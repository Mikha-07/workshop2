#!/usr/bin/env python3
"""Audit BGE skill-pair seed labels and prepare a review queue for Colab.

The operational pair is directional: skill1 is the vacancy's wanted skill
and skill2 is the student's held skill. Never collapse reversed pairs.
Existing seed labels remain legacy single-reviewer labels, not holdout data.
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from datetime import datetime, timezone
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
                raise ValueError(f"{path.name}:{line_no}: invalid JSON: {exc.msg}") from exc
            if not isinstance(row, dict):
                raise ValueError(f"{path.name}:{line_no}: expected JSON object")
            rows.append(row)
    return rows


def write_jsonl(path: Path, rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8", newline="\\n") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\\n")


def pair_key(row: dict) -> tuple[str, str]:
    """Keep wanted/held order; operational transfer labels need not be symmetric."""
    a = str(row.get("skill1", "")).strip().casefold()
    b = str(row.get("skill2", "")).strip().casefold()
    if not a or not b:
        raise ValueError("Every BGE pair must have both skill names")
    if a == b:
        raise ValueError(f"Self-pair is not valid: {a}")
    return a, b


def prepare(seed_rows: list[dict], unlabelled_rows: list[dict], output: Path) -> dict:
    seen: dict[tuple[str, str], int] = {}
    for index, row in enumerate(seed_rows, 1):
        label = row.get("label")
        if type(label) is not int or label not in (0, 1):
            raise ValueError(f"Seed row {index}: label must be integer 0 or 1")
        key = pair_key(row)
        if key in seen:
            if seen[key] != label:
                raise ValueError(f"Conflicting labels for directed skill pair: {key}")
            raise ValueError(f"Duplicate seed pair: {key}")
        seen[key] = label

    unlabelled_seen = set()
    for index, row in enumerate(unlabelled_rows, 1):
        if "label" not in row or row["label"] is not None:
            raise ValueError(f"Unlabelled row {index}: label must remain null")
        key = pair_key(row)
        if key in unlabelled_seen:
            raise ValueError(f"Duplicate unlabelled directed pair: {key}")
        if key in seen:
            raise ValueError(f"Directed pair appears in both seed and unlabelled queue: {key}")
        unlabelled_seen.add(key)

    counts = Counter(row["label"] for row in seed_rows)
    output.mkdir(parents=True, exist_ok=True)
    write_jsonl(output / "bge_legacy_seed_pairs_for_review.jsonl", [
        {**row, "review_status": "legacy_label_needs_independent_review"}
        for row in seed_rows
    ])
    write_jsonl(output / "bge_catalogue_pairs_unlabelled.jsonl", [
        {**row, "label": None, "label_status": "needs_human_review"}
        for row in unlabelled_rows
    ])
    summary = {
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "status": "passed",
        "pair_direction": "skill1_vacancy_wanted_skill__skill2_student_held_skill",
        "duplicate_seed_pairs": 0,
        "conflicting_seed_labels": 0,
        "legacy_seed_pair_count": len(seed_rows),
        "legacy_positive_count": counts[1],
        "legacy_negative_count": counts[0],
        "unlabelled_catalogue_pair_count": len(unlabelled_rows),
        "unlabelled_pairs_with_labels": 0,
        "independent_holdout_created": False,
        "limitations": [
            "Legacy seed labels are single-reviewer labels and require independent review.",
            "Legacy seed pairs are not an independent validation or test set.",
            "Reversed pairs are distinct because labels describe vacancy-wanted versus student-held skill transfer.",
            "No train/validation/test split is created from the small legacy seed set.",
            "Catalogue pairs remain unlabelled; category and vacancy co-occurrence are not similarity labels.",
        ],
    }
    (output / "bge_pair_audit.json").write_text(
        json.dumps(summary, indent=2) + "\\n", encoding="utf-8"
    )
    return summary


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", required=True, type=Path)
    parser.add_argument("--unlabelled", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)
    summary = prepare(read_jsonl(args.seed), read_jsonl(args.unlabelled), args.out)
    print(json.dumps(summary, indent=2))
    print(f"Prepared files: {args.out.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
