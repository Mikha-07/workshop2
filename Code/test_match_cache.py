import unittest
import sys
import types
from contextlib import contextmanager
from datetime import datetime, timezone
from unittest.mock import Mock, patch

import match_cache


class MatchCacheFingerprintTests(unittest.TestCase):
    def setUp(self):
        match_cache._CATALOGUE_VERSION = None
        match_cache.clear_memory()
        self.student = {
            "student_id": 7,
            "full_name": "Student A",
            "programme": "Artificial Intelligence",
            "cgpa": 3.5,
            "tuah_score": 185,
            "skills": {12: "adv", 3: "inter"},
            "cvs": [{"file_name": "private-cv.pdf"}],
        }
        self.vacancy = {
            "vacancy_id": 22,
            "title": "AI Intern",
            "programme": "Artificial Intelligence",
            "min_cgpa": 3.0,
            "weights": (0.25, 0.4, 0.2, 0.15),
            "skills": [
                {"skill_id": 12, "name": "Python", "required": True, "weight": 1.0},
                {"skill_id": 3, "name": "SQL", "required": False, "weight": 0.5},
            ],
        }

    def test_fingerprint_is_deterministic_across_skill_dict_order(self):
        first = match_cache.input_fingerprint(self.student, self.vacancy,
                                              model="test-model", formula="v1")
        reordered = dict(self.student)
        reordered["skills"] = {3: "inter", 12: "adv"}
        second = match_cache.input_fingerprint(reordered, self.vacancy,
                                               model="test-model", formula="v1")
        self.assertEqual(first, second)

    def test_relevant_student_change_invalidates(self):
        original = match_cache.input_fingerprint(self.student, self.vacancy,
                                                 model="test-model", formula="v1")
        changed = dict(self.student)
        changed["tuah_score"] = 250
        self.assertNotEqual(original, match_cache.input_fingerprint(
            changed, self.vacancy, model="test-model", formula="v1"))

    def test_relevant_vacancy_weight_change_invalidates(self):
        original = match_cache.input_fingerprint(self.student, self.vacancy,
                                                 model="test-model", formula="v1")
        changed = dict(self.vacancy)
        changed["weights"] = (0.3, 0.35, 0.2, 0.15)
        self.assertNotEqual(original, match_cache.input_fingerprint(
            self.student, changed, model="test-model", formula="v1"))

    def test_skill_requirement_change_invalidates(self):
        original = match_cache.input_fingerprint(self.student, self.vacancy,
                                                 model="test-model", formula="v1")
        changed = dict(self.vacancy)
        changed["skills"] = list(self.vacancy["skills"]) + [
            {"skill_id": 99, "name": "Docker", "required": True, "weight": 1.0}
        ]
        self.assertNotEqual(original, match_cache.input_fingerprint(
            self.student, changed, model="test-model", formula="v1"))

    def test_model_or_formula_change_invalidates(self):
        original = match_cache.input_fingerprint(self.student, self.vacancy,
                                                 model="bge-v1", formula="formula-v1")
        self.assertNotEqual(original, match_cache.input_fingerprint(
            self.student, self.vacancy, model="bge-v2", formula="formula-v1"))
        self.assertNotEqual(original, match_cache.input_fingerprint(
            self.student, self.vacancy, model="bge-v1", formula="formula-v2"))

    def test_irrelevant_display_and_cv_fields_do_not_invalidate(self):
        original = match_cache.input_fingerprint(self.student, self.vacancy,
                                                 model="test-model", formula="v1")
        changed = dict(self.student)
        changed["full_name"] = "Renamed Student"
        changed["cvs"] = [{"file_name": "new-cv.pdf"}]
        changed_vacancy = dict(self.vacancy)
        changed_vacancy["title"] = "Different display title"
        self.assertEqual(original, match_cache.input_fingerprint(
            changed, changed_vacancy, model="test-model", formula="v1"))

    def _fake_database(self, cached_rows):
        fake_db = types.ModuleType("db")
        fake_db.query = Mock(return_value={
            "catalogue_version": "catalogue-v1",
            "cached_rows": cached_rows,
        })

        class Cursor:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        class Connection:
            def cursor(self):
                return Cursor()

        @contextmanager
        def connection():
            yield Connection()

        fake_db.connection = connection
        fake_skillmatch = types.ModuleType("skillmatch")
        fake_skillmatch.clear_cache = Mock()
        fake_psycopg2 = types.ModuleType("psycopg2")
        fake_extras = types.ModuleType("psycopg2.extras")
        fake_extras.Json = lambda value: value
        fake_extras.execute_values = Mock()
        fake_psycopg2.extras = fake_extras
        modules = {
            "db": fake_db,
            "skillmatch": fake_skillmatch,
            "psycopg2": fake_psycopg2,
            "psycopg2.extras": fake_extras,
        }
        return modules, fake_db, fake_extras, fake_skillmatch

    def _computed_match(self, student, vacancy):
        return {
            "total_score": 75.0,
            "skill_score": 80.0,
            "cgpa_score": 70.0,
            "programme_score": 100.0,
            "tuah_score": 40.0,
            "experience_score": 40.0,
            "matched_skills": ["Python"],
            "similar_skills": [],
            "missing_skills": [],
            "missing_required": [],
            "weights_used": {"skills": 0.4},
            "computed_at": datetime(2026, 12, 8, tzinfo=timezone.utc),
        }

    def test_cache_hit_skips_compute_and_write(self):
        version = "model-v1|catalogue=catalogue-v1"
        formula = "formula-v1"
        fingerprint = match_cache.input_fingerprint(
            self.student, self.vacancy, model=version, formula=formula
        )
        cached = {
            "student_id": 7,
            "vacancy_id": 22,
            "input_hash": fingerprint,
            "model_version": version,
            "formula_version": formula,
            "payload": {"total_score": 91.0, "matched_skills": ["Python"]},
            "computed_at": datetime(2026, 12, 8, tzinfo=timezone.utc),
        }
        modules, fake_db, extras, fake_skillmatch = self._fake_database([cached])
        compute = Mock()
        with patch.dict(sys.modules, modules), \
             patch.object(match_cache, "model_version", return_value="model-v1"), \
             patch.object(match_cache, "formula_version", return_value=formula):
            results = match_cache.get_many(self.student, [self.vacancy], compute)

        self.assertEqual(fake_db.query.call_count, 1)
        self.assertTrue(fake_db.query.call_args.kwargs["one"])
        compute.assert_not_called()
        extras.execute_values.assert_not_called()
        self.assertTrue(results[22]["cache_hit"])
        self.assertEqual(results[22]["total_score"], 91.0)

    def test_cache_miss_computes_and_batch_saves(self):
        modules, fake_db, extras, fake_skillmatch = self._fake_database([])
        compute = Mock(side_effect=self._computed_match)
        with patch.dict(sys.modules, modules), \
             patch.object(match_cache, "model_version", return_value="model-v1"), \
             patch.object(match_cache, "formula_version", return_value="formula-v1"):
            results = match_cache.get_many(
                self.student,
                [self.vacancy, {**self.vacancy, "vacancy_id": 23}],
                compute,
            )

        self.assertEqual(fake_db.query.call_count, 1)
        self.assertEqual(compute.call_count, 2)
        extras.execute_values.assert_called_once()
        self.assertEqual(len(extras.execute_values.call_args.args[2]), 2)
        self.assertFalse(results[22]["cache_hit"])
        self.assertFalse(results[23]["cache_hit"])

    def test_stale_fingerprint_recomputes(self):
        modules, fake_db, extras, fake_skillmatch = self._fake_database([{
            "student_id": 7,
            "vacancy_id": 22,
            "input_hash": "old-hash",
            "model_version": "model-v1|catalogue=catalogue-v1",
            "formula_version": "formula-v1",
            "payload": {"total_score": 91.0},
            "computed_at": datetime(2026, 12, 7, tzinfo=timezone.utc),
        }])
        compute = Mock(side_effect=self._computed_match)
        with patch.dict(sys.modules, modules), \
             patch.object(match_cache, "model_version", return_value="model-v1"), \
             patch.object(match_cache, "formula_version", return_value="formula-v1"):
            result = match_cache.get_many(self.student, [self.vacancy], compute)[22]

        compute.assert_called_once()
        extras.execute_values.assert_called_once()
        self.assertFalse(result["cache_hit"])
        self.assertEqual(result["total_score"], 75.0)


    def test_many_students_share_one_cache_read_and_batch_write(self):
        students = [
            self.student,
            {**self.student, "student_id": 8, "cgpa": 3.8},
            {**self.student, "student_id": 9, "cgpa": 3.2},
        ]
        modules, fake_db, extras, fake_skillmatch = self._fake_database([])
        compute = Mock(side_effect=self._computed_match)
        with patch.dict(sys.modules, modules), \
             patch.object(match_cache, "model_version", return_value="model-v1"), \
             patch.object(match_cache, "formula_version", return_value="formula-v1"):
            results = match_cache.get_many_students(students, self.vacancy, compute)

        self.assertEqual(fake_db.query.call_count, 1)
        self.assertEqual(compute.call_count, 3)
        extras.execute_values.assert_called_once()
        self.assertEqual(len(extras.execute_values.call_args.args[2]), 3)
        self.assertEqual(set(results), {7, 8, 9})

    def test_arbitrary_pair_batch_deduplicates_repeated_applications(self):
        modules, fake_db, extras, fake_skillmatch = self._fake_database([])
        compute = Mock(side_effect=self._computed_match)
        pairs = [
            (self.student, self.vacancy),
            (self.student, self.vacancy),
            ({**self.student, "student_id": 8}, self.vacancy),
        ]
        with patch.dict(sys.modules, modules), \
             patch.object(match_cache, "model_version", return_value="model-v1"), \
             patch.object(match_cache, "formula_version", return_value="formula-v1"):
            results = match_cache.get_pairs(pairs, compute)

        self.assertEqual(fake_db.query.call_count, 1)
        self.assertEqual(compute.call_count, 2)
        self.assertEqual(len(results), 2)
        self.assertEqual(len(extras.execute_values.call_args.args[2]), 2)


    def test_skill_catalogue_version_change_invalidates(self):
        old_version = "model-v1|catalogue=old-catalogue"
        formula = "formula-v1"
        fingerprint = match_cache.input_fingerprint(
            self.student, self.vacancy, model=old_version, formula=formula
        )
        modules, fake_db, extras, fake_skillmatch = self._fake_database([{
            "student_id": 7,
            "vacancy_id": 22,
            "input_hash": fingerprint,
            "model_version": old_version,
            "formula_version": formula,
            "payload": {"total_score": 99.0},
            "computed_at": datetime(2026, 12, 7, tzinfo=timezone.utc),
        }])
        compute = Mock(side_effect=self._computed_match)
        with patch.dict(sys.modules, modules), \
             patch.object(match_cache, "model_version", return_value="model-v1"), \
             patch.object(match_cache, "formula_version", return_value=formula):
            result = match_cache.get_many(self.student, [self.vacancy], compute)[22]

        compute.assert_called_once()
        extras.execute_values.assert_called_once()
        self.assertFalse(result["cache_hit"])
        self.assertEqual(result["total_score"], 75.0)


    def test_cache_identity_does_not_load_the_embedding_model(self):
        fake_skillmatch = types.ModuleType("skillmatch")
        fake_skillmatch.MODEL_NAME = "BAAI/bge-small-en-v1.5"
        fake_skillmatch.BACKEND_ENV = "SKILLMATCH_BACKEND"
        fake_skillmatch.MIN_ENV = "SKILLMATCH_MIN"
        fake_skillmatch.MIN_SIMILARITY = {"tfidf": 0.35, "embedding": 0.72}
        fake_skillmatch.backend = Mock(side_effect=AssertionError(
            "cache identity must not instantiate the embedding model"
        ))
        with patch.dict(sys.modules, {"skillmatch": fake_skillmatch}), \
             patch.dict("os.environ", {}, clear=True):
            identity = match_cache.model_version()

        fake_skillmatch.backend.assert_not_called()
        self.assertIn("backend-config=auto", identity)
        self.assertIn("BAAI/bge-small-en-v1.5", identity)


    def test_catalogue_change_clears_process_local_skill_vectors(self):
        modules, fake_db, extras, fake_skillmatch = self._fake_database([])
        compute = Mock(side_effect=self._computed_match)
        with patch.dict(sys.modules, modules), \
             patch.object(match_cache, "model_version", return_value="model-v1"), \
             patch.object(match_cache, "formula_version", return_value="formula-v1"):
            match_cache.get_many(self.student, [self.vacancy], compute)
            fake_db.query.return_value = {
                "catalogue_version": "catalogue-v2",
                "cached_rows": [],
            }
            # The catalogue hash is only re-read when the refresh interval is
            # due; make the next read due so the change is observed.
            match_cache._MEMORY_STATE["checked_at"] = 0.0
            match_cache.get_many(self.student, [self.vacancy], compute)

        self.assertEqual(fake_skillmatch.clear_cache.call_count, 2)

    def test_repeated_read_of_same_pairs_skips_the_database(self):
        modules, fake_db, extras, fake_skillmatch = self._fake_database([])
        compute = Mock(side_effect=self._computed_match)
        with patch.dict(sys.modules, modules), \
             patch.object(match_cache, "model_version", return_value="model-v1"), \
             patch.object(match_cache, "formula_version", return_value="formula-v1"):
            first = match_cache.get_many(self.student, [self.vacancy], compute)
            second = match_cache.get_many(self.student, [self.vacancy], compute)

        self.assertEqual(fake_db.query.call_count, 1)
        self.assertEqual(compute.call_count, 1)
        self.assertEqual(first[22]["total_score"], second[22]["total_score"])
        self.assertTrue(second[22]["cache_hit"])

    def test_empty_batch_does_not_touch_database(self):
        modules, fake_db, extras, fake_skillmatch = self._fake_database([])
        with patch.dict(sys.modules, modules):
            self.assertEqual(match_cache.get_many(self.student, [], Mock()), {})
        fake_db.query.assert_not_called()


if __name__ == "__main__":
    unittest.main()
