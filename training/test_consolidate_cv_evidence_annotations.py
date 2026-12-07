import json
import tempfile
import unittest
from pathlib import Path

from consolidate_cv_evidence_annotations import consolidate


class ConsolidationTests(unittest.TestCase):
    def setUp(self):
        self.base_tasks = [
            {"task_id": "b1", "student_group": "s1", "skill_id": 1,
             "skill_name": "Python", "passage": "Built with Python.",
             "split": "train", "gold_label": None},
            {"task_id": "b2", "student_group": "s2", "skill_id": 2,
             "skill_name": "SQL", "passage": "SQL in class.",
             "split": "validation", "gold_label": None},
        ]
        self.base_annotations = [
            {"task_id": "b1", "label": "demonstrated_in_project",
             "note": "checked", "reviewed_at_utc": "2026-12-07T00:00:00Z"}
        ]
        self.v2_tasks = [
            {"task_id": "v1", "student_group": "s1", "skill_id": 3,
             "skill_name": "Troubleshooting", "passage": "Troubleshooting at work.",
             "split": "train", "gold_label": None},
            {"task_id": "v2", "student_group": "s3", "skill_id": 4,
             "skill_name": "Excel", "passage": "Excel validation example.",
             "split": "validation", "gold_label": None},
        ]
        self.v2_annotations = [
            {"task_id": "v1", "label": "demonstrated_in_work", "note": "Claude"},
            {"task_id": "v2", "label": "mentioned_only", "note": "holdout"}
        ]

    def test_keeps_ai_provisional_separate_and_holdout_unlabelled(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = consolidate(self.base_tasks, self.base_annotations,
                                 self.v2_tasks, self.v2_annotations, Path(tmp))
            combined = [json.loads(x) for x in
                        (Path(tmp) / "cv_evidence_train_combined_experimental.jsonl").read_text().splitlines()]
            self.assertEqual(len(combined), 2)
            ai = next(row for row in combined if row["task_id"] == "v1")
            self.assertFalse(ai["is_gold_label"])
            self.assertIsNone(ai["gold_label"])
            self.assertEqual(ai["suggested_label"], "demonstrated_in_work")
            self.assertTrue(ai["requires_human_review"])
            self.assertEqual(ai["label_provenance"], "claude_ai_suggestion_v2_unverified")
            human = next(row for row in combined if row["task_id"] == "b1")
            self.assertTrue(human["is_gold_label"])
            self.assertEqual(human["gold_label"], "demonstrated_in_project")
            self.assertIsNone(human["suggested_label"])
            val = [json.loads(x) for x in
                   (Path(tmp) / "cv_evidence_validation_unlabelled.jsonl").read_text().splitlines()]
            self.assertTrue(all(row["label"] is None for row in val))
            self.assertEqual(report["training_rows"]["combined_experimental"], 2)

    def test_rejects_student_split_leakage(self):
        bad = [dict(self.v2_tasks[0], split="test")]
        with self.assertRaisesRegex(ValueError, "student_group"):
            consolidate(self.base_tasks, self.base_annotations, bad,
                         self.v2_annotations[:1], Path(tempfile.mkdtemp()))

    def test_rejects_duplicate_evidence_across_splits(self):
        bad = [dict(self.v2_tasks[0], skill_id=1,
                    passage="  BUILT with Python. ", split="test",
                    student_group="s3")]
        with self.assertRaisesRegex(ValueError, "crosses data splits"):
            consolidate(self.base_tasks, self.base_annotations, bad,
                         self.v2_annotations[:1], Path(tempfile.mkdtemp()))

    def test_rejects_missing_v2_training_annotation(self):
        with self.assertRaisesRegex(ValueError, "training annotations missing"):
            consolidate(self.base_tasks, self.base_annotations,
                         self.v2_tasks, [], Path(tempfile.mkdtemp()))


if __name__ == "__main__":
    unittest.main()
