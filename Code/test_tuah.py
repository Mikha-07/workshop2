import unittest

import profile_completion
from options import PRIORITIES
from tuah import (BALANCED_WEIGHT, BANDS, TUAH_FIRST_WEIGHT, band_for,
                  matching_score, star_rating, worked_examples)


class TuahMatchingScoreTests(unittest.TestCase):
    def test_missing_score_is_unavailable(self):
        self.assertIsNone(star_rating(None))
        self.assertIsNone(matching_score(None))

    def test_example_screenshot_185_points_is_two_stars_and_40(self):
        self.assertEqual(star_rating(185), 2)
        self.assertEqual(matching_score(185), 40.0)

    def test_published_star_band_boundaries(self):
        cases = [
            (0, 0), (80, 0), (81, 1), (100, 1),
            (101, 2), (200, 2), (201, 3), (300, 3),
            (301, 4), (400, 4), (400.01, 5), (700, 5),
        ]
        for score, expected in cases:
            with self.subTest(score=score):
                self.assertEqual(star_rating(score), expected)
                self.assertEqual(matching_score(score), expected * 20.0)

    def test_negative_score_is_rejected(self):
        with self.assertRaises(ValueError):
            matching_score(-1)

    def test_non_finite_score_is_rejected(self):
        for score in (float("nan"), float("inf"), float("-inf")):
            with self.subTest(score=score):
                with self.assertRaises(ValueError):
                    matching_score(score)


class TuahExplanationTests(unittest.TestCase):
    """The table the pages render must be the mapping the engine applies."""

    def test_band_table_endpoints_match_star_rating(self):
        for band in BANDS:
            stars = band["stars"]
            self.assertEqual(band["contribution"], stars * 20)
            endpoints = [v for v in (band["min"], band["max"]) if v is not None]
            for score in endpoints:
                with self.subTest(stars=stars, score=score):
                    self.assertEqual(star_rating(score), stars)

    def test_every_whole_point_from_0_to_1000_lands_in_one_band(self):
        for score in range(0, 1001):
            matching = [b for b in BANDS if star_rating(score) == b["stars"]]
            self.assertEqual(len(matching), 1, score)
            self.assertEqual(band_for(score), matching[0])

    def test_band_for_missing_score(self):
        self.assertIsNone(band_for(None))

    def test_example_weights_match_the_employer_presets(self):
        self.assertEqual(PRIORITIES["balanced"]["weights"][3], BALANCED_WEIGHT)
        self.assertEqual(PRIORITIES["tuah"]["weights"][3], TUAH_FIRST_WEIGHT)

    def test_worked_examples_use_the_real_functions(self):
        examples = worked_examples()
        self.assertEqual(len(examples), 3)
        by_total = {e["reported"]: e for e in examples}
        middle = by_total[185]
        self.assertEqual(middle["stars"], 2)
        self.assertEqual(middle["contribution"], 40.0)
        self.assertEqual(middle["balanced_points"], 10.0)
        self.assertEqual(middle["tuah_first_points"], 18.0)
        self.assertEqual(by_total[60]["stars"], 0)
        self.assertEqual(by_total[60]["contribution"], 0.0)
        self.assertEqual(by_total[350]["stars"], 4)
        self.assertEqual(by_total[350]["contribution"], 80.0)


class TuahCompletionPenaltyTests(unittest.TestCase):
    """A missing TUAH Index counts as an incomplete profile."""

    def profile(self, tuah_score):
        return {
            "cgpa_value": 3.5,
            "programme": "BACS",
            "phone": "0123456789",
            "skills": {"1": "advanced"},
            "education": [{"education_id": 1}],
            "tuah_score": tuah_score,
        }

    def test_all_six_essentials_give_no_penalty(self):
        complete = profile_completion.check(self.profile(185))
        self.assertEqual(complete["total"], 6)
        self.assertEqual(complete["missing"], [])
        self.assertEqual(complete["factor"], 1.0)

    def test_missing_tuah_lowers_the_factor(self):
        complete = profile_completion.check(self.profile(185))
        missing = profile_completion.check(self.profile(None))
        self.assertIn("TUAH Index (self-reported)", missing["missing"])
        self.assertLess(missing["factor"], complete["factor"])
        # One of six items missing costs 10/6 of a point of the total.
        self.assertAlmostEqual((complete["factor"] - missing["factor"]) * 100,
                               1.7, delta=0.05)

    def test_tuah_is_never_scored_as_zero(self):
        missing = profile_completion.check(self.profile(None))
        self.assertEqual(matching_score(None), None)
        self.assertIn("tuah", [item["key"] for item in missing["items"]])


if __name__ == "__main__":
    unittest.main()
