import unittest

import match_cache


class MatchCacheFingerprintTests(unittest.TestCase):
    def setUp(self):
        self.student = {
            "student_id": 7,
            "full_name": "Student A",
            "programme": "Artificial Intelligence",
            "cgpa": 3.5,
            "tuah_score": 185,
            "skills": {12: "adv", 3: "inter"},
            "cvs": [{"file_name": "private-cv.pdf"}],
        }
        self.vacancy = {
            "vacancy_id": 22,
            "title": "AI Intern",
            "programme": "Artificial Intelligence",
            "min_cgpa": 3.0,
            "weights": (0.25, 0.4, 0.2, 0.15),
            "skills": [
                {"skill_id": 12, "name": "Python", "required": True, "weight": 1.0},
                {"skill_id": 3, "name": "SQL", "required": False, "weight": 0.5},
            ],
        }

    def test_fingerprint_is_deterministic_across_skill_dict_order(self):
        first = match_cache.input_fingerprint(self.student, self.vacancy,
                                              model="test-model", formula="v1")
        reordered = dict(self.student)
        reordered["skills"] = {3: "inter", 12: "adv"}
        second = match_cache.input_fingerprint(reordered, self.vacancy,
                                               model="test-model", formula="v1")
        self.assertEqual(first, second)

    def test_relevant_student_change_invalidates(self):
        original = match_cache.input_fingerprint(self.student, self.vacancy,
                                                 model="test-model", formula="v1")
        changed = dict(self.student)
        changed["tuah_score"] = 250
        self.assertNotEqual(original, match_cache.input_fingerprint(
            changed, self.vacancy, model="test-model", formula="v1"))

    def test_relevant_vacancy_weight_change_invalidates(self):
        original = match_cache.input_fingerprint(self.student, self.vacancy,
                                                 model="test-model", formula="v1")
        changed = dict(self.vacancy)
        changed["weights"] = (0.3, 0.35, 0.2, 0.15)
        self.assertNotEqual(original, match_cache.input_fingerprint(
            self.student, changed, model="test-model", formula="v1"))

    def test_skill_requirement_change_invalidates(self):
        original = match_cache.input_fingerprint(self.student, self.vacancy,
                                                 model="test-model", formula="v1")
        changed = dict(self.vacancy)
        changed["skills"] = list(self.vacancy["skills"]) + [
            {"skill_id": 99, "name": "Docker", "required": True, "weight": 1.0}
        ]
        self.assertNotEqual(original, match_cache.input_fingerprint(
            self.student, changed, model="test-model", formula="v1"))

    def test_model_or_formula_change_invalidates(self):
        original = match_cache.input_fingerprint(self.student, self.vacancy,
                                                 model="bge-v1", formula="formula-v1")
        self.assertNotEqual(original, match_cache.input_fingerprint(
            self.student, self.vacancy, model="bge-v2", formula="formula-v1"))
        self.assertNotEqual(original, match_cache.input_fingerprint(
            self.student, self.vacancy, model="bge-v1", formula="formula-v2"))

    def test_irrelevant_display_and_cv_fields_do_not_invalidate(self):
        original = match_cache.input_fingerprint(self.student, self.vacancy,
                                                 model="test-model", formula="v1")
        changed = dict(self.student)
        changed["full_name"] = "Renamed Student"
        changed["cvs"] = [{"file_name": "new-cv.pdf"}]
        changed_vacancy = dict(self.vacancy)
        changed_vacancy["title"] = "Different display title"
        self.assertEqual(original, match_cache.input_fingerprint(
            changed, changed_vacancy, model="test-model", formula="v1"))


if __name__ == "__main__":
    unittest.main()
