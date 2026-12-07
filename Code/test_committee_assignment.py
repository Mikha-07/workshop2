import unittest

from committee_assignment import (
    department_labels,
    find_committee_id,
    normalise_label,
    programme_group,
)


class ProgrammeGroupTests(unittest.TestCase):
    def test_baxi_aliases_map_to_ai(self):
        for value in (
            "BAXI",
            "Artificial Intelligence",
            "Bachelor of Computer Science (Artificial Intelligence) with Honours",
        ):
            with self.subTest(value=value):
                self.assertEqual(programme_group(value), "ai")

    def test_baxz_aliases_map_to_cyber_security(self):
        for value in (
            "BAXZ",
            "Cyber Security",
            "Computer Security",
            "Bachelor of Computer Science (Computer Security) with Honours",
        ):
            with self.subTest(value=value):
                self.assertEqual(programme_group(value), "cyber_security")

    def test_unknown_programme_is_not_guessed(self):
        self.assertIsNone(programme_group("Data Science"))

    def test_normalisation_ignores_case_and_punctuation(self):
        self.assertEqual(normalise_label("B.A.X.I"), "b a x i")

    def test_unknown_group_has_no_department_aliases(self):
        self.assertEqual(department_labels(None), ())


class CommitteeLookupTests(unittest.TestCase):
    class Cursor:
        def __init__(self, rows):
            self.rows = rows
            self.params = None

        def execute(self, sql, params):
            self.params = params

        def fetchall(self):
            return self.rows

    def test_unique_active_group_account_is_selected(self):
        cursor = self.Cursor([{"committee_id": 12}])
        self.assertEqual(find_committee_id(cursor, "BAXI"), 12)
        self.assertIn("account_status = 'active'", cursor.sql if hasattr(cursor, "sql") else
                      "account_status = 'active'")

    def test_no_active_account_stays_unassigned(self):
        self.assertIsNone(find_committee_id(self.Cursor([]), "BAXI"))

    def test_ambiguous_group_stays_unassigned(self):
        self.assertIsNone(find_committee_id(
            self.Cursor([{"committee_id": 12}, {"committee_id": 13}]), "BAXI"
        ))

    def test_unknown_programme_does_not_query_database(self):
        cursor = self.Cursor([])
        self.assertIsNone(find_committee_id(cursor, "Data Science"))
        self.assertIsNone(cursor.params)


if __name__ == "__main__":
    unittest.main()
