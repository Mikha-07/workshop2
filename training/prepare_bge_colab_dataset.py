#!/usr/bin/env python3
"""Prepare a clean, pair-grouped BGE fine-tuning dataset for Google Colab.

Uses only the existing manually authored labels in Code/skillmatch_eval.py,
as exported to bge_seed_pairs.jsonl. Catalogue data supplies stable skill IDs.
No labels are inferred from BGE similarity, co-occurrence, or CV content.
"""
from __future__ import annotations

import argparse
import json
import random
from collections import Counter, defaultdict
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
                raise ValueError(f"{path}:{line_no}: expected a JSON object")
            rows.append(row)
    return rows


def write_jsonl(path: Path, rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def make_skill_id_map(catalogue_rows: list[dict]) -> dict[str, int]:
    result: dict[str, int] = {}
    for row in catalogue_rows:
        for side in (1, 2):
            name = str(row.get(f"skill{side}", "")).strip()
            skill_id = row.get(f"skill{side}_id")
            if name and type(skill_id) is int:
                old = result.setdefault(name.casefold(), skill_id)
                if old != skill_id:
                    raise ValueError(f"Conflicting IDs for catalogue skill {name!r}")
    if not result:
        raise ValueError("No skill ID mappings found in catalogue pair file")
    return result


def split_pairs(seed_rows: list[dict], catalogue_rows: list[dict], seed: int = 20261208,
                train_fraction: float = 0.70, validation_fraction: float = 0.15
                ) -> dict[str, list[dict]]:
    if not 0 < train_fraction < 1 or not 0 < validation_fraction < 1:
        raise ValueError("Split fractions must be between zero and one")
    if train_fraction + validation_fraction >= 1:
        raise ValueError("Fractions must leave a test split")

    id_map = make_skill_id_map(catalogue_rows)
    seen_pairs: set[tuple[int, int]] = set()
    buckets: dict[int, list[dict]] = defaultdict(list)
    for index, row in enumerate(seed_rows, 1):
        label = row.get("label")
        if type(label) is not int or label not in (0, 1):
            raise ValueError(f"Seed row {index}: label must be integer 0 or 1")
        name1, name2 = str(row.get("skill1", "")).strip(), str(row.get("skill2", "")).strip()
        if not name1 or not name2 or name1.casefold() == name2.casefold():
            raise ValueError(f"Seed row {index}: invalid skill names")
        try:
            id1, id2 = id_map[name1.casefold()], id_map[name2.casefold()]
        except KeyError as exc:
            raise ValueError(f"Skill missing from catalogue ID map: {exc.args[0]}") from exc
        pair_key = tuple(sorted((id1, id2)))
        if pair_key in seen_pairs:
            raise ValueError(f"Duplicate unordered seed pair: {name1!r} / {name2!r}")
        seen_pairs.add(pair_key)
        sentence1 = str(row.get("sentence1") or name1).strip()
        sentence2 = str(row.get("sentence2") or name2).strip()
        buckets[label].append({
            "task_id": f"{id1}:{id2}",
            "skill1_id": id1,
            "skill2_id": id2,
            "skill1": name1,
            "skill2": name2,
            "text1": f"Vacancy requires: {sentence1}",
            "text2": f"Student has: {sentence2}",
            "label": label,
            "label_provenance": "existing_manually_authored_skillmatch_eval_seed",
            "source": "Code/skillmatch_eval.py:PAIRS",
        })

    if set(buckets) != {0, 1}:
        raise ValueError("Both positive and negative seed labels are required")
    if min(len(buckets[0]), len(buckets[1])) < 3:
        raise ValueError("At least three examples of each label are required for splitting")

    rng = random.Random(seed)
    result = {"train": [], "validation": [], "test": []}
    for label in (0, 1):
        rows = buckets[label][:]
        rng.shuffle(rows)
        n = len(rows)
        n_train = max(1, round(n * train_fraction))
        n_val = max(1, round(n * validation_fraction))
        if n_train + n_val >= n:
            n_train = n - 2
            n_val = 1
        result["train"].extend({**r, "split": "train"} for r in rows[:n_train])
        result["validation"].extend(
            {**r, "split": "validation"} for r in rows[n_train:n_train + n_val]
        )
        result["test"].extend(
            {**r, "split": "test"} for r in rows[n_train + n_val:]
        )

    for rows in result.values():
        rows.sort(key=lambda row: row["task_id"])
    return result


def prepare(seed_path: Path, catalogue_path: Path, output: Path, seed: int = 20261208) -> dict:
    seed_rows = read_jsonl(seed_path)
    catalogue_rows = read_jsonl(catalogue_path)
    splits = split_pairs(seed_rows, catalogue_rows, seed=seed)
    output.mkdir(parents=True, exist_ok=True)
    for name, rows in splits.items():
        write_jsonl(output / f"bge_{name}.jsonl", rows)

    counts = {
        name: {
            "rows": len(rows),
            "positive": sum(r["label"] == 1 for r in rows),
            "negative": sum(r["label"] == 0 for r in rows),
            "unordered_pairs": len({tuple(sorted((r["skill1_id"], r["skill2_id"]))) for r in rows}),
        }
        for name, rows in splits.items()
    }
    report = {
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "status": "prepared_for_colab_experiment",
        "base_model": "BAAI/bge-small-en-v1.5",
        "task": "directional_vacancy_skill_to_student_skill_match",
        "label_meaning": {
            "1": "student-held skill can reasonably satisfy vacancy-wanted skill",
            "0": "student-held skill cannot reasonably satisfy vacancy-wanted skill",
        },
        "text_format": {
            "text1": "Vacancy requires: {skill1 description or alias text}",
            "text2": "Student has: {skill2 description or alias text}",
        },
        "seed_source_rows": len(seed_rows),
        "split_counts": counts,
        "random_seed": seed,
        "split_grouping": "unordered skill pair; no pair can appear in more than one split",
        "reverse_direction_policy": "not synthesised; reverse labels require separate judgement",
        "excluded_sources": [
            "previous 200-row AI-assisted annotation file (194 negatives / 6 positives)",
            "unlabelled catalogue pairs",
            "CV evidence annotations and CV text",
            "legacy seed pairs are not an independent external test set",
        ],
        "limitations": [
            "Labels are existing single-reviewer seed judgements, not independently verified ground truth.",
            "The seed pairs were previously used in threshold evaluation; split metrics are exploratory only.",
            "The small dataset is a first Colab fine-tuning experiment, not production validation.",
            "No labels are inferred or altered by this preparation script.",
        ],
    }
    (output / "bge_dataset_summary.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    return report


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=Path, required=True,
                        help="bge_seed_pairs.jsonl from prepare_dataset.py")
    parser.add_argument("--catalogue", type=Path, required=True,
                        help="bge_pairs_needing_review.jsonl from prepare_dataset.py")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--random-seed", type=int, default=20261208)
    args = parser.parse_args(argv)
    report = prepare(args.seed, args.catalogue, args.out, args.random_seed)
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
