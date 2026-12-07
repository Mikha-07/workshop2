import unittest
from collections import Counter

from prepare_dataset import (
    build_bge_data,
    build_cv_annotations,
    contains_skill,
    assign_grouped_splits,
    deduplicate_within_split,
    pseudonym,
    redact_text,
    remove_cross_split_duplicate_evidence,
    split_passages,
    validate_cv_annotations,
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
        self.assertNotIn("\x7f", redact_text("Built Python.\x7f Used SQL."))

    def test_passage_split_and_skill_match(self):
        passages = split_passages("Built a Python application. Used SQL for reporting.")
        self.assertEqual(len(passages), 2)
        self.assertTrue(contains_skill(passages[0], "Python"))
        self.assertFalse(contains_skill(passages[0], "Py"))

    def test_grouped_splits_are_stable_balanced_and_leakage_safe(self):
        secret = b"x" * 32
        tasks = []
        for index in range(10):
            tasks.append({
                "student_group": f"student-{index}",
                "skill_id": 1,
                "passage": "Shared exact evidence" if index in (0, 1) else f"Unique evidence {index}",
            })
        first = assign_grouped_splits(tasks, secret)
        second = assign_grouped_splits(tasks, secret)
        self.assertEqual(first, second)
        self.assertEqual(set(first.values()), {"train", "validation", "test"})
        self.assertEqual(sorted(Counter(first.values()).values()), [1, 2, 7])
        self.assertNotEqual(pseudonym(secret, "student", 123), "123")

    def test_duplicate_skill_passages_are_removed_from_later_evaluation_splits(self):
        tasks = [
            {"task_id": "a", "student_group": "s1", "skill_id": 1,
             "passage": "Built a Python app.", "split": "train"},
            {"task_id": "b", "student_group": "s2", "skill_id": 1,
             "passage": "Built a Python app.", "split": "validation"},
            {"task_id": "c", "student_group": "s3", "skill_id": 2,
             "passage": "Built a Python app.", "split": "test"},
            {"task_id": "d", "student_group": "s4", "skill_id": 1,
             "passage": "Used SQL in a project.", "split": "test"},
        ]
        kept, excluded = remove_cross_split_duplicate_evidence(tasks)
        self.assertEqual({task["task_id"] for task in kept}, {"a", "c", "d"})
        self.assertEqual(excluded, 1)
        validate_cv_annotations(kept)

    def test_within_split_duplicates_collapse_but_keep_occurrence_provenance(self):
        tasks = [
            {"task_id": "a", "student_group": "s1", "cv_group": "c1",
             "skill_id": 1, "passage": "Built a Python app.", "split": "train",
             "candidate_source": "extraction_candidate", "extraction_review_status": "confirmed"},
            {"task_id": "b", "student_group": "s2", "cv_group": "c2",
             "skill_id": 1, "passage": " BUILT   A PYTHON APP. ", "split": "train",
             "candidate_source": "catalogue_mention_candidate", "extraction_review_status": "pending_review"},
            {"task_id": "c", "student_group": "s3", "cv_group": "c3",
             "skill_id": 1, "passage": "Built a Python app.", "split": "test",
             "candidate_source": "extraction_candidate", "extraction_review_status": "confirmed"},
        ]
        unique, occurrences, excluded = deduplicate_within_split(tasks)
        self.assertEqual(len(unique), 2)
        self.assertEqual(len(occurrences), 3)
        self.assertEqual(excluded, 1)
        train_task = next(task for task in unique if task["split"] == "train")
        self.assertEqual(train_task["occurrence_count"], 2)
        train_occurrences = [row for row in occurrences if row["split"] == "train"]
        self.assertEqual({row["student_group"] for row in train_occurrences}, {"s1", "s2"})
        self.assertEqual({row["cv_group"] for row in train_occurrences}, {"c1", "c2"})

    def test_cv_tasks_are_unlabelled_and_include_catalogue_mentions(self):
        skills = [
            {"skill_id": 1, "skill_name": "Python", "category": "Programming"},
            {"skill_id": 2, "skill_name": "SQL", "category": "Database"},
        ]
        cvs = [{
            "cv_id": 10,
            "student_id": 7,
            "parsed_text": (
                "Aina Example\nEmail: aina@example.com\n"
                "Built a Python application. Used SQL for reporting."
            ),
            "extracted_name": "Aina Example",
            "extracted_skills": [{"name": "Python", "skill_id": 1}],
            "extracted_experience": {"email": "aina@example.com"},
            "review_status": "pending_review",
        }]
        tasks, occurrences, _ = build_cv_annotations(cvs, skills, b"x" * 32)
        self.assertEqual({task["skill_name"] for task in tasks}, {"Python", "SQL"})
        self.assertTrue(all(task["gold_label"] is None for task in tasks))
        self.assertTrue(all(task["label_status"] == "needs_human_review" for task in tasks))
        sources = {task["skill_name"]: task["candidate_source"] for task in tasks}
        self.assertEqual(sources["Python"], "extraction_candidate")
        self.assertEqual(sources["SQL"], "catalogue_mention_candidate")
        self.assertTrue(all("aina@example.com" not in task["passage"] for task in tasks))
        self.assertTrue(all(task["split"] == "train" for task in tasks))
        self.assertEqual(len(occurrences), len(tasks))
        self.assertTrue(all(task["occurrence_count"] == 1 for task in tasks))
        validate_cv_annotations(tasks)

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
