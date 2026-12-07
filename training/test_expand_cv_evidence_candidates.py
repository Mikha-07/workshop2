import unittest

from expand_cv_evidence_candidates import (
    alias_terms,
    build_alias_expansion_tasks,
    contains_term,
)


class CvEvidenceExpansionTests(unittest.TestCase):
    def test_alias_filter_keeps_distinctive_terms_only(self):
        terms = alias_terms("pandas numpy sql query py")
        self.assertEqual(terms, ["pandas", "numpy"])
        noisy = alias_terms("python application prototype project analysis network")
        self.assertEqual(noisy, [])
        self.assertFalse(contains_term("I used pandas for analysis.", "and"))

    def test_builds_unlabelled_alias_tasks_and_preserves_existing_student_split(self):
        secret = b"x" * 32
        cvs = [{
            "cv_id": 20,
            "student_id": 7,
            "parsed_text": (
                "Built a dashboard with pandas and numpy. "
                "Used SQL for reporting."
            ),
            "extracted_name": None,
            "extracted_experience": {},
            "review_status": "pending_review",
        }]
        skills = [
            {"skill_id": 1, "skill_name": "Python"},
            {"skill_id": 2, "skill_name": "SQL"},
        ]
        from prepare_dataset import pseudonym
        student_group = pseudonym(secret, "student", 7)
        base_tasks = [{
            "student_group": student_group,
            "skill_id": 1,
            "passage": "Already reviewed Python passage.",
            "split": "train",
        }]
        tasks, summary = build_alias_expansion_tasks(
            cvs, skills, base_tasks, secret,
            {"Python": "py python3 pandas numpy", "SQL": "structured query language select join query database"},
        )
        self.assertTrue(tasks)
        self.assertTrue(all(row["gold_label"] is None for row in tasks))
        self.assertTrue(all(row["label_status"] == "needs_human_review" for row in tasks))
        self.assertTrue(all(row["split"] == "train" for row in tasks))
        self.assertTrue(all(row["student_group"] == student_group for row in tasks))
        self.assertTrue(any(row["skill_name"] == "Python" for row in tasks))
        self.assertFalse(any(row["skill_name"] == "SQL" for row in tasks))
        self.assertEqual(summary["status"], "candidate_queue_created")

    def test_does_not_duplicate_existing_skill_passage(self):
        secret = b"y" * 32
        from prepare_dataset import pseudonym
        student_group = pseudonym(secret, "student", 8)
        cv = {
            "cv_id": 21, "student_id": 8,
            "parsed_text": "Used pandas to clean a dataset.",
            "extracted_experience": {}, "review_status": "confirmed",
        }
        passage = "Used pandas to clean a dataset."
        base = [{
            "student_group": student_group, "skill_id": 1,
            "passage": passage, "split": "validation",
        }]
        tasks, _ = build_alias_expansion_tasks(
            [cv], [{"skill_id": 1, "skill_name": "Python"}], base,
            secret, {"Python": "pandas numpy"},
        )
        self.assertEqual(tasks, [])


if __name__ == "__main__":
    unittest.main()
