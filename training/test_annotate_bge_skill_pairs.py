import json
import tempfile
import unittest
from pathlib import Path

from annotate_bge_skill_pairs import load_annotations, load_tasks, save_annotations


class BgePairAnnotationTests(unittest.TestCase):
    def test_loads_only_unlabelled_directed_pairs(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "pairs.jsonl"
            rows = [
                {"skill1_id": 1, "skill2_id": 2, "skill1": "SQL",
                 "skill2": "PostgreSQL", "sentence1": "SQL", "sentence2": "PostgreSQL",
                 "label": None},
            ]
            source.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
            tasks = load_tasks(source)
            self.assertEqual([task["task_id"] for task in tasks], ["1:2", "2:1"])
            self.assertEqual(tasks[1]["skill1"], "PostgreSQL")
            self.assertEqual(tasks[1]["skill2"], "SQL")
            self.assertEqual(tasks[1]["sentence1"], "PostgreSQL")
            self.assertEqual(tasks[1]["sentence2"], "SQL")
            self.assertTrue(tasks[1]["generated_reverse_direction"])

    def test_rejects_prelabelled_and_duplicate_pairs(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "pairs.jsonl"
            row = {"skill1_id": 1, "skill2_id": 2, "skill1": "SQL",
                   "skill2": "PostgreSQL", "label": 1}
            source.write_text(json.dumps(row) + "\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "null label"):
                load_tasks(source)
            row["label"] = None
            source.write_text(json.dumps(row) + "\n" + json.dumps(row) + "\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Duplicate directed pair"):
                load_tasks(source)

    def test_reversed_pair_is_distinct(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "pairs.jsonl"
            rows = [
                {"skill1_id": 1, "skill2_id": 2, "skill1": "A", "skill2": "B", "label": None},
                {"skill1_id": 2, "skill2_id": 1, "skill1": "B", "skill2": "A", "label": None},
            ]
            source.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
            self.assertEqual(len(load_tasks(source)), 2)

    def test_annotation_round_trip_and_rejects_unknown_or_duplicate(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "annotations.jsonl"
            annotation = {"task_id": "1:2", "skill1_id": 1, "skill2_id": 2,
                          "skill1": "SQL", "skill2": "PostgreSQL", "label": 1,
                          "note": "", "reviewed_at_utc": "2026-12-07T00:00:00+00:00"}
            save_annotations(output, {"1:2": annotation})
            self.assertEqual(load_annotations(output, {"1:2"})["1:2"], annotation)
            with self.assertRaises(ValueError):
                load_annotations(output, {"2:3"})
            output.write_text(output.read_text() + output.read_text(), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Duplicate annotation"):
                load_annotations(output, {"1:2"})


if __name__ == "__main__":
    unittest.main()
