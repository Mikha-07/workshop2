"""Tests for conservative programme classification and compatibility."""
import unittest
import programmematch


class ProgrammeMatchTests(unittest.TestCase):
    def test_award_wording_and_honours_normalise(self):
        self.assertEqual(programmematch.classify("Bachelor of Science in Computer Science (Hons)")["family"], "Computer Science")
        self.assertEqual(programmematch.classify("Diploma in Information Technology")["family"], "Information Technology")

    def test_same_family_gets_full_score(self):
        self.assertEqual(programmematch.score("BSc Computer Science", "Computer Science"), 100.0)

    def test_reviewed_related_family_gets_half_score(self):
        self.assertEqual(programmematch.score("Artificial Intelligence", "Computer Science"), 50.0)

    def test_relationships_are_not_transitive(self):
        self.assertEqual(programmematch.score("Artificial Intelligence", "Computer Networking"), 0.0)

    def test_unknown_title_is_not_guessed(self):
        result = programmematch.compare("Future Digital Innovation", "Computer Science")
        self.assertEqual(result["score"], 0.0)
        self.assertEqual(result["status"], "unclassified")
        self.assertIsNone(result["student"])

    def test_empty_vacancy_preference_is_not_scored(self):
        self.assertIsNone(programmematch.score("Computer Science", ""))

    def test_programme_codes_offered_by_the_form_are_recognised(self):
        # The profile and vacancy forms offer these codes, so a student and a
        # vacancy that both use one must score as the same programme family.
        for code, family in (("BAXI", "Artificial Intelligence"),
                             ("BAXZ", "Cyber Security")):
            with self.subTest(code=code):
                self.assertEqual(programmematch.classify(code)["family"], family)
                self.assertEqual(programmematch.score(code, code), 100.0)

    def test_full_utem_degree_titles_are_recognised(self):
        ai = "Bachelor of Computer Science (Artificial Intelligence) with Honours"
        security = "Bachelor of Computer Science (Computer Security) with Honours"
        self.assertEqual(programmematch.score(ai, "BAXI"), 100.0)
        self.assertEqual(programmematch.score(security, "BAXZ"), 100.0)
        self.assertEqual(programmematch.score(ai, "Computer Science"), 50.0)

    def test_qualification_level_does_not_change_subject_family(self):
        diploma = programmematch.classify("Diploma in Computer Science")
        degree = programmematch.classify("Bachelor of Computer Science")
        self.assertEqual(diploma["family"], degree["family"])
        self.assertEqual(diploma["qualification_level"], "diploma")
        self.assertEqual(degree["qualification_level"], "degree")


if __name__ == "__main__":
    unittest.main()
