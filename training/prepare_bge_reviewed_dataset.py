#!/usr/bin/env python3
"""Prepare reviewed directional BGE pairs with leakage-safe pair-group splits.

Input is the human-reviewed output of select_bge_review_pairs.py. Every
unordered skill pair stays in one split, including both directions, so a
reverse pair can never leak from train into validation/test.
"""
from __future__ import annotations

import argparse
import json
import random
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows = []
    with path.open(encoding="utf-8") as handle:
        for line_no, line in enumerate(handle, 1):
            if not line.strip():
                continue
            row = json.loads(line)
            if not isinstance(row, dict):
                raise ValueError(f"{path}:{line_no}: expected a JSON object")
            rows.append(row)
    return rows


def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def validate_reviewed_rows(rows: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """Validate labels and group all directional rows by unordered pair."""
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    task_ids = set()
    direction_keys = set()
    for index, row in enumerate(rows, 1):
        task_id = str(row.get("task_id") or "").strip()
        group_id = str(row.get("pair_group_id") or "").strip()
        label = row.get("label")
        if not task_id or not group_id:
            raise ValueError(f"Row {index}: task_id and pair_group_id are required")
        if task_id in task_ids:
            raise ValueError(f"Duplicate task_id: {task_id}")
        task_ids.add(task_id)
        if type(label) is not int or label not in (0, 1):
            raise ValueError(f"Row {index}: label must be human-reviewed integer 0 or 1")
        for field in ("text1", "text2"):
            if not str(row.get(field) or "").strip():
                raise ValueError(f"Row {index}: {field} is required")
        vacancy_id = row.get("vacancy_skill_id")
        student_id = row.get("student_skill_id")
        if type(vacancy_id) is not int or type(student_id) is not int:
            raise ValueError(f"Row {index}: directional skill IDs must be integers")
        direction = (group_id, vacancy_id, student_id)
        if direction in direction_keys:
            raise ValueError(f"Duplicate direction in pair group {group_id}")
        direction_keys.add(direction)
        if vacancy_id == student_id:
            raise ValueError(f"Self-pair is invalid: {group_id}")
        expected_group_id = f"{min(vacancy_id, student_id)}:{max(vacancy_id, student_id)}"
        if group_id != expected_group_id:
            raise ValueError(f"Pair group ID {group_id} does not match skill IDs {expected_group_id}")
        groups[group_id].append(row)

    if not groups:
        raise ValueError("No reviewed rows found")

    for group_id, group_rows in groups.items():
        if len(group_rows) != 2:
            raise ValueError(f"Pair group {group_id} must contain both directions")
        ids = {
            (r["vacancy_skill_id"], r["student_skill_id"])
            for r in group_rows
        }
        a, b = next(iter(ids))
        if (b, a) not in ids:
            raise ValueError(f"Pair group {group_id} has duplicate/non-reverse directions")
    return groups


def split_reviewed_rows(
    rows: list[dict[str, Any]],
    seed: int = 20261209,
    train_fraction: float = 0.70,
    validation_fraction: float = 0.15,
) -> dict[str, list[dict[str, Any]]]:
    if not 0 < train_fraction < 1 or not 0 < validation_fraction < 1:
        raise ValueError("Split fractions must be between zero and one")
    if train_fraction + validation_fraction >= 1:
        raise ValueError("Fractions must leave a test split")

    groups = validate_reviewed_rows(rows)
    group_ids = sorted(groups)
    if len(group_ids) < 10:
        raise ValueError("At least 10 unordered skill pairs are required for grouped splitting")

    rng = random.Random(seed)
    rng.shuffle(group_ids)
    total = len(group_ids)
    n_train = max(1, round(total * train_fraction))
    n_validation = max(1, round(total * validation_fraction))
    if n_train + n_validation >= total:
        n_train = total - 2
        n_validation = 1

    assignment = {}
    for group_id in group_ids[:n_train]:
        assignment[group_id] = "train"
    for group_id in group_ids[n_train:n_train + n_validation]:
        assignment[group_id] = "validation"
    for group_id in group_ids[n_train + n_validation:]:
        assignment[group_id] = "test"

    result = {"train": [], "validation": [], "test": []}
    for group_id, group_rows in groups.items():
        split = assignment[group_id]
        for row in group_rows:
            result[split].append({
                "task_id": row["task_id"],
                "pair_group_id": group_id,
                "vacancy_skill_id": row["vacancy_skill_id"],
                "student_skill_id": row["student_skill_id"],
                "text1": row["text1"],
                "text2": row["text2"],
                "label": row["label"],
                "label_provenance": row.get("label_provenance") or "human_review_required",
                "label_reason": row.get("label_reason"),
                "split": split,
            })

    for split_rows in result.values():
        split_rows.sort(key=lambda row: row["task_id"])

    split_group_ids = {
        name: {row["pair_group_id"] for row in split_rows}
        for name, split_rows in result.items()
    }
    if (split_group_ids["train"] & split_group_ids["validation"]
            or split_group_ids["train"] & split_group_ids["test"]
            or split_group_ids["validation"] & split_group_ids["test"]):
        raise AssertionError("Unordered pair leakage detected")

    for name, split_rows in result.items():
        labels = {row["label"] for row in split_rows}
        if labels != {0, 1}:
            raise ValueError(
                f"{name} split must contain both labels; found {sorted(labels)}. "
                "Review more pairs or change the split seed."
            )
    return result


def prepare(input_path: Path, output: Path, seed: int = 20261209) -> dict[str, Any]:
    source_rows = read_jsonl(input_path)
    splits = split_reviewed_rows(source_rows, seed=seed)
    output.mkdir(parents=True, exist_ok=True)
    for name, split_rows in splits.items():
        write_jsonl(output / f"bge_{name}.jsonl", split_rows)

    counts = {}
    for name, split_rows in splits.items():
        labels = Counter(row["label"] for row in split_rows)
        counts[name] = {
            "directional_rows": len(split_rows),
            "unordered_pairs": len({row["pair_group_id"] for row in split_rows}),
            "positive": labels[1],
            "negative": labels[0],
        }
    report = {
        "status": "ready_for_colab_finetuning",
        "base_model": "BAAI/bge-small-en-v1.5",
        "input_reviewed_rows": len(source_rows),
        "reviewed_unordered_pairs": len({row["pair_group_id"] for row in source_rows}),
        "split_counts": counts,
        "random_seed": seed,
        "split_policy": "unordered pair groups; both directions stay in the same split",
        "label_policy": "only existing human-reviewed 0/1 labels are accepted; no pseudo-labels",
        "evaluation_policy": (
            "select threshold on validation only; evaluate test once with that fixed threshold"
        ),
        "limitations": [
            "Human labels should be independently checked for consistency.",
            "The test set is only independent if it has not been used for model or threshold tuning.",
            "This experiment does not deploy or replace the production matcher.",
        ],
    }
    (output / "bge_dataset_summary.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    return report


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reviewed", type=Path, required=True,
                        help="human-reviewed JSONL created from bge_review_batch_*.jsonl")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--random-seed", type=int, default=20261209)
    args = parser.parse_args(argv)
    report = prepare(args.reviewed, args.out, args.random_seed)
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
