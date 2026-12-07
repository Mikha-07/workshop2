import json
import tempfile
import unittest
from pathlib import Path

from prepare_bge_colab_dataset import split_pairs


class PrepareBgeColabDatasetTests(unittest.TestCase):
    def setUp(self):
        self.catalogue = [
            {"skill1": "Python", "skill1_id": 1, "skill2": "Java", "skill2_id": 2},
            {"skill1": "SQL", "skill1_id": 3, "skill2": "MySQL", "skill2_id": 4},
            {"skill1": "React", "skill1_id": 5, "skill2": "Vue.js", "skill2_id": 6},
            {"skill1": "Photoshop", "skill1_id": 7, "skill2": "Networking", "skill2_id": 8},
            {"skill1": "Flask", "skill1_id": 9, "skill2": "Django", "skill2_id": 10},
            {"skill1": "Excel", "skill1_id": 11, "skill2": "TensorFlow", "skill2_id": 12},
        ]
        self.seed = [
            {"skill1": "Python", "skill2": "Java", "sentence1": "Python", "sentence2": "Java", "label": 0},
            {"skill1": "SQL", "skill2": "MySQL", "sentence1": "SQL", "sentence2": "MySQL", "label": 1},
            {"skill1": "React", "skill2": "Vue.js", "sentence1": "React", "sentence2": "Vue.js", "label": 1},
            {"skill1": "Photoshop", "skill2": "Networking", "sentence1": "Photoshop", "sentence2": "Networking", "label": 0},
            {"skill1": "Flask", "skill2": "Django", "sentence1": "Flask", "sentence2": "Django", "label": 1},
            {"skill1": "Excel", "skill2": "TensorFlow", "sentence1": "Excel", "sentence2": "TensorFlow", "label": 0},
        ]

    def test_all_splits_have_both_classes_and_no_pair_leakage(self):
        splits = split_pairs(self.seed, self.catalogue, seed=7)
        self.assertEqual(set(splits), {"train", "validation", "test"})
        seen = {}
        for name, rows in splits.items():
            self.assertEqual({row["label"] for row in rows}, {0, 1})
            for row in rows:
                pair = tuple(sorted((row["skill1_id"], row["skill2_id"])))
                self.assertNotIn(pair, seen)
                seen[pair] = name
                self.assertTrue(row["text1"].startswith("Vacancy requires:"))
                self.assertTrue(row["text2"].startswith("Student has:"))

    def test_rejects_duplicate_unordered_pairs(self):
        rows = self.seed + [{
            **self.seed[0], "skill1": "Java", "skill2": "Python"
        }]
        with self.assertRaisesRegex(ValueError, "Duplicate unordered"):
            split_pairs(rows, self.catalogue)

    def test_rejects_missing_catalogue_skill(self):
        rows = self.seed[:]
        rows[0] = {**rows[0], "skill1": "Not in catalogue"}
        with self.assertRaisesRegex(ValueError, "missing from catalogue"):
            split_pairs(rows, self.catalogue)

    def test_rejects_invalid_labels(self):
        rows = self.seed[:]
        rows[0] = {**rows[0], "label": None}
        with self.assertRaisesRegex(ValueError, "label must be integer"):
            split_pairs(rows, self.catalogue)


if __name__ == "__main__":
    unittest.main()
