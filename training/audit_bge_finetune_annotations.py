#!/usr/bin/env python3
"""Audit directional BGE skill-transfer annotations against the source task file.

This tool checks file integrity, task coverage, both directions per pair,
provenance, and label distribution. It deliberately does NOT infer labels:
semantic transferability cannot be established from BGE similarity alone.
"""
from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path


IDENTITY_FIELDS = ("task_id", "skill1_id", "skill2_id", "skill1", "skill2", "sentence1", "sentence2")


def read_jsonl(path: Path) -> list[dict]:
    rows = []
    with path.open(encoding="utf-8") as handle:
        for line_no, line in enumerate(handle, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{line_no}: invalid JSON: {exc.msg}") from exc
            if not isinstance(row, dict):
                raise ValueError(f"{path}:{line_no}: expected a JSON object")
            rows.append(row)
    return rows


def directed_id(row: dict) -> str:
    a, b = row.get("skill1_id"), row.get("skill2_id")
    if type(a) is not int or type(b) is not int or a == b:
        raise ValueError(f"Invalid skill IDs in task {row.get('task_id')!r}")
    expected = f"{a}:{b}"
    if row.get("task_id") != expected:
        raise ValueError(f"task_id {row.get('task_id')!r} should be {expected!r}")
    return expected


def audit(tasks: list[dict], annotations: list[dict]) -> dict:
    task_by_id = {}
    for row in tasks:
        key = directed_id(row)
        if key in task_by_id:
            raise ValueError(f"Duplicate source task: {key}")
        task_by_id[key] = row

    annotation_by_id = {}
    for row in annotations:
        key = directed_id(row)
        if key in annotation_by_id:
            raise ValueError(f"Duplicate annotation: {key}")
        if key not in task_by_id:
            raise ValueError(f"Annotation refers to unknown task: {key}")
        source = task_by_id[key]
        for field in IDENTITY_FIELDS:
            if row.get(field) != source.get(field):
                raise ValueError(
                    f"{key}: {field} differs from source task "
                    f"({row.get(field)!r} != {source.get(field)!r})"
                )
        label = row.get("label")
        if type(label) is not int or label not in (0, 1):
            raise ValueError(f"{key}: label must be integer 0 or 1")
        if not str(row.get("label_provenance", "")).strip():
            raise ValueError(f"{key}: missing label_provenance")
        if not str(row.get("label_reason", "")).strip():
            raise ValueError(f"{key}: missing label_reason")
        annotation_by_id[key] = row

    missing = sorted(set(task_by_id) - set(annotation_by_id))
    if missing:
        raise ValueError(
            f"Missing {len(missing)} annotations; first missing IDs: {', '.join(missing[:10])}"
        )

    task_pairs = defaultdict(set)
    pair_labels = defaultdict(dict)
    for row in annotations:
        a, b = row["skill1_id"], row["skill2_id"]
        pair = tuple(sorted((a, b)))
        task_pairs[pair].add((a, b))
        pair_labels[pair][(a, b)] = row["label"]

    incomplete_pairs = [
        pair for pair, directions in task_pairs.items()
        if directions != {(pair[0], pair[1]), (pair[1], pair[0])}
    ]
    if incomplete_pairs:
        raise ValueError(
            f"{len(incomplete_pairs)} unordered pairs are missing a reverse direction"
        )

    counts = Counter(str(row["label"]) for row in annotations)
    total = len(annotations)
    positives = counts["1"]
    negatives = counts["0"]
    positive_rate = positives / total if total else 0.0
    positive_pairs = sum(1 for labels in pair_labels.values() if 1 in labels.values())
    mixed_direction_pairs = sum(
        1 for labels in pair_labels.values() if set(labels.values()) == {0, 1}
    )

    warnings = []
    if positives == 0 or negatives == 0:
        warnings.append("Only one class is present; supervised binary fine-tuning cannot proceed.")
    elif positive_rate < 0.10:
        warnings.append(
            "Positive class is below 10%; inspect label policy and examples before training. "
            "Do not change labels merely to force balance."
        )
    if positive_pairs == 0:
        warnings.append("No unordered pair has a positive direction.")
    if len(task_by_id) != len(annotations):
        warnings.append("Source and annotation row counts differ.")

    return {
        "status": "structurally_valid_with_warnings" if warnings else "structurally_valid",
        "source_task_count": len(tasks),
        "annotation_count": total,
        "unordered_pair_count": len(task_pairs),
        "label_counts": {"0": negatives, "1": positives},
        "positive_rate": positive_rate,
        "unordered_pairs_with_any_positive_direction": positive_pairs,
        "unordered_pairs_with_mixed_direction_labels": mixed_direction_pairs,
        "missing_task_count": len(missing),
        "duplicate_task_count": 0,
        "missing_provenance_count": 0,
        "missing_reason_count": 0,
        "warnings": warnings,
        "semantic_correctness_verified": False,
        "note": (
            "Structural validation does not establish whether a skill can practically "
            "satisfy another skill. Labels remain provisional unless independently reviewed."
        ),
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tasks", type=Path, required=True,
                        help="Original bge_finetune_review_tasks.jsonl")
    parser.add_argument("--annotations", type=Path, required=True,
                        help="Completed annotations JSONL")
    parser.add_argument("--out", type=Path, default=None,
                        help="Optional path for a JSON audit report")
    args = parser.parse_args(argv)

    try:
        report = audit(read_jsonl(args.tasks), read_jsonl(args.annotations))
    except (OSError, ValueError) as exc:
        parser.exit(2, f"Validation failed: {exc}\n")

    rendered = json.dumps(report, indent=2)
    print(rendered)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(rendered + "\n", encoding="utf-8")
        print(f"Audit saved to: {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
