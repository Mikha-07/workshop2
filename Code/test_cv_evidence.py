import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import cv_evidence


class FakeEncoder:
    def encode(self, texts, **kwargs):
        return list(range(len(texts)))


class FakeClassifier:
    def __init__(self, labels):
        self.labels = labels

    def predict(self, embeddings):
        return self.labels[:len(embeddings)]


class CVEvidenceTests(unittest.TestCase):
    def test_candidate_passages_match_skill_and_alias(self):
        text = (
            "Projects\nBuilt a dashboard with pandas and Python. "
            "Used pandas to clean data.\n"
            "Email: student@example.com\n"
            "Pythonista is not the same token."
        )
        passages = cv_evidence.candidate_passages(
            text, "Pandas & NumPy", aliases=["pandas"]
        )
        self.assertEqual(len(passages), 2)
        self.assertIn("student@example.com", text)
        self.assertTrue(all("student@example.com" not in item for item in passages))

    def test_candidate_passages_obey_token_boundaries(self):
        self.assertEqual(
            cv_evidence.candidate_passages("I am a Pythonista.", "Python"),
            [],
        )

    def test_long_lines_are_chunked(self):
        passages = cv_evidence.split_passages("A" * 1500, max_chars=700)
        self.assertEqual([len(item) for item in passages], [700, 700, 100])

    def test_consensus_is_required_before_showing_a_label(self):
        skills = [{"skill_id": 4, "name": "Python"}]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "gold_only").mkdir()
            (root / "gold_only" / "logistic_regression.joblib").touch()
            (root / "gold_only" / "linear_svm.joblib").touch()
            with patch.object(
                cv_evidence, "_load_models",
                return_value=(
                    FakeEncoder(),
                    FakeClassifier(["mentioned_only"]),
                    FakeClassifier(["mentioned_only"]),
                ),
            ):
                result = cv_evidence.suggest_for_skills(
                    skills, "Built a Python script.", model_dir=root
                )
        suggestion = result[4][0]
        self.assertEqual(suggestion["predicted_label"], "mentioned_only")
        self.assertTrue(suggestion["models_agree"])
        self.assertEqual(suggestion["status"], "experimental_suggestion")

    def test_disagreement_does_not_choose_a_model(self):
        skills = [{"skill_id": 4, "name": "Python"}]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "gold_only").mkdir()
            (root / "gold_only" / "logistic_regression.joblib").touch()
            (root / "gold_only" / "linear_svm.joblib").touch()
            with patch.object(
                cv_evidence, "_load_models",
                return_value=(
                    FakeEncoder(),
                    FakeClassifier(["mentioned_only"]),
                    FakeClassifier(["demonstrated_in_project"]),
                ),
            ):
                result = cv_evidence.suggest_for_skills(
                    skills, "Built a Python script.", model_dir=root
                )
        suggestion = result[4][0]
        self.assertIsNone(suggestion["predicted_label"])
        self.assertFalse(suggestion["models_agree"])
        self.assertEqual(suggestion["status"], "model_disagreement")

    def test_missing_models_disable_suggestions(self):
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(
                cv_evidence.suggest_for_skills(
                    [{"skill_id": 1, "name": "Python"}],
                    "Built with Python.",
                    model_dir=directory,
                ),
                {},
            )


if __name__ == "__main__":
    unittest.main()
