#!/usr/bin/env python3
"""Validate Claude-assisted CV evidence annotations against a local task JSONL.

Local-only. Checks every task (including holdout IDs), but writes training
suggestions only. Validation/test labels are counted as received and excluded
from the training output. AI suggestions are never treated as gold labels.
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

LABELS = {
    "mentioned_only",
    "demonstrated_in_project",
    "demonstrated_in_work",
    "demonstrated_elsewhere",
    "not_relevant_or_false_positive",
}


def read_jsonl(path: Path) -> list[dict]:
    rows = []
    with path.open("r", encoding="utf-8") as handle:
        for line_no, line in enumerate(handle, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path.name}:{line_no}: invalid JSON: {exc}") from exc
            if not isinstance(row, dict):
                raise ValueError(f"{path.name}:{line_no}: expected a JSON object")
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


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tasks", required=True, type=Path)
    parser.add_argument("--annotations", required=True, type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args(argv)

    tasks = read_jsonl(args.tasks)
    task_by_id: dict[str, dict] = {}
    for line_no, row in enumerate(tasks, 1):
        task_id = str(row.get("task_id", "")).strip()
        if not task_id:
            parser.error(f"Task row {line_no} has no task_id")
        if task_id in task_by_id:
            parser.error(f"Duplicate task_id in task file: {task_id}")
        task_by_id[task_id] = row

    expected_train = {
        tid for tid, task in task_by_id.items() if task.get("split") == "train"
    }
    expected_all = set(task_by_id)
    raw_annotations = read_jsonl(args.annotations)

    seen: set[str] = set()
    duplicates: list[str] = []
    unknown: list[str] = []
    invalid: list[str] = []
    missing_id = 0
    accepted_train: dict[str, dict] = {}
    accepted_holdout: set[str] = set()

    for row in raw_annotations:
        task_id = str(row.get("task_id", "")).strip()
        label = row.get("label")
        if not task_id:
            missing_id += 1
            continue
        if task_id in seen:
            duplicates.append(task_id)
            continue
        seen.add(task_id)
        if task_id not in expected_all:
            unknown.append(task_id)
            continue
        if label not in LABELS:
            invalid.append(task_id)
            continue
        task = task_by_id[task_id]
        if task.get("split") != "train":
            accepted_holdout.add(task_id)
            continue
        note = str(row.get("note", "")).strip()
        if len(note) > 1000:
            note = note[:1000]
        accepted_train[task_id] = {
            "task_id": task_id,
            "label": label,
            "note": note,
            "reviewed_at_utc": str(
                row.get("reviewed_at_utc") or datetime.now(timezone.utc).isoformat()
            ),
            "annotation_source": "claude_ai_suggestion",
            "requires_human_review": True,
        }

    missing_train = sorted(expected_train - set(accepted_train))
    missing_all = sorted(expected_all - (set(accepted_train) | accepted_holdout))
    train_counts = Counter(row["label"] for row in accepted_train.values())
    out_path = args.out or args.annotations.with_name(args.annotations.stem + "_validated.jsonl")
    report_path = args.report or args.annotations.with_name(args.annotations.stem + "_audit.json")
    ordered = [
        accepted_train[tid] for tid, task in task_by_id.items()
        if task.get("split") == "train" and tid in accepted_train
    ]
    write_jsonl(out_path, ordered)

    problems = bool(missing_all or duplicates or unknown or invalid or missing_id)
    report = {
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "status": "complete" if not problems else "needs_correction",
        "annotation_source": "Claude AI suggestions; not human-verified gold labels",
        "tasks_total": len(tasks),
        "expected_training_tasks": len(expected_train),
        "expected_validation_test_tasks": len(expected_all - expected_train),
        "received_annotation_rows": len(raw_annotations),
        "valid_training_suggestions": len(accepted_train),
        "valid_validation_test_annotations_excluded_from_training": len(accepted_holdout),
        "missing_training_annotations": len(missing_train),
        "missing_annotations_all_splits": len(missing_all),
        "duplicate_task_ids": len(duplicates),
        "unknown_task_ids": len(unknown),
        "invalid_label_task_ids": len(invalid),
        "rows_missing_task_id": missing_id,
        "training_label_counts": {
            label: train_counts.get(label, 0) for label in sorted(LABELS)
        },
        "outputs": {
            "training_suggestions_only": str(out_path.resolve()),
            "audit_report": str(report_path.resolve()),
        },
        "privacy": "Report contains counts only; no CV passages or task IDs.",
        "note": (
            "Validation/test annotations were excluded from the training file. "
            "Do not train on Claude suggestions as gold labels until human verification."
        ),
    }
    report_path.write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if report["status"] == "complete" else 2


if __name__ == "__main__":
    raise SystemExit(main())
