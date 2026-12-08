import tempfile
import unittest
from pathlib import Path

try:
    from .prepare_bge_reviewed_dataset import split_reviewed_rows
except ImportError:
    from prepare_bge_reviewed_dataset import split_reviewed_rows


def make_rows(pair_count=40):
    rows = []
    for i in range(pair_count):
        a, b = i * 2 + 1, i * 2 + 2
        label_ab = i % 2
        label_ba = 1 - label_ab if i % 3 == 0 else label_ab
        rows.append({
            "task_id": f"{a}:{b}", "pair_group_id": f"{a}:{b}",
            "vacancy_skill_id": a, "student_skill_id": b,
            "text1": f"Vacancy requires: skill {a}",
            "text2": f"Student has: skill {b}",
            "label": label_ab, "label_provenance": "human_reviewed",
        })
        rows.append({
            "task_id": f"{b}:{a}", "pair_group_id": f"{a}:{b}",
            "vacancy_skill_id": b, "student_skill_id": a,
            "text1": f"Vacancy requires: skill {b}",
            "text2": f"Student has: skill {a}",
            "label": label_ba, "label_provenance": "human_reviewed",
        })
    return rows


class PrepareBgeReviewedDatasetTests(unittest.TestCase):
    def test_both_directions_stay_in_same_split_without_pair_leakage(self):
        splits = split_reviewed_rows(make_rows(), seed=11)
        group_splits = {}
        for name, rows in splits.items():
            self.assertEqual({row["label"] for row in rows}, {0, 1})
            for row in rows:
                group = row["pair_group_id"]
                self.assertNotIn(group, group_splits)
                group_splits[group] = name
        self.assertEqual(len(group_splits), 40)

    def test_rejects_unreviewed_or_invalid_label(self):
        rows = make_rows()
        rows[0]["label"] = None
        with self.assertRaisesRegex(ValueError, "human-reviewed integer"):
            split_reviewed_rows(rows)

    def test_rejects_duplicate_task(self):
        rows = make_rows()
        rows.append(dict(rows[0]))
        with self.assertRaisesRegex(ValueError, "Duplicate task_id"):
            split_reviewed_rows(rows)

    def test_rejects_incomplete_nonreverse_group(self):
        rows = make_rows()
        rows[1]["student_skill_id"] = 999
        with self.assertRaisesRegex(ValueError, "does not match skill IDs"):
            split_reviewed_rows(rows)

    def test_deterministic_split(self):
        first = split_reviewed_rows(make_rows(), seed=99)
        second = split_reviewed_rows(make_rows(), seed=99)
        self.assertEqual(first, second)


if ( __name__ == "__main__" ):
    unittest.main()
