import unittest

import tuah


class TuahRubricTests(unittest.TestCase):
    def test_published_indicator_points(self):
        self.assertEqual(tuah.score_e1("director"), 10)
        self.assertEqual(tuah.score_e2("international"), 15)
        self.assertEqual(tuah.score_e3("1st"), 10)
        self.assertEqual(tuah.score_e4("international"), 20)
        self.assertEqual(tuah.score_e5("mpp", "chair"), 15)

    def test_cgpa_bands(self):
        self.assertEqual(tuah.score_e6_cgpa(2.00), 4)
        self.assertEqual(tuah.score_e6_cgpa(2.50), 6)
        self.assertEqual(tuah.score_e6_cgpa(3.00), 8)
        self.assertEqual(tuah.score_e6_cgpa(3.50), 10)
        self.assertIsNone(tuah.score_e6_cgpa(None))

    def test_undocumented_international_award_is_not_guessed(self):
        self.assertIsNone(tuah.score_e6_award("international"))

    def test_competency_boundaries(self):
        self.assertIsNone(tuah.competency_level(19))
        self.assertEqual(tuah.competency_level(20), "Novice")
        self.assertEqual(tuah.competency_level(21), "Intermediate")
        self.assertEqual(tuah.competency_level(51), "Advanced")
        self.assertEqual(tuah.competency_level(81), "Distinguished")
        self.assertEqual(tuah.star_tier(401), 5)

    def test_only_approved_records_are_counted(self):
        records = [
            {"status": "approved", "academic_year": "2026", "dimension": tuah.DIMENSIONS[0], "points": 10},
            {"status": "pending", "academic_year": "2026", "dimension": tuah.DIMENSIONS[0], "points": 99},
            {"status": "approved", "academic_year": "2025", "dimension": tuah.DIMENSIONS[1], "points": 8},
        ]
        result = tuah.calculate_totals(records, "2026")
        self.assertEqual(result["total"], 10)
        self.assertEqual(result["approved_records"], 1)


if __name__ == "__main__":
    unittest.main()
