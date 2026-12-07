import unittest

from audit_bge_finetune_annotations import audit


def task(a, b, label=None):
    return {
        "task_id": f"{a}:{b}", "skill1_id": a, "skill2_id": b,
        "skill1": f"S{a}", "skill2": f"S{b}",
        "sentence1": f"desc {a}", "sentence2": f"desc {b}",
        "label": label,
    }


def annotation(a, b, label):
    row = task(a, b)
    row.update({
        "label": label,
        "label_provenance": "ai_assisted_provisional",
        "label_reason": "Test rationale",
    })
    return row


class BgeAnnotationAuditTests(unittest.TestCase):
    def test_validates_full_bidirectional_annotations(self):
        tasks = []
        annotations = []
        for a in range(1, 25, 2):
            tasks.extend([task(a, a + 1), task(a + 1, a)])
            annotations.extend([
                annotation(a, a + 1, 1),
                annotation(a + 1, a, 0),
            ])
        report = audit(tasks, annotations)
        self.assertEqual(report["status"], "structurally_valid")
        self.assertEqual(report["unordered_pair_count"], 12)
        self.assertEqual(report["label_counts"], {"0": 12, "1": 12})
        self.assertEqual(report["unordered_pairs_with_mixed_direction_labels"], 12)

    def test_warns_on_extreme_class_imbalance_without_relabelling(self):
        tasks = []
        annotations = []
        for a in range(1, 25, 2):
            tasks.extend([task(a, a + 1), task(a + 1, a)])
            annotations.extend([
                annotation(a, a + 1, 0),
                annotation(a + 1, a, 0),
            ])
        report = audit(tasks, annotations)
        self.assertEqual(report["label_counts"], {"0": 24, "1": 0})
        self.assertTrue(report["warnings"])
        self.assertEqual([r["label"] for r in annotations], [0] * 24)

    def test_rejects_missing_reverse_direction(self):
        tasks = [task(1, 2), task(2, 1)]
        with self.assertRaisesRegex(ValueError, "Missing 1 annotations"):
            audit(tasks, [annotation(1, 2, 1)])

    def test_rejects_identity_mismatch(self):
        tasks = [task(1, 2), task(2, 1)]
        rows = [annotation(1, 2, 1), annotation(2, 1, 0)]
        rows[0]["skill2"] = "Wrong skill"
        with self.assertRaisesRegex(ValueError, "skill2 differs"):
            audit(tasks, rows)

    def test_rejects_missing_provenance(self):
        tasks = [task(1, 2), task(2, 1)]
        rows = [annotation(1, 2, 1), annotation(2, 1, 0)]
        rows[0].pop("label_provenance")
        with self.assertRaisesRegex(ValueError, "missing label_provenance"):
            audit(tasks, rows)


if __name__ == "__main__":
    unittest.main()
