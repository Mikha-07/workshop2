"""PostgreSQL integration test for the persistent match cache.

All test tables live in a uniquely named disposable schema. The test never
creates, drops, or modifies application tables in the database's public schema.
Use MATCH_CACHE_TEST_DATABASE_URL to make the test database explicit.
"""

import os
import sys
import types
import unittest
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import psycopg2
from psycopg2.extras import RealDictCursor

import match_cache


DSN = os.environ.get("MATCH_CACHE_TEST_DATABASE_URL")


@unittest.skipUnless(
    DSN,
    "MATCH_CACHE_TEST_DATABASE_URL is not configured; refusing to use DATABASE_URL",
)
class MatchCachePostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.schema = "li_match_cache_test_" + uuid.uuid4().hex
        cls.admin = psycopg2.connect(DSN)
        with cls.admin:
            with cls.admin.cursor() as cur:
                cur.execute('CREATE SCHEMA "{}"'.format(cls.schema))

        cls.connection_options = "-c search_path={},public".format(cls.schema)
        cls.direct = psycopg2.connect(DSN, options=cls.connection_options)
        with cls.direct:
            with cls.direct.cursor() as cur:
                cur.execute("CREATE TABLE student (student_id INTEGER PRIMARY KEY)")
                cur.execute("CREATE TABLE vacancy (vacancy_id INTEGER PRIMARY KEY)")
                cur.execute(
                    """CREATE TABLE skill (
                        skill_id INTEGER PRIMARY KEY,
                        skill_name TEXT NOT NULL,
                        category TEXT
                    )"""
                )
                migration = (
                    Path(__file__).parent / "migrations" /
                    "2026-12-08_match_cache.sql"
                ).read_text(encoding="utf-8")
                cur.execute(migration)
                cur.execute("INSERT INTO student VALUES (7)")
                cur.execute("INSERT INTO vacancy VALUES (22)")
                cur.execute(
                    "INSERT INTO skill VALUES (12, 'Python', 'Programming')"
                )

        # match_cache imports db lazily. Supply a test-only adapter whose
        # connections are explicitly scoped to this disposable schema. This
        # avoids using the application's shared connection pool or public data.
        cls.test_db = types.ModuleType("db")

        @contextmanager
        def test_connection():
            conn = psycopg2.connect(DSN, options=cls.connection_options)
            try:
                # Match the application's connection() transaction semantics:
                # commit successful writes and roll back exceptions.
                with conn:
                    yield conn
            finally:
                conn.close()

        def test_query(sql, params=None, one=False):
            with test_connection() as conn:
                with conn.cursor(cursor_factory=RealDictCursor) as cur:
                    cur.execute(sql, params)
                    if one:
                        row = cur.fetchone()
                        return dict(row) if row is not None else None
                    return [dict(row) for row in cur.fetchall()]

        cls.test_db.connection = test_connection
        cls.test_db.query = test_query

    @classmethod
    def tearDownClass(cls):
        try:
            # Close the schema-scoped session before dropping its schema so an
            # open read transaction cannot block cleanup.
            cls.direct.close()
            with cls.admin:
                with cls.admin.cursor() as cur:
                    cur.execute('DROP SCHEMA IF EXISTS "{}" CASCADE'.format(cls.schema))
        finally:
            cls.admin.close()

    def setUp(self):
        self.db_patch = patch.dict(sys.modules, {"db": self.test_db})
        self.db_patch.start()
        self.student = {
            "student_id": 7,
            "programme": "Artificial Intelligence",
            "cgpa": 3.5,
            "tuah_score": 185,
            "skills": {12: "adv"},
        }
        self.vacancy = {
            "vacancy_id": 22,
            "programme": "Artificial Intelligence",
            "min_cgpa": 3.0,
            "weights": (0.25, 0.4, 0.2, 0.15),
            "skills": [
                {"skill_id": 12, "name": "Python", "required": True, "weight": 1.0}
            ],
        }

    def tearDown(self):
        self.db_patch.stop()

    def test_cache_hit_profile_and_catalogue_invalidation(self):
        calls = []

        def compute(student, vacancy):
            calls.append((student["student_id"], vacancy["vacancy_id"]))
            return {
                "total_score": 82.0,
                "skill_score": 100.0,
                "cgpa_score": 85.0,
                "programme_score": 100.0,
                "tuah_score": 40.0,
                "experience_score": 40.0,
                "matched_skills": ["Python"],
                "similar_skills": [],
                "missing_skills": [],
                "missing_required": [],
                "weights_used": {"skills": 0.4},
                "computed_at": datetime.now(timezone.utc),
            }

        with patch.object(match_cache, "model_version", return_value="test-model"), \
             patch.object(match_cache, "formula_version", return_value="test-formula"):
            first = match_cache.get_many(self.student, [self.vacancy], compute)[22]
            second = match_cache.get_many(self.student, [self.vacancy], compute)[22]
            self.assertFalse(first["cache_hit"])
            self.assertTrue(second["cache_hit"])
            self.assertEqual(len(calls), 1)

            changed_student = dict(self.student, tuah_score=250)
            third = match_cache.get_many(changed_student, [self.vacancy], compute)[22]
            self.assertFalse(third["cache_hit"])
            self.assertEqual(len(calls), 2)

            with self.direct:
                with self.direct.cursor() as cur:
                    cur.execute(
                        "UPDATE skill SET category='Programming and Data' "
                        "WHERE skill_id=12"
                    )
            fourth = match_cache.get_many(changed_student, [self.vacancy], compute)[22]
            self.assertFalse(fourth["cache_hit"])
            self.assertEqual(len(calls), 3)

        with self.direct:
            with self.direct.cursor() as cur:
                cur.execute(
                    "SELECT count(*) FROM match_cache "
                    "WHERE student_id=7 AND vacancy_id=22"
                )
                self.assertEqual(cur.fetchone()[0], 1)


if __name__ == "__main__":
    unittest.main()
