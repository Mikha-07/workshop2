"""Persistent, version-aware cache for LI-Match student-vacancy scores.

The cache stores only the calculated match breakdown, not CV text or other
personal source documents. A deterministic fingerprint of the inputs is
checked on every read; changed profiles, vacancy requirements, weights,
matching backend/model, threshold, or formula version cause a recalculation.
"""

import hashlib
import json
import os

# Increment whenever MODULE3.compute_match's scoring semantics change.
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
        # Avoid insignificant binary representation differences.
        return round(value, 8)
    if value is None or isinstance(value, (str, int, bool)):
        return value
    return str(value)


def input_fingerprint(student, vacancy, model=None, formula=None):
    """Hash only fields that can affect compute_match's result."""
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


def get_or_compute(student, vacancy, compute_fn):
    """Return a current cached match, or compute and atomically replace it.

    A concurrent cold miss may do duplicate computation, but the composite
    primary key and single-statement upsert guarantee one consistent current
    row. The cache never serves a row whose fingerprint/version differs.
    """
    from psycopg2.extras import Json
    from db import query

    sid = student["student_id"]
    vid = vacancy["vacancy_id"]
    version = model_version()
    fingerprint = input_fingerprint(student, vacancy, model=version)

    row = query(
        """SELECT payload, computed_at
             FROM match_cache
            WHERE student_id=%s AND vacancy_id=%s
              AND input_hash=%s AND model_version=%s
              AND formula_version=%s AND status='completed'""",
        (sid, vid, fingerprint, version, FORMULA_VERSION),
        one=True,
    )
    if row:
        payload = row["payload"]
        if isinstance(payload, str):
            payload = json.loads(payload)
        result = dict(payload)
        result["computed_at"] = row["computed_at"]
        result["cache_hit"] = True
        return result

    result = dict(compute_fn(student, vacancy))
    computed_at = result.pop("computed_at", None)
    # The database timestamp is authoritative; payload remains JSON-safe.
    total = float(result["total_score"])
    query(
        """INSERT INTO match_cache
               (student_id, vacancy_id, total_score, input_hash, model_version,
                formula_version, payload, status, computed_at, updated_at)
           VALUES (%s, %s, %s, %s, %s, %s, %s, 'completed',
                   COALESCE(%s, now()), now())
           ON CONFLICT (student_id, vacancy_id) DO UPDATE SET
               total_score=EXCLUDED.total_score,
               input_hash=EXCLUDED.input_hash,
               model_version=EXCLUDED.model_version,
               formula_version=EXCLUDED.formula_version,
               payload=EXCLUDED.payload,
               status='completed',
               computed_at=EXCLUDED.computed_at,
               updated_at=now()""",
        (sid, vid, total, fingerprint, version, FORMULA_VERSION,
         Json(_stable_value(result)), computed_at),
    )
    saved = dict(result)
    saved["computed_at"] = computed_at
    saved["cache_hit"] = False
    return saved
