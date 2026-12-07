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
            legacy = (root / "bge_legacy_seed_pairs_for_review.jsonl").read_text()
            queue = (root / "bge_catalogue_pairs_unlabelled.jsonl").read_text()
            self.assertIn("legacy_label_needs_independent_review", legacy)
            self.assertIn('"label": null', queue)

    def test_rejects_conflicting_reversed_pair(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(ValueError, "Conflicting labels"):
                prepare([
                    {"skill1": "Python", "skill2": "Java", "label": 1},
                    {"skill1": "Java", "skill2": "Python", "label": 0},
                ], [], Path(directory))

    def test_rejects_duplicate_seed_pair(self):
        with tempfile.TemporaryDirectory() as directory:
            row = {"skill1": "Python", "skill2": "Java", "label": 1}
            with self.assertRaisesRegex(ValueError, "Duplicate seed"):
                prepare([row, dict(row)], [], Path(directory))

    def test_rejects_labels_in_unlabelled_queue(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(ValueError, "must remain null"):
                prepare([], [{"skill1": "Python", "skill2": "SQL", "label": 1}], Path(directory))

    def test_rejects_pair_present_in_both_files(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(ValueError, "both seed and unlabelled"):
                prepare(
                    [{"skill1": "Python", "skill2": "SQL", "label": 1}],
                    [{"skill1": "SQL", "skill2": "Python", "label": None}],
                    Path(directory),
                )


if __name__ == "__main__":
    unittest.main()
