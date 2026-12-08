import unittest

try:
    from .select_bge_review_pairs import (
        assign_quantile_bands,
        directional_tasks,
        make_candidate_pairs,
        stratified_sample,
    )
except ImportError:
    from select_bge_review_pairs import (
        assign_quantile_bands,
        directional_tasks,
        make_candidate_pairs,
        stratified_sample,
    )


class SelectBgeReviewPairsTests(unittest.TestCase):
    def setUp(self):
        self.catalogue = [
            {"skill1_id": 1, "skill1": "Python", "sentence1": "Python programming",
             "skill2_id": 2, "skill2": "Java", "sentence2": "Java programming"},
            {"skill1_id": 1, "skill1": "Python", "sentence1": "Python programming",
             "skill2_id": 3, "skill2": "SQL", "sentence2": "SQL databases"},
            {"skill1_id": 2, "skill1": "Java", "sentence1": "Java programming",
             "skill2_id": 3, "skill2": "SQL", "sentence2": "SQL databases"},
        ]

    def test_excludes_seed_pairs_as_unordered_groups(self):
        pairs = make_candidate_pairs(
            self.catalogue,
            [{"skill1": "Java", "skill2": "Python", "label": 0}],
        )
        self.assertEqual({row["pair_group_id"] for row in pairs}, {"1:3", "2:3"})

    def test_emits_both_directions_as_unlabelled_tasks(self):
        pairs = make_candidate_pairs(self.catalogue, [])
        scored = assign_quantile_bands([
            {**row, "similarity_score": float(i) / 10}
            for i, row in enumerate(pairs)
        ])
        tasks = directional_tasks(scored)
        self.assertEqual(len(tasks), 2 * len(pairs))
        self.assertTrue(all(row["label"] is None for row in tasks))
        self.assertTrue(all(row["label_status"] == "needs_human_review" for row in tasks))
        self.assertEqual(
            {(row["vacancy_skill_id"], row["student_skill_id"]) for row in tasks},
            {(1, 2), (2, 1), (1, 3), (3, 1), (2, 3), (3, 2)},
        )

    def test_stratified_sample_is_deterministic(self):
        rows = [
            {"pair_group_id": str(i), "similarity_band": f"Q{i % 5 + 1}"}
            for i in range(50)
        ]
        a = stratified_sample(rows, 20, 17)
        b = stratified_sample(rows, 20, 17)
        self.assertEqual(a, b)
        self.assertEqual(len(a), 20)


if __name__ == "__main__":
    unittest.main()
