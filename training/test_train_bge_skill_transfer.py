import unittest

from prepare_dataset import load_aliases, skill_text
from train_bge_skill_transfer import (
    best_threshold, make_role_text, metrics, split_by_unordered_pair,
)


def annotation(a, b, label):
    return {"task_id": f"{a}:{b}", "skill1_id": a, "skill2_id": b,
            "skill1": f"S{a}", "skill2": f"S{b}",
            "sentence1": f"S{a}", "sentence2": f"S{b}", "label": label}


class BgeSkillTransferTrainingTests(unittest.TestCase):
    def test_reverse_directions_stay_in_same_split(self):
        rows = []
        for a in range(1, 25, 2):
            rows.extend([annotation(a, a + 1, 1), annotation(a + 1, a, 0)])
        splits = split_by_unordered_pair(rows, seed=4)
        locations = {}
        for name, subset in splits.items():
            for row in subset:
                key = tuple(sorted((row["skill1_id"], row["skill2_id"])))
                locations.setdefault(key, set()).add(name)
        self.assertTrue(all(len(value) == 1 for value in locations.values()))
        self.assertEqual(set(splits), {"train", "validation", "test"})

    def test_rejects_missing_reverse_direction(self):
        rows = [annotation(i, i + 1, 1) for i in range(1, 22, 2)]
        with self.assertRaisesRegex(ValueError, "Both directions"):
            split_by_unordered_pair(rows)

    def test_rejects_boolean_labels(self):
        rows = []
        for a in range(1, 23, 2):
            rows.extend([annotation(a, a + 1, True), annotation(a + 1, a, 0)])
        with self.assertRaisesRegex(ValueError, "integer label"):
            split_by_unordered_pair(rows)

    def test_role_text_encodes_direction(self):
        left, right = make_role_text(annotation(1, 2, 1))
        self.assertTrue(left.startswith("Vacancy requires:"))
        self.assertTrue(right.startswith("Student has:"))

    def test_training_text_matches_production_catalogue_alias_format(self):
        # prepare_dataset reads this same literal ALIASES mapping from
        # Code/skillmatch.py; production sentence() uses that mapping too.
        aliases = load_aliases()
        canonical = skill_text("Python", aliases)
        training_row = {
            "sentence1": canonical,
            "sentence2": canonical,
            "skill1": "Python",
            "skill2": "Python",
        }
        vacancy_text, student_text = make_role_text(training_row)
        self.assertEqual(vacancy_text, "Vacancy requires: " + canonical)
        self.assertEqual(student_text, "Student has: " + canonical)
        # Read the expected alias text from the same production mapping that
        # prepare_dataset reads, so narrowing an alias list does not leave this
        # test asserting an older wording.
        self.assertEqual(canonical, "Python. " + aliases["Python"])
        self.assertTrue(canonical.startswith("Python. "))

    def test_metrics(self):
        self.assertEqual(metrics([0.9, 0.1], [1, 0], 0.5)["accuracy"], 1.0)
        self.assertEqual(best_threshold([0.9, 0.1], [1, 0])["f1"], 1.0)


if __name__ == "__main__":
    unittest.main()
