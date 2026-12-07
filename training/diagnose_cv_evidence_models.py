#!/usr/bin/env python3
"""Run non-evaluative diagnostics on unlabelled CV evidence validation tasks.

This reports predicted-label distributions and agreement between two trained
classifiers. It does NOT measure accuracy, validate labels, or select a model.
The input must contain validation-split tasks only; test tasks are rejected.
"""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
from typing import Any


def read_validation_tasks(path: Path) -> list[dict[str, Any]]:
    rows = []
    seen = set()
    with path.open(encoding="utf-8") as handle:
        for line_no, line in enumerate(handle, 1):
            if not line.strip():
                continue
            row = json.loads(line)
            if not isinstance(row, dict):
                raise ValueError(f"line {line_no}: expected JSON object")
            task_id = str(row.get("task_id") or "").strip()
            if not task_id or task_id in seen:
                raise ValueError(f"line {line_no}: missing or duplicate task_id")
            if row.get("split") != "validation":
                raise ValueError(
                    f"task {task_id}: only validation tasks are allowed; "
                    "test and training tasks must not be used here"
                )
            if row.get("gold_label") is not None or row.get("label") is not None:
                raise ValueError(f"task {task_id}: expected an unlabelled task")
            if not row.get("skill_name") or not row.get("passage"):
                raise ValueError(f"task {task_id}: missing skill_name or passage")
            seen.add(task_id)
            rows.append(row)
    if not rows:
        raise ValueError("No validation tasks found")
    return rows


def task_text(row: dict[str, Any]) -> str:
    return f"Skill: {row['skill_name']}\\nCV passage: {row['passage']}"


def run_diagnostics(
    tasks: list[dict[str, Any]],
    models_dir: Path,
    output_path: Path,
    model_name: str = "BAAI/bge-small-en-v1.5",
    batch_size: int = 32,
) -> dict[str, Any]:
    try:
        import joblib
        from sentence_transformers import SentenceTransformer
    except ImportError as exc:
        raise RuntimeError(
            "Install sentence-transformers and joblib in the training environment."
        ) from exc

    encoder = SentenceTransformer(model_name, device="cpu")
    embeddings = encoder.encode(
        [task_text(row) for row in tasks],
        batch_size=batch_size,
        show_progress_bar=True,
        convert_to_numpy=True,
        normalize_embeddings=True,
    )

    predictions: dict[str, list[str]] = {}
    label_counts: dict[str, dict[str, int]] = {}
    for version in ("gold_only", "with_provisional"):
        for classifier_name in ("logistic_regression", "linear_svm"):
            artifact = models_dir / version / f"{classifier_name}.joblib"
            if not artifact.is_file():
                raise FileNotFoundError(f"Missing model artifact: {artifact}")
            bundle = joblib.load(artifact)
            if bundle.get("purpose") != "CV passage evidence classification only":
                raise ValueError(f"Unexpected model purpose in {artifact}")
            if bundle.get("affects_matching_score") is not False:
                raise ValueError(f"Model is not marked evidence-only: {artifact}")
            key = f"{version}/{classifier_name}"
            labels = [str(value) for value in bundle["classifier"].predict(embeddings)]
            predictions[key] = labels
            label_counts[key] = dict(sorted(Counter(labels).items()))

    keys = list(predictions)
    agreement = {}
    for i, left in enumerate(keys):
        for right in keys[i + 1:]:
            same = sum(a == b for a, b in zip(predictions[left], predictions[right]))
            agreement[f"{left} vs {right}"] = {
                "agree": same,
                "disagree": len(tasks) - same,
                "agreement_rate": round(same / len(tasks), 4),
            }

    rows_out = []
    for index, task in enumerate(tasks):
        rows_out.append({
            "task_id": task["task_id"],
            "split": "validation",
            "skill_name": task["skill_name"],
            "predictions": {key: predictions[key][index] for key in keys},
        })

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8", newline="\\n") as handle:
        for row in rows_out:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\\n")

    report = {
        "status": "diagnostics_completed_not_evaluated",
        "purpose": "unlabelled_validation_prediction_and_model_agreement",
        "validation_tasks": len(tasks),
        "predicted_label_counts": label_counts,
        "pairwise_model_agreement": agreement,
        "predictions_file": str(output_path),
        "important_limitations": [
            "No validation labels were supplied, so accuracy, precision, recall and F1 cannot be calculated.",
            "Agreement between models does not prove that either prediction is correct.",
            "This diagnostic does not select a winning model or authorize production deployment.",
            "The test split is not read or modified.",
            "Predictions are supplementary evidence categories and do not affect matching scores.",
        ],
    }
    report_path = output_path.with_name(output_path.stem + "_report.json")
    report_path.write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\\n",
        encoding="utf-8",
    )
    return report


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--validation", required=True, type=Path,
                        help="cv_evidence_validation_unlabelled.jsonl only")
    parser.add_argument("--models", required=True, type=Path,
                        help="Parent directory containing gold_only/ and with_provisional/")
    parser.add_argument("--out", required=True, type=Path,
                        help="Local JSONL path for predictions")
    parser.add_argument("--model", default="BAAI/bge-small-en-v1.5")
    parser.add_argument("--batch-size", type=int, default=32)
    args = parser.parse_args(argv)

    tasks = read_validation_tasks(args.validation)
    report = run_diagnostics(
        tasks, args.models, args.out, args.model, args.batch_size
    )
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
