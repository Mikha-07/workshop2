"""Tests for curriculum evidence assembly and safe fallback behaviour."""
import unittest
from unittest.mock import patch

import programme_intelligence


class CurriculumProgrammeTests(unittest.TestCase):
    def test_title_alone_is_not_treated_as_curriculum(self):
        result = programme_intelligence.analyse("Computer Science", [])
        self.assertEqual(result["status"], "insufficient_curriculum")
        self.assertFalse(result["used_for_score"])

    def test_education_description_is_used_as_evidence(self):
        text = programme_intelligence.curriculum_text("Unknown course", [{
            "field_of_study": "Computing",
            "qualification": "Bachelor",
            "description": "Modules include algorithms, programming, databases, networks, software testing and operating systems."
        }])
        self.assertIn("algorithms", text.lower())
        self.assertNotIn("Unknown course", text)

    def test_short_curriculum_does_not_produce_a_suggestion(self):
        result = programme_intelligence.analyse("Unknown course", [{
            "field_of_study": "IT", "qualification": "", "description": "Computing"
        }])
        self.assertEqual(result["status"], "insufficient_curriculum")

    def test_tfidf_fallback_is_diagnostic_only(self):
        with patch.object(programme_intelligence.skillmatch, "model", return_value=None):
            result = programme_intelligence.analyse("Other", [{
                "field_of_study": "Computing",
                "qualification": "Degree",
                "description": "Algorithms programming software design testing databases networking operating systems and data analytics."
            }])
        self.assertEqual(result["engine"], "tfidf")
        self.assertEqual(len(result["suggestions"]), 3)
        self.assertFalse(result["used_for_score"])


if __name__ == "__main__":
    unittest.main()
