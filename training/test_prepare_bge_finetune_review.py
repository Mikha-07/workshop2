import json
import tempfile
import unittest
from pathlib import Path

from prepare_bge_finetune_review import select_pairs, validate_source


def row(a, b):
    return {"skill1_id": a, "skill2_id": b, "skill1": f"S{a}", "skill2": f"S{b}",
            "sentence1": f"S{a}", "sentence2": f"S{b}", "label": None}


class FineTuneReviewPreparationTests(unittest.TestCase):
    def test_emits_both_directions_with_distinct_ids_and_no_labels(self):
        source = [row(1, 2), row(3, 4), row(5, 6), row(7, 8)]
        tasks = select_pairs(source, [0.2, 0.4, 0.6, 0.8], 2, seed=7, max_per_skill=8)
        self.assertEqual(len(tasks), 4)
        self.assertEqual({task["label"] for task in tasks}, {None})
        self.assertEqual({task["task_id"] for task in tasks},
                         {f'{task["skill1_id"]}:{task["skill2_id"]}' for task in tasks})
        directed = {(task["skill1_id"], task["skill2_id"]) for task in tasks}
        for a, b in directed:
            self.assertIn((b, a), directed)

    def test_rejects_duplicate_unordered_source_pair(self):
        with self.assertRaisesRegex(ValueError, "Duplicate unordered"):
            validate_source([row(1, 2), row(2, 1)])

    def test_rejects_prelabelled_source(self):
        item = row(1, 2)
        item["label"] = 1
        with self.assertRaisesRegex(ValueError, "must be unlabelled"):
            validate_source([item])

    def test_rejects_invalid_count(self):
        with self.assertRaisesRegex(ValueError, "outside source size"):
            select_pairs([row(1, 2)], [0.5], 2)


if __name__ == "__main__":
    unittest.main()
