#!/usr/bin/env python3
"""Select unlabelled, high-similarity BGE skill-pair candidates for human review.

Similarity is used only to prioritise likely hard negatives. It never creates
labels. Each unordered pair is written once; annotate_bge_skill_pairs.py adds
the reverse direction so both transfer decisions are reviewed independently.
"""
from __future__ import annotations

import argparse
import json
import random
from collections import defaultdict
from pathlib import Path
from typing import Any


def read_jsonl(path: Path | None) -> list[dict[str, Any]]:
    if path is None:
        return []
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


def unordered_key(a: Any, b: Any) -> tuple[int, int]:
    if type(a) is not int or type(b) is not int or a == b:
        raise ValueError("Skill IDs must be distinct integers")
    return tuple(sorted((a, b)))


def reviewed_pair_keys(rows: list[dict[str, Any]],
                       name_to_id: dict[str, int]) -> set[tuple[int, int]]:
    keys = set()
    for row in rows:
        a, b = row.get("skill1_id"), row.get("skill2_id")
        if type(a) is not int:
            a = name_to_id.get(str(row.get("skill1") or "").strip().casefold())
        if type(b) is not int:
            b = name_to_id.get(str(row.get("skill2") or "").strip().casefold())
        if type(a) is int and type(b) is int and a != b:
            keys.add(unordered_key(a, b))
    return keys


def candidate_pairs(
    catalogue: list[dict[str, Any]],
    seed: list[dict[str, Any]],
    reviewed: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    name_to_id: dict[str, int] = {}
    for row in catalogue:
        for side in (1, 2):
            name = str(row.get(f"skill{side}") or "").strip().casefold()
            sid = row.get(f"skill{side}_id")
            if name and type(sid) is int:
                previous = name_to_id.setdefault(name, sid)
                if previous != sid:
                    raise ValueError(f"Conflicting catalogue IDs for skill {name!r}")
    excluded = (reviewed_pair_keys(seed, name_to_id)
                | reviewed_pair_keys(reviewed, name_to_id))
    unique: dict[tuple[int, int], dict[str, Any]] = {}
    for line_no, row in enumerate(catalogue, 1):
        a, b = row.get("skill1_id"), row.get("skill2_id")
        if type(a) is not int or type(b) is not int or a == b:
            continue
        key = unordered_key(a, b)
        if key in excluded:
            continue
        names = {a: str(row.get("skill1") or "").strip(),
                 b: str(row.get("skill2") or "").strip()}
        sentences = {a: str(row.get("sentence1") or names[a]).strip(),
                     b: str(row.get("sentence2") or names[b]).strip()}
        if not names[a] or not names[b]:
            raise ValueError(f"Catalogue row {line_no} is missing skill names")
        first, second = key
        candidate = {
            "pair_group_id": f"{first}:{second}",
            "skill1_id": first,
            "skill2_id": second,
            "skill1": names[first],
            "skill2": names[second],
            "sentence1": sentences[first],
            "sentence2": sentences[second],
        }
        prior = unique.get(key)
        if prior and (prior["skill1"], prior["skill2"]) != (candidate["skill1"], candidate["skill2"]):
            raise ValueError(f"Conflicting catalogue names for pair {key}")
        unique.setdefault(key, candidate)
    return list(unique.values())


def score_candidates(pairs: list[dict[str, Any]], model_name: str) -> list[dict[str, Any]]:
    try:
        import numpy as np
        from sentence_transformers import SentenceTransformer
    except ImportError as exc:
        raise RuntimeError("Install sentence-transformers and numpy: py -m pip install sentence-transformers numpy") from exc
    skill_texts: dict[int, str] = {}
    for row in pairs:
        skill_texts[row["skill1_id"]] = row["sentence1"]
        skill_texts[row["skill2_id"]] = row["sentence2"]
    ids = sorted(skill_texts)
    model = SentenceTransformer(model_name)
    vectors = model.encode([skill_texts[sid] for sid in ids],
                           normalize_embeddings=True, convert_to_numpy=True,
                           show_progress_bar=True, batch_size=64)
    by_id = {sid: vectors[i] for i, sid in enumerate(ids)}
    scored = []
    for row in pairs:
        score = float(np.dot(by_id[row["skill1_id"]], by_id[row["skill2_id"]]))
        scored.append({**row, "candidate_similarity_score": score})
    return scored


def assign_bands(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    ordered = sorted(rows, key=lambda r: (r["candidate_similarity_score"], r["pair_group_id"]))
    total = len(ordered)
    return [{**row, "similarity_band": f"Q{min(4, i * 5 // max(1, total)) + 1}"}
            for i, row in enumerate(ordered)]


def stratified_hard_sample(rows: list[dict[str, Any]], sample_pairs: int, seed: int,
                           hard_share: float = 0.70) -> list[dict[str, Any]]:
    if sample_pairs < 1:
        raise ValueError("--sample-pairs must be positive")
    if not 0.5 <= hard_share <= 1:
        raise ValueError("--hard-share must be between 0.5 and 1")
    rng = random.Random(seed)
    buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        buckets[row["similarity_band"]].append(row)
    for bucket in buckets.values():
        rng.shuffle(bucket)
    target = min(sample_pairs, len(rows))
    hard_target = min(target, round(target * hard_share))
    selected = []
    # Spend most of the batch on Q4/Q5, the most semantically similar pairs.
    hard_pool = buckets["Q4"] + buckets["Q5"]
    rng.shuffle(hard_pool)
    selected.extend(hard_pool[:hard_target])
    remaining = [row for band in ("Q1", "Q2", "Q3", "Q4", "Q5")
                 for row in buckets[band] if row not in selected]
    rng.shuffle(remaining)
    selected.extend(remaining[:target - len(selected)])
    return sorted(selected, key=lambda r: r["pair_group_id"])


def make_review_tasks(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    tasks = []
    for row in rows:
        tasks.append({
            "task_id": f'{row["skill1_id"]}:{row["skill2_id"]}',
            "pair_group_id": row["pair_group_id"],
            "skill1_id": row["skill1_id"],
            "skill2_id": row["skill2_id"],
            "skill1": row["skill1"],
            "skill2": row["skill2"],
            "sentence1": row["sentence1"],
            "sentence2": row["sentence2"],
            "candidate_similarity_score": row["candidate_similarity_score"],
            "similarity_band": row["similarity_band"],
            "label": None,
            "label_status": "needs_human_review",
            "label_provenance": None,
            "label_reason": None,
            "review_instruction": (
                "Label 1 only if skill2 (student-held) can practically satisfy "
                "skill1 (vacancy-required). Otherwise label 0. Judge the reverse "
                "direction independently; similarity is not a label."
            ),
        })
    return tasks


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalogue", type=Path, required=True)
    parser.add_argument("--seed", type=Path, required=True)
    parser.add_argument("--reviewed", type=Path,
                        help="Existing bge_pair_annotations.jsonl; both directions excluded")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--sample-pairs", type=int, default=250)
    parser.add_argument("--hard-share", type=float, default=0.70)
    parser.add_argument("--random-seed", type=int, default=20261209)
    parser.add_argument("--model", default="BAAI/bge-small-en-v1.5")
    args = parser.parse_args(argv)

    pairs = candidate_pairs(read_jsonl(args.catalogue), read_jsonl(args.seed),
                            read_jsonl(args.reviewed))
    if not pairs:
        raise SystemExit("No unreviewed catalogue pairs remain after exclusions.")
    scored = assign_bands(score_candidates(pairs, args.model))
    selected = stratified_hard_sample(scored, args.sample_pairs,
                                      args.random_seed, args.hard_share)
    tasks = make_review_tasks(selected)
    write_jsonl(args.out, tasks)
    summary = {
        "candidate_unordered_pairs": len(pairs),
        "selected_unordered_pairs": len(selected),
        "annotation_input_rows": len(tasks),
        "expected_directional_reviews_after_annotation_ui": len(tasks) * 2,
        "labels_assigned": 0,
        "all_labels_remain_null": True,
        "seed_and_prior_reviewed_pairs_excluded_unordered": True,
        "high_similarity_share_target": args.hard_share,
        "similarity_used_for": "review_candidate_prioritisation_only_never_as_label",
        "similarity_band_counts": {
            band: sum(row["similarity_band"] == band for row in selected)
            for band in ("Q1", "Q2", "Q3", "Q4", "Q5")
        },
        "random_seed": args.random_seed,
        "output": str(args.out),
    }
    summary_path = args.out.with_name(args.out.stem + "_summary.json")
    summary_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
