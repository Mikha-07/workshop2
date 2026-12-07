#!/usr/bin/env python3
"""Build privacy-minimised BGE and CV-intelligence datasets from LI-Match AI.

The PostgreSQL connection is forced read-only at both connection and
transaction level. This script never inserts, updates, or deletes database
records. It exports skill-pair review data and CV evidence annotation tasks;
it does not turn unreviewed extraction output into ground-truth labels.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import hmac
import itertools
import json
import os
import re
import secrets
import sys
import unicodedata
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
CODE = ROOT / "Code"
DEFAULT_OUTPUT_ROOT = ROOT / "training" / "exports"

EMAIL_RE = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.I)
PHONE_RE = re.compile(r"(?<!\w)(?:\+?60|0)\s?\d{1,2}[- ]?\d{3,4}[- ]?\d{4}(?!\w)")
MATRIC_RE = re.compile(r"\b[B-D]\d{7,10}\b", re.I)
GENERIC_PHONE_RE = re.compile(r"(?<!\w)\+?\d[\d\s().-]{7,}\d(?!\w)")
URL_RE = re.compile(r"\b(?:https?://|www\.)\S+", re.I)
CONTACT_LINE_RE = re.compile(
    r"^\s*(?:email|e-mail|phone|mobile|contact|matric(?:ulation)?\s*(?:no|number)?|"
    r"address|current\s+location|location|linkedin|portfolio\s+url)\s*[:\-].*$",
    re.I,
)


def load_environment() -> None:
    """Load Code/.env when python-dotenv is installed; never print its values."""
    try:
        from dotenv import load_dotenv
        load_dotenv(CODE / ".env")
    except ImportError:
        pass


def read_python_assignment(path: Path, variable: str) -> Any:
    """Read a literal assignment from a Python file without importing app code."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in tree.body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if any(isinstance(target, ast.Name) and target.id == variable for target in targets):
                return ast.literal_eval(node.value)
    raise ValueError(f"Could not find a literal {variable} assignment in {path}")


def load_seed_pairs() -> list[tuple[str, str, int]]:
    pairs = read_python_assignment(CODE / "skillmatch_eval.py", "PAIRS")
    cleaned = []
    for item in pairs:
        if not isinstance(item, (tuple, list)) or len(item) != 3:
            raise ValueError("Unexpected PAIRS entry in Code/skillmatch_eval.py")
        left, right, label = item
        if label not in (0, 1):
            raise ValueError(f"Invalid seed label: {label!r}")
        cleaned.append((str(left), str(right), int(label)))
    return cleaned


def load_aliases() -> dict[str, str]:
    try:
        value = read_python_assignment(CODE / "skillmatch.py", "ALIASES")
        return {str(key): str(alias) for key, alias in value.items()}
    except (OSError, ValueError, SyntaxError):
        return {}


def skill_text(name: str, aliases: dict[str, str]) -> str:
    alias = aliases.get(name, "").strip()
    return f"{name}. {alias}".strip() if alias else name


def get_split_secret() -> bytes:
    """Create a local-only HMAC key so student IDs never leave the process."""
    secret_path = ROOT / "training" / ".dataset_split_secret"
    secret_path.parent.mkdir(parents=True, exist_ok=True)
    if secret_path.exists():
        secret = secret_path.read_bytes()
    else:
        secret = secrets.token_bytes(32)
        fd = os.open(secret_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(secret)
    if len(secret) < 32:
        raise RuntimeError(f"{secret_path} is invalid; remove it locally and rerun.")
    return secret


def pseudonym(secret: bytes, kind: str, raw_id: Any) -> str:
    digest = hmac.new(secret, f"{kind}:{raw_id}".encode(), hashlib.sha256).hexdigest()
    return digest[:20]


def normalise_passage(text: str) -> str:
    """Stable comparison key for duplicate-evidence grouping."""
    return " ".join(unicodedata.normalize("NFKC", str(text or "")).casefold().split())


def _component_roots(tasks: list[dict[str, Any]]) -> set[str]:
    students = {str(task["student_group"]) for task in tasks}
    parent = {student: student for student in students}

    def find(student: str) -> str:
        if parent[student] != student:
            parent[student] = find(parent[student])
        return parent[student]

    evidence_students: dict[tuple[str, str], list[str]] = {}
    for task in tasks:
        key = (str(task["skill_id"]), normalise_passage(task["passage"]))
        evidence_students.setdefault(key, []).append(str(task["student_group"]))
    for members in evidence_students.values():
        for member in members[1:]:
            left, right = find(members[0]), find(member)
            if left != right:
                parent[right] = left
    return {find(student) for student in students}


def assign_grouped_splits(tasks: list[dict[str, Any]], secret: bytes) -> dict[str, str]:
    """Balance students while keeping identical skill/passage evidence in one split."""
    students = {str(task["student_group"]) for task in tasks}
    if len(students) < 3:
        return {student: "train" for student in students}

    parent = {student: student for student in students}

    def find(student: str) -> str:
        if parent[student] != student:
            parent[student] = find(parent[student])
        return parent[student]

    def union(left: str, right: str) -> None:
        root_left, root_right = find(left), find(right)
        if root_left != root_right:
            parent[root_right] = root_left

    evidence_students: dict[tuple[str, str], list[str]] = {}
    for task in tasks:
        key = (str(task["skill_id"]), normalise_passage(task["passage"]))
        evidence_students.setdefault(key, []).append(str(task["student_group"]))
    for members in evidence_students.values():
        for member in members[1:]:
            union(members[0], member)

    components: dict[str, list[str]] = {}
    for student in students:
        components.setdefault(find(student), []).append(student)

    total = len(students)
    train_target = max(1, round(total * 0.70))
    validation_target = max(1, round(total * 0.15))
    test_target = max(1, total - train_target - validation_target)
    targets = {"train": train_target, "validation": validation_target, "test": test_target}
    while sum(targets.values()) > total:
        targets["train"] -= 1

    def order(item: tuple[str, list[str]]) -> tuple[int, str]:
        members = sorted(item[1])
        digest = hmac.new(secret, ("component:" + "|".join(members)).encode(), hashlib.sha256).hexdigest()
        return (-len(members), digest)

    used = {name: 0 for name in targets}
    assigned: dict[str, str] = {}
    tie_order = {"train": 2, "validation": 1, "test": 0}
    for _, members in sorted(components.items(), key=order):
        split = max(targets, key=lambda name: (targets[name] - used[name], tie_order[name]))
        for student in members:
            assigned[student] = split
        used[split] += len(members)
    return assigned


def redact_text(text: str, sensitive_values: list[Any] | None = None) -> str:
    """Remove direct identifiers and invisible control/format characters."""
    cleaned = unicodedata.normalize("NFKC", str(text or ""))
    cleaned = "".join(
        char if char in "\\n\\r\\t" or unicodedata.category(char) not in {"Cc", "Cf", "Cs"}
        else " "
        for char in cleaned
    )
    for value in sensitive_values or []:
        candidate = str(value or "").strip()
        if len(candidate) >= 3:
            cleaned = re.sub(re.escape(candidate), "[REDACTED]", cleaned, flags=re.I)
    cleaned = EMAIL_RE.sub("[REDACTED_EMAIL]", cleaned)
    cleaned = PHONE_RE.sub("[REDACTED_PHONE]", cleaned)
    cleaned = MATRIC_RE.sub("[REDACTED_ID]", cleaned)
    cleaned = GENERIC_PHONE_RE.sub("[REDACTED_PHONE]", cleaned)
    cleaned = URL_RE.sub("[REDACTED_URL]", cleaned)
    lines = []
    for line in cleaned.replace("\r", "\n").splitlines():
        line = " ".join(line.split()).strip()
        if not line or CONTACT_LINE_RE.match(line):
            continue
        lines.append(line)
    return "\n".join(lines)


def split_passages(text: str, max_chars: int = 700) -> list[str]:
    """Split sanitised text into short line/sentence passages."""
    passages: list[str] = []
    for line in (text or "").splitlines():
        pieces = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9])", line)
        for piece in pieces:
            piece = " ".join(piece.split()).strip()
            if not piece:
                continue
            if len(piece) <= max_chars:
                passages.append(piece)
            else:
                for start in range(0, len(piece), max_chars):
                    chunk = piece[start:start + max_chars].strip()
                    if chunk:
                        passages.append(chunk)
    return passages


def contains_skill(passage: str, name: str) -> bool:
    pattern = r"(?<![A-Za-z0-9])" + re.escape(name) + r"(?![A-Za-z0-9])"
    return bool(re.search(pattern, passage, re.I))


def jsonl_write(path: Path, rows: list[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def connect_read_only():
    """Open a PostgreSQL connection that rejects writes at server level."""
    load_environment()
    dsn = os.environ.get("DATABASE_URL")
    if not dsn:
        raise RuntimeError(
            "DATABASE_URL is missing. Set it in Code/.env or your environment. "
            "Use a read-only database role where possible."
        )
    try:
        import psycopg2
        from psycopg2.extras import RealDictCursor
    except ImportError as exc:
        raise RuntimeError("Install psycopg2-binary before running the exporter.") from exc

    conn = psycopg2.connect(
        dsn,
        connect_timeout=15,
        cursor_factory=RealDictCursor,
    )
    conn.set_session(readonly=True, autocommit=False)
    return conn


def fetch_database() -> dict[str, list[dict[str, Any]]]:
    """Fetch only fields needed for preparation, in one read-only transaction."""
    queries = {
        "skills": """
            SELECT skill_id, skill_name, category
            FROM skill ORDER BY skill_id
        """,
        "student_skill_quality": """
            SELECT source::text AS source, is_confirmed, COUNT(*) AS total
            FROM student_skill GROUP BY source, is_confirmed
            ORDER BY source, is_confirmed
        """,
        "vacancy_skill_demand": """
            SELECT vs.skill_id, s.skill_name, COUNT(*) AS vacancy_count,
                   COUNT(*) FILTER (WHERE vs.is_required) AS required_count
            FROM vacancy_skill vs
            JOIN skill s ON s.skill_id = vs.skill_id
            GROUP BY vs.skill_id, s.skill_name
            ORDER BY vacancy_count DESC, s.skill_name
        """,
        # CV extraction columns differ between deployed database revisions.
        # The exporter discovers the live schema and selects only columns that
        # actually exist; absent optional metadata is returned as NULL.
        "cvs": None,
    }

    conn = connect_read_only()
    try:
        with conn.cursor() as cur:
            cur.execute("SET TRANSACTION READ ONLY")
            cur.execute("SET LOCAL statement_timeout = '60s'")
            data = {}
            for name, sql in queries.items():
                if name == "cvs":
                    cur.execute(
                        """
                        SELECT column_name
                        FROM information_schema.columns
                        WHERE table_schema = current_schema()
                          AND table_name = 'cv_extraction'
                        """
                    )
                    extraction_columns = {row["column_name"] for row in cur.fetchall()}
                    optional = {
                        "extracted_name": (
                            "e.extracted_name" if "extracted_name" in extraction_columns
                            else "NULL::text"
                        ),
                        "extracted_skills": (
                            "e.extracted_skills" if "extracted_skills" in extraction_columns
                            else "NULL::jsonb"
                        ),
                        "extracted_experience": (
                            "e.extracted_experience" if "extracted_experience" in extraction_columns
                            else "NULL::jsonb"
                        ),
                        "review_status": (
                            "e.review_status::text" if "review_status" in extraction_columns
                            else "'no_extraction'::text"
                        ),
                    }
                    sql = f"""
                        SELECT c.cv_id, c.student_id, c.parsed_text,
                               {optional['extracted_name']} AS extracted_name,
                               {optional['extracted_skills']} AS extracted_skills,
                               {optional['extracted_experience']} AS extracted_experience,
                               {optional['review_status']} AS review_status
                        FROM student_cv c
                        LEFT JOIN LATERAL (
                            SELECT *
                            FROM cv_extraction
                            WHERE cv_id = c.cv_id
                            ORDER BY extraction_id DESC
                            LIMIT 1
                        ) e ON TRUE
                        WHERE c.parsed_text IS NOT NULL
                          AND btrim(c.parsed_text) <> ''
                        ORDER BY c.cv_id
                    """
                cur.execute(sql)
                data[name] = [dict(row) for row in cur.fetchall()]
        conn.rollback()
        return data
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def build_bge_data(
    skills: list[dict[str, Any]],
    vacancy_demand: list[dict[str, Any]],
    seed_pairs: list[tuple[str, str, int]],
    aliases: dict[str, str],
):
    by_name = {str(row["skill_name"]).casefold(): row for row in skills}
    labelled, missing = [], []
    seen = set()
    for left, right, label in seed_pairs:
        a, b = by_name.get(left.casefold()), by_name.get(right.casefold())
        if not a or not b:
            missing.append(left if not a else right)
            continue
        key = (left.casefold(), right.casefold(), label)
        if key in seen:
            continue
        seen.add(key)
        labelled.append({
            "sentence1": skill_text(a["skill_name"], aliases),
            "sentence2": skill_text(b["skill_name"], aliases),
            "label": label,
            "skill1": a["skill_name"],
            "skill2": b["skill_name"],
            "source": "Code/skillmatch_eval.py:PAIRS",
            "label_provenance": "existing manually authored seed; requires independent review",
            "split": "seed_only_not_a_holdout",
        })

    unlabelled = []
    for left, right in itertools.combinations(sorted(skills, key=lambda x: x["skill_id"]), 2):
        unlabelled.append({
            "sentence1": skill_text(left["skill_name"], aliases),
            "sentence2": skill_text(right["skill_name"], aliases),
            "skill1_id": left["skill_id"],
            "skill2_id": right["skill_id"],
            "skill1": left["skill_name"],
            "skill2": right["skill_name"],
            "label": None,
            "label_status": "needs_human_review",
        })

    demand = [{
        "skill_name": row["skill_name"],
        "vacancy_count": int(row["vacancy_count"]),
        "required_count": int(row["required_count"]),
        "use": "context_only_not_a_similarity_label",
    } for row in vacancy_demand]
    return labelled, unlabelled, missing, demand


def validate_cv_annotations(tasks: list[dict[str, Any]]) -> None:
    """Fail closed if labels, control characters, or split leakage are detected."""
    ids = [task["task_id"] for task in tasks]
    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate CV annotation task_id values detected.")
    student_splits: dict[str, set[str]] = {}
    evidence_splits: dict[tuple[str, str], set[str]] = {}
    for task in tasks:
        if task.get("gold_label") is not None:
            raise ValueError("CV annotation tasks must remain unlabelled until human review.")
        if not task.get("passage", "").strip():
            raise ValueError("An empty CV passage was generated.")
        if any(
            unicodedata.category(char) in {"Cc", "Cf", "Cs"} and char not in "\\n\\r\\t"
            for char in task["passage"]
        ):
            raise ValueError("A CV passage still contains an invisible control/format character.")
        student_splits.setdefault(str(task["student_group"]), set()).add(task["split"])
        key = (str(task["skill_id"]), normalise_passage(task["passage"]))
        evidence_splits.setdefault(key, set()).add(task["split"])
    if any(len(splits) > 1 for splits in student_splits.values()):
        raise ValueError("A student's CV tasks were assigned to more than one split.")
    if any(len(splits) > 1 for splits in evidence_splits.values()):
        raise ValueError("Identical skill/passage evidence leaked across dataset splits.")


def build_cv_annotations(
    cvs: list[dict[str, Any]],
    skills: list[dict[str, Any]],
    secret: bytes,
):
    """Create anonymised, passage-level review tasks; all gold labels stay null."""
    skill_by_id = {int(row["skill_id"]): row for row in skills}
    tasks = []
    counts: Counter = Counter()

    for cv in cvs:
        student_key = pseudonym(secret, "student", cv["student_id"])
        cv_key = pseudonym(secret, "cv", cv["cv_id"])
        extracted = cv.get("extracted_skills") or []
        review_status = str(cv.get("review_status") or "no_extraction")
        if not isinstance(extracted, list):
            extracted = []

        extracted_candidate_ids = set()
        candidate_ids = []
        for item in extracted:
            if isinstance(item, dict):
                try:
                    sid = int(item.get("skill_id"))
                except (TypeError, ValueError):
                    continue
                if sid in skill_by_id:
                    extracted_candidate_ids.add(sid)
                    if sid not in candidate_ids:
                        candidate_ids.append(sid)

        structured = cv.get("extracted_experience") or {}
        if not isinstance(structured, dict):
            structured = {}
        sensitive = [
            cv.get("extracted_name"), structured.get("name"),
            structured.get("email"), structured.get("phone"),
            structured.get("matric_no"), structured.get("location"),
        ]
        safe_text = redact_text(cv.get("parsed_text", ""), sensitive)
        passages = split_passages(safe_text)

        # Add exact catalogue mentions even when the extraction supplied some
        # candidates; this recovers additional skill evidence and paraphrase
        # review opportunities without assigning any labels automatically.
        for row in skills:
            sid = int(row["skill_id"])
            if sid not in candidate_ids and any(
                contains_skill(p, row["skill_name"]) for p in passages
            ):
                candidate_ids.append(sid)

        for sid in candidate_ids:
            skill = skill_by_id[sid]
            matching = [p for p in passages if contains_skill(p, skill["skill_name"])]
            for index, passage in enumerate(matching[:5]):
                tasks.append({
                    "task_id": f"{cv_key}:{sid}:{index}",
                    "student_group": student_key,
                    "cv_group": cv_key,
                    "skill_id": sid,
                    "skill_name": skill["skill_name"],
                    "passage": passage,
                    "extraction_review_status": review_status,
                    "candidate_source": (
                        "extraction_candidate" if sid in extracted_candidate_ids
                        else "catalogue_mention_candidate"
                    ),
                    "gold_label": None,
                    "label_status": "needs_human_review",
                    "allowed_labels": [
                        "mentioned_only", "demonstrated_in_project",
                        "demonstrated_in_work", "demonstrated_elsewhere",
                        "not_relevant_or_false_positive",
                    ],
                })
                counts["cv_annotation_tasks"] += 1
        counts["parsed_cvs"] += 1
        counts[f"cvs_{review_status}"] += 1

    split_by_student = assign_grouped_splits(tasks, secret)
    for task in tasks:
        task["split"] = split_by_student[str(task["student_group"])]

    counts["cv_annotation_tasks"] = len(tasks)
    counts["cv_unique_student_groups"] = len(split_by_student)
    counts["cv_leakage_components"] = len(_component_roots(tasks))
    counts["cv_unique_passages"] = len({normalise_passage(task["passage"]) for task in tasks})
    counts["cv_unique_skill_passage_pairs"] = len({
        (str(task["skill_id"]), normalise_passage(task["passage"])) for task in tasks
    })
    counts["cv_tasks_with_control_chars"] = sum(
        any(unicodedata.category(char) in {"Cc", "Cf", "Cs"} and char not in "\\n\\r\\t"
            for char in task["passage"])
        for task in tasks
    )
    for split_name in ("train", "validation", "test"):
        counts[f"cv_tasks_{split_name}"] = sum(task["split"] == split_name for task in tasks)
        counts[f"cv_students_{split_name}"] = len({
            task["student_group"] for task in tasks if task["split"] == split_name
        })
    validate_cv_annotations(tasks)
    return tasks, counts


def write_outputs(data, output: Path, secret: bytes):
    output.mkdir(parents=True, exist_ok=True)
    aliases = load_aliases()
    seed_pairs = load_seed_pairs()
    bge_labelled, bge_unlabelled, missing, demand = build_bge_data(
        data["skills"], data["vacancy_skill_demand"], seed_pairs, aliases
    )
    cv_tasks, cv_counts = build_cv_annotations(data["cvs"], data["skills"], secret)

    jsonl_write(output / "bge_seed_pairs.jsonl", bge_labelled)
    jsonl_write(output / "bge_pairs_needing_review.jsonl", bge_unlabelled)
    validate_cv_annotations(cv_tasks)
    jsonl_write(output / "cv_evidence_annotation_tasks.jsonl", cv_tasks)
    jsonl_write(output / "vacancy_skill_demand_context.jsonl", demand)

    summary = {
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "privacy": {
            "raw_student_ids_exported": False,
            "raw_cv_ids_exported": False,
            "full_cv_text_exported": False,
            "automated_direct_identifier_redaction_applied": True,
            "manual_redaction_review_required": True,
            "production_database_modified": False,
            "split_secret_stored_locally_outside_export": True,
        },
        "counts": {
            "catalogue_skills": len(data["skills"]),
            "student_skill_quality_groups": len(data["student_skill_quality"]),
            "vacancy_skill_demand_rows": len(demand),
            "parsed_cv_records": len(data["cvs"]),
            "bge_seed_pairs_exported": len(bge_labelled),
            "bge_catalogue_pairs_unlabelled": len(bge_unlabelled),
            "bge_seed_pairs_missing_catalogue_skill": len(missing),
            **dict(cv_counts),
        },
        "missing_seed_pair_skill_names": sorted(set(missing)),
        "student_skill_quality": [
            {**row, "total": int(row["total"])}
            for row in data["student_skill_quality"]
        ],
        "important_limitations": [
            "Existing BGE seed labels are small and are not an independent holdout set.",
            "Catalogue pairs are unlabelled; no similarity labels are inferred from category or co-occurrence.",
            "Every CV passage has gold_label=null until a human annotator reviews it.",
            "CV extraction review status is metadata, not a passage-level evidence label.",
            "CV splits keep each student together and also group students sharing identical skill/passage evidence to prevent leakage.",
            "Split allocation is deterministic for the current student/evidence groups and local HMAC secret; a changed dataset can change allocations.",
            "Review and correct redactions before sharing any export outside the project.",
        ],
    }
    (output / "dataset_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, default=str) + "\n",
        encoding="utf-8",
    )
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out", type=Path,
        help="output directory (default: training/exports/<UTC timestamp>)",
    )
    args = parser.parse_args(argv)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    output = args.out or (DEFAULT_OUTPUT_ROOT / f"run-{stamp}")

    try:
        secret = get_split_secret()
        data = fetch_database()
        summary = write_outputs(data, output, secret)
    except Exception as exc:
        print(f"Dataset preparation failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1

    print(f"Dataset export complete: {output}")
    print(json.dumps(summary["counts"], indent=2))
    print("Database mode: read-only; no production records were changed.")
    print("Review dataset_summary.json and manually inspect redaction quality before sharing.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
