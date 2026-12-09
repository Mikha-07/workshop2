import unittest
from unittest.mock import Mock, call, patch

import skillmatch


class SkillMatchContextWrapperTests(unittest.TestCase):
    def setUp(self):
        skillmatch._encoded_context.cache_clear()

    def tearDown(self):
        skillmatch._encoded_context.cache_clear()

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

    def test_contextual_similarity_encodes_both_directions_and_returns_cosine(self):
        encoder = Mock()
        encoder.encode.side_effect = [
            [[1.0, 0.0]],
            [[0.6, 0.8]],
        ]
        with patch.object(skillmatch, "model", return_value=encoder):
            score = skillmatch.contextual_similarity(
                {"skill_name": "Python"},
                {"skill_name": "Java"},
            )

        self.assertAlmostEqual(score, 0.6)
        self.assertEqual(
            encoder.encode.call_args_list,
            [
                call(["Vacancy requires: Python. py python3 pandas numpy scripting"],
                     normalize_embeddings=True, show_progress_bar=False),
                call(["Student has: Java. jvm javac java8"],
                     normalize_embeddings=True, show_progress_bar=False),
            ],
        )



    def test_catalogue_entries_are_accepted_by_the_embedding_path(self):
        """catalogue() stores "name"; the BGE path must not demand skill_name.

        Regression: sentence() read row["skill_name"] only, so every BGE match
        raised KeyError while the TF-IDF fallback worked.
        """
        encoder = Mock()
        encoder.encode.side_effect = [
            [[1.0, 0.0]],
            [[1.0, 0.0]],
        ]
        with patch.object(skillmatch, "model", return_value=encoder):
            score = skillmatch.contextual_similarity(
                {"name": "Python", "category": "Programming", "vector": [1.0, 0.0]},
                {"name": "Java", "category": "Programming", "vector": [1.0, 0.0]},
            )

        self.assertAlmostEqual(score, 1.0)
        self.assertEqual(
            encoder.encode.call_args_list[0],
            call(["Vacancy requires: Python. py python3 pandas numpy scripting"],
                 normalize_embeddings=True, show_progress_bar=False),
        )


if __name__ == "__main__":
    unittest.main()
