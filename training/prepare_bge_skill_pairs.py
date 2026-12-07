#!/usr/bin/env python3
"""Audit BGE skill-pair seed labels and prepare a review queue for Colab.

Existing seed labels are preserved as legacy single-reviewer labels. They are
not split into train/validation/test and are not presented as an independent
evaluation set. Unlabelled catalogue pairs remain unlabelled.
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
            row = json.loads(line)
            if not isinstance(row, dict):
                raise ValueError(f"{path.name}:{line_no}: expected JSON object")
            rows.append(row)
    return rows


def write_jsonl(path: Path, rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def pair_key(row: dict) -> tuple[str, str]:
    a = str(row.get("skill1", "")).strip().casefold()
    b = str(row.get("skill2", "")).strip().casefold()
    if not a or not b:
        raise ValueError("Every BGE pair must have both skill names")
    if a == b:
        raise ValueError(f"Self-pair is not valid: {a}")
    return tuple(sorted((a, b)))


def prepare(seed_rows: list[dict], unlabelled_rows: list[dict], output: Path) -> dict:
    seen: dict[tuple[str, str], int] = {}
    for index, row in enumerate(seed_rows, 1):
        if row.get("label") not in (0, 1):
            raise ValueError(f"Seed row {index}: label must be integer 0 or 1")
        key = pair_key(row)
        if key in seen:
            if seen[key] != row["label"]:
                raise ValueError(f"Conflicting labels for skill pair: {key}")
            raise ValueError(f"Duplicate seed pair: {key}")
        seen[key] = row["label"]

    unlabelled_seen = set()
    for index, row in enumerate(unlabelled_rows, 1):
        if row.get("label") is not None:
            raise ValueError(f"Unlabelled row {index}: label must remain null")
        key = pair_key(row)
        if key in unlabelled_seen:
            raise ValueError(f"Duplicate unlabelled pair: {key}")
        if key in seen:
            raise ValueError(f"Pair appears in both seed and unlabelled queue: {key}")
        unlabelled_seen.add(key)

    counts = Counter(row["label"] for row in seed_rows)
    output.mkdir(parents=True, exist_ok=True)
    # Keep provenance and labels intact; do not call these gold labels.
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
        "legacy_seed_pair_count": len(seed_rows),
        "legacy_positive_count": counts[1],
        "legacy_negative_count": counts[0],
        "unlabelled_catalogue_pair_count": len(unlabelled_rows),
        "duplicate_seed_pairs": 0,
        "conflicting_seed_labels": 0,
        "unlabelled_pairs_with_labels": 0,
        "independent_holdout_created": False,
        "limitations": [
            "Legacy seed labels are single-reviewer labels and require independent review.",
            "Legacy seed pairs are not an independent validation or test set.",
            "No train/validation/test split is created from the small legacy seed set.",
            "Catalogue pairs remain unlabelled; category and vacancy co-occurrence are not similarity labels.",
        ],
    }
    (output / "bge_pair_audit.json").write_text(
        json.dumps(summary, indent=2) + "\n", encoding="utf-8"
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
