"""AI matching engine for LI-Match AI.

Every match score in the platform comes from this file. The calculation itself
lives in MODULE3.compute_match and is imported rather than copied, so there is
exactly one implementation of the formula:

    skills      each skill the vacancy asks for counts by its own weight
                (required 1.00, nice to have 0.50), multiplied by how good the
                student is at it (basic 0.60, intermediate 0.85, advanced 1.00)
    CGPA        70-100 when it meets the vacancy minimum, below 50 when it does
                not
    programme   same recognised programme family 100, reviewed related family 50, other 0
    TUAH        student-reported total mapped to official star band (0-100 in 20-point steps)

Those four 0-100 parts are combined with the weights the employer saved for
that vacancy in match_config, so one student can rank differently for two
vacancies.

Everything here reads and writes the database only; there are no pages or
routes. Run it from the command line to see the ranking, or import the
functions from another module:

    python matching.py                      # published vacancies, top 5 each
    python matching.py --vacancy 4 --limit 10
    python matching.py --student 7
    python matching.py --all                # include draft and closed vacancies
    python matching.py --refresh            # rewrite the scores stored on applications
    python matching.py --csv ranking.csv

Notes
-----
* A part that cannot be checked - a vacancy with no skills attached, or no
  preferred programme - is left out of the total and its weight is shared
  among the other parts, so nobody collects free points for it. That part's
  score is left empty (None, shown as n/a) instead of a 100 nobody earned, and
  ``weights_used`` says what actually counted.
* Scores are stored on match_result when a student applies, and ``refresh``
  recomputes them after a profile, CV or employer weighting changes.
"""

import argparse
import csv
import sys
from collections import defaultdict

from psycopg2.extras import Json, execute_values

import MODULE3
from db import connection, query

# Import-time skill cache. The skill table is fetched once at import time
# and reused across every request, so the matching engine no longer opens
# a pooled connection per render. The cache is read-only after import and
# shared by all worker processes. Mirrors MODULE3's `_cache_lock`.
import threading
_cache_lock = threading.Lock()

_SKILL_IDS = None
_SKILL_NAMES = None
_SKILL_BY_NAME = None
_TAXONOMY = None

def _ensure_skills():
    """Populate the module-level skill maps and taxonomy once.

    The names here must be the module's own underscore-prefixed globals: an
    earlier version declared ``global SKILL_IDS`` while the module only defined
    ``_SKILL_IDS``, so the first call raised NameError and every caller of
    load_students() failed with it.
    """
    global _SKILL_IDS, _SKILL_NAMES, _SKILL_BY_NAME, _TAXONOMY
    if _SKILL_IDS is not None:
        return
    with _cache_lock:
        if _SKILL_IDS is not None:
            return
        # Build into locals and publish only once both queries have returned:
        # a failed load (a saturated pool, a dropped connection) leaves the
        # cache empty, so the next call retries instead of serving a silently
        # incomplete skill table for the life of the process.
        ids, names, by_name = {}, {}, {}
        for row in query("SELECT skill_id, skill_name FROM skill"):
            ids[row["skill_id"]] = row["skill_name"]
            names[row["skill_name"]] = row["skill_id"]
            by_name[row["skill_name"].strip().lower()] = row["skill_id"]
        taxonomy = query("SELECT skill_id, skill_name, category FROM skill "
                         "ORDER BY category, skill_name")
        _SKILL_IDS, _SKILL_NAMES, _SKILL_BY_NAME = ids, names, by_name
        _TAXONOMY = taxonomy

def clear_skill_cache():
    """Forget the cached skill names after the skill table gained a row.

    The maps are built once per process, so a skill a student typed is invisible
    to the matching engine until they are dropped. Called after a save that
    created a skill; the next caller reloads the table.
    """
    global _SKILL_IDS, _SKILL_NAMES, _SKILL_BY_NAME, _TAXONOMY
    with _cache_lock:
        _SKILL_IDS = _SKILL_NAMES = _SKILL_BY_NAME = _TAXONOMY = None

# The four parts, in the order the breakdown is shown.
PARTS = (
    ("skill_score", "Skills", "skill_weight"),
    ("cgpa_score", "CGPA", "cgpa_weight"),
    ("programme_score", "Programme", "programme_weight"),
    ("experience_score", "TUAH Index", "experience_weight"),
)

# ===================================================================
#  LOADING
# ===================================================================
STUDENT_SQL = """
    SELECT s.student_id, s.user_id, s.full_name, s.matric_no, s.programme,
           s.cgpa, s.phone, s.tuah_score, s.profile_status, s.committee_id
    FROM student s
"""

SKILL_SQL = """
    SELECT student_id, skill_id, proficiency
    FROM student_skill
    WHERE is_confirmed AND student_id = ANY(%s)
"""

EXPERIENCE_SQL = """
    SELECT student_id, title, organisation, start_date, end_date, description
    FROM student_experience
    WHERE is_confirmed AND student_id = ANY(%s)
    ORDER BY start_date DESC NULLS LAST
"""

EDUCATION_SQL = """
    SELECT student_id, qualification, field_of_study, description
    FROM student_education
    WHERE student_id = ANY(%s)
    ORDER BY (start_date IS NULL), start_date DESC NULLS LAST
"""

PREFERENCE_SQL = """
    SELECT student_id, pref_location, pref_industry, pref_duration_months,
           pref_duration_weeks, min_allowance
    FROM li_preference
    WHERE student_id = ANY(%s)
"""

def load_students(student_ids=None):
    """Every student with the parts the calculation needs, including education curriculum evidence.

    The same shape MODULE3.load_student builds for one person, so the engine
    can score a whole cohort without a query per student.
    """
    _ensure_skills()
    sql = STUDENT_SQL + " WHERE TRUE"
    params = []

    if student_ids is not None:
        sql += " AND s.student_id = ANY(%s)"
        params.append(list(student_ids))

    rows = query(sql + " ORDER BY s.full_name", params)

    if not rows:
        return []

    ids = [r["student_id"] for r in rows]

    skills = defaultdict(dict)
    for r in query(SKILL_SQL, (ids,)):
        skills[r["student_id"]][r["skill_id"]] = r["proficiency"] or "basic"

    experience = defaultdict(list)
    for r in query(EXPERIENCE_SQL, (ids,)):
        experience[r["student_id"]].append(r)

    education = defaultdict(list)
    for r in query(EDUCATION_SQL, (ids,)):
        education[r["student_id"]].append(r)

    preferences = {
        r["student_id"]: {
            "pref_location": r["pref_location"],
            "pref_industry": r["pref_industry"],
            "pref_duration_months": r["pref_duration_months"],
            "pref_duration_weeks": r["pref_duration_weeks"],
            "min_allowance": MODULE3.num(r["min_allowance"]),
        }
        for r in query(PREFERENCE_SQL, (ids,))
    }

    return [{
        "student_id": r["student_id"],
        "user_id": r["user_id"],
        "full_name": r["full_name"] or "Student",
        "matric_no": r["matric_no"],
        "programme": r["programme"],
        "cgpa": MODULE3.num(r["cgpa"]),
        "cgpa_value": r["cgpa"],
        "phone": r["phone"],
        "tuah_score": MODULE3.maybe_num(r["tuah_score"]),
        "profile_status": r["profile_status"],
        "committee_id": r["committee_id"],
        "skills": skills[r["student_id"]],
        "experience": experience[r["student_id"]],
        "education": education[r["student_id"]],
        "preference": preferences.get(r["student_id"]),
        "cvs": [],
    } for r in rows]

def load_student(student_id):
    """One student, or None."""
    found = load_students([student_id])
    return found[0] if found else None

def load_vacancies(vacancy_ids=None, published_only=True, include_deleted=False):
    """Vacancies with their skills and the employer's weights (MODULE3's loader)."""
    return MODULE3.load_vacancies(vacancy_ids, published_only=published_only, include_deleted=include_deleted)

# ===================================================================
#  SCORING
# ===================================================================
def score(student, vacancy):
    """The match for one student and one vacancy, with the preference fit."""
    match = MODULE3.cached_compute_match(student, vacancy)
    match["fit"] = MODULE3.pref_fit(vacancy, student.get("preference"))
    return match

def shown(value, width=7):
    """A part score for a table column: n/a when the factor could not be checked."""
    return ("%*.1f" % (width, value)) if value is not None else ("%*s" % (width, "n/a"))

def weights_of(vacancy):
    """The vacancy's four weights as percentages, for printing."""
    cgpa, skills, programme, experience = vacancy["weights"]
    return {"cgpa_weight": cgpa, "skill_weight": skills,
            "programme_weight": programme, "experience_weight": experience}

# combine() names the parts "skills", "cgpa", ... while the vacancy columns are
# called skill_weight, cgpa_weight, ...; this maps one to the other.
PART_WEIGHT_KEYS = {
    "skill_weight": "skills",
    "cgpa_weight": "cgpa",
    "programme_weight": "programme",
    "experience_weight": "tuah",
}

# How each part is explained to an employer or an administrator.
PART_NOTES = {
    "skill_score": ("earned points \u00f7 the skill worth the vacancy asks for \u00d7 100; "
                    "a skill credited through a close one earns its share of it"),
    "cgpa_score": "70 at the vacancy minimum, rising to 100 at 4.00; below it, under 50",
    "programme_score": "same programme 100 \u00b7 related 50 \u00b7 other 0",
    "experience_score": "student-reported TUAH total mapped by official star band: 0, 20, 40, 60, 80 or 100; missing scores are excluded",
}

def breakdown(student, vacancy, stored=None):
    """The four parts of a match, with the weight each one carried.

    Scored from the profile as it is now, because a saved score can be out of
    date after a CV, skill or vacancy change; ``stored`` is only the fallback
    when the profile or vacancy has since been removed. Returns
    (parts, total), where each part is {label, score, weight, points, note}.
    """
    if student and vacancy:
        match = MODULE3.cached_compute_match(student, vacancy)
        used = match["weights_used"]
        total = match["total_score"]
    else:
        match = None
        used = {}
        total = (float(stored["total_score"])
                 if stored and stored["total_score"] is not None else None)

    parts = []

    for key, label, weight_key in PARTS:
        if match:
            value = match[key]
            weight = used.get(PART_WEIGHT_KEYS[weight_key])
        else:
            value = (stored or {}).get(key)
            value = float(value) if value is not None else None
            weight = None

        note = PART_NOTES[key]

        if match and key == "programme_score":
            analysis = match.get("programme_analysis") or {}
            suggestions = analysis.get("suggestions") or []
            if suggestions:
                top = suggestions[0]
                engine = (analysis.get("engine") or "unknown").upper()
                note += (" · curriculum analysis (%s, diagnostic only; not included "
                         "in score) suggests %s (%.3f). Review the programme "
                         "curriculum before treating this as a classification."
                         % (engine, top["family"], top["similarity"]))
            elif analysis.get("status") == "insufficient_curriculum":
                note += (" · no curriculum description is available yet; add "
                         "course/module details to the student's Education description "
                         "to receive an AI suggestion.")

        # Say which skills were credited only because they are close to one the
        # vacancy asks for, so the score can still be defended line by line.
        if match and key == "skill_score" and match.get("similar_skills"):
            note += " \u00b7 counted as close: " + ", ".join(
                "%s \u2248 %s (%.2f)" % (n["wanted"], n["have"], n["similarity"])
                for n in match["similar_skills"]
            )

        parts.append({
            "key": key,
            "label": label,
            "score": value,
            "weight": weight,
            "points": (round(value * weight, 1)
                       if value is not None and weight is not None else None),
            "note": note,
        })

    return parts, total

# How a proficiency level reads on a page.
LEVEL_LABELS = {"basic": "basic", "inter": "intermediate", "adv": "advanced"}

def skill_breakdown(student, vacancy, match, parts):
    """One row per skill the vacancy asks for, with the points it earned.

    The shares add up to the whole skills part and the points add up to the
    skills part's points, so the line items can never disagree with the table
    above them. ``parts`` is what breakdown() returned.
    """
    if not student or not vacancy:
        return []

    wanted = vacancy.get("skills") or []
    total_w = sum(max(s.get("weight") or 0.0, 0.0) for s in wanted)

    if not total_w:
        return []

    part = next((p for p in parts if p["key"] == "skill_score"), None)
    part_points = (part or {}).get("points") or 0.0

    close = {n["wanted"]: n for n in ((match or {}).get("similar_skills") or [])}

    rows = []

    for s in wanted:
        weight = max(s.get("weight") or 0.0, 0.0)
        share = weight / total_w
        level = (student.get("skills") or {}).get(s["skill_id"])

        if level:
            credit = MODULE3.PROF_CREDIT.get(level, MODULE3.PROF_CREDIT["basic"])
            how = "%s on the profile (%s of the skill)" % (
                LEVEL_LABELS.get(level, level), pct(credit)
            )
        elif s["name"] in close:
            near = close[s["name"]]
            credit = near.get("credit", near["similarity"])
            how = "counted as close to %s (%s similar)" % (
                near["have"], pct(near["similarity"])
            )
        else:
            credit = 0.0
            how = "not on the profile"

        rows.append({
            "name": s["name"],
            "must": s["required"],
            "share": share,
            "how": how,
            "earned": share * credit,
            "points": part_points * share * credit,
        })

    return rows

def pct(value):
    """A fraction as a whole percentage, e.g. 0.4 -> '40%'."""
    return "%.0f%%" % (value * 100)

def explain(parts, total, match, vacancy, student):
    """The same score in plain words, for someone who is not a developer.

    Returns None when the profile or the vacancy has been removed and only a
    saved score is left. Otherwise:

        summary        one sentence with the total
        priority_line  what the employer weighted most, and their preset
        priority       [{"label", "share", "score", "points"}], heaviest first
        wants          [{"name", "must", "share", "status"}] - every skill the
                       vacancy asks for and whether the applicant has it
        criteria       [{"label", "asked", "student", "met"}] - the other asks
        lines          one plain sentence per scored part
        verdict        the part that costs the most points

    Everything is read from the match the pages already computed, so the words
    can never disagree with the table underneath them.
    """
    if not match or not vacancy or not student:
        return None

    by_key = {p["key"]: p for p in parts}
    wanted = vacancy.get("skills") or []
    matched = list(match.get("matched_skills") or [])
    close = {n["wanted"]: n for n in (match.get("similar_skills") or [])}
    missing = list(match.get("missing_skills") or [])

    priority = [{"label": p["label"], "share": p["weight"],
                 "score": p["score"], "points": p["points"]}
                for p in parts if p["weight"] is not None]
    priority.sort(key=lambda p: -p["share"])

    preset = vacancy.get("priority_label") or ""
    weights_text = " \u00b7 ".join("%s %s" % (p["label"], pct(p["share"])) for p in priority)
    priority_line = ("This vacancy uses %s: %s. The heaviest part is %s (%s)."
                     % ("the \u201c%s\u201d priority" % preset if preset and preset != "Custom"
                        else "custom weights",
                        weights_text, priority[0]["label"], pct(priority[0]["share"])))

    # --- the skills the vacancy asks for, and where this applicant stands ----
    total_worth = sum(max(s["weight"], 0.0) for s in wanted) or 1.0
    wants = []
    for s in wanted:
        level = student["skills"].get(s["skill_id"])
        if level:
            status = "Has it (%s)" % LEVEL_LABELS.get(level, level)
        elif s["name"] in close:
            n = close[s["name"]]
            status = "Close: %s, %s similar" % (n["have"], pct(n["similarity"]))
        else:
            status = "Missing"
        wants.append({"name": s["name"], "must": s["required"],
                      "share": s["weight"] / total_worth, "status": status})

    # --- the other criteria, and whether they are met ------------------------
    cgpa = student.get("cgpa")
    min_cgpa = vacancy.get("min_cgpa") or 0.0
    programme = vacancy.get("programme") or ""
    prog_score = by_key["programme_score"]["score"]
    criteria = [
        {"label": "Minimum CGPA", "asked": "%.2f" % min_cgpa,
         "student": "%.2f" % cgpa if cgpa is not None else "not set",
         "met": (cgpa is not None and cgpa >= min_cgpa)},
        {"label": "Programme", "asked": programme or "any programme",
         "student": student.get("programme") or "not set",
         "met": None if prog_score is None else prog_score >= 100},
    ]

    # --- one sentence per part, using the numbers already on the page --------
    lines = []

    skills_part = by_key["skill_score"]
    if not wanted or skills_part["score"] is None:
        lines.append("Skills: this vacancy lists no skills, so this part is left "
                     "out and its weight is shared among the other parts.")
    else:
        bits = []
        for amount, verb, what in ((len(matched), "are", "on the profile"),
                                   (len(close), "are", "close enough to count"),
                                   (len(missing), "are", "missing")):
            if amount:
                bits.append("%d %s %s" % (amount, "is" if amount == 1 else verb, what))
        counted = ", ".join(bits[:-1]) + " and " + bits[-1] if len(bits) > 1 else bits[0]
        lines.append("Skills: of the %d skills this vacancy asks for, %s. Skills are "
                     "%s of the score; this applicant scores %.1f of 100 there, so "
                     "they add %.1f points."
                     % (len(wanted), counted, pct(skills_part["weight"] or 0),
                        skills_part["score"], skills_part["points"] or 0))
        must_missing = [s["name"] for s in wanted if s["required"] and s["name"] in missing]
        if must_missing:
            lines.append("Must-have skills not on the profile: %s." % ", ".join(must_missing))

    cgpa_part = by_key["cgpa_score"]
    if cgpa is None:
        lines.append("CGPA: the student has not recorded one, so this part scores 0.")
    elif cgpa < min_cgpa:
        lines.append("CGPA: %.2f is below the %.2f this vacancy asks for, so the "
                     "part scores %.1f of 100 and adds %.1f points."
                     % (cgpa, min_cgpa, cgpa_part["score"], cgpa_part["points"] or 0))
    else:
        lines.append("CGPA: %.2f meets the %.2f asked for and scores %.1f of 100 "
                     "(70 at the minimum, 100 at 4.00), adding %.1f points."
                     % (cgpa, min_cgpa, cgpa_part["score"], cgpa_part["points"] or 0))

    prog_part = by_key["programme_score"]
    if prog_part["score"] is None:
        lines.append("Programme: this vacancy names no preferred programme, so this "
                     "part is left out.")
    else:
        programme_fit = MODULE3.programmematch.compare(
            student.get("programme"), programme
        )
        if programme_fit["status"] == "unclassified":
            fit = ("the programme title could not be mapped confidently to the "
                   "recognised taxonomy; it receives no programme-fit points")
        elif prog_part["score"] == 100:
            fit = "the same recognised programme family, which earns full marks"
        elif prog_part["score"] == 50:
            fit = "a reviewed related programme family, which earns half marks"
        else:
            fit = "not recognised as the same or a reviewed related programme family"
        lines.append("Programme: the vacancy prefers %s and the student is on %s - %s. "
                     "This part scores %.1f of 100 and adds %.1f points."
                     % (programme or "any programme", student.get("programme") or "none",
                        fit, prog_part["score"], prog_part["points"] or 0))

    raw_tuah = student.get("tuah_score")
    tuah_part = by_key["experience_score"]
    if raw_tuah is None:
        lines.append("TUAH Index: the student has not reported a score. The TUAH "
                     "part is left out and its weight is shared among the other "
                     "available parts. A missing TUAH Index also counts as an "
                     "incomplete profile, which reduces the total by about 1.7 "
                     "points.")
    else:
        lines.append("TUAH Index: the student reported %.2f points. LI-Match maps "
                     "the official TUAH star band to a matching contribution of 0, 20, "
                     "40, 60, 80 or 100. This adds %.1f points to this match. The reported "
                     "score is not independently verified."
                     % (raw_tuah, tuah_part["points"] or 0))

    # --- the single part that costs the most ---------------------------------
    scored = [p for p in parts if p["score"] is not None and p["weight"] is not None]
    lost = [(p["weight"] * (100.0 - p["score"]), p) for p in scored]
    lost.sort(key=lambda pair: -pair[0])
    if lost and lost[0][0] >= 1:
        gap, part = lost[0]
        verdict = ("The biggest gap is %s: it is %s of the score and the applicant "
                   "earned %.1f of 100 there, which costs about %.1f points."
                   % (part["label"], pct(part["weight"]), part["score"], gap))
    else:
        verdict = "Every part that could be checked scored full marks."

    return {
        "summary": "%s scores %.1f out of 100 for this vacancy."
                   % (student.get("full_name") or "This applicant", total or 0),
        "priority_line": priority_line,
        "priority": priority,
        "wants": wants,
        "criteria": criteria,
        "lines": lines,
        "verdict": verdict,
    }

def rank_students(vacancy, students=None):
    """Everyone scored against one vacancy, best first.

    Returns a list of {"student", "match"} dicts. Ties fall back to the name so
    the order is stable between runs.
    """
    if students is None:
        students = load_students()

    matches = MODULE3.cached_compute_matches_for_students(students, vacancy)
    ranked = [{"student": s, "match": matches[s["student_id"]]} for s in students]
    for row in ranked:
        row["match"]["fit"] = MODULE3.pref_fit(vacancy, row["student"].get("preference"))
    ranked.sort(key=lambda r: (-r["match"]["total_score"], r["student"]["full_name"]))
    return ranked

def rank_vacancies(student, published_only=True, vacancy_ids=None):
    """Every vacancy scored for one student, best first."""
    vacancies = load_vacancies(vacancy_ids, published_only=published_only)
    matches = MODULE3.cached_compute_matches(student, vacancies)
    rows = [{"vacancy": v, "match": matches[v["vacancy_id"]]}
            for v in vacancies]
    for row in rows:
        row["match"]["fit"] = MODULE3.pref_fit(
            row["vacancy"], student.get("preference")
        )
    rows.sort(key=lambda r: (-r["match"]["total_score"], r["vacancy"]["title"]))
    return rows

def ranking(vacancy_id, published_only=False, limit=None):
    """Shorthand: rank every student against one vacancy id."""
    found = load_vacancies([vacancy_id], published_only=published_only)
    if not found:
        return None, []
    ranked = rank_students(found[0])
    return found[0], ranked[:limit] if limit else ranked

# ===================================================================
#  STORING
# ===================================================================
STORED_SQL = """
    SELECT m.match_id, a.application_id, a.student_id, a.vacancy_id
    FROM match_result m
    JOIN application a ON a.application_id = m.application_id
"""

UPDATE_SQL = """
    UPDATE match_result AS m
    SET total_score = v.total_score,
        skill_score = v.skill_score,
        cgpa_score = v.cgpa_score,
        programme_score = v.programme_score,
        experience_score = v.experience_score,
        matched_skills = v.matched_skills,
        missing_skills = v.missing_skills,
        computed_at = now()
    FROM (VALUES %s) AS v(match_id, total_score, skill_score, cgpa_score,
                          programme_score, experience_score,
                          matched_skills, missing_skills)
    WHERE m.match_id = v.match_id
"""

def refresh_stored_matches(vacancy_id=None, student_id=None):
    """Recompute the score saved on each application and write it back.

    The score is snapshotted when a student applies, so it can go stale when a
    skill is confirmed later or the employer changes the vacancy's weights.
    Narrow it to one vacancy or one student with the optional ids.
    Returns the number of applications updated.
    """
    sql = STORED_SQL
    params = []
    where = []
    if vacancy_id is not None:
        where.append("a.vacancy_id=%s")
        params.append(vacancy_id)
    if student_id is not None:
        where.append("a.student_id=%s")
        params.append(student_id)
    if where:
        sql += " WHERE " + " AND ".join(where)

    stored = query(sql, params)
    if not stored:
        return 0

    students = {s["student_id"]: s for s in load_students({r["student_id"] for r in stored})}
    # every stored application, including ones on closed or draft vacancies
    vacancies = {v["vacancy_id"]: v
                 for v in load_vacancies({r["vacancy_id"] for r in stored}, published_only=False)}

    valid_pairs = [
        (students[r["student_id"]], vacancies[r["vacancy_id"]])
        for r in stored
        if students.get(r["student_id"]) and vacancies.get(r["vacancy_id"])
    ]
    current_matches = MODULE3.cached_compute_pairs(valid_pairs)

    updates = []
    for r in stored:
        if not students.get(r["student_id"]) or not vacancies.get(r["vacancy_id"]):
            continue
        m = current_matches[(r["student_id"], r["vacancy_id"])]
        updates.append((r["match_id"], m["total_score"], m["skill_score"], m["cgpa_score"],
                        m["programme_score"], m["tuah_score"] if m.get("tuah_score") is not None else m["experience_score"],
                        Json(m["matched_skills"]), Json(m["missing_skills"])))

    if not updates:
        return 0

    with connection() as conn, conn.cursor() as cur:
        # A part score can be NULL (factor not checkable), so every column is
        # cast explicitly: execute_values otherwise types a NULL batch as text.
        execute_values(cur, UPDATE_SQL, updates,
                       template="(%s::int,%s::numeric,%s::numeric,%s::numeric,%s::numeric,%s::numeric,%s::jsonb,%s::jsonb)")

    return len(updates)

def application_match(application_id):
    """The score stored for one application, or None."""
    row = query("SELECT * FROM match_result WHERE application_id=%s", (application_id,), one=True)
    return MODULE3.match_from_row(row) if row else None

# ===================================================================
#  COMMAND LINE
# ===================================================================
def describe(vacancy):
    parts = ", ".join("%s %d%%" % (label, round(weights_of(vacancy)[key] * 100))
                      for _, label, key in PARTS)
    text = ("Vacancy %d  %s  ·  %s  ·  %s  ·  min CGPA %.2f\n"
            "  weights: %s%s" % (
                vacancy["vacancy_id"], vacancy["title"], vacancy["company_name"],
                vacancy["programme"] or "any programme", vacancy["min_cgpa"], parts,
                "" if vacancy["status"] == "published" else "  [%s]" % vacancy["status"]))
    if not vacancy["skills"]:
        text += "\n  note: no skills listed, so the skills weight is shared"
    if not (vacancy["programme"] or "").strip():
        text += "\n  note: no programme preference, so its weight is shared"
    return text

def print_vacancy_ranking(vacancy, ranked, limit):
    print(describe(vacancy))
    if not ranked:
        print("  no students to score yet\n")
        return

    print("  %-3s %-28s %-6s %7s %7s %6s %6s %7s  %s" %
          ("#", "Student", "CGPA", "Skills", "CGPA%", "Prog", "TUAH", "Total", "Missing required"))
    for position, row in enumerate(ranked[:limit], start=1):
        s, m = row["student"], row["match"]
        print("  %-3d %-28s %-6.2f %s %s %s %s %7.1f  %s" % (
            position, ("%s (%s)" % (s["full_name"], s["programme"] or "no programme"))[:28],
            s["cgpa"], shown(m["skill_score"]), shown(m["cgpa_score"]),
            shown(m["programme_score"], 6), shown(m["experience_score"], 6),
            m["total_score"], ", ".join(m["missing_required"]) or "-"))
    print()

def print_student_ranking(student, rows):
    print("Student %d  %s  ·  %s  ·  CGPA %.2f  ·  %d confirmed skills%s\n" % (
        student["student_id"], student["full_name"], student["programme"] or "no programme",
        student["cgpa"], len(student["skills"]),
        "" if student["preference"] else "  ·  no LI preferences set"))
    if not rows:
        print("  no vacancies to score yet\n")
        return

    print("  %-3s %-30s %-18s %7s  %s" % ("#", "Vacancy", "Company", "Total", "Matched / missing skills"))
    for position, row in enumerate(rows, start=1):
        v, m = row["vacancy"], row["match"]
        print("  %-3d %-30s %-18s %7.1f  %d matched, %d missing" % (
            position, v["title"][:30], v["company_name"][:18], m["total_score"],
            len(m["matched_skills"]), len(m["missing_skills"])))
    print()

def write_csv(path, rows):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["vacancy_id", "vacancy", "company", "student_id", "student",
                         "programme", "cgpa", "skill_score", "cgpa_score", "programme_score",
                         "tuah_score", "total_score", "missing_required"])
        for v, ranked in rows:
            for row in ranked:
                s, m = row["student"], row["match"]
                writer.writerow([v["vacancy_id"], v["title"], v["company_name"],
                                 s["student_id"], s["full_name"], s["programme"] or "",
                                 s["cgpa"], m["skill_score"], m["cgpa_score"],
                                 m["programme_score"], m["experience_score"],
                                 m["total_score"], "; ".join(m["missing_required"])])

def main(argv=None):
    parser = argparse.ArgumentParser(description="Score students against internship vacancies.")
    parser.add_argument("--vacancy", type=int, help="only this vacancy")
    parser.add_argument("--student", type=int, help="score every vacancy for this student")
    parser.add_argument("--limit", type=int, default=5, help="students shown per vacancy (default 5)")
    parser.add_argument("--all", action="store_true", help="include draft and closed vacancies")
    parser.add_argument("--refresh", action="store_true", help="recompute the scores saved on applications")
    parser.add_argument("--csv", metavar="PATH", help="write the full ranking to a CSV file")
    args = parser.parse_args(argv)

    if args.refresh:
        print("Refreshed %d stored match score(s)." % refresh_stored_matches(args.vacancy))

    if args.student is not None:
        student = load_student(args.student)
        if not student:
            print("No student with id %d." % args.student, file=sys.stderr)
            return 1
        ranked = rank_vacancies(student, published_only=not args.all,
                                vacancy_ids=[args.vacancy] if args.vacancy else None)
        print_student_ranking(student, ranked)
        if args.csv:
            write_csv(args.csv, [(r["vacancy"], [{"student": student, "match": r["match"]}])
                                 for r in ranked])
            print("Wrote %s." % args.csv)
        return 0

    vacancies = load_vacancies([args.vacancy] if args.vacancy else None,
                               published_only=not args.all and args.vacancy is None)
    if not vacancies:
        print("No vacancies to score.")
        return 0

    students = load_students()
    if not students:
        print("There are no student profiles yet, so there is nothing to match.\n"
              "Administer students from Admin → Accounts (or Import CSV) first.")

    everything = []
    for vacancy in vacancies:
        ranked = rank_students(vacancy, students)
        print_vacancy_ranking(vacancy, ranked, args.limit)
        everything.append((vacancy, ranked))

    if args.csv:
        write_csv(args.csv, everything)
        print("Wrote %s." % args.csv)

    return 0

if __name__ == "__main__":
    sys.exit(main())
