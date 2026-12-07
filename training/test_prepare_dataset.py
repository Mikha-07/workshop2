import unittest

from prepare_dataset import (
    build_bge_data,
    contains_skill,
    pseudonym,
    redact_text,
    split_passages,
    student_split,
)


class DatasetPreparationTests(unittest.TestCase):
    def test_redacts_direct_identifiers(self):
        text = (
            "Aina Binti Example\nEmail: aina@example.com\n"
            "Phone: 012-3456789\nMatric No: B12345678\n"
            "Built a Python application for inventory tracking."
        )
        safe = redact_text(
            text,
            ["Aina Binti Example", "aina@example.com", "012-3456789", "B12345678"],
        )
        self.assertNotIn("Aina Binti Example", safe)
        self.assertNotIn("aina@example.com", safe)
        self.assertNotIn("012-3456789", safe)
        self.assertNotIn("B12345678", safe)
        self.assertIn("Python application", safe)

    def test_passage_split_and_skill_match(self):
        passages = split_passages("Built a Python application. Used SQL for reporting.")
        self.assertEqual(len(passages), 2)
        self.assertTrue(contains_skill(passages[0], "Python"))
        self.assertFalse(contains_skill(passages[0], "Py"))

    def test_student_split_is_stable_and_pseudonymous(self):
        secret = b"x" * 32
        first = student_split(secret, 123)
        second = student_split(secret, 123)
        self.assertEqual(first, second)
        self.assertNotIn("123", first[0])
        self.assertIn(first[1], {"train", "validation", "test"})
        self.assertNotEqual(pseudonym(secret, "student", 123), "123")

    def test_bge_pairs_keep_labels_and_unlabelled_pairs_null(self):
        skills = [
            {"skill_id": 1, "skill_name": "Python", "category": "Programming"},
            {"skill_id": 2, "skill_name": "Java", "category": "Programming"},
            {"skill_id": 3, "skill_name": "SQL", "category": "Database"},
        ]
        labelled, unlabelled, missing, demand = build_bge_data(
            skills,
            [{"skill_id": 1, "skill_name": "Python", "vacancy_count": 2, "required_count": 1}],
            [("Python", "Java", 0), ("Python", "Missing", 1)],
            {"Python": "py scripting"},
        )
        self.assertEqual(len(labelled), 1)
        self.assertEqual(labelled[0]["label"], 0)
        self.assertEqual(labelled[0]["sentence1"], "Python. py scripting")
        self.assertTrue(all(row["label"] is None for row in unlabelled))
        self.assertEqual(missing, ["Missing"])
        self.assertEqual(demand[0]["use"], "context_only_not_a_similarity_label")


if __name__ == "__main__":
    unittest.main()
