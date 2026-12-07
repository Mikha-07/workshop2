#!/usr/bin/env python3
"""Privacy-safe aggregate audit of alias-expansion annotation suggestions.

Prints counts by alias, skill and extraction status. Never prints passages,
task IDs, student IDs or CV IDs. Only training-split suggestions are analysed.
"""
from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path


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


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tasks", required=True, type=Path)
    parser.add_argument("--annotations", required=True, type=Path)
    parser.add_argument("--top", type=int, default=30)
    args = parser.parse_args(argv)

    tasks = {
        str(row.get("task_id")): row
        for row in read_jsonl(args.tasks)
        if row.get("split") == "train"
    }
    annotations = {}
    duplicate_ids = set()
    for row in read_jsonl(args.annotations):
        tid = str(row.get("task_id", "")).strip()
        if tid in annotations:
            duplicate_ids.add(tid)
        annotations[tid] = row

    alias_stats = defaultdict(Counter)
    skill_stats = defaultdict(Counter)
    review_stats = defaultdict(Counter)
    matched_tasks = 0
    unlabelled = 0
    for tid, task in tasks.items():
        ann = annotations.get(tid)
        if not ann or ann.get("label") not in {
            "mentioned_only", "demonstrated_in_project", "demonstrated_in_work",
            "demonstrated_elsewhere", "not_relevant_or_false_positive"
        }:
            unlabelled += 1
            continue
        label = ann["label"]
        matched_tasks += 1
        skill = str(task.get("skill_name") or "UNKNOWN")
        status = str(task.get("extraction_review_status") or "UNKNOWN")
        skill_stats[skill][label] += 1
        review_stats[status][label] += 1
        aliases = task.get("alias_matches") or ["(no alias field)"]
        for alias in set(str(a).casefold() for a in aliases):
            alias_stats[alias][label] += 1

    fp = "not_relevant_or_false_positive"
    def line(key, c):
        total = sum(c.values())
        rate = 100 * c[fp] / total if total else 0
        return {
            "name": key,
            "total": total,
            "false_positive": c[fp],
            "false_positive_percent": round(rate, 1),
            "mentioned_only": c["mentioned_only"],
            "demonstrated_in_project": c["demonstrated_in_project"],
            "demonstrated_in_work": c["demonstrated_in_work"],
            "demonstrated_elsewhere": c["demonstrated_elsewhere"],
        }

    alias_rows = [line(k, v) for k, v in alias_stats.items()]
    alias_rows.sort(key=lambda x: (x["false_positive"], x["total"]), reverse=True)
    skill_rows = [line(k, v) for k, v in skill_stats.items()]
    skill_rows.sort(key=lambda x: (x["false_positive"], x["total"]), reverse=True)
    review_rows = [line(k, v) for k, v in review_stats.items()]

    report = {
        "training_tasks": len(tasks),
        "matched_valid_suggestions": matched_tasks,
        "unlabelled_or_invalid_training_tasks": unlabelled,
        "duplicate_annotation_ids": len(duplicate_ids),
        "overall_label_counts": dict(Counter(
            annotations[tid]["label"] for tid in tasks
            if tid in annotations and annotations[tid].get("label") in {
                "mentioned_only", "demonstrated_in_project", "demonstrated_in_work",
                "demonstrated_elsewhere", fp
            }
        )),
        "top_aliases_by_false_positive_count": alias_rows[:max(1, args.top)],
        "skills_by_false_positive_count": skill_rows[:max(1, args.top)],
        "labels_by_extraction_review_status": review_rows,
        "privacy": "Aggregate counts only; no passages, task IDs or personal identifiers.",
    }
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
