"""Persistent, version-aware cache for LI-Match student-vacancy scores.

Only the calculated breakdown is stored; CV text and source documents are not.
Input fingerprints prevent stale results from being served after any scoring
input, matcher configuration, model version, or formula version changes.
"""

import hashlib
import json
import os

FORMULA_VERSION = os.environ.get("MATCH_FORMULA_VERSION", "tuah-starband-v1")
CACHE_SCHEMA_VERSION = 1


def model_version():
    """Identify the active matching backend and its relevant configuration."""
    import skillmatch

    configured = (os.environ.get("BGE_MODEL_VERSION")
                  or os.environ.get("BGE_MODEL_NAME")
                  or getattr(skillmatch, "MODEL_NAME", "unknown"))
    backend = skillmatch.backend()
    threshold = skillmatch.min_similarity()
    matcher_version = (os.environ.get("SKILL_MATCHER_VERSION")
                       or getattr(skillmatch, "MATCHER_VERSION", "skillmatch-v1"))
    return "%s|%s|threshold=%s|matcher=%s|cache-schema=%s" % (
        backend, configured, threshold, matcher_version, CACHE_SCHEMA_VERSION
    )


def _stable_value(value):
    """Convert nested input values to deterministic JSON-compatible values."""
    if isinstance(value, dict):
        return {str(k): _stable_value(value[k]) for k in sorted(value, key=lambda x: str(x))}
    if isinstance(value, (list, tuple)):
        return [_stable_value(v) for v in value]
    if hasattr(value, "isoformat"):
        return value.isoformat()
    if isinstance(value, float):
        return round(value, 8)
    if value is None or isinstance(value, (str, int, bool)):
        return value
    return str(value)


def input_fingerprint(student, vacancy, model=None, formula=None):
    """Hash only fields that can affect MODULE3.compute_match's result."""
    student_skills = [
        (int(skill_id), proficiency or "basic")
        for skill_id, proficiency in (student.get("skills") or {}).items()
    ]
    student_skills.sort(key=lambda item: item[0])

    vacancy_skills = [
        {
            "skill_id": int(skill.get("skill_id")),
            "name": skill.get("name"),
            "required": bool(skill.get("required")),
            "weight": skill.get("weight"),
        }
        for skill in (vacancy.get("skills") or [])
    ]
    vacancy_skills.sort(key=lambda item: item["skill_id"])

    inputs = {
        "student": {
            "student_id": student.get("student_id"),
            "programme": student.get("programme"),
            "cgpa": student.get("cgpa"),
            "tuah_score": student.get("tuah_score"),
            "skills": student_skills,
        },
        "vacancy": {
            "vacancy_id": vacancy.get("vacancy_id"),
            "programme": vacancy.get("programme"),
            "min_cgpa": vacancy.get("min_cgpa"),
            "weights": vacancy.get("weights"),
            "skills": vacancy_skills,
        },
        "model_version": model if model is not None else model_version(),
        "formula_version": formula if formula is not None else FORMULA_VERSION,
    }
    encoded = json.dumps(_stable_value(inputs), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def get_many(student, vacancies, compute_fn):
    """Load a student's cached vacancy matches in one read and batch-save misses.

    The composite primary key prevents duplicate current rows. Concurrent cold
    misses may perform duplicate calculation, but their upserts are atomic and
    converge on one complete row; no partially calculated result is exposed.
    """
    if not vacancies:
        return {}

    from psycopg2.extras import Json, execute_values
    from db import connection, query

    sid = student["student_id"]
    version = model_version()
    vacancy_ids = [vacancy["vacancy_id"] for vacancy in vacancies]
    by_id = {vacancy["vacancy_id"]: vacancy for vacancy in vacancies}
    fingerprints = {
        vacancy_id: input_fingerprint(student, vacancy, model=version)
        for vacancy_id, vacancy in by_id.items()
    }

    rows = query(
        """SELECT vacancy_id, input_hash, model_version, formula_version,
                  payload, computed_at
             FROM match_cache
            WHERE student_id=%s AND vacancy_id = ANY(%s)
              AND status='completed'""",
        (sid, vacancy_ids),
    )
    stored = {row["vacancy_id"]: row for row in rows}
    results = {}
    pending = []

    for vacancy_id, vacancy in by_id.items():
        row = stored.get(vacancy_id)
        if (row and row["input_hash"].strip() == fingerprints[vacancy_id]
                and row["model_version"] == version
                and row["formula_version"] == FORMULA_VERSION):
            payload = row["payload"]
            if isinstance(payload, str):
                payload = json.loads(payload)
            result = dict(payload)
            result["computed_at"] = row["computed_at"]
            result["cache_hit"] = True
            results[vacancy_id] = result
            continue

        result = dict(compute_fn(student, vacancy))
        computed_at = result.pop("computed_at", None)
        total = float(result["total_score"])
        safe_payload = _stable_value(result)
        results[vacancy_id] = {
            **result, "computed_at": computed_at, "cache_hit": False
        }
        pending.append((
            sid, vacancy_id, total, fingerprints[vacancy_id], version,
            FORMULA_VERSION, Json(safe_payload), computed_at,
        ))

    if pending:
        with connection() as conn, conn.cursor() as cur:
            execute_values(
                cur,
                """INSERT INTO match_cache
                       (student_id, vacancy_id, total_score, input_hash,
                        model_version, formula_version, payload, status,
                        computed_at, updated_at)
                   VALUES %s
                   ON CONFLICT (student_id, vacancy_id) DO UPDATE SET
                       total_score=EXCLUDED.total_score,
                       input_hash=EXCLUDED.input_hash,
                       model_version=EXCLUDED.model_version,
                       formula_version=EXCLUDED.formula_version,
                       payload=EXCLUDED.payload,
                       status='completed',
                       computed_at=EXCLUDED.computed_at,
                       updated_at=now()""",
                [
                    (sid, vid, total, fingerprint, model, formula, payload,
                     "completed", computed_at, computed_at)
                    for (sid, vid, total, fingerprint, model, formula,
                         payload, computed_at) in pending
                ],
                page_size=100,
            )

    return results


def get_or_compute(student, vacancy, compute_fn):
    """Single-pair convenience wrapper around the batched cache path."""
    return get_many(student, [vacancy], compute_fn)[vacancy["vacancy_id"]]
