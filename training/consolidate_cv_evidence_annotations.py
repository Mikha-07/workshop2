#!/usr/bin/env python3
"""Consolidate CV evidence annotations while preserving label provenance.

Reads local JSONL only. The original annotation file is treated as user-reviewed
only because the operator explicitly supplies it via --reviewed-annotations.
Claude expansion suggestions remain provisional and are never called gold.
Validation/test tasks are exported without labels.
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
import re
import unicodedata

LABELS = {
    "mentioned_only",
    "demonstrated_in_project",
    "demonstrated_in_work",
    "demonstrated_elsewhere",
    "not_relevant_or_false_positive",
}
SPLITS = {"train", "validation", "test"}


def read_jsonl(path: Path) -> list[dict]:
    rows = []
    with path.open(encoding="utf-8") as handle:
        for line_no, line in enumerate(handle, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path.name}:{line_no}: invalid JSON") from exc
            if not isinstance(row, dict):
                raise ValueError(f"{path.name}:{line_no}: expected object")
            rows.append(row)
    return rows


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    with temp.open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
        handle.flush()
    temp.replace(path)


def passage_key(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", str(value or "")).casefold().split())


def index_tasks(rows: list[dict], source: str) -> dict[str, dict]:
    indexed = {}
    for number, row in enumerate(rows, 1):
        task_id = str(row.get("task_id") or "").strip()
        if not task_id or task_id in indexed:
            raise ValueError(f"{source} task row {number}: missing/duplicate task_id")
        if row.get("split") not in SPLITS:
            raise ValueError(f"{source} task {task_id}: invalid split")
        if row.get("gold_label") is not None:
            raise ValueError(f"{source} task {task_id}: expected null gold_label")
        if not row.get("student_group") or not row.get("skill_id") or not row.get("passage"):
            raise ValueError(f"{source} task {task_id}: missing grouping/evidence fields")
        indexed[task_id] = row
    return indexed


def index_annotations(rows: list[dict], tasks: dict[str, dict], source: str,
                      provenance: str, is_gold: bool) -> dict[str, dict]:
    indexed = {}
    for number, row in enumerate(rows, 1):
        task_id = str(row.get("task_id") or "").strip()
        if not task_id or task_id in indexed:
            raise ValueError(f"{source} annotation row {number}: missing/duplicate task_id")
        if task_id not in tasks:
            raise ValueError(f"{source} annotation {task_id}: unknown task_id")
        if row.get("label") not in LABELS:
            raise ValueError(f"{source} annotation {task_id}: invalid label")
        if tasks[task_id]["split"] != "train":
            # Holdout suggestions are intentionally discarded, never consolidated.
            continue
        indexed[task_id] = {
            "label": row["label"],
            "note": str(row.get("note") or "")[:1000],
            "reviewed_at_utc": row.get("reviewed_at_utc"),
            "label_provenance": provenance,
            "is_gold_label": is_gold,
            "requires_human_review": not is_gold,
        }
    expected = {tid for tid, task in tasks.items() if task["split"] == "train"}
    missing = expected - set(indexed)
    if missing:
        raise ValueError(
            f"{source}: {len(missing)} training annotations missing; "
            f"first missing task_id: {sorted(missing)[0]}"
        )
    unexpected = set(indexed) - expected
    if unexpected:
        raise ValueError(f"{source}: annotation/task split mismatch")
    return indexed


def consolidate(base_tasks: list[dict], reviewed_annotations: list[dict],
                expansion_tasks: list[dict], ai_annotations: list[dict],
                output_dir: Path) -> dict:
    base = index_tasks(base_tasks, "base")
    expansion = index_tasks(expansion_tasks, "expansion")
    overlap = set(base) & set(expansion)
    if overlap:
        raise ValueError(f"Task ID collision between sources: {sorted(overlap)[0]}")

    all_tasks = {**base, **expansion}
    group_splits: dict[str, str] = {}
    cross_split_evidence: dict[tuple[str, str], str] = {}
    for task_id, task in all_tasks.items():
        group = str(task["student_group"])
        split = task["split"]
        prior = group_splits.setdefault(group, split)
        if prior != split:
            raise ValueError("A student_group appears in multiple splits")
        evidence = (str(task["skill_id"]), passage_key(task["passage"]))
        prior_split = cross_split_evidence.setdefault(evidence, split)
        if prior_split != split:
            raise ValueError("Duplicate skill/passage evidence crosses data splits")

    reviewed = index_annotations(
        reviewed_annotations, base, "reviewed source",
        "user_confirmed_review_of_original_245", True,
    )
    provisional = index_annotations(
        ai_annotations, expansion, "Claude V2 source",
        "claude_ai_suggestion_v2_unverified", False,
    )
    if set(reviewed) & set(provisional):
        raise ValueError("Annotation task IDs overlap between sources")

    combined = []
    for source_tasks, annotations in ((base, reviewed), (expansion, provisional)):
        for task_id, task in source_tasks.items():
            if task["split"] != "train":
                continue
            annotation = annotations[task_id]
            combined.append({
                **task,
                "label": annotation["label"],
                "gold_label": annotation["label"] if annotation["is_gold_label"] else None,
                "suggested_label": None if annotation["is_gold_label"] else annotation["label"],
                "label_provenance": annotation["label_provenance"],
                "is_gold_label": annotation["is_gold_label"],
                "requires_human_review": annotation["requires_human_review"],
                "reviewer_note": annotation["note"],
                "reviewed_at_utc": annotation["reviewed_at_utc"],
            })
    combined.sort(key=lambda row: (row["label_provenance"], row["task_id"]))

    validation = [dict(row, gold_label=None, label=None) for row in all_tasks.values()
                  if row["split"] == "validation"]
    test = [dict(row, gold_label=None, label=None) for row in all_tasks.values()
            if row["split"] == "test"]

    human_rows = [row for row in combined if row["is_gold_label"]]
    ai_rows = [row for row in combined if not row["is_gold_label"]]
    counts = Counter(row["label"] for row in combined)
    human_counts = Counter(row["label"] for row in human_rows)
    ai_counts = Counter(row["label"] for row in ai_rows)
    split_counts = Counter(row["split"] for row in all_tasks.values())

    output_dir.mkdir(parents=True, exist_ok=True)
    write_jsonl(output_dir / "cv_evidence_train_combined_experimental.jsonl", combined)
    write_jsonl(output_dir / "cv_evidence_train_user_reviewed.jsonl", human_rows)
    write_jsonl(output_dir / "cv_evidence_train_ai_provisional.jsonl", ai_rows)
    write_jsonl(output_dir / "cv_evidence_validation_unlabelled.jsonl", validation)
    write_jsonl(output_dir / "cv_evidence_test_unlabelled.jsonl", test)

    report = {
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "status": "passed",
        "source_task_counts": {"base": len(base), "alias_expansion_v2": len(expansion)},
        "training_rows": {
            "user_reviewed_original": len(human_rows),
            "ai_provisional_v2": len(ai_rows),
            "combined_experimental": len(combined),
        },
        "holdout_tasks_unlabelled": {
            "validation": len(validation),
            "test": len(test),
        },
        "combined_label_counts": {label: counts[label] for label in sorted(LABELS)},
        "user_reviewed_label_counts": {label: human_counts[label] for label in sorted(LABELS)},
        "ai_provisional_label_counts": {label: ai_counts[label] for label in sorted(LABELS)},
        "student_groups": len(group_splits),
        "student_groups_by_split": {
            split: len({str(row["student_group"]) for row in all_tasks.values()
                        if row["split"] == split})
            for split in sorted(SPLITS)
        },
        "cross_split_student_leakage": 0,
        "cross_split_duplicate_evidence": 0,
        "outputs": [
            "cv_evidence_train_combined_experimental.jsonl",
            "cv_evidence_train_user_reviewed.jsonl",
            "cv_evidence_train_ai_provisional.jsonl",
            "cv_evidence_validation_unlabelled.jsonl",
            "cv_evidence_test_unlabelled.jsonl",
        ],
        "limitations": [
            "The 245 original labels are treated as user-reviewed based on the operator's explicit confirmation; this script cannot independently verify semantic correctness.",
            "The 106 V2 Claude labels are provisional suggestions, not gold labels. The combined file is experimental only.",
            "The AI-provisional subset must not be used as gold data or for final evaluation.",
            "Validation/test labels are discarded and both holdout files remain unlabelled.",
            "Structural checks do not prove that passages support their labels.",
        ],
    }
    (output_dir / "cv_evidence_consolidation_audit.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return report


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-tasks", required=True, type=Path)
    parser.add_argument("--reviewed-annotations", required=True, type=Path)
    parser.add_argument("--v2-tasks", required=True, type=Path)
    parser.add_argument("--v2-annotations", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)
    report = consolidate(
        read_jsonl(args.base_tasks), read_jsonl(args.reviewed_annotations),
        read_jsonl(args.v2_tasks), read_jsonl(args.v2_annotations), args.out,
    )
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
