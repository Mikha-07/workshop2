#!/usr/bin/env python3
"""Select a balanced, human-review batch of directional BGE skill pairs.

The BGE score is used only to stratify review candidates. It never becomes a
label. Every selected unordered pair is emitted in both vacancy->student
directions, each with label=null, because transferability can be asymmetric.
Pairs already present in the seed labels are excluded to reduce leakage.
"""
from __future__ import annotations

import argparse
import json
import random
from collections import defaultdict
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
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def pair_key(a: int, b: int) -> tuple[int, int]:
    if a == b:
        raise ValueError("A skill cannot be paired with itself")
    return tuple(sorted((int(a), int(b))))


def make_candidate_pairs(
    catalogue_rows: list[dict[str, Any]],
    seed_rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Deduplicate unordered catalogue pairs and exclude already-labelled pairs."""
    names_to_ids: dict[str, int] = {}
    for row in catalogue_rows:
        for side in (1, 2):
            name = str(row.get(f"skill{side}", "")).strip()
            sid = row.get(f"skill{side}_id")
            if name and type(sid) is int:
                prior = names_to_ids.setdefault(name.casefold(), sid)
                if prior != sid:
                    raise ValueError(f"Conflicting skill IDs for {name!r}")

    excluded = set()
    for row in seed_rows:
        left = names_to_ids.get(str(row.get("skill1", "")).casefold())
        right = names_to_ids.get(str(row.get("skill2", "")).casefold())
        if left is not None and right is not None and left != right:
            excluded.add(pair_key(left, right))

    unique: dict[tuple[int, int], dict[str, Any]] = {}
    for row in catalogue_rows:
        a, b = row.get("skill1_id"), row.get("skill2_id")
        if type(a) is not int or type(b) is not int or a == b:
            continue
        key = pair_key(a, b)
        if key in excluded:
            continue
        # Preserve the descriptions belonging to the IDs after canonical ordering.
        by_id = {
            int(a): (str(row["skill1"]), str(row.get("sentence1") or row["skill1"])),
            int(b): (str(row["skill2"]), str(row.get("sentence2") or row["skill2"])),
        }
        first_name, first_text = by_id[key[0]]
        second_name, second_text = by_id[key[1]]
        unique.setdefault(key, {
            "pair_group_id": f"{key[0]}:{key[1]}",
            "skill_a_id": key[0],
            "skill_b_id": key[1],
            "skill_a": first_name,
            "skill_b": second_name,
            "skill_a_text": first_text,
            "skill_b_text": second_text,
        })
    return list(unique.values())


def assign_quantile_bands(pairs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Assign deterministic, approximately equal-sized score bands."""
    ordered = sorted(pairs, key=lambda row: (float(row["similarity_score"]), row["pair_group_id"]))
    total = len(ordered)
    result = []
    for index, row in enumerate(ordered):
        band = min(4, index * 5 // max(1, total))
        result.append({**row, "similarity_band": f"Q{band + 1}"})
    return result


def stratified_sample(
    pairs: list[dict[str, Any]], sample_pairs: int, seed: int
) -> list[dict[str, Any]]:
    if sample_pairs < 1:
        raise ValueError("--sample-pairs must be at least 1")
    rng = random.Random(seed)
    buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in pairs:
        buckets[row["similarity_band"]].append(row)
    for rows in buckets.values():
        rng.shuffle(rows)

    target = min(sample_pairs, len(pairs))
    band_names = [f"Q{i}" for i in range(1, 6)]
    base, remainder = divmod(target, len(band_names))
    quotas = {name: base + (1 if i < remainder else 0)
              for i, name in enumerate(band_names)}
    selected = []
    leftovers = []
    for band in band_names:
        rows = buckets.get(band, [])
        take = min(quotas[band], len(rows))
        selected.extend(rows[:take])
        leftovers.extend(rows[take:])
    if len(selected) < target:
        rng.shuffle(leftovers)
        selected.extend(leftovers[:target - len(selected)])
    return sorted(selected, key=lambda row: row["pair_group_id"])


def directional_tasks(selected_pairs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    tasks = []
    for pair in selected_pairs:
        directions = [
            (pair["skill_a_id"], pair["skill_a"], pair["skill_a_text"],
             pair["skill_b_id"], pair["skill_b"], pair["skill_b_text"]),
            (pair["skill_b_id"], pair["skill_b"], pair["skill_b_text"],
             pair["skill_a_id"], pair["skill_a"], pair["skill_a_text"]),
        ]
        for vacancy_id, vacancy_name, vacancy_text, student_id, student_name, student_text in directions:
            tasks.append({
                "task_id": f"{vacancy_id}:{student_id}",
                "pair_group_id": pair["pair_group_id"],
                "vacancy_skill_id": vacancy_id,
                "vacancy_skill": vacancy_name,
                "student_skill_id": student_id,
                "student_skill": student_name,
                "text1": f"Vacancy requires: {vacancy_text}",
                "text2": f"Student has: {student_text}",
                "similarity_score": float(pair["similarity_score"]),
                "similarity_band": pair["similarity_band"],
                "label": None,
                "label_status": "needs_human_review",
                "label_provenance": None,
                "label_reason": None,
                "review_instruction": (
                    "Label 1 only if the student's skill can reasonably satisfy "
                    "the vacancy's required skill; otherwise label 0. Judge this "
                    "direction independently from the reverse direction."
                ),
            })
    return sorted(tasks, key=lambda row: (row["pair_group_id"], row["vacancy_skill_id"]))


def score_candidates(pairs: list[dict[str, Any]], model_name: str) -> list[dict[str, Any]]:
    try:
        import numpy as np
        from sentence_transformers import SentenceTransformer
    except ImportError as exc:
        raise RuntimeError(
            "Install sentence-transformers and numpy: "
            "py -m pip install sentence-transformers numpy"
        ) from exc

    skill_texts: dict[int, str] = {}
    for pair in pairs:
        skill_texts[pair["skill_a_id"]] = pair["skill_a_text"]
        skill_texts[pair["skill_b_id"]] = pair["skill_b_text"]
    skill_ids = sorted(skill_texts)
    model = SentenceTransformer(model_name)
    vectors = model.encode(
        [skill_texts[sid] for sid in skill_ids],
        normalize_embeddings=True,
        convert_to_numpy=True,
        show_progress_bar=True,
    )
    vector_by_id = {sid: vectors[i] for i, sid in enumerate(skill_ids)}
    scored = []
    for pair in pairs:
        score = float(np.dot(
            vector_by_id[pair["skill_a_id"]],
            vector_by_id[pair["skill_b_id"]],
        ))
        scored.append({**pair, "similarity_score": score})
    return assign_quantile_bands(scored)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalogue", type=Path, required=True,
                        help="bge_pairs_needing_review.jsonl from the BGE exporter")
    parser.add_argument("--seed", type=Path, required=True,
                        help="bge_seed_pairs.jsonl; existing seed pairs are excluded")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--sample-pairs", type=int, default=250,
                        help="number of unordered pairs to sample (default: 250)")
    parser.add_argument("--random-seed", type=int, default=20261209)
    parser.add_argument("--model", default="BAAI/bge-small-en-v1.5")
    args = parser.parse_args(argv)

    candidates = make_candidate_pairs(read_jsonl(args.catalogue), read_jsonl(args.seed))
    if not candidates:
        raise SystemExit("No unlabelled catalogue pairs remain after excluding seed pairs.")
    scored = score_candidates(candidates, args.model)
    selected = stratified_sample(scored, args.sample_pairs, args.random_seed)
    tasks = directional_tasks(selected)
    write_jsonl(args.out, tasks)

    summary = {
        "candidate_unordered_pairs": len(candidates),
        "selected_unordered_pairs": len(selected),
        "directional_review_tasks": len(tasks),
        "labels_assigned": 0,
        "label_status": "all_rows_need_human_review",
        "existing_seed_pairs_excluded": True,
        "both_directions_emitted": True,
        "similarity_used_for": "candidate_stratification_only_not_label_generation",
        "random_seed": args.random_seed,
        "similarity_band_counts": {
            band: sum(row["similarity_band"] == band for row in selected)
            for band in ("Q1", "Q2", "Q3", "Q4", "Q5")
        },
        "output": str(args.out),
    }
    summary_path = args.out.with_name(args.out.stem + "_summary.json")
    summary_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
