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
_CATALOGUE_VERSION = None


def model_version():
    """Identify backend/model settings and hash matcher implementation source."""
    import inspect
    import skillmatch

    configured = (os.environ.get("BGE_MODEL_VERSION")
                  or getattr(skillmatch, "MODEL_NAME", "unknown"))
    # Do not call skillmatch.backend() or min_similarity() here: both can
    # instantiate SentenceTransformer on a cold process. A valid persistent
    # cache hit must not load BGE merely to decide whether BGE can be skipped.
    backend_config = (os.environ.get(skillmatch.BACKEND_ENV) or "auto").strip().lower()
    threshold_config = os.environ.get(skillmatch.MIN_ENV) or json.dumps(
        skillmatch.MIN_SIMILARITY, sort_keys=True
    )
    try:
        matcher_source = hashlib.sha256(
            inspect.getsource(skillmatch).encode("utf-8")
        ).hexdigest()[:16]
    except (OSError, TypeError):
        matcher_source = os.environ.get("SKILL_MATCHER_VERSION", "skillmatch-v1")
    return "model=%s|backend-config=%s|threshold-config=%s|source=%s|cache-schema=%s" % (
        configured, backend_config, threshold_config, matcher_source,
        CACHE_SCHEMA_VERSION
    )


def formula_version():
    """Hash the scoring functions so code changes automatically invalidate rows."""
    import inspect
    import MODULE3
    import programmematch
    import programme_intelligence
    import tuah

    functions = (
        MODULE3.compute_match,
        MODULE3.combine,
        MODULE3.cgpa_score,
        MODULE3.programme_score,
        programmematch.score,
        programme_intelligence.analyse,
        MODULE3.num,
        tuah.matching_score,
        input_fingerprint,
        _stable_value,
        _ensure_matcher_cache_current,
        model_version,
        get_pairs,
    )
    source = "\n".join(inspect.getsource(function) for function in functions)
    source += "|cache-schema=%s" % CACHE_SCHEMA_VERSION
    source += json.dumps(_stable_value({
        "proficiency_credit": MODULE3.PROF_CREDIT,
        # The alias values, not just the family names: adding a programme code
        # or title alias changes the score, so it must change the fingerprint.
        "programme_aliases": {
            family: sorted(aliases | {family})
            for family, aliases in sorted(programmematch._FAMILY_ALIASES.items())
        },
        "programme_related": sorted(
            sorted(group) for group in programmematch._RELATED_GROUPS
        ),
    }), sort_keys=True)
    digest = hashlib.sha256(source.encode("utf-8")).hexdigest()[:16]
    return "%s|%s" % (FORMULA_VERSION, digest)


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


def _ensure_matcher_cache_current(version):
    """Clear process-local matcher vectors when taxonomy or config changes."""
    global _CATALOGUE_VERSION
    if _CATALOGUE_VERSION != version:
        import skillmatch

        skillmatch.clear_cache()
        _CATALOGUE_VERSION = version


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
        "formula_version": formula if formula is not None else formula_version(),
    }
    encoded = json.dumps(_stable_value(inputs), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def get_pairs(pairs, compute_fn):
    """Load and save a batch of arbitrary student-vacancy pairs in two DB trips.

    Each pair is calculated only when its current input fingerprint differs
    from the saved row. This supports both one-student/many-vacancy and
    many-student/one-vacancy ranking without an N+1 cache query pattern.
    """
    if not pairs:
        return {}

    from psycopg2.extras import Json, execute_values
    from db import connection, query

    unique_pairs = {}
    for student, vacancy in pairs:
        key = (student["student_id"], vacancy["vacancy_id"])
        unique_pairs[key] = (student, vacancy)

    pair_keys = list(unique_pairs)
    student_ids = [key[0] for key in pair_keys]
    vacancy_ids = [key[1] for key in pair_keys]
    version = model_version()
    active_formula = formula_version()

    cache_state = query(
        """WITH catalogue AS (
               SELECT md5(COALESCE(
                          jsonb_agg(
                              jsonb_build_array(skill_id, skill_name, category)
                              ORDER BY skill_id
                          )::text,
                          '[]'
                      )) AS catalogue_version
                 FROM skill
           ), wanted AS (
               SELECT * FROM unnest(%s::integer[], %s::integer[])
                    AS pair(student_id, vacancy_id)
           ), cached AS (
               SELECT mc.student_id, mc.vacancy_id, mc.input_hash,
                      mc.model_version, mc.formula_version, mc.payload,
                      mc.computed_at
                 FROM match_cache mc
                WHERE EXISTS (
                    SELECT 1 FROM wanted
                     WHERE wanted.student_id=mc.student_id
                       AND wanted.vacancy_id=mc.vacancy_id
                )
                  AND mc.status='completed'
           )
           SELECT catalogue.catalogue_version,
                  COALESCE(
                      json_agg(json_build_object(
                          'student_id', cached.student_id,
                          'vacancy_id', cached.vacancy_id,
                          'input_hash', cached.input_hash,
                          'model_version', cached.model_version,
                          'formula_version', cached.formula_version,
                          'payload', cached.payload,
                          'computed_at', cached.computed_at
                      )) FILTER (WHERE cached.student_id IS NOT NULL),
                      '[]'::json
                  ) AS cached_rows
             FROM catalogue LEFT JOIN cached ON TRUE
            GROUP BY catalogue.catalogue_version""",
        (student_ids, vacancy_ids),
        one=True,
    )
    version = "%s|catalogue=%s" % (version, cache_state["catalogue_version"])
    _ensure_matcher_cache_current(version)
    fingerprints = {
        key: input_fingerprint(student, vacancy, model=version, formula=active_formula)
        for key, (student, vacancy) in unique_pairs.items()
    }
    stored = {
        (row["student_id"], row["vacancy_id"]): row
        for row in cache_state["cached_rows"]
    }

    results = {}
    pending = []
    for key, (student, vacancy) in unique_pairs.items():
        row = stored.get(key)
        if (row and row["input_hash"].strip() == fingerprints[key]
                and row["model_version"] == version
                and row["formula_version"] == active_formula):
            payload = row["payload"]
            if isinstance(payload, str):
                payload = json.loads(payload)
            result = dict(payload)
            result["computed_at"] = row["computed_at"]
            result["cache_hit"] = True
            results[key] = result
            continue

        result = dict(compute_fn(student, vacancy))
        computed_at = result.pop("computed_at", None)
        total = float(result["total_score"])
        results[key] = {**result, "computed_at": computed_at, "cache_hit": False}
        pending.append((
            key[0], key[1], total, fingerprints[key], version,
            active_formula, Json(_stable_value(result)), computed_at,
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


def get_many(student, vacancies, compute_fn):
    """Return a student's results for many vacancies, keyed by vacancy id."""
    sid = student["student_id"]
    pairs = [(student, vacancy) for vacancy in vacancies]
    results = get_pairs(pairs, compute_fn)
    return {vid: results[(sid, vid)] for vid in (v["vacancy_id"] for v in vacancies)}


def get_many_students(students, vacancy, compute_fn):
    """Return one vacancy's results for many students, keyed by student id."""
    pairs = [(student, vacancy) for student in students]
    results = get_pairs(pairs, compute_fn)
    return {
        student["student_id"]: results[(student["student_id"], vacancy["vacancy_id"])]
        for student in students
    }


def get_or_compute(student, vacancy, compute_fn):
    """Single-pair convenience wrapper around the batched cache path."""
    return get_many(student, [vacancy], compute_fn)[vacancy["vacancy_id"]]
