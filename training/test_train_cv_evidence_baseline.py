import unittest

from train_cv_evidence_baseline import prepare_training_rows, make_model_text


def row(task_id, label, is_gold, split="train"):
    return {
        "task_id": task_id,
        "student_group": "student-" + task_id,
        "skill_name": "Python",
        "passage": "Built a Python application.",
        "split": split,
        "label": label,
        "gold_label": label if is_gold else None,
        "suggested_label": None if is_gold else label,
        "is_gold_label": is_gold,
        "requires_human_review": not is_gold,
        "label_provenance": "reviewed" if is_gold else "ai_provisional",
    }


class CVEvidenceTrainingDataTests(unittest.TestCase):
    def setUp(self):
        self.rows = [
            row("a", "mentioned_only", True),
            row("b", "demonstrated_in_project", True),
            row("c", "demonstrated_elsewhere", True),
            row("d", "demonstrated_in_work", False),
            row("e", "not_relevant_or_false_positive", False),
        ]

    def test_gold_only_excludes_provisional_labels(self):
        selected = prepare_training_rows(self.rows)
        self.assertEqual(len(selected), 3)
        self.assertEqual({item["label"] for item in selected}, {
            "mentioned_only",
            "demonstrated_in_project",
            "demonstrated_elsewhere",
        })
        self.assertTrue(all(item["sample_weight"] == 1.0 for item in selected))

    def test_experimental_mode_uses_lower_provisional_weight(self):
        selected = prepare_training_rows(
            self.rows, include_provisional=True, provisional_weight=0.2
        )
        self.assertEqual(len(selected), 5)
        provisional = [item for item in selected if item["label_provenance"] == "ai_provisional"]
        self.assertEqual(len(provisional), 2)
        self.assertTrue(all(item["sample_weight"] == 0.2 for item in provisional))

    def test_rejects_validation_or_test_rows(self):
        bad = [*self.rows, row("holdout", "mentioned_only", True, split="validation")]
        with self.assertRaisesRegex(ValueError, "non-training split"):
            prepare_training_rows(bad)

    def test_rejects_invalid_provisional_provenance_shape(self):
        bad = [*self.rows]
        bad[3] = {**bad[3], "requires_human_review": False}
        with self.assertRaisesRegex(ValueError, "must require review"):
            prepare_training_rows(bad, include_provisional=True)

    def test_model_input_contains_skill_and_passage(self):
        text = make_model_text({
            "skill_name": "Python",
            "passage": "Built a Python application.",
        })
        self.assertIn("Python", text)
        self.assertIn("Built a Python application.", text)

    def test_rejects_duplicate_task_ids(self):
        with self.assertRaisesRegex(ValueError, "duplicate task_id"):
            prepare_training_rows([self.rows[0], self.rows[0]])


if __name__ == "__main__":
    unittest.main()
