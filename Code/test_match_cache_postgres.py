"""PostgreSQL integration test for the persistent match cache.

Uses a disposable schema and synthetic records; no student or vacancy data.
"""

import os
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import psycopg2

import match_cache


DSN = os.environ.get("DATABASE_URL")


@unittest.skipUnless(DSN, "DATABASE_URL is not configured")
class MatchCachePostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.direct = psycopg2.connect(DSN)
        with cls.direct:
            with cls.direct.cursor() as cur:
                cur.execute("DROP TABLE IF EXISTS match_cache, student, vacancy, skill CASCADE")
                cur.execute("CREATE TABLE student (student_id INTEGER PRIMARY KEY)")
                cur.execute("CREATE TABLE vacancy (vacancy_id INTEGER PRIMARY KEY)")
                cur.execute("""CREATE TABLE skill (
                    skill_id INTEGER PRIMARY KEY,
                    skill_name TEXT NOT NULL,
                    category TEXT
                )""")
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

    @classmethod
    def tearDownClass(cls):
        try:
            import db
            db._get_read_pool().closeall()
            db._get_pool().closeall()
        except Exception:
            pass
        cls.direct.close()

    def setUp(self):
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

        with patch.object(match_cache, "model_version", return_value="test-model"), \\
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
                    cur.execute("UPDATE skill SET category='Programming and Data' WHERE skill_id=12")
            fourth = match_cache.get_many(changed_student, [self.vacancy], compute)[22]
            self.assertFalse(fourth["cache_hit"])
            self.assertEqual(len(calls), 3)

        with self.direct.cursor() as cur:
            cur.execute("SELECT count(*) FROM match_cache WHERE student_id=7 AND vacancy_id=22")
            self.assertEqual(cur.fetchone()[0], 1)


if __name__ == "__main__":
    unittest.main()
