import unittest

from tuah import matching_score, star_rating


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


if __name__ == "__main__":
    unittest.main()
