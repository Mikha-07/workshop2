import json
import tempfile
import unittest
from pathlib import Path

from diagnose_cv_evidence_models import read_validation_tasks, task_text


class ValidationTaskTests(unittest.TestCase):
    def write_rows(self, rows):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        path = Path(temp.name) / "tasks.jsonl"
        path.write_text(
            "".join(json.dumps(row) + "\\n" for row in rows),
            encoding="utf-8",
        )
        return path

    def task(self, **overrides):
        row = {
            "task_id": "task-1",
            "split": "validation",
            "gold_label": None,
            "label": None,
            "skill_name": "Python",
            "passage": "Built a small data tool using Python.",
        }
        row.update(overrides)
        return row

    def test_accepts_unlabelled_validation_rows(self):
        rows = read_validation_tasks(self.write_rows([self.task()]))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["task_id"], "task-1")

    def test_rejects_test_split(self):
        with self.assertRaisesRegex(ValueError, "only validation tasks"):
            read_validation_tasks(self.write_rows([self.task(split="test")]))

    def test_rejects_labelled_rows(self):
        with self.assertRaisesRegex(ValueError, "unlabelled task"):
            read_validation_tasks(
                self.write_rows([self.task(label="mentioned_only")])
            )

    def test_rejects_duplicate_task_ids(self):
        with self.assertRaisesRegex(ValueError, "duplicate task_id"):
            read_validation_tasks(self.write_rows([self.task(), self.task()]))

    def test_formats_input_like_training_script(self):
        self.assertEqual(
            task_text(self.task()),
            "Skill: Python\nCV passage: Built a small data tool using Python.",
        )


if __name__ == "__main__":
    unittest.main()
