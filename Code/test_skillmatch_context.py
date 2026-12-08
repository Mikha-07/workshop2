import unittest

import skillmatch


class SkillMatchContextWrapperTests(unittest.TestCase):
    def test_vacancy_wrapper_uses_directional_prefix_and_catalogue_text(self):
        row = {"skill_name": "Python", "category": "Programming"}
        text = skillmatch.context_wrapper("vacancy", row)
        self.assertEqual(text, "Vacancy requires: Python. py python3 pandas numpy scripting")

    def test_student_wrapper_uses_opposite_directional_prefix(self):
        row = {"skill_name": "SQL", "category": "Database"}
        text = skillmatch.context_wrapper("student", row)
        self.assertEqual(text, "Student has: SQL. structured query language select join query database")

    def test_unknown_role_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "role must be"):
            skillmatch.context_wrapper("employer", {"skill_name": "Python"})

    def test_wrapper_does_not_invent_proficiency_or_evidence(self):
        row = {"skill_name": "Python", "category": "Programming"}
        text = skillmatch.context_wrapper("student", row)
        self.assertNotIn("Intermediate", text)
        self.assertNotIn("project", text.lower())
        self.assertNotIn("experience", text.lower())


if __name__ == "__main__":
    unittest.main()
