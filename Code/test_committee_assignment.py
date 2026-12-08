import unittest

from committee_assignment import (
    department_labels,
    find_committee_id,
    normalise_label,
    programme_group,
    resolve_admin_assignment,
    sync_student_placements,
)


class ProgrammeGroupTests(unittest.TestCase):
    def test_baxi_aliases_map_to_ai(self):
        for value in (
            "BAXI",
            "BAXI - Bachelor of Computer Science (Artificial Intelligence) with Honours",
            "Artificial Intelligence",
            "Bachelor of Computer Science (Artificial Intelligence) with Honours",
        ):
            with self.subTest(value=value):
                self.assertEqual(programme_group(value), "ai")

    def test_baxz_aliases_map_to_cyber_security(self):
        for value in (
            "BAXZ",
            "BAXZ - Bachelor of Computer Science (Computer Security) with Honours",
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

    def test_department_aliases_are_explicit_and_group_specific(self):
        self.assertIn("artificial intelligence", department_labels("ai"))
        self.assertIn("cyber security", department_labels("cyber_security"))
        self.assertNotIn("computer security", department_labels("ai"))


class CommitteeLookupTests(unittest.TestCase):
    class Cursor:
        def __init__(self, rows):
            self.rows = rows
            self.params = None
            self.sql = None

        def execute(self, sql, params):
            self.sql = sql
            self.params = params

        def fetchall(self):
            return self.rows

    def test_unique_active_group_account_is_selected(self):
        cursor = self.Cursor([{"committee_id": 12}])
        self.assertEqual(find_committee_id(cursor, "BAXI"), 12)
        self.assertIn("account_status = 'active'", cursor.sql)
        self.assertIn("= ANY(%s)", cursor.sql)
        self.assertEqual(len(cursor.params[0]), len(department_labels("ai")))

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

    def test_admin_explicit_selection_is_manual(self):
        cursor = self.Cursor([])
        self.assertEqual(resolve_admin_assignment(cursor, "BAXI", 44), (44, "manual"))
        self.assertIsNone(cursor.params)

    def test_admin_blank_selection_uses_unique_programme_mapping(self):
        cursor = self.Cursor([{"committee_id": 12}])
        self.assertEqual(resolve_admin_assignment(cursor, "BAXI", None), (12, "automatic"))

    def test_admin_blank_selection_clears_unmapped_or_ambiguous_assignment(self):
        for rows, programme in (([], "BAXI"),
                                ([{"committee_id": 12}, {"committee_id": 13}], "BAXI"),
                                ([], "Data Science")):
            with self.subTest(rows=rows, programme=programme):
                self.assertEqual(
                    resolve_admin_assignment(self.Cursor(rows), programme, None),
                    (None, None),
                )

    def test_placement_sync_updates_only_rows_that_differ(self):
        cursor = self.Cursor([])
        sync_student_placements(cursor, 7, 12)
        self.assertIn("UPDATE placement AS p", cursor.sql)
        self.assertIn("p.committee_id IS DISTINCT FROM %s", cursor.sql)
        self.assertEqual(cursor.params, (12, 7, 12))


if __name__ == "__main__":
    unittest.main()
