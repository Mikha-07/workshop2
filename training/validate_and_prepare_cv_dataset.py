#!/usr/bin/env python3
"""Validate reviewed CV evidence labels and prepare split-safe Colab JSONL files.

This tool reads local export files only. It never connects to PostgreSQL, edits
source tasks, changes annotations, or uploads CV passages anywhere.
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
SPLITS = ("train", "validation", "test")


def read_jsonl(path: Path) -> list[dict]:
    rows = []
    with path.open(encoding="utf-8") as handle:
        for line_no, line in enumerate(handle, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path.name}:{line_no}: invalid JSON: {exc}") from exc
            if not isinstance(row, dict):
                raise ValueError(f"{path.name}:{line_no}: each JSONL row must be an object")
            rows.append(row)
    return rows


def write_jsonl(path: Path, rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def audit(tasks: list[dict], annotations: list[dict]) -> tuple[dict, dict[str, dict]]:
    task_by_id = {}
    for index, task in enumerate(tasks, 1):
        task_id = task.get("task_id")
        if not task_id or task_id in task_by_id:
            raise ValueError(f"Task row {index}: missing or duplicate task_id")
        if task.get("split") not in SPLITS:
            raise ValueError(f"Task {task_id}: invalid split {task.get('split')!r}")
        if task.get("gold_label") is not None:
            raise ValueError(f"Task {task_id}: source task must have gold_label=null")
        if not task.get("passage") or not task.get("skill_name"):
            raise ValueError(f"Task {task_id}: passage or skill_name is missing")
        task_by_id[task_id] = task

    annotation_by_id = {}
    for index, annotation in enumerate(annotations, 1):
        task_id = annotation.get("task_id")
        if not task_id or task_id in annotation_by_id:
            raise ValueError(f"Annotation row {index}: missing or duplicate task_id")
        if task_id not in task_by_id:
            raise ValueError(f"Annotation {task_id}: task_id does not exist in task file")
        if task_by_id[task_id]["split"] != "train":
            raise ValueError(f"Annotation {task_id}: validation/test labels are not allowed")
        if annotation.get("label") not in LABELS:
            raise ValueError(f"Annotation {task_id}: invalid label {annotation.get('label')!r}")
        annotation_by_id[task_id] = annotation

    train_ids = {key for key, row in task_by_id.items() if row["split"] == "train"}
    missing = sorted(train_ids - annotation_by_id.keys())
    if missing:
        raise ValueError(
            f"{len(missing)} training tasks have no annotation; "
            f"first missing task_id: {missing[0]}"
        )

    label_counts = Counter(row["label"] for row in annotation_by_id.values())
    split_counts = Counter(row["split"] for row in task_by_id.values())
    stale_ai_note_count = sum(
        "AI-suggested; please verify" in str(row.get("note", ""))
        for row in annotation_by_id.values()
    )
    summary = {
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "status": "passed",
        "task_counts": {split: split_counts[split] for split in SPLITS},
        "annotation_count": len(annotation_by_id),
        "label_counts": {label: label_counts[label] for label in sorted(LABELS)},
        "missing_train_annotations": 0,
        "validation_test_annotations": 0,
        "stale_ai_suggestion_note_count": stale_ai_note_count,
        "limitations": [
            "This audit checks IDs, labels, split boundaries and completeness; it does not independently judge semantic correctness of each passage-label pair.",
            "Reviewer notes are preserved verbatim. AI-suggestion wording is flagged for manual cleanup, never silently rewritten.",
            "Validation and test tasks remain unlabelled and are not included in the training file.",
        ],
    }
    return summary, annotation_by_id


def prepare(task_path: Path, annotation_path: Path, output_dir: Path) -> dict:
    tasks = read_jsonl(task_path)
    annotations = read_jsonl(annotation_path)
    summary, annotation_by_id = audit(tasks, annotations)

    train_rows = []
    validation_rows = []
    test_rows = []
    for task in tasks:
        split = task["split"]
        if split == "train":
            row = dict(task)
            annotation = annotation_by_id[row["task_id"]]
            row["gold_label"] = annotation["label"]
            row["label_status"] = "human_reviewed"
            row["reviewed_at_utc"] = annotation.get("reviewed_at_utc")
            row["reviewer_note"] = annotation.get("note", "")
            train_rows.append(row)
        elif split == "validation":
            validation_rows.append(dict(task))
        else:
            test_rows.append(dict(task))

    output_dir.mkdir(parents=True, exist_ok=True)
    write_jsonl(output_dir / "cv_evidence_train.jsonl", train_rows)
    write_jsonl(output_dir / "cv_evidence_validation_unlabelled.jsonl", validation_rows)
    write_jsonl(output_dir / "cv_evidence_test_unlabelled.jsonl", test_rows)
    (output_dir / "cv_evidence_audit.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return summary


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tasks", required=True, type=Path)
    parser.add_argument("--annotations", required=True, type=Path)
    parser.add_argument("--out", type=Path, help="output folder (default: beside annotation file)")
    args = parser.parse_args(argv)
    output = (args.out or args.annotations.resolve().parent / "colab_ready").resolve()
    summary = prepare(args.tasks.resolve(), args.annotations.resolve(), output)
    print(json.dumps(summary, indent=2))
    print(f"Prepared files: {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
