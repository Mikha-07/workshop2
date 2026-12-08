#!/usr/bin/env python3
"""Create a balanced, directional human-review sample for BGE skill transfer.

The source catalogue queue contains each unordered pair once. This script
creates both vacancy-wanted/student-held directions, scores pairs with the
current frozen BGE encoder, and samples across similarity bands while
limiting how often any one skill appears. It never assigns labels.
"""
from __future__ import annotations

import argparse
import json
import random
from collections import Counter
from pathlib import Path


def read_jsonl(path: Path) -> list[dict]:
    rows = []
    with path.open(encoding="utf-8") as handle:
        for line_no, line in enumerate(handle, 1):
            if line.strip():
                row = json.loads(line)
                if not isinstance(row, dict):
                    raise ValueError(f"Expected object at line {line_no}")
                rows.append(row)
    return rows


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def validate_source(rows: list[dict]) -> None:
    seen = set()
    for i, row in enumerate(rows, 1):
        for field in ("skill1_id", "skill2_id", "skill1", "skill2", "sentence1", "sentence2"):
            if row.get(field) is None or str(row[field]).strip() == "":
                raise ValueError(f"Missing {field} in source row {i}")
        a, b = int(row["skill1_id"]), int(row["skill2_id"])
        if a == b:
            raise ValueError(f"Self-pair in source row {i}")
        key = tuple(sorted((a, b)))
        if key in seen:
            raise ValueError(f"Duplicate unordered source pair: {key}")
        seen.add(key)
        if row.get("label") is not None:
            raise ValueError(f"Source pair must be unlabelled at row {i}")


def select_pairs(rows: list[dict], scores: list[float], count: int,
                 seed: int = 20261208, max_per_skill: int = 8) -> list[dict]:
    """Select unordered pairs by score quartile and skill coverage."""
    if len(rows) != len(scores):
        raise ValueError("Every source pair must have exactly one score")
    if count < 1 or count > len(rows):
        raise ValueError("Requested pair count is outside source size")
    rng = random.Random(seed)
    ordered = sorted(range(len(rows)), key=lambda i: scores[i])
    # Four approximately equal similarity bands.
    bands = [[] for _ in range(4)]
    for rank, idx in enumerate(ordered):
        band = min(3, rank * 4 // max(1, len(ordered)))
        bands[band].append(idx)
    for band in bands:
        rng.shuffle(band)

    selected, usage = [], Counter()
    # Round-robin bands prevents the sample being dominated by easy extremes.
    while len(selected) < count:
        progressed = False
        for band in bands:
            while band:
                idx = band.pop()
                row = rows[idx]
                a, b = int(row["skill1_id"]), int(row["skill2_id"])
                if usage[a] >= max_per_skill or usage[b] >= max_per_skill:
                    continue
                selected.append(idx)
                usage[a] += 1
                usage[b] += 1
                progressed = True
                break
            if len(selected) == count:
                break
        if not progressed:
            raise ValueError(
                "Could not meet requested sample size with max_per_skill; "
                "increase --max-per-skill or reduce --pairs"
            )

    tasks = []
    for idx in selected:
        row, score = rows[idx], float(scores[idx])
        for wanted, held, sent_wanted, sent_held in (
            (1, 2, "sentence1", "sentence2"),
            (2, 1, "sentence2", "sentence1"),
        ):
            wanted_id, held_id = int(row[f"skill{wanted}_id"]), int(row[f"skill{held}_id"])
            tasks.append({
                "task_id": f"{wanted_id}:{held_id}",
                "skill1_id": wanted_id,
                "skill2_id": held_id,
                "skill1": row[f"skill{wanted}"],
                "skill2": row[f"skill{held}"],
                "sentence1": row[sent_wanted],
                "sentence2": row[sent_held],
                "base_bge_similarity": round(score, 6),
                "similarity_band": min(3, ordered.index(idx) * 4 // max(1, len(ordered))),
                "label": None,
                "label_status": "needs_human_review",
                "direction": "vacancy_wants_skill1_student_has_skill2",
            })
    rng.shuffle(tasks)
    return tasks


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pairs", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--pairs-to-review", type=int, default=100,
                        help="number of unordered pairs; both directions are emitted")
    parser.add_argument("--seed", type=int, default=20261208)
    parser.add_argument("--max-per-skill", type=int, default=8)
    parser.add_argument("--model", default="BAAI/bge-small-en-v1.5")
    args = parser.parse_args(argv)

    rows = read_jsonl(args.pairs)
    validate_source(rows)
    try:
        from sentence_transformers import SentenceTransformer
    except ImportError as exc:
        raise SystemExit("Install sentence-transformers to score the review sample.") from exc
    model = SentenceTransformer(args.model, device="cpu")
    texts = [text for row in rows for text in (row["sentence1"], row["sentence2"])]
    vectors = model.encode(texts, normalize_embeddings=True, batch_size=64,
                           show_progress_bar=True)
    scores = [
        float(vectors[2 * i] @ vectors[2 * i + 1])
        for i in range(len(rows))
    ]
    tasks = select_pairs(rows, scores, args.pairs_to_review, args.seed, args.max_per_skill)
    write_jsonl(args.out, tasks)
    band_counts = Counter(row["similarity_band"] for row in tasks)
    summary = {
        "status": "prepared",
        "source_unordered_pairs": len(rows),
        "sampled_unordered_pairs": args.pairs_to_review,
        "directional_review_tasks": len(tasks),
        "labels_assigned": 0,
        "model": args.model,
        "similarity_band_task_counts": dict(sorted(band_counts.items())),
        "max_per_skill": args.max_per_skill,
        "seed": args.seed,
        "directional_pair_rule": "both orientations of each unordered pair are included",
        "review_question": "Can the student's held skill (skill2) reasonably satisfy the vacancy's wanted skill (skill1)?",
        "holdout_warning": "This is a review queue, not a train/validation/test split. Splitting occurs after labels are collected, grouped by unordered skill pair.",
    }
    audit = args.out.with_name("bge_finetune_review_audit.json")
    audit.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
