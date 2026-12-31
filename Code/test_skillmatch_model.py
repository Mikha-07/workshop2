import importlib
import logging
import os
import sys
import unittest
from unittest.mock import patch

import skillmatch


class SkillMatchModelSelectionTests(unittest.TestCase):
    def _reload(self, env):
        os.environ.pop("SKILLMATCH_MODEL", None)
        os.environ.pop("SKILLMATCH_MIN", None)
        os.environ.pop("SKILLMATCH_BACKEND", None)
        for key, value in env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        return importlib.reload(skillmatch)

    def test_default_model_is_base_bge(self):
        # Empty value means "unset"; .env is still loaded but does not override
        # an existing (even if empty) variable.
        sm = self._reload({"SKILLMATCH_MODEL": ""})
        self.assertEqual(sm.MODEL_NAME, "BAAI/bge-small-en-v1.5")
        self.assertEqual(sm.MIN_SIMILARITY["embedding"], 0.72)

    def test_default_threshold_is_0_72(self):
        sm = self._reload({"SKILLMATCH_MODEL": ""})
        self.assertEqual(sm.MIN_SIMILARITY["embedding"], 0.72)

    def test_finetuned_model_selected_uses_0_742(self):
        sm = self._reload({"SKILLMATCH_MODEL": "models/bge_limatch_small_new"})
        self.assertEqual(sm.MODEL_NAME, "models/bge_limatch_small_new")
        self.assertEqual(sm.MIN_SIMILARITY["embedding"], 0.742)

    def test_skillmatch_min_overrides_base(self):
        sm = self._reload({"SKILLMATCH_MIN": "0.5"})
        self.assertEqual(sm.min_similarity(), 0.5)

    def test_skillmatch_min_overrides_finetuned(self):
        sm = self._reload({"SKILLMATCH_MODEL": "models/bge_limatch_small_new", "SKILLMATCH_MIN": "0.6"})
        self.assertEqual(sm.min_similarity(), 0.6)

    def test_relative_path_resolves_from_code_folder(self):
        resolved = skillmatch._resolve_model_name("models/bge_limatch_small_new")
        expected = os.path.join(os.path.dirname(os.path.abspath(skillmatch.__file__)),
                                "models", "bge_limatch_small_new")
        self.assertEqual(resolved, expected)

    def test_hub_model_name_is_not_rewritten(self):
        self.assertEqual(skillmatch._resolve_model_name("BAAI/bge-small-en-v1.5"),
                         "BAAI/bge-small-en-v1.5")

    def test_failed_load_logs_warning_and_returns_none(self):
        with patch("sentence_transformers.SentenceTransformer",
                   side_effect=RuntimeError("boom")):
            skillmatch.clear_cache()
            result = skillmatch.model()
        self.assertIsNone(result)
        self.assertIsNotNone(skillmatch.engine_note())

    def tearDown(self):
        skillmatch.clear_cache()
        os.environ.pop("SKILLMATCH_MIN", None)
        os.environ.pop("SKILLMATCH_BACKEND", None)
        os.environ["SKILLMATCH_MODEL"] = "models/bge_limatch_small_new"
        importlib.reload(skillmatch)

    def test_backend_falls_back_to_tfidf_on_failure(self):
        with patch("sentence_transformers.SentenceTransformer",
                   side_effect=RuntimeError("boom")):
            skillmatch.clear_cache()
            self.assertEqual(skillmatch.backend(), "tfidf")


if __name__ == "__main__":
    unittest.main()
