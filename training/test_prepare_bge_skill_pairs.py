import json
import tempfile
import unittest
from pathlib import Path

from prepare_bge_skill_pairs import prepare


class BgePairPreparationTests(unittest.TestCase):
    def test_keeps_legacy_labels_and_unlabelled_queue_separate(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            seed = [{"skill1": "Python", "skill2": "Java", "label": 0,
                     "sentence1": "Python", "sentence2": "Java"}]
            unlabelled = [{"skill1": "Python", "skill2": "SQL", "label": None}]
            summary = prepare(seed, unlabelled, root)
            self.assertEqual(summary["legacy_seed_pair_count"], 1)
            self.assertFalse(summary["independent_holdout_created"])
            self.assertIn("skill1_vacancy_wanted_skill", summary["pair_direction"])
            legacy = (root / "bge_legacy_seed_pairs_for_review.jsonl").read_text()
            queue = (root / "bge_catalogue_pairs_unlabelled.jsonl").read_text()
            self.assertIn("legacy_label_needs_independent_review", legacy)
            self.assertIn('"label": null', queue)
            audit = json.loads((root / "bge_pair_audit.json").read_text())
            self.assertEqual(audit["status"], "passed")

    def test_reversed_pairs_are_distinct_and_may_have_different_labels(self):
        with tempfile.TemporaryDirectory() as directory:
            summary = prepare([
                {"skill1": "Python", "skill2": "Java", "label": 1},
                {"skill1": "Java", "skill2": "Python", "label": 0},
            ], [], Path(directory))
            self.assertEqual(summary["legacy_seed_pair_count"], 2)

    def test_rejects_conflicting_duplicate_directed_pair(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(ValueError, "Conflicting labels"):
                prepare([
                    {"skill1": "Python", "skill2": "Java", "label": 1},
                    {"skill1": " python ", "skill2": "JAVA", "label": 0},
                ], [], Path(directory))

    def test_rejects_duplicate_seed_pair(self):
        with tempfile.TemporaryDirectory() as directory:
            row = {"skill1": "Python", "skill2": "Java", "label": 1}
            with self.assertRaisesRegex(ValueError, "Duplicate seed"):
                prepare([row, dict(row)], [], Path(directory))

    def test_rejects_boolean_seed_label(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(ValueError, "integer 0 or 1"):
                prepare([{"skill1": "Python", "skill2": "Java", "label": True}],
                        [], Path(directory))

    def test_rejects_labels_in_unlabelled_queue(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(ValueError, "must remain null"):
                prepare([], [{"skill1": "Python", "skill2": "SQL", "label": 1}],
                        Path(directory))

    def test_rejects_pair_present_in_both_files(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(ValueError, "both seed and unlabelled"):
                prepare(
                    [{"skill1": "Python", "skill2": "SQL", "label": 1}],
                    [{"skill1": "python", "skill2": "SQL", "label": None}],
                    Path(directory),
                )

    def test_reversed_pair_is_not_false_overlap_between_files(self):
        with tempfile.TemporaryDirectory() as directory:
            summary = prepare(
                [{"skill1": "Python", "skill2": "SQL", "label": 1}],
                [{"skill1": "SQL", "skill2": "Python", "label": None}],
                Path(directory),
            )
            self.assertEqual(summary["unlabelled_catalogue_pair_count"], 1)

    def test_rejects_self_pair_and_missing_name(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(ValueError, "Self-pair"):
                prepare([], [{"skill1": "Python", "skill2": "python", "label": None}],
                        Path(directory))
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(ValueError, "both skill names"):
                prepare([], [{"skill1": "Python", "label": None}], Path(directory))


if __name__ == "__main__":
    unittest.main()
