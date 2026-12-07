import json
import tempfile
import unittest
from pathlib import Path

from annotate_cv_evidence import LABELS, load_annotations, load_tasks, save_annotations


class AnnotationToolTests(unittest.TestCase):
    def test_load_tasks_exposes_only_train_split(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "tasks.jsonl"
            rows = [
                {"task_id": "train-1", "split": "train", "skill_name": "Python",
                 "passage": "Built a Python app.", "gold_label": None},
                {"task_id": "val-1", "split": "validation", "skill_name": "SQL",
                 "passage": "Used SQL.", "gold_label": None},
            ]
            source.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
            tasks = load_tasks(source)
            self.assertEqual([row["task_id"] for row in tasks], ["train-1"])

    def test_load_tasks_rejects_duplicate_ids(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "tasks.jsonl"
            row = {"task_id": "same", "split": "train", "skill_name": "Python",
                   "passage": "Built a Python app.", "gold_label": None}
            source.write_text(json.dumps(row) + "\n" + json.dumps(row) + "\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                load_tasks(source)

    def test_annotation_round_trip_and_label_validation(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "annotations.jsonl"
            annotation = {
                "task_id": "train-1",
                "label": "demonstrated_in_project",
                "note": "Project context is explicit.",
                "reviewed_at_utc": "2026-12-07T00:00:00+00:00",
            }
            save_annotations(output, {"train-1": annotation})
            loaded = load_annotations(output, {"train-1"})
            self.assertEqual(loaded["train-1"], annotation)
            self.assertEqual(len(LABELS), 5)
            with self.assertRaises(ValueError):
                load_annotations(output, {"different-task"})


if __name__ == "__main__":
    unittest.main()
