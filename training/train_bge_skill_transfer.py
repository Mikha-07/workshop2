#!/usr/bin/env python3
"""Fine-tune BGE for directional vacancy-skill transfer decisions.

Only the newly reviewed directional queue is used. The legacy 65 seed pairs
are deliberately excluded because they helped choose the existing threshold.
Both directions of an unordered skill pair stay in one split to prevent leakage.
"""
from __future__ import annotations

import argparse
import json
import random
from collections import Counter, defaultdict
from pathlib import Path

LABELS = {0, 1}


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


def split_by_unordered_pair(annotations: list[dict], seed: int = 20261208,
                            train_fraction: float = 0.70,
                            validation_fraction: float = 0.15) -> dict[str, list[dict]]:
    if not 0 < train_fraction < 1 or not 0 < validation_fraction < 1:
        raise ValueError("Split fractions must be between zero and one")
    if train_fraction + validation_fraction >= 1:
        raise ValueError("Train and validation fractions must leave a test split")
    grouped = defaultdict(list)
    seen = set()
    for row in annotations:
        task_id = str(row.get("task_id", ""))
        a, b = row.get("skill1_id"), row.get("skill2_id")
        label = row.get("label")
        if not task_id or type(a) is not int or type(b) is not int or a == b:
            raise ValueError("Annotation has invalid task ID or skill IDs")
        if type(label) is not int or label not in LABELS:
            raise ValueError(f"Annotation {task_id} must have integer label 0 or 1")
        expected = f"{a}:{b}"
        if task_id != expected:
            raise ValueError(f"Task ID does not match direction: {task_id}")
        if not row.get("skill1") or not row.get("skill2"):
            raise ValueError(f"Missing skill names for {task_id}")
        if task_id in seen:
            raise ValueError(f"Duplicate directional annotation: {task_id}")
        seen.add(task_id)
        grouped[tuple(sorted((a, b)))].append(row)

    if len(grouped) < 10:
        raise ValueError("At least 10 unordered skill pairs are required")
    # Require both directions so directionality is genuinely learned and
    # both orientations can be held out together.
    for pair, rows in grouped.items():
        directions = {(r["skill1_id"], r["skill2_id"]) for r in rows}
        if directions != {(pair[0], pair[1]), (pair[1], pair[0])}:
            raise ValueError(f"Both directions are required for pair {pair}")

    # Stratify by the two directional labels as a group signature. This
    # preserves reverse-direction pairs while distributing label patterns.
    buckets = defaultdict(list)
    for key, rows in grouped.items():
        signature = tuple(sorted(row["label"] for row in rows))
        buckets[signature].append(key)
    rng = random.Random(seed)
    assignment = {}
    for keys in buckets.values():
        rng.shuffle(keys)
        n_train = max(1, int(len(keys) * train_fraction))
        n_val = max(1, int(len(keys) * validation_fraction)) if len(keys) >= 3 else 0
        if n_train + n_val >= len(keys):
            n_train = max(1, len(keys) - 1)
            n_val = 0
        for i, key in enumerate(keys):
            assignment[key] = "train" if i < n_train else (
                "validation" if i < n_train + n_val else "test"
            )
    if set(assignment.values()) != {"train", "validation", "test"}:
        raise ValueError("Need enough unordered pairs across label patterns for all three splits")
    result = {name: [] for name in ("train", "validation", "test")}
    for key, rows in grouped.items():
        result[assignment[key]].extend(rows)
    for rows in result.values():
        rows.sort(key=lambda r: r["task_id"])
    return result


def make_role_text(row: dict) -> tuple[str, str]:
    return (
        "Vacancy requires: " + str(row["sentence1"] or row["skill1"]),
        "Student has: " + str(row["sentence2"] or row["skill2"]),
    )


def cosine_scores(model, rows: list[dict], role_prefix: bool) -> list[float]:
    import numpy as np

    pairs = []
    for row in rows:
        if role_prefix:
            pairs.extend(make_role_text(row))
        else:
            pairs.extend((str(row.get("sentence1") or row["skill1"]),
                          str(row.get("sentence2") or row["skill2"])))
    vectors = model.encode(pairs, normalize_embeddings=True, batch_size=64,
                           show_progress_bar=False)
    return [float(np.dot(vectors[2*i], vectors[2*i+1])) for i in range(len(rows))]


def best_threshold(scores: list[float], labels: list[int]) -> dict:
    candidates = sorted({0.0, 1.0, *scores})
    best = None
    for threshold in candidates:
        predictions = [int(score >= threshold) for score in scores]
        tp = sum(p == 1 and y == 1 for p, y in zip(predictions, labels))
        fp = sum(p == 1 and y == 0 for p, y in zip(predictions, labels))
        fn = sum(p == 0 and y == 1 for p, y in zip(predictions, labels))
        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / (tp + fn) if tp + fn else 0.0
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        row = {"threshold": float(threshold), "precision": precision,
               "recall": recall, "f1": f1}
        if best is None or (row["f1"], row["precision"], row["threshold"]) > (
            best["f1"], best["precision"], best["threshold"]
        ):
            best = row
    return best


def metrics(scores: list[float], labels: list[int], threshold: float) -> dict:
    predictions = [int(score >= threshold) for score in scores]
    tp = sum(p == 1 and y == 1 for p, y in zip(predictions, labels))
    tn = sum(p == 0 and y == 0 for p, y in zip(predictions, labels))
    fp = sum(p == 1 and y == 0 for p, y in zip(predictions, labels))
    fn = sum(p == 0 and y == 1 for p, y in zip(predictions, labels))
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {"count": len(labels), "accuracy": (tp + tn) / len(labels) if labels else 0.0,
            "precision": precision, "recall": recall, "f1": f1,
            "true_positive": tp, "true_negative": tn,
            "false_positive": fp, "false_negative": fn}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--annotations", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--model", default="BAAI/bge-small-en-v1.5")
    parser.add_argument("--epochs", type=int, default=3)
    parser.add_argument("--batch-size", type=int, default=16)
    parser.add_argument("--seed", type=int, default=20261208)
    parser.add_argument("--device", choices=("auto", "cpu", "cuda"), default="auto",
                        help="training device; auto uses CUDA when available")
    args = parser.parse_args(argv)
    if args.epochs < 1 or args.batch_size < 1:
        parser.error("--epochs and --batch-size must be positive")

    annotations = read_jsonl(args.annotations)
    splits = split_by_unordered_pair(annotations, args.seed)
    if any(not rows for rows in splits.values()):
        raise SystemExit("Every split must contain labelled examples")
    train_labels = [r["label"] for r in splits["train"]]
    val_labels = [r["label"] for r in splits["validation"]]
    test_labels = [r["label"] for r in splits["test"]]
    if len(set(train_labels)) < 2 or len(set(val_labels)) < 2 or len(set(test_labels)) < 2:
        raise SystemExit("Each train, validation and test split must contain both labels (0 and 1).")

    try:
        import torch
        from sentence_transformers import SentenceTransformer, InputExample, losses
        from torch.utils.data import DataLoader
    except ImportError as exc:
        raise SystemExit("Install sentence-transformers and torch before fine-tuning.") from exc

    if args.device == "cuda" and not torch.cuda.is_available():
        raise SystemExit("--device cuda was requested, but CUDA is not available.")
    device = ("cuda" if torch.cuda.is_available() else "cpu") if args.device == "auto" else args.device

    args.out.mkdir(parents=True, exist_ok=True)
    model = SentenceTransformer(args.model, device=device)
    val = splits["validation"]
    test = splits["test"]

    # Baselines: current symmetric input and a role-prefixed frozen encoder.
    base_symmetric_test = cosine_scores(model, test, role_prefix=False)
    base_role_val = cosine_scores(model, val, role_prefix=True)
    base_role_test = cosine_scores(model, test, role_prefix=True)
    threshold = best_threshold(base_role_val, val_labels)["threshold"]

    examples = []
    for row in splits["train"]:
        left, right = make_role_text(row)
        examples.append(InputExample(texts=[left, right], label=float(row["label"])))
    loader = DataLoader(examples, shuffle=True, batch_size=args.batch_size)
    loss = losses.CosineSimilarityLoss(model=model)
    model.fit(
        train_objectives=[(loader, loss)],
        epochs=args.epochs,
        warmup_steps=max(1, int(len(loader) * args.epochs * 0.1)),
        output_path=str(args.out / "fine_tuned_model"),
        show_progress_bar=True,
    )

    tuned = SentenceTransformer(str(args.out / "fine_tuned_model"), device=device)
    tuned_val = cosine_scores(tuned, val, role_prefix=True)
    tuned_threshold = best_threshold(tuned_val, val_labels)["threshold"]
    tuned_test = cosine_scores(tuned, test, role_prefix=True)

    report = {
        "status": "trained",
        "task": "directional_vacancy_skill_transfer",
        "base_model": args.model,
        "fine_tuned_model_path": str(args.out / "fine_tuned_model"),
        "epochs": args.epochs,
        "batch_size": args.batch_size,
        "device": device,
        "seed": args.seed,
        "label_meaning": {"1": "student-held skill can satisfy vacancy-wanted skill",
                          "0": "student-held skill cannot satisfy vacancy-wanted skill"},
        "role_prefixes": {"left": "Vacancy requires:", "right": "Student has:"},
        "split_unordered_pair_counts": {
            name: len({tuple(sorted((r["skill1_id"], r["skill2_id"]))) for r in rows})
            for name, rows in splits.items()
        },
        "split_directional_row_counts": {name: len(rows) for name, rows in splits.items()},
        "split_label_counts": {name: dict(Counter(str(r["label"]) for r in rows))
                               for name, rows in splits.items()},
        "threshold_selected_on_validation_only": {
            "base_role_prefixed": best_threshold(base_role_val, val_labels),
            "fine_tuned": best_threshold(tuned_val, val_labels),
        },
        "test_metrics": {
            "base_original_symmetric": metrics(base_symmetric_test, test_labels,
                                                threshold=0.72),
            "base_role_prefixed": metrics(base_role_test, test_labels, threshold=threshold),
            "fine_tuned": metrics(tuned_test, test_labels, threshold=tuned_threshold),
        },
        "limitations": [
            "Small single-reviewer dataset; results are exploratory, not proof of generalisation.",
            "The 65 legacy pairs used to choose the existing threshold are excluded.",
            "Both directions of each unordered skill pair remain in one split.",
            "Thresholds for role-prefixed models are selected on validation, never test.",
            "The test set is evaluated once after training and must not be used for tuning.",
            "No production model, matching threshold, score formula, or database is changed.",
        ],
    }
    (args.out / "training_report.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
