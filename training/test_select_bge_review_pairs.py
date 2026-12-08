import unittest

try:
    from .select_bge_review_pairs import (
        assign_bands, candidate_pairs, make_review_tasks,
        reviewed_pair_keys, stratified_hard_sample,
    )
except ImportError:
    from select_bge_review_pairs import (
        assign_bands, candidate_pairs, make_review_tasks,
        reviewed_pair_keys, stratified_hard_sample,
    )


class SelectBgeReviewPairsTests(unittest.TestCase):
    def setUp(self):
        self.catalogue = [
            {"skill1_id": 1, "skill1": "Python", "sentence1": "Python py pandas",
             "skill2_id": 2, "skill2": "Java", "sentence2": "Java jvm"},
            {"skill1_id": 2, "skill1": "Java", "sentence1": "Java jvm",
             "skill2_id": 1, "skill2": "Python", "sentence2": "Python py pandas"},
            {"skill1_id": 1, "skill1": "Python", "sentence1": "Python",
             "skill2_id": 3, "skill2": "SQL", "sentence2": "SQL database"},
            {"skill1_id": 2, "skill1": "Java", "sentence1": "Java",
             "skill2_id": 3, "skill2": "SQL", "sentence2": "SQL database"},
        ]

    def test_excludes_seed_and_reviewed_pairs_in_both_directions(self):
        pairs = candidate_pairs(
            self.catalogue,
            [{"skill1_id": 2, "skill2_id": 1, "label": 0}],
            [{"skill1_id": 3, "skill2_id": 1, "label": 1}],
        )
        self.assertEqual([row["pair_group_id"] for row in pairs], ["2:3"])

    def test_excludes_legacy_seed_pairs_that_only_have_names(self):
        pairs = candidate_pairs(
            self.catalogue,
            [{"skill1": "Java", "skill2": "Python", "label": 0}],
            [],
        )
        self.assertEqual([row["pair_group_id"] for row in pairs], ["1:3", "2:3"])

    def test_canonical_order_preserves_matching_names_and_alias_sentences(self):
        pairs = candidate_pairs(self.catalogue, [], [])
        row = next(item for item in pairs if item["pair_group_id"] == "1:2")
        self.assertEqual((row["skill1"], row["sentence1"]), ("Python", "Python py pandas"))
        self.assertEqual((row["skill2"], row["sentence2"]), ("Java", "Java jvm"))

    def test_all_review_tasks_are_null_label_and_ui_can_add_reverse(self):
        rows = assign_bands([
            {"pair_group_id": "1:2", "skill1_id": 1, "skill2_id": 2,
             "skill1": "Python", "skill2": "Java",
             "sentence1": "Python py", "sentence2": "Java jvm",
             "candidate_similarity_score": 0.83}
        ])
        tasks = make_review_tasks(rows)
        self.assertEqual(len(tasks), 1)
        self.assertIsNone(tasks[0]["label"])
        self.assertEqual(tasks[0]["task_id"], "1:2")
        self.assertIn("sentence1", tasks[0])
        self.assertEqual(tasks[0]["label_status"], "needs_human_review")

    def test_high_similarity_sampling_prioritises_q4_q5(self):
        rows = []
        for i in range(1, 6):
            for n in range(10):
                rows.append({"pair_group_id": f"{i}-{n}", "similarity_band": f"Q{i}"})
        selected = stratified_hard_sample(rows, 10, 42, 0.7)
        self.assertEqual(len(selected), 10)
        self.assertGreaterEqual(sum(r["similarity_band"] in ("Q4", "Q5") for r in selected), 7)
        self.assertEqual(selected, stratified_hard_sample(rows, 10, 42, 0.7))

    def test_invalid_similarity_share_rejected(self):
        with self.assertRaises(ValueError):
            stratified_hard_sample([], 10, 1, 0.2)


if __name__ == "__main__":
    unittest.main()
