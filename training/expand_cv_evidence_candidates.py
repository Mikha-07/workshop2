#!/usr/bin/env python3
"""Create extra CV evidence annotation tasks from distinctive skill aliases.

This is a local, read-only expansion pass. It imports the Stage 2 read-only
exporter, reuses its redaction and pseudonymisation functions, and never writes
to PostgreSQL. Alias matches are candidates only: every label remains null and
requires human review.
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from prepare_dataset import (
    fetch_database,
    get_split_secret,
    load_aliases,
    normalise_passage,
    pseudonym,
    redact_text,
    split_passages,
)

LABELS = [
    "mentioned_only",
    "demonstrated_in_project",
    "demonstrated_in_work",
    "demonstrated_elsewhere",
    "not_relevant_or_false_positive",
]
SPLITS = ("train", "validation", "test")
GENERIC_ALIASES = {
    "api", "app", "apps", "backend", "class", "code", "component",
    "database", "development", "frontend", "framework", "html", "http",
    "javascript", "json", "language", "model", "programming", "query",
    "server", "software", "sql", "web",
    # High-frequency, low-specificity terms found in the first alias audit.
    # These often occur in unrelated CV contexts and do not identify a skill.
    "python", "application", "prototype", "project", "analysis", "learning",
    "support", "management", "network", "design", "training", "requirements",
    "machine", "testing", "native", "structured", "document", "interface",
    "customer", "single", "page",
}


def alias_terms(value: str) -> list[str]:
    """Keep distinctive aliases; discard broad words likely to match by chance."""
    terms = []
    for raw in re.split(r"[,;|\s]+", str(value or "")):
        term = " ".join(raw.casefold().split()).strip()
        if not term or term in GENERIC_ALIASES or len(term) < 4:
            continue
        if term not in terms:
            terms.append(term)
    return terms


def contains_term(passage: str, term: str) -> bool:
    pattern = r"(?<![A-Za-z0-9])" + re.escape(term) + r"(?![A-Za-z0-9])"
    return bool(re.search(pattern, passage, re.I))


def split_for_student(student_group: str, existing: dict[str, str], secret: bytes) -> str:
    """Preserve existing export splits; assign previously unseen groups deterministically."""
    if student_group in existing:
        return existing[student_group]
    digest = hmac.new(
        secret, ("expansion-split:" + student_group).encode(), hashlib.sha256
    ).digest()
    bucket = int.from_bytes(digest[:4], "big") % 100
    return "train" if bucket < 70 else "validation" if bucket < 85 else "test"


def build_alias_expansion_tasks(
    cvs: list[dict[str, Any]],
    skills: list[dict[str, Any]],
    base_tasks: list[dict[str, Any]],
    secret: bytes,
    aliases: dict[str, str],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Find alias-only evidence absent from the original exact-name task set."""
    skill_by_id = {int(row["skill_id"]): row for row in skills}
    aliases_by_id = {
        sid: alias_terms(aliases.get(str(row["skill_name"]), ""))
        for sid, row in skill_by_id.items()
    }
    existing_student_splits: dict[str, str] = {}
    existing_evidence = set()
    for task in base_tasks:
        group = str(task["student_group"])
        split = str(task["split"])
        previous = existing_student_splits.setdefault(group, split)
        if previous != split:
            raise ValueError("Base task file assigns one student to multiple splits")
        existing_evidence.add((
            str(task["skill_id"]), normalise_passage(task["passage"])
        ))

    expanded: dict[tuple[str, str, str], dict[str, Any]] = {}
    counts: Counter = Counter()
    for cv in cvs:
        student_group = pseudonym(secret, "student", cv["student_id"])
        cv_group = pseudonym(secret, "cv", cv["cv_id"])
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
        split = split_for_student(student_group, existing_student_splits, secret)

        for sid, skill in skill_by_id.items():
            terms = aliases_by_id.get(sid, [])
            if not terms:
                continue
            for passage in passages:
                if any(contains_term(passage, term) for term in terms):
                    evidence_key = (str(sid), normalise_passage(passage))
                    # Do not move existing validation/test evidence into train or
                    # create duplicate annotation work for already-reviewed tasks.
                    if evidence_key in existing_evidence:
                        continue
                    key = (cv_group, str(sid), evidence_key[1])
                    if key in expanded:
                        expanded[key]["occurrence_count"] += 1
                        continue
                    digest = hashlib.sha256(
                        (cv_group + "|" + str(sid) + "|" + evidence_key[1]).encode()
                    ).hexdigest()[:16]
                    expanded[key] = {
                        "task_id": f"alias:{cv_group}:{sid}:{digest}",
                        "student_group": student_group,
                        "cv_group": cv_group,
                        "skill_id": sid,
                        "skill_name": skill["skill_name"],
                        "passage": passage,
                        "candidate_source": "distinctive_alias_mention_candidate",
                        "alias_matches": [
                            term for term in terms if contains_term(passage, term)
                        ],
                        "extraction_review_status": str(
                            cv.get("review_status") or "no_extraction"
                        ),
                        "split": split,
                        "gold_label": None,
                        "label_status": "needs_human_review",
                        "allowed_labels": LABELS,
                        "occurrence_count": 1,
                    }
                    counts["alias_candidate_occurrences"] += 1

    tasks = list(expanded.values())
    counts["unique_alias_tasks"] = len(tasks)
    counts["students_with_alias_tasks"] = len({
        row["student_group"] for row in tasks
    })
    counts["tasks_train"] = sum(row["split"] == "train" for row in tasks)
    counts["tasks_validation"] = sum(row["split"] == "validation" for row in tasks)
    counts["tasks_test"] = sum(row["split"] == "test" for row in tasks)
    summary = {
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "status": "candidate_queue_created",
        "counts": dict(counts),
        "label_counts": {label: 0 for label in LABELS},
        "policy": [
            "All alias matches are unlabelled candidates, never automatic evidence labels.",
            "Only distinctive aliases of at least four characters are considered; generic and empirically high-noise aliases are excluded.",
            "Existing exact-name tasks are excluded to avoid duplicate annotation work.",
            "Existing student train/validation/test assignments are preserved.",
            "Validation and test candidates remain unlabelled and are never included in training annotations.",
            "Alias matching may produce false positives; human review is mandatory.",
            "High-noise terms identified by the first annotation audit are excluded from future candidate generation.",
        ],
        "limitations": [
            "This expands recall of candidate discovery, not the number of independently verified examples.",
            "It cannot guarantee examples for demonstrated_in_work or other rare labels.",
            "Automated redaction is imperfect; inspect local output before sharing.",
        ],
    }
    return tasks, summary


def read_jsonl(path: Path) -> list[dict]:
    rows = []
    with path.open(encoding="utf-8") as handle:
        for line_no, line in enumerate(handle, 1):
            if line.strip():
                row = json.loads(line)
                if not isinstance(row, dict):
                    raise ValueError(f"Expected JSON object at line {line_no}")
                rows.append(row)
    return rows


def write_jsonl(path: Path, rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-tasks", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)
    base_tasks = read_jsonl(args.base_tasks)
    secret = get_split_secret()
    data = fetch_database()  # server-enforced read-only transaction
    tasks, summary = build_alias_expansion_tasks(
        data["cvs"], data["skills"], base_tasks, secret, load_aliases()
    )
    args.out.mkdir(parents=True, exist_ok=True)
    write_jsonl(args.out / "cv_evidence_alias_expansion_tasks.jsonl", tasks)
    (args.out / "cv_evidence_alias_expansion_summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    print(f"Expansion queue: {args.out.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
