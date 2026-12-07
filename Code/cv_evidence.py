"""Experimental, student-facing CV evidence suggestions.

This module is deliberately separate from skill extraction and vacancy matching.
It reads local model artifacts only when CV_EVIDENCE_MODEL_DIR is configured.
"""
from __future__ import annotations

import logging
import os
import re
import threading
import unicodedata
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

LABEL_DISPLAY = {
    "mentioned_only": "Mentioned only",
    "demonstrated_in_project": "Demonstrated in a project",
    "demonstrated_elsewhere": "Demonstrated elsewhere",
}

_MODEL_LOCK = threading.Lock()
_MODEL_CACHE: dict[str, tuple[Any, Any, Any]] = {}


def configured_model_dir(value: str | None = None) -> Path | None:
    """Resolve the optional local model directory; relative paths use Code/."""
    raw = value if value is not None else os.environ.get("CV_EVIDENCE_MODEL_DIR", "")
    if not str(raw or "").strip():
        return None
    path = Path(str(raw).strip()).expanduser()
    if not path.is_absolute():
        path = Path(__file__).resolve().parent / path
    return path.resolve()


def model_available(model_dir: str | Path | None = None) -> bool:
    """Return whether both gold-only model artifacts are present."""
    path = configured_model_dir(str(model_dir)) if model_dir is not None else configured_model_dir()
    return bool(path and all(
        (path / "gold_only" / (name + ".joblib")).is_file()
        for name in ("logistic_regression", "linear_svm")
    ))


def split_passages(text: str, max_chars: int = 700) -> list[str]:
    """Mirror the training exporter's line/sentence segmentation."""
    passages: list[str] = []
    cleaned = unicodedata.normalize("NFKC", str(text or ""))
    cleaned = "".join(
        char if char in "\n\r\t" or unicodedata.category(char) not in {"Cc", "Cf", "Cs"}
        else " "
        for char in cleaned
    )
    for raw_line in cleaned.replace("\r", "\n").splitlines():
        line = " ".join(raw_line.split()).strip()
        if not line or re.match(
            r"^(email|e-mail|phone|mobile|contact|address|location|linkedin)\s*[:：-]",
            line, re.I,
        ):
            continue
        line = re.sub(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b",
                      "[REDACTED_EMAIL]", line, flags=re.I)
        line = re.sub(r"https?://\S+|www\.\S+", "[REDACTED_URL]", line, flags=re.I)
        line = re.sub(r"\b(?:\+?60|0)\s?\d{1,2}[- ]?\d{3,4}[- ]?\d{4}\b",
                      "[REDACTED_PHONE]", line)
        line = re.sub(r"\b[B-D]\d{7,10}\b", "[REDACTED_ID]", line, flags=re.I)
        for piece in re.split(r"(?<=[.!?])\s+(?=[A-Z0-9])", line):
            piece = " ".join(piece.split()).strip()
            if not piece:
                continue
            if len(piece) <= max_chars:
                passages.append(piece)
            else:
                passages.extend(
                    piece[start:start + max_chars].strip()
                    for start in range(0, len(piece), max_chars)
                    if piece[start:start + max_chars].strip()
                )
    return passages


def contains_skill(passage: str, skill_name: str, aliases: tuple[str, ...] | list[str] = ()) -> bool:
    """Use the same conservative token boundaries as CV skill extraction."""
    for term in (skill_name, *aliases):
        term = str(term or "").strip()
        if not term:
            continue
        pattern = r"(?<![a-z0-9+#])" + re.escape(term) + r"(?![a-z0-9+#])"
        if re.search(pattern, passage, re.I):
            return True
    return False


def candidate_passages(
    text: str,
    skill_name: str,
    aliases: tuple[str, ...] | list[str] = (),
    limit: int = 5,
) -> list[str]:
    """Find up to five CV passages containing this extracted skill."""
    if not skill_name or not text:
        return []
    found: list[str] = []
    seen: set[str] = set()
    for passage in split_passages(text):
        key = " ".join(passage.casefold().split())
        if key not in seen and contains_skill(passage, skill_name, aliases):
            seen.add(key)
            found.append(passage)
            if len(found) >= max(1, limit):
                break
    return found


def _load_models(model_dir: Path):
    """Load the BGE encoder and both gold-only classifiers once per process."""
    cache_key = str(model_dir)
    with _MODEL_LOCK:
        if cache_key in _MODEL_CACHE:
            return _MODEL_CACHE[cache_key]
        import joblib
        from sentence_transformers import SentenceTransformer

        bundles = []
        for name in ("logistic_regression", "linear_svm"):
            artifact = model_dir / "gold_only" / (name + ".joblib")
            if not artifact.is_file():
                raise FileNotFoundError("CV evidence model artifact not found: %s" % artifact)
            bundle = joblib.load(artifact)
            if bundle.get("purpose") != "CV passage evidence classification only":
                raise ValueError("Unexpected CV evidence model purpose: %s" % artifact)
            if bundle.get("affects_matching_score") is not False:
                raise ValueError("CV evidence model must not affect matching scores.")
            bundles.append(bundle)

        encoder_names = {bundle.get("encoder_name") for bundle in bundles}
        if len(encoder_names) != 1 or not next(iter(encoder_names)):
            raise ValueError("The two CV evidence models must use the same encoder.")
        encoder = SentenceTransformer(next(iter(encoder_names)), device="cpu")
        loaded = (encoder, bundles[0]["classifier"], bundles[1]["classifier"])
        _MODEL_CACHE[cache_key] = loaded
        return loaded


def suggest_for_skills(
    skills: list[dict[str, Any]],
    parsed_text: str,
    aliases_by_skill: dict[int, tuple[str, ...] | list[str]] | None = None,
    model_dir: str | Path | None = None,
) -> dict[int, list[dict[str, Any]]]:
    """Return consensus-only experimental suggestions for extracted skills.

    A label is shown only when the gold-only Logistic Regression and Linear SVM
    agree. Disagreement is surfaced without choosing either model's prediction.
    No probabilities or proficiency estimates are produced.
    """
    path = configured_model_dir(str(model_dir)) if model_dir is not None else configured_model_dir()
    if not path or not model_available(path):
        return {}

    pairs: list[tuple[int, str, str]] = []
    for skill in skills:
        skill_id = skill.get("skill_id")
        if not isinstance(skill_id, int):
            continue
        name = str(skill.get("name") or "").strip()
        aliases = (aliases_by_skill or {}).get(skill_id, ())
        for passage in candidate_passages(parsed_text, name, aliases):
            pairs.append((skill_id, name, passage))
    if not pairs:
        return {}

    encoder, logistic, svm = _load_models(path)
    embeddings = encoder.encode(
        ["Skill: %s\nCV passage: %s" % (name, passage)
         for _, name, passage in pairs],
        batch_size=32,
        show_progress_bar=False,
        convert_to_numpy=True,
        normalize_embeddings=True,
    )
    logistic_labels = logistic.predict(embeddings)
    svm_labels = svm.predict(embeddings)

    results: dict[int, list[dict[str, Any]]] = {}
    for (skill_id, _name, passage), left, right in zip(
        pairs, logistic_labels, svm_labels
    ):
        agree = str(left) == str(right)
        label = str(left) if agree and str(left) in LABEL_DISPLAY else None
        results.setdefault(skill_id, []).append({
            "passage": passage,
            "predicted_label": label,
            "display_label": LABEL_DISPLAY.get(label) if label else None,
            "models_agree": agree,
            "status": "experimental_suggestion" if label else "model_disagreement",
        })
    return results
