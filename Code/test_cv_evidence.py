import unittest

import cv_evidence


class CVMissingSkillSuggestionTests(unittest.TestCase):
    def setUp(self):
        self.catalogue = [
            {"skill_id": 1, "skill_name": "React"},
            {"skill_id": 2, "skill_name": "Vue.js"},
            {"skill_id": 3, "skill_name": "Python"},
            {"skill_id": 4, "skill_name": "JavaScript"},
            {"skill_id": 5, "skill_name": "UI/UX Design"},
            {"skill_id": 6, "skill_name": "Machine Learning"},
        ]

    def test_suggests_only_explicit_aliases_missed_by_extractor(self):
        result = cv_evidence.suggest_missing_skills(
            "Built a ReactJS interface and used ECMAScript for scripting.",
            {3},
            self.catalogue,
        )
        self.assertEqual(
            [(item["skill_id"], item["name"]) for item in result],
            [(1, "React"), (4, "JavaScript")],
        )

    def test_does_not_suggest_already_extracted_skill(self):
        result = cv_evidence.suggest_missing_skills(
            "Built a ReactJS interface.",
            {1},
            self.catalogue,
        )
        self.assertEqual(result, [])

    def test_does_not_infer_from_related_or_implied_terms(self):
        result = cv_evidence.suggest_missing_skills(
            "Built a frontend dashboard and analysed data for a predictive project.",
            set(),
            self.catalogue,
        )
        self.assertEqual(result, [])

    def test_whole_token_boundaries_avoid_partial_matches(self):
        result = cv_evidence.suggest_missing_skills(
            "I am a ReactJSX developer and use Pythonista.",
            set(),
            self.catalogue,
        )
        self.assertEqual(result, [])

    def test_canonical_catalogue_name_is_a_direct_mention(self):
        result = cv_evidence.suggest_missing_skills(
            "My project used Python and React.",
            set(),
            self.catalogue,
        )
        self.assertEqual([item["name"] for item in result], ["React", "Python"])

    def test_extracts_explicit_proficiency_before_and_after_skill(self):
        cases = [
            ("Beginner in Python.", "basic"),
            ("Intermediate proficiency in Python.", "inter"),
            ("Advanced skills in Python.", "adv"),
            ("Python (intermediate).", "inter"),
            ("Python: Advanced.", "adv"),
            ("Expert in Python.", "adv"),
        ]
        for passage, expected in cases:
            with self.subTest(passage=passage):
                self.assertEqual(
                    cv_evidence.extract_skill_proficiency(passage, ("Python",)),
                    expected,
                )

    def test_does_not_guess_proficiency_from_usage_or_years(self):
        self.assertIsNone(
            cv_evidence.extract_skill_proficiency(
                "Used Python in three projects over two years.", ("Python",)
            )
        )

    def test_conflicting_proficiency_labels_are_left_unset(self):
        self.assertIsNone(
            cv_evidence.extract_skill_proficiency(
                "Beginner in Python. Advanced in Python.", ("Python",)
            )
        )

    def test_no_cv_text_means_no_suggestions(self):
        self.assertEqual(
            cv_evidence.suggest_missing_skills("", set(), self.catalogue),
            [],
        )


if __name__ == "__main__":
    unittest.main()
