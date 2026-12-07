#!/usr/bin/env python3
"""Validate Claude-assisted CV evidence annotations against a local task JSONL.

The script is local-only: it does not access PostgreSQL or upload CV passages.
It checks the training split only and writes a clean, UI-compatible suggestion
file plus a privacy-safe summary report. AI suggestions are never called gold.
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
    parser.add_argument("--tasks", required=True, type=Path,
                        help="cv_evidence_alias_expansion_tasks.jsonl")
    parser.add_argument("--annotations", required=True, type=Path,
                        help="Claude-produced annotation JSONL")
    parser.add_argument("--out", type=Path,
                        help="clean output path (default: <annotations stem>_validated.jsonl)")
    parser.add_argument("--report", type=Path,
                        help="summary report path (default: <annotations stem>_audit.json)")
    args = parser.parse_args(argv)

    tasks = read_jsonl(args.tasks)
    train_tasks = [r for r in tasks if r.get("split") == "train"]
    expected_list = [str(r.get("task_id", "")) for r in train_tasks]
    if any(not x for x in expected_list):
        parser.error("Task file contains a training row without task_id")
    if len(expected_list) != len(set(expected_list)):
        parser.error("Task file contains duplicate training task IDs")
    expected = set(expected_list)

    raw_annotations = read_jsonl(args.annotations)
    seen: set[str] = set()
    duplicates: list[str] = []
    unknown: list[str] = []
    invalid: list[str] = []
    missing_id = 0
    accepted: dict[str, dict] = {}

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
        if task_id not in expected:
            unknown.append(task_id)
            continue
        if label not in LABELS:
            invalid.append(task_id)
            continue
        note = str(row.get("note", "")).strip()
        if len(note) > 1000:
            note = note[:1000]
        accepted[task_id] = {
            "task_id": task_id,
            "label": label,
            "note": note,
            "reviewed_at_utc": str(row.get("reviewed_at_utc") or datetime.now(timezone.utc).isoformat()),
            "annotation_source": "claude_ai_suggestion",
            "requires_human_review": True,
        }

    missing = sorted(expected - set(accepted))
    counts = Counter(row["label"] for row in accepted.values())
    out_path = args.out or args.annotations.with_name(args.annotations.stem + "_validated.jsonl")
    report_path = args.report or args.annotations.with_name(args.annotations.stem + "_audit.json")
    ordered = [accepted[task_id] for task_id in expected_list if task_id in accepted]
    write_jsonl(out_path, ordered)

    report = {
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "status": "complete" if not (missing or duplicates or unknown or invalid or missing_id) else "needs_correction",
        "annotation_source": "Claude AI suggestions; not human-verified gold labels",
        "tasks_total": len(tasks),
        "expected_training_tasks": len(expected),
        "received_annotation_rows": len(raw_annotations),
        "valid_unique_annotations": len(accepted),
        "missing_annotations": len(missing),
        "duplicate_task_ids": len(duplicates),
        "unknown_or_non_training_task_ids": len(unknown),
        "invalid_label_task_ids": len(invalid),
        "rows_missing_task_id": missing_id,
        "label_counts": {label: counts.get(label, 0) for label in sorted(LABELS)},
        "outputs": {
            "validated_suggestions": str(out_path.resolve()),
            "audit_report": str(report_path.resolve()),
        },
        "privacy": "Report contains counts only; no CV passages or task IDs.",
        "note": "Do not train on these as gold labels until a human reviewer verifies them.",
    }
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if report["status"] == "complete" else 2


if __name__ == "__main__":
    raise SystemExit(main())
