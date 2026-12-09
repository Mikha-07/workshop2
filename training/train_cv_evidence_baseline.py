#!/usr/bin/env python3
"""Train evidence-only CV passage classifiers on consolidated local JSONL.

This script does not extract skills, alter student profiles, or change LI-Match
matching scores. The gold-only model uses user-reviewed labels only. An optional
experimental model may include provisional AI labels with a lower sample weight.
"""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
from typing import Any

LABELS = {
    "mentioned_only",
    "demonstrated_in_project",
    "demonstrated_in_work",
    "demonstrated_elsewhere",
    "not_relevant_or_false_positive",
}


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with path.open(encoding="utf-8") as handle:
        for line_no, line in enumerate(handle, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path.name}:{line_no}: invalid JSON") from exc
            if not isinstance(row, dict):
                raise ValueError(f"{path.name}:{line_no}: expected an object")
            rows.append(row)
    return rows


def prepare_training_rows(
    rows: list[dict[str, Any]],
    include_provisional: bool = False,
    provisional_weight: float = 0.25,
) -> list[dict[str, Any]]:
    """Select training rows while enforcing provenance and train-only boundaries."""
    if not 0 < provisional_weight <= 1:
        raise ValueError("provisional_weight must be greater than 0 and at most 1")

    selected = []
    seen = set()
    for number, row in enumerate(rows, 1):
        task_id = str(row.get("task_id") or "").strip()
        if not task_id or task_id in seen:
            raise ValueError(f"row {number}: missing or duplicate task_id")
        seen.add(task_id)
        if row.get("split") != "train":
            raise ValueError(f"task {task_id}: non-training split is not allowed")
        if not row.get("skill_name") or not row.get("passage"):
            raise ValueError(f"task {task_id}: missing skill_name or passage")

        if row.get("is_gold_label") is True:
            label = row.get("gold_label")
            weight = 1.0
            provenance = row.get("label_provenance")
            if label not in LABELS:
                raise ValueError(f"task {task_id}: invalid gold label")
            if row.get("requires_human_review") is True:
                raise ValueError(f"task {task_id}: gold row cannot require review")
        elif include_provisional and row.get("is_gold_label") is False:
            label = row.get("suggested_label")
            weight = provisional_weight
            provenance = row.get("label_provenance")
            if label not in LABELS:
                raise ValueError(f"task {task_id}: invalid provisional label")
            if row.get("requires_human_review") is not True:
                raise ValueError(f"task {task_id}: provisional row must require review")
        else:
            continue

        selected.append({
            "task_id": task_id,
            "student_group": str(row.get("student_group") or ""),
            "skill_name": str(row["skill_name"]).strip(),
            "passage": str(row["passage"]).strip(),
            "label": label,
            "sample_weight": weight,
            "label_provenance": provenance,
        })

    if not selected:
        raise ValueError("No eligible training rows found")
    if len({row["label"] for row in selected}) < 2:
        raise ValueError("At least two distinct labels are required to train a classifier")
    return selected


def make_model_text(row: dict[str, Any]) -> str:
    return f"Skill: {row['skill_name']}\nCV passage: {row['passage']}"


def train_models(
    rows: list[dict[str, Any]],
    output_dir: Path,
    model_name: str,
    batch_size: int = 32,
) -> dict[str, Any]:
    """Encode passages with BGE and fit two lightweight classifiers."""
    try:
        import joblib
        import numpy as np
        from sentence_transformers import SentenceTransformer
        from sklearn.linear_model import LogisticRegression
        from sklearn.svm import LinearSVC
    except ImportError as exc:
        raise RuntimeError(
            "Training dependencies are missing. Install sentence-transformers, "
            "scikit-learn, joblib and numpy in the application environment."
        ) from exc

    texts = [make_model_text(row) for row in rows]
    labels = [row["label"] for row in rows]
    weights = np.asarray([row["sample_weight"] for row in rows], dtype=float)

    encoder = SentenceTransformer(model_name, device="cpu")
    embeddings = encoder.encode(
        texts,
        batch_size=batch_size,
        show_progress_bar=True,
        convert_to_numpy=True,
        normalize_embeddings=True,
    )

    classifiers = {
        "logistic_regression": LogisticRegression(
            max_iter=3000, class_weight="balanced", random_state=42
        ),
        "linear_svm": LinearSVC(class_weight="balanced", random_state=42),
    }

    output_dir.mkdir(parents=True, exist_ok=True)
    for name, classifier in classifiers.items():
        classifier.fit(embeddings, labels, sample_weight=weights)
        joblib.dump(
            {
                "encoder_name": model_name,
                "classifier": classifier,
                "labels": sorted(set(labels)),
                "input_format": "Skill: {skill_name}\\nCV passage: {passage}",
                "purpose": "CV passage evidence classification only",
                "affects_matching_score": False,
            },
            output_dir / f"{name}.joblib",
        )

    label_counts = Counter(labels)
    provenance_counts = Counter(row["label_provenance"] for row in rows)
    report = {
        "status": "trained",
        "purpose": "evidence_only",
        "affects_matching_score": False,
        "encoder": model_name,
        "training_rows": len(rows),
        "student_groups": len({row["student_group"] for row in rows}),
        "label_counts": dict(sorted(label_counts.items())),
        "provenance_counts": dict(sorted(provenance_counts.items())),
        "supported_labels": sorted(set(labels)),
        "classifiers": list(classifiers),
        "evaluation": {
            "status": "not_performed",
            "reason": (
                "The supplied validation and test tasks are unlabelled. "
                "Training-set fit is not reported as generalisation performance."
            ),
        },
        "limitations": [
            "This model classifies a candidate skill and its CV passage; it does not discover all skills in a CV.",
            "It does not estimate actual proficiency or determine whether a student truly possesses a skill.",
            "It does not replace spaCy extraction or BGE vacancy matching.",
            "Only labels represented in the training data can be learned.",
            "The AI-provisional experiment is weak supervision, not gold-standard training.",
            "No production scoring or database code is modified.",
        ],
    }
    (output_dir / "training_report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path,
                        help="Consolidated combined experimental training JSONL")
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--model", default="BAAI/bge-small-en-v1.5")
    parser.add_argument("--batch-size", type=int, default=32)
    parser.add_argument("--include-provisional", action="store_true",
                        help="Also train a separate weak-label experiment using provisional suggestions")
    parser.add_argument("--provisional-weight", type=float, default=0.25)
    args = parser.parse_args(argv)

    all_rows = read_jsonl(args.input)
    gold_rows = prepare_training_rows(all_rows, include_provisional=False)
    report = train_models(
        gold_rows, args.out / "gold_only",
        args.model, args.batch_size,
    )
    reports = {"gold_only": report}

    if args.include_provisional:
        experimental_rows = prepare_training_rows(
            all_rows, include_provisional=True,
            provisional_weight=args.provisional_weight,
        )
        experimental = train_models(
            experimental_rows, args.out / "with_provisional",
            args.model, args.batch_size,
        )
        reports["with_provisional_experimental"] = experimental

    print(json.dumps(reports, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
