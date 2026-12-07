import unittest

from tuah import matching_score


class TuahMatchingScoreTests(unittest.TestCase):
    def test_missing_score_is_unavailable(self):
        self.assertIsNone(matching_score(None))

    def test_score_is_scaled_against_400(self):
        self.assertEqual(matching_score(200), 50.0)

    def test_zero_score_is_zero(self):
        self.assertEqual(matching_score(0), 0.0)

    def test_scores_above_400_are_capped_for_matching(self):
        self.assertEqual(matching_score(500), 100.0)

    def test_negative_score_is_rejected(self):
        with self.assertRaises(ValueError):
            matching_score(-1)


if __name__ == "__main__":
    unittest.main()
