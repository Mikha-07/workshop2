import json
import tempfile
import unittest
from pathlib import Path

from validate_and_prepare_cv_dataset import audit, prepare


class CvDatasetPreparationTests(unittest.TestCase):
    def setUp(self):
        self.tasks = [
            {"task_id": "tr-1", "split": "train", "skill_name": "Python",
             "skill_id": 1, "passage": "Built a Python project.", "gold_label": None},
            {"task_id": "va-1", "split": "validation", "skill_name": "SQL",
             "skill_id": 2, "passage": "Used SQL in class.", "gold_label": None},
            {"task_id": "te-1", "split": "test", "skill_name": "Java",
             "skill_id": 3, "passage": "Java was listed.", "gold_label": None},
        ]
        self.annotations = [
            {"task_id": "tr-1", "label": "demonstrated_in_project",
             "note": "human checked", "reviewed_at_utc": "2026-12-07T00:00:00+00:00"}
        ]

    def test_audit_accepts_complete_train_only_labels(self):
        summary, _ = audit(self.tasks, self.annotations)
        self.assertEqual(summary["task_counts"]["train"], 1)
        self.assertEqual(summary["annotation_count"], 1)
        self.assertEqual(summary["label_counts"]["demonstrated_in_project"], 1)

    def test_rejects_missing_train_annotation(self):
        with self.assertRaisesRegex(ValueError, "no annotation"):
            audit(self.tasks, [])

    def test_rejects_validation_annotation(self):
        bad = self.annotations + [{"task_id": "va-1", "label": "mentioned_only"}]
        with self.assertRaisesRegex(ValueError, "validation/test"):
            audit(self.tasks, bad)

    def test_rejects_duplicate_annotation_ids(self):
        with self.assertRaisesRegex(ValueError, "duplicate task_id"):
            audit(self.tasks, self.annotations * 2)

    def test_prepare_writes_split_safe_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            task_file = root / "tasks.jsonl"
            annotation_file = root / "annotations.jsonl"
            output = root / "out"
            task_file.write_text("".join(json.dumps(row) + "\n" for row in self.tasks), encoding="utf-8")
            annotation_file.write_text("".join(json.dumps(row) + "\n" for row in self.annotations), encoding="utf-8")
            prepare(task_file, annotation_file, output)
            train = [json.loads(line) for line in (output / "cv_evidence_train.jsonl").read_text().splitlines()]
            val = (output / "cv_evidence_validation_unlabelled.jsonl").read_text()
            test = (output / "cv_evidence_test_unlabelled.jsonl").read_text()
            self.assertEqual(train[0]["gold_label"], "demonstrated_in_project")
            self.assertEqual(train[0]["label_status"], "human_reviewed")
            self.assertIn('"gold_label": null', val)
            self.assertIn('"gold_label": null', test)


if __name__ == "__main__":
    unittest.main()
