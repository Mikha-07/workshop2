import json
import os
import threading
import time
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from functools import wraps

from flask import (Blueprint, abort, flash, g, redirect, render_template,
                   request, send_file, session, url_for)
from psycopg2.extras import Json

import options

import profile_completion
import qualification
import programmematch
import programme_intelligence
import skillmatch

import tuah
import paging

import cvtext
# The dashboard shows the same profile completion percentage as the Module 1
# overview page, from the same code, so the two never disagree.
import MODULE1
from db import connection, lock_active_cv, query
from uploads import cv_full_path, logo_full_path, store_cv

# Every timestamp is stored as UTC; the pages show Malaysia time.
tz = timezone(timedelta(hours=8), "Asia/Kuala_Lumpur")

# Import-time skill-taxonomy cache. The skill table is fetched once at import
# time and reused across every request, so a render no longer opens a pooled
# connection per page load. The cache is read-only after import and shared by
# all worker processes. Mirrors matching.py's `_cache_lock`.
import threading
_cache_lock = threading.Lock()

_SKILL_TAXONOMY = None



def _ensure_skill_taxonomy():
    """Fetch the skill table once; cached globally after the first call."""
    global _SKILL_TAXONOMY
    if _SKILL_TAXONOMY is not None:
        return _SKILL_TAXONOMY
    with _cache_lock:
        if _SKILL_TAXONOMY is not None:
            return _SKILL_TAXONOMY
        _SKILL_TAXONOMY = query("SELECT skill_id, skill_name, category FROM skill "
                                "ORDER BY category, skill_name")
    return _SKILL_TAXONOMY





bp = Blueprint("module3", __name__, url_prefix="/module3")


@bp.route("/company/<int:company_id>/logo")
def public_company_logo(company_id):
    """Serve only a company logo for display on published vacancy listings."""
    company = query(
        "SELECT logo_path FROM company WHERE company_id=%s",
        (company_id,),
        one=True,
    )
    full_path = logo_full_path(company["logo_path"]) if company else None
    if not full_path:
        abort(404)
    return send_file(full_path, conditional=True, max_age=3600)


PROF_CREDIT = {"basic": 0.60, "inter": 0.85, "adv": 1.00}      # how much a skill counts
PROF_LABEL = {"basic": "Basic", "inter": "Intermediate", "adv": "Advanced"}

EVENT_TITLE = {"applied": "Application submitted", "shortlisted": "Shortlisted by the employer",
               "interview": "Moved to the interview stage", "offered": "Offer issued",
               "accepted": "You accepted the offer", "rejected": "Application was not successful",
               "closed": "Vacancy closed", "withdrawn": "You withdrew this application"}


# ---------- small helpers ----------
def num(x, default=0.0):
    return float(x) if x is not None else default


def maybe_num(x):
    """A stored score, or None when the factor could not be checked."""
    return None if x is None else float(x)


def as_list(value):
    """JSON columns come back as lists; tolerate text just in case."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return []
    return list(value) if value else []


def future(dt):
    return dt is not None and dt >= datetime.now(dt.tzinfo)


def months_between(a, b):
    return max(0, (b.year - a.year) * 12 + b.month - a.month)


def transaction(work):
    """Run work(cursor) in one transaction."""
    with connection() as conn, conn.cursor() as cur:
        return work(cur)

def notify(cur, user_id, application_id, message, dedupe_key=None):
    """One notification, at most once per dedupe key."""
    cur.execute(
        """INSERT INTO notification (user_id, application_id, message, dedupe_key)
           VALUES (%s,%s,%s,%s)
           ON CONFLICT (user_id, dedupe_key) WHERE dedupe_key IS NOT NULL
           DO NOTHING""",
        (user_id, application_id, message, dedupe_key))




# ===================================================================
#  LOADING DATA
# ===================================================================
def load_student(user_id):
    # The student row and the internship preference are read together: one
    # round trip instead of two on every student page.
    s = query("""SELECT s.*, to_json(p) AS preference_row
                 FROM student s
                 LEFT JOIN li_preference p ON p.student_id = s.student_id
                 WHERE s.user_id=%s""", (user_id,), one=True)
    if not s:
        return None
    sid = s["student_id"]
    # The taxonomy is fetched once at import time and reused across all
    # requests, so this path no longer opens a pooled connection per call.
    _ensure_skill_taxonomy()
    # Read the profile straight from the database. A process-wide per-student
    # cache is deliberately not used: Module 1 edits these rows, so a cache
    # would serve stale skills to the very pages that match a student against a
    # vacancy. (The earlier attempt also held a global lock across four network
    # round trips, which serialised every request, and it raised
    # UnboundLocalError on every call because the name was never declared
    # global.)
    skills = query("SELECT skill_id, proficiency FROM student_skill WHERE student_id=%s AND is_confirmed", (sid,))
    experience = query("""SELECT title, organisation, start_date, end_date, description FROM student_experience
                          WHERE student_id=%s AND is_confirmed ORDER BY start_date DESC NULLS LAST""", (sid,))
    education = query("""SELECT qualification, field_of_study, description
                          FROM student_education WHERE student_id=%s
                          ORDER BY (start_date IS NULL), start_date DESC NULLS LAST""", (sid,))
    pref = s.get("preference_row")
    cvs = query("""SELECT cv_id, file_path, file_type, is_active, uploaded_at FROM student_cv
                           WHERE student_id=%s ORDER BY is_active DESC, uploaded_at DESC""", (sid,))
    return {
        "student_id": sid, "user_id": user_id, "full_name": s["full_name"] or "Student",
        "matric_no": s["matric_no"], "programme": s["programme"], "cgpa": num(s["cgpa"]),
        "phone": s["phone"],
        # num() turns a missing CGPA into 0.0 for the score; the dashboard
        # shows the real value (or nothing) from this one.
        "cgpa_value": s["cgpa"],
        "tuah_score": s.get("tuah_score"),
        "profile_status": s.get("profile_status"),
        "skills": {r["skill_id"]: r["proficiency"] or "basic" for r in skills},
        "experience": experience,
        "education": education,
        "preference": ({"pref_location": pref["pref_location"], "pref_industry": pref["pref_industry"],
                        "pref_duration_months": pref["pref_duration_months"],
                        "pref_duration_weeks": pref.get("pref_duration_weeks"),
                        "min_allowance": num(pref["min_allowance"])} if pref else None),
        "cvs": [{**c, "file_name": os.path.basename(c["file_path"] or "") or "CV"} for c in cvs],
    }


def priority_label(weights):
    for p in options.PRIORITIES.values():
        if all(abs(a - b) < 0.005 for a, b in zip(p["weights"], weights)):
            return p["label"]
    return "Custom"


def load_vacancies(vacancy_ids=None, published_only=False, include_deleted=False,
                   qualification_level=None):
    """Vacancies with company, required skills and the employer's match weights.

    ``qualification_level`` ('diploma' or 'degree') filters in SQL, so an
    ineligible vacancy never reaches the page or the matching engine. A
    vacancy marked 'both' matches either level.
    """

    sql = """SELECT v.vacancy_id, v.title, v.description, v.programme, v.min_cgpa, v.location,
                    v.city, v.postcode, v.duration_months, v.duration_weeks,
                    v.start_date, v.end_date, v.allowance, v.quota, v.offer_limit,
                    v.status, v.published_at,
                    v.deleted_at, v.eligible_qualification::text AS eligible_qualification,
                    c.company_name, c.industry, c.user_id AS company_user, c.company_id, c.logo_path
             FROM vacancy v JOIN company c ON c.company_id = v.company_id WHERE TRUE"""
    params = []
    if not include_deleted:
        sql += " AND v.deleted_at IS NULL"
    if published_only:
        sql += " AND v.status='published'"
    if qualification_level:
        sql += " AND (v.eligible_qualification::text = 'both' OR v.eligible_qualification::text = %s)"
        params.append(qualification_level)
    if vacancy_ids is not None:
        sql += " AND v.vacancy_id = ANY(%s)"
        params.append(list(vacancy_ids))
    rows = query(sql, params)
    if not rows:
        return []
    ids = [r["vacancy_id"] for r in rows]
    skills = defaultdict(list)
    programmes = defaultdict(list)
    configs = {}

    # Skills, accepted programmes and match weights in one statement. They used
    # to be three queries in a row, and a student dashboard loads two vacancy
    # sets, so the page paid six round trips for data that belongs together.
    # The JSON columns carry no dates, so nothing here is turned into a string.
    details = query("""
        SELECT v.vacancy_id,
               (SELECT coalesce(json_agg(json_build_object(
                           'skill_id', vs.skill_id, 'name', sk.skill_name,
                           'required', vs.is_required, 'weight', vs.weight)
                           ORDER BY vs.skill_id), '[]')
                  FROM vacancy_skill vs JOIN skill sk ON sk.skill_id = vs.skill_id
                 WHERE vs.vacancy_id = v.vacancy_id) AS skills,
               (SELECT coalesce(json_agg(vp.programme ORDER BY vp.programme), '[]')
                  FROM vacancy_programme vp
                 WHERE vp.vacancy_id = v.vacancy_id) AS programmes,
               (SELECT row_to_json(mc) FROM match_config mc
                 WHERE mc.vacancy_id = v.vacancy_id) AS config
          FROM vacancy v WHERE v.vacancy_id = ANY(%s)""", (ids,))

    for d in details:
        for s in d["skills"]:
            skills[d["vacancy_id"]].append({
                "skill_id": s["skill_id"], "name": s["name"],
                "required": bool(s["required"]),
                "weight": num(s["weight"], 1.0 if s["required"] else 0.5),
            })
        # Every programme a vacancy accepts. A vacancy with no row here keeps
        # the single programme column it always had.
        programmes[d["vacancy_id"]] = list(d["programmes"] or [])
        if d["config"]:
            configs[d["vacancy_id"]] = d["config"]
    out = []
    for r in rows:
        c = configs.get(r["vacancy_id"])
        weights = ((num(c["cgpa_weight"]), num(c["skill_weight"]), num(c["programme_weight"]),
                    num(c["experience_weight"])) if c else (0.25, 0.25, 0.25, 0.25))
        out.append({
            "vacancy_id": r["vacancy_id"], "title": r["title"], "description": r["description"] or "",
            "programme": r["programme"], "min_cgpa": num(r["min_cgpa"]), "location": r["location"] or "-",
            "city": r["city"], "postcode": r["postcode"],
            "programmes": programmes.get(r["vacancy_id"]) or (
                [r["programme"]] if (r["programme"] or "").strip() else []),
            "duration_months": r["duration_months"], "duration_weeks": r["duration_weeks"],
            "start_date": r["start_date"], "end_date": r["end_date"],
            "allowance": num(r["allowance"]), "quota": r["quota"], "offer_limit": r["offer_limit"],
            "status": r["status"],
            "eligible_qualification": r["eligible_qualification"],
            "eligible_label": qualification.label(r["eligible_qualification"]),
            "published_at": r["published_at"], "company_name": r["company_name"],
            "industry": r["industry"] or "-", "company_user": r["company_user"],
            "company_id": r["company_id"] if "company_id" in r else None,
            "logo_path": r["logo_path"],
            "skills": sorted(skills[r["vacancy_id"]], key=lambda s: (not s["required"], s["name"])),
            "weights": weights, "priority_label": priority_label(weights),
        })
    return out


# ===================================================================
#  MATCHING ENGINE
# ===================================================================
def programme_score(student_programme, vacancy_programme):
    """Canonical programme family: same 100, reviewed related 50, other 0."""
    return programmematch.score(student_programme, vacancy_programme)


def cgpa_score(cgpa, minimum):
    """0-100: 70 at the vacancy minimum, rising to 100 at 4.00; below it, under 50.

    A vacancy without a minimum scores the whole 0-4.00 scale, instead of
    giving everyone the 70 that "met the minimum" would hand out.
    """
    c = min(max(num(cgpa), 0.0), 4.0)
    mn = num(minimum)
    if mn <= 0:
        return c / 4.0 * 100
    if mn >= 4.0:
        return 100.0 if c >= mn else 50 * c / mn
    if c >= mn:
        return 70 + 30 * (c - mn) / (4.0 - mn)
    return 50 * c / mn


def experience_months(entries, today=None):
    """Confirmed months, counted up to today at the latest.

    A future end date (an internship that is still running, or one not started
    yet) only earns the months served so far, so nobody is credited early.
    """
    today = today or date.today()
    months = 0
    for e in entries:
        if not e["start_date"]:
            continue
        end = min(e["end_date"], today) if e["end_date"] else today
        months += months_between(e["start_date"], end)
    return months


def combine(parts):
    """Weighted average of (name, weight, score) parts, 0-100.

    A part scored None could not be checked - the vacancy lists no skills, or
    names no preferred programme - so it is left out and its weight is shared
    among the parts that do have data. Otherwise an unlisted factor would give
    every student the same free points. Weights that do not add up to 1.00 are
    normalised, and a factor weighted 0 or less is ignored.
    """
    live = [(name, max(num(weight), 0.0), float(s)) for name, weight, s in parts if s is not None]
    total_w = sum(weight for _, weight, _ in live)
    if total_w <= 0:
        live = [(name, 1.0, float(s)) for name, _, s in parts if s is not None]
        total_w = float(len(live))
    if not live:
        return 0.0, {}
    return (min(100.0, max(0.0, sum(w * s for _, w, s in live) / total_w)),
            {name: w / total_w for name, w, _ in live})


def compute_match(student, vac):
    """Score a student against a vacancy (0-100 per part) and combine with the vacancy's weights.

    The total is the weighted average of the parts, so a part that could not be
    checked (see combine) does not count. ``weights_used`` reports the weight
    each part actually had in the total.
    """
    w_cgpa, w_skill, w_prog, w_tuah = vac["weights"]

    # skills: each vacancy skill counts by its weight, and the student's skill counts by proficiency
    total_w = got = 0.0
    matched, missing, missing_required, similar = [], [], [], []
    for s in vac["skills"]:
        weight = max(num(s["weight"], 1.0 if s["required"] else 0.5), 0.0)
        total_w += weight
        level = student["skills"].get(s["skill_id"])
        if level:
            got += weight * PROF_CREDIT.get(level, PROF_CREDIT["basic"])
            matched.append(s["name"])
            continue

        # Not on the profile: a skill the AI layer finds close to it still counts,
        # in proportion to the similarity (see skillmatch.py). A close skill earns
        # that fraction of what knowing the exact skill would have earned.
        near = skillmatch.best_match(s["skill_id"], student["skills"], PROF_CREDIT)
        if near:
            got += weight * near["credit"]
            similar.append({"wanted": s["name"], "have": near["name"],
                            "similarity": near["similarity"],
                            "credit": near["credit"]})
            continue

        missing.append(s["name"])
        if s["required"]:
            missing_required.append(s["name"])
    # nothing listed means there is nothing to score, so the part carries no weight
    skill = min(100.0, got / total_w * 100) if total_w else None

    cgpa = cgpa_score(student["cgpa"], vac["min_cgpa"])

    # Every programme the vacancy accepts has equal weight: the student's
    # best fit decides the part, and still earns at most one programme score
    # (100 same, 50 reviewed-related, 0 other).
    wanted_programmes = [p for p in (vac.get("programmes") or []) if (p or "").strip()]
    if not wanted_programmes and (vac.get("programme") or "").strip():
        wanted_programmes = [vac["programme"]]

    prog = None
    best_programme = None
    for candidate in wanted_programmes:
        score = programme_score(student["programme"], candidate)
        if score is not None and (prog is None or score > prog):
            prog, best_programme = score, candidate
    programme_analysis = (programme_intelligence.analyse(
        student.get("programme"), student.get("education") or []
    ) if best_programme else {
        "status": "not_required", "engine": None, "suggestions": [],
        "used_for_score": False,
    })

    # TUAH is calculated outside LI-Match and reported by the student.
    # Convert its official star band to a discrete 0-100 matching contribution.
    # The original total remains stored on the student profile.
    tuah_score = tuah.matching_score(student.get("tuah_score"))

    total, used = combine([
        ("cgpa", w_cgpa, cgpa),
        ("skills", w_skill, skill),
        ("programme", w_prog, prog),
        ("tuah", w_tuah, tuah_score),
    ])

    # An incomplete profile still ranks, but it cannot earn a headline
    # score the student has not backed with the information the engine
    # scores. Only the five essential items count; data a student may
    # genuinely not have (projects, work experience, preferences) is never
    # penalised.
    completeness = profile_completion.check(student)
    factor = profile_completion.factor(completeness)
    total_before = total

    if factor < 1.0:
        total = min(100.0, max(0.0, total * factor))

    return {
        "total_score": round(total, 1),
        "total_before_penalty": round(total_before, 1),
        "completion_factor": round(factor, 3),
        "profile_completion": completeness,
        "skill_score": round(skill, 1) if skill is not None else None,
        "cgpa_score": round(cgpa, 1),
        "programme_score": round(prog, 1) if prog is not None else None,
        "programme_analysis": programme_analysis,
        "tuah_score": round(tuah_score, 1) if tuah_score is not None else None,
        "experience_score": round(tuah_score, 1) if tuah_score is not None else None,
        "matched_skills": matched, "similar_skills": similar,
        "missing_skills": missing, "missing_required": missing_required,
        "weights_used": used, "computed_at": datetime.now(),
    }


def cached_compute_matches(student, vacancies):
    """Return current matches for many vacancies with one cache read/write batch."""
    from match_cache import get_many
    return get_many(student, vacancies, compute_match)


def cached_compute_matches_for_students(students, vacancy):
    """Return current matches for many students against one vacancy in a batch."""
    from match_cache import get_many_students
    return get_many_students(students, vacancy, compute_match)


def cached_compute_pairs(pairs):
    """Return current matches for an arbitrary batch of student-vacancy pairs."""
    from match_cache import get_pairs
    return get_pairs(pairs, compute_match)


def cached_compute_match(student, vacancy):
    """Single-pair convenience wrapper around the batch cache."""
    return cached_compute_matches(student, [vacancy])[vacancy["vacancy_id"]]


def match_from_row(m, vacancy=None):
    """A stored match in the same shape compute_match returns.

    missing_required is not a column, so pass the vacancy to rebuild it from
    the required skills the stored row lists as missing.
    """
    missing = as_list(m["missing_skills"])
    required = {s["name"] for s in vacancy["skills"] if s["required"]} if vacancy else set()
    return {"total_score": num(m["total_score"]), "skill_score": maybe_num(m["skill_score"]),
            "cgpa_score": maybe_num(m["cgpa_score"]), "programme_score": maybe_num(m["programme_score"]),
            "tuah_score": maybe_num(m.get("tuah_score", m.get("experience_score"))),
            "experience_score": maybe_num(m.get("tuah_score", m.get("experience_score"))), "matched_skills": as_list(m["matched_skills"]),
            "similar_skills": [], "missing_skills": missing,
            "missing_required": [n for n in missing if n in required],
            "computed_at": m["computed_at"]}


def pref_fit(vac, pref):
    """Which of the student's LI preferences this vacancy satisfies."""
    if not pref:
        return {}
    fit = {}
    if pref["pref_location"]:
        fit["Location"] = vac["location"] == pref["pref_location"] or vac["location"].startswith("Remote")
    if pref["pref_industry"]:
        fit["Industry"] = vac["industry"] == pref["pref_industry"]

    if pref.get("pref_duration_weeks"):
        fit["Duration"] = vac.get("duration_weeks") == pref["pref_duration_weeks"]
    elif pref.get("pref_duration_months"):
        fit["Duration"] = vac.get("duration_months") == pref["pref_duration_months"]
    if pref["min_allowance"]:
        fit["Allowance"] = vac["allowance"] >= pref["min_allowance"]
    return fit


# ===================================================================
#  APPLICATIONS
# ===================================================================
def accepted_offer(student_id):
    """The vacancy behind this student's accepted offer, or None.

    An accepted offer is a confirmed placement. A *pending* offer is not: a
    student may hold several offers and accept only one, so pending offers do
    not close the vacancy list.
    """
    return query(
        """
        SELECT a.application_id, v.vacancy_id, v.title, c.company_name
        FROM application a
        JOIN offer o ON o.application_id = a.application_id
        JOIN vacancy v ON v.vacancy_id = a.vacancy_id
        JOIN company c ON c.company_id = v.company_id
        WHERE a.student_id=%s AND o.offer_status='accepted'
        ORDER BY o.responded_at DESC NULLS LAST
        LIMIT 1
        """,
        (student_id,), one=True,
    )


def view_app(a, v, m, interviews, offer, student, current_match=None):
    """An application plus what the pages need: vacancy, match, tag text and colour, next interview."""
    # Scored from the profile as it is now, so a skill or CV confirmed after
    # applying shows up. The stored row only says when it was last saved.
    match = current_match or cached_compute_match(student, v)
    match["application_score_saved_at"] = m["computed_at"] if m else None
    label = cls = a["status"]
    if a["status"] == "closed":
        label, cls = "vacancy closed", "closed"
    elif a["status"] == "withdrawn":
        label, cls = "Withdrawn by student", "withdrawn"
    elif a["status"] == "offered" and offer:
        if offer["offer_status"] == "declined":
            label, cls = "offer declined", "rejected"
        elif offer["offer_status"] == "expired":
            label, cls = "offer expired", "closed"
    elif v.get("deleted_at") and a["status"] in ("applied", "shortlisted", "interview", "offered"):
        # An older row whose vacancy was removed before the status was closed.
        label, cls = "vacancy closed", "closed"
    upcoming = [i for i in interviews if i["interview_status"] == "scheduled" and future(i["scheduled_at"])]
    return {**a, "vacancy": v, "match": match, "label": label, "cls": cls, "offer": offer,
            "interviews": interviews, "next_interview": upcoming[0] if upcoming else None}


def load_applications(student, application_id=None):
    """This student's applications (newest first), each with vacancy, match, interviews and offer."""
    sql = """SELECT application_id, vacancy_id, cv_id, status, applied_at, updated_at
             FROM application WHERE student_id=%s"""
    params = [student["student_id"]]
    if application_id is not None:
        sql += " AND application_id=%s"
        params.append(application_id)
    rows = query(sql + " ORDER BY applied_at DESC", params)
    if not rows:
        return []
    ids = [r["application_id"] for r in rows]
    vacs = {v["vacancy_id"]: v for v in load_vacancies({r["vacancy_id"] for r in rows}, include_deleted=True)}
    matches = {m["application_id"]: m for m in query("SELECT * FROM match_result WHERE application_id = ANY(%s)", (ids,))}
    interviews = defaultdict(list)
    for i in query("SELECT * FROM interview WHERE application_id = ANY(%s) ORDER BY scheduled_at", (ids,)):
        interviews[i["application_id"]].append(i)
    offers = {o["application_id"]: o for o in query("SELECT * FROM offer WHERE application_id = ANY(%s)", (ids,))}
    current_matches = cached_compute_matches(student, list(vacs.values()))
    return [view_app(dict(r), vacs[r["vacancy_id"]], matches.get(r["application_id"]),
                     interviews.get(r["application_id"], []), offers.get(r["application_id"]), student,
                     current_matches.get(r["vacancy_id"]))
            for r in rows]


def group_of(view):
    if view["cls"] in ("rejected", "closed", "withdrawn"):
        return "closed"
    if view["status"] in ("offered", "accepted"):
        return "offers"
    return "active"


def timeline(a):
    """Status history from application_status_log, plus the student's answer to an offer."""
    log = query("""SELECT old_status, new_status, changed_by, changed_at FROM application_status_log
                   WHERE application_id=%s ORDER BY changed_at""", (a["application_id"],))
    me = g.student["user_id"]
    events = [{"when": e["changed_at"].astimezone(tz) if e["changed_at"].tzinfo else e["changed_at"],
               "title": EVENT_TITLE.get(e["new_status"], e["new_status"].title()),
               "by": "You" if e["changed_by"] == me else (a["vacancy"]["company_name"] if e["changed_by"] else "System"),
               "cls": e["new_status"]} for e in log]
    if not events:
        events = [{"when": a["applied_at"].astimezone(tz) if a["applied_at"].tzinfo else a["applied_at"],
                   "title": EVENT_TITLE["applied"], "by": "You", "cls": "applied"}]
    offer = a["offer"]
    if offer and offer["offer_status"] == "declined" and offer["responded_at"]:
        when = offer["responded_at"].astimezone(tz) if offer["responded_at"].tzinfo else offer["responded_at"]
        events.append({"when": when, "title": "You declined the offer", "by": "You", "cls": "rejected"})
    if offer and offer["offer_status"] == "expired" and offer["expiry_date"]:
        when = datetime.combine(offer["expiry_date"], datetime.max.time().replace(microsecond=0))
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc).astimezone(tz)
        events.append({"when": when,
                       "title": "Offer expired without a response", "by": "System", "cls": "closed"})
    return events


def vacancy_row(v, applications, current_match=None):
    return {"v": v, "match": current_match or cached_compute_match(g.student, v),
            "fit": pref_fit(v, g.student["preference"]),
            "application": applications.get(v["vacancy_id"])}


# ---------- template helpers ----------

def _weeks(vacancy):
    """Duration in weeks, using the old month value when weeks is empty."""
    weeks = vacancy.get("duration_weeks")
    if weeks:
        return weeks
    months = vacancy.get("duration_months")
    return max(1, round(months * 4.345)) if months else None


@bp.app_template_filter("fduration")
def fduration(vacancy):
    """A vacancy duration in weeks, falling back to the old month value."""
    weeks = vacancy.get("duration_weeks")
    if weeks:
        return "%d week%s" % (weeks, "" if weeks == 1 else "s")
    months = vacancy.get("duration_months")
    if months:
        # The old column is in months. Show it in weeks, the unit every other
        # page uses, instead of switching units for an old record.
        converted = max(1, round(months * 4.345))
        return "%d week%s" % (converted, "" if converted == 1 else "s")
    return "-"
@bp.app_template_filter("fdate")
def fdate(d):
    if d is None:
        return "-"
    try:
        return d.astimezone(timezone.utc).astimezone(tz).strftime("%d %b %Y")
    except Exception:
        return d.strftime("%d %b %Y")


@bp.app_template_filter("fdt")
def fdt(d):
    if d is None:
        return "-"
    try:
        return d.astimezone(timezone.utc).astimezone(tz).strftime("%d %b %Y, %I:%M %p")
    except Exception:
        return d.strftime("%d %b %Y, %I:%M %p")


@bp.context_processor
def inject():
    student = getattr(g, "student", None)
    return {"student": student, "unread": getattr(g, "unread", 0), "proficiency": PROF_LABEL} if student else {}


# A pending offer past its expiry date becomes 'expired'. This used to be a
# write statement on every page load - the slowest statement on the dashboard,
# paid by every request whether or not the student even had an offer, and on
# the same read pool the pages themselves use. It now runs at most once every
# few minutes, which is all the freshness this needs.
_OFFER_EXPIRY_AT = {"at": 0.0}
OFFER_EXPIRY_EVERY = 300


def expire_offers():
    """Mark expired pending offers once every OFFER_EXPIRY_EVERY seconds."""
    now = time.time()
    if now - _OFFER_EXPIRY_AT["at"] < OFFER_EXPIRY_EVERY:
        return
    _OFFER_EXPIRY_AT["at"] = now
    rows = query(
        """UPDATE offer o SET offer_status='expired'
           FROM application a
           JOIN vacancy v ON v.vacancy_id = a.vacancy_id
           JOIN company c ON c.company_id = v.company_id
           JOIN student s ON s.student_id = a.student_id
           WHERE o.application_id = a.application_id
             AND o.offer_status='pending' AND o.expiry_date < current_date
           RETURNING o.offer_id, o.application_id, s.user_id,
                     v.title, c.company_name, c.user_id AS company_user""")

    for row in rows:
        query(
            """INSERT INTO notification
                   (user_id, application_id, message, dedupe_key)
               VALUES (%s,%s,%s,%s)
               ON CONFLICT (user_id, dedupe_key) WHERE dedupe_key IS NOT NULL
               DO NOTHING""",
            (row["user_id"], row["application_id"],
             'Your offer from %s for "%s" expired without a reply. The '
             'employer may offer the position to another student.'
             % (row["company_name"], row["title"]),
             "offer-expired:%d" % row["offer_id"]))

        if row["company_user"]:
            query(
                """INSERT INTO notification
                       (user_id, application_id, message, dedupe_key)
                   VALUES (%s,%s,%s,%s)
                   ON CONFLICT (user_id, dedupe_key) WHERE dedupe_key IS NOT NULL
                   DO NOTHING""",
                (row["company_user"], row["application_id"],
                 'Your offer for "%s" expired because the student did not '
                 'reply. You can offer the position to another applicant.'
                 % row["title"],
                 "offer-expired-employer:%d" % row["offer_id"]))

def expire_offers_soon():
    """Start the offer expiry in a background thread when its turn has come.

    Both sides of an offer call this. An overdue offer that still shows as
    pending keeps a position looking taken, and the student pages used to be
    the only trigger, so a quiet day left the employer looking at stale data.
    """
    if time.time() - _OFFER_EXPIRY_AT["at"] < OFFER_EXPIRY_EVERY:
        return
    threading.Thread(target=expire_offers, name="offer-expiry",
                     daemon=True).start()


def student_only(f):
    """Signed in (through login.py) and has a student profile."""
    @wraps(f)
    def wrapper(*args, **kwargs):
        if "user_id" not in session:
            return redirect(url_for("login.login"))
        g.student = load_student(session["user_id"])
        if not g.student:
            return "Your student profile has not been created yet. Please contact the administrator.", 403
        # Expiring overdue offers writes rows. The timestamp inside keeps
        # it to one run every five minutes; the thread keeps that one run out
        # of the page load that triggered it.
        expire_offers_soon()
        g.unread = query("SELECT COUNT(*) AS n FROM notification WHERE user_id=%s AND NOT is_read",
                         (session["user_id"],), one=True)["n"]
        return f(*args, **kwargs)
    return wrapper


# ===================================================================
#  ROUTES
# ===================================================================
def profile_summary(student):
    """Everything the dashboard says about the profile, read from the database.

    The completion figure comes from MODULE1.completion, the same function the
    Module 1 overview uses, so the two pages agree item by item instead of
    drifting apart.
    """
    sid = student["student_id"]

    education = query(
        """SELECT institution, qualification, qualification_level, field_of_study,
                  start_date, end_date
           FROM student_education WHERE student_id=%s
           ORDER BY (start_date IS NULL), start_date DESC, education_id""",
        (sid,),
    )

    skills = query(
        """SELECT sk.skill_name, sk.category, ss.proficiency, ss.source
           FROM student_skill ss JOIN skill sk USING (skill_id)
           WHERE ss.student_id=%s AND ss.is_confirmed
           ORDER BY sk.category, sk.skill_name""",
        (sid,),
    )

    cvs = query(
        """SELECT c.cv_id, c.file_path, c.file_type, c.parse_status, c.is_active,
                  c.uploaded_at, e.review_status
           FROM student_cv c
           LEFT JOIN LATERAL (
               SELECT review_status FROM cv_extraction x
               WHERE x.cv_id = c.cv_id
               ORDER BY extraction_id DESC LIMIT 1
           ) e ON TRUE
           WHERE c.student_id=%s
           ORDER BY c.is_active DESC, c.uploaded_at DESC""",
        (sid,),
    )

    counts = query(
        """SELECT (SELECT count(*) FROM student_project WHERE student_id=%s) AS projects,
                  (SELECT count(*) FROM student_certification WHERE student_id=%s)
                      AS certifications""",
        (sid, sid), one=True,
    )

    completion = MODULE1.completion({
        "row": {**student, "cgpa": student["cgpa_value"]},
        "preference": student["preference"],
        "skills": student["skills"],
        "education": education,
        "experience": student["experience"],
        "projects": [True] * counts["projects"],
    })

    categories = defaultdict(int)
    for row in skills:
        categories[options.SKILL_CATEGORIES.get(row["category"], row["category"])] += 1

    return {
        "completion": completion,
        "education": education,
        "skills": skills,
        "skill_categories": sorted(categories.items()),
        "cvs": cvs,
        "latest_cv": (cvs or [None])[0],
        "projects": counts["projects"],
        "certifications": counts["certifications"],
    }


@bp.route("/")
@student_only
def dashboard():
    views = load_applications(g.student)
    applied = {a["vacancy_id"]: a for a in views}
    qual = qualification.of_student(g.student["student_id"], g.student["programme"])
    # Only vacancies this student may apply to reach the recommendations.
    recommendation_vacancies = [
        v for v in load_vacancies(published_only=True,
                                  qualification_level=qual["level"])
        if v["vacancy_id"] not in applied
    ]
    recommendation_matches = cached_compute_matches(g.student, recommendation_vacancies)
    recs = sorted(
        (vacancy_row(v, applied, recommendation_matches.get(v["vacancy_id"]))
         for v in recommendation_vacancies),
        key=lambda r: r["match"]["total_score"], reverse=True
    )[:3]
    interviews = sorted(({"a": a, "i": a["next_interview"]} for a in views if a["next_interview"]),
                        key=lambda x: x["i"]["scheduled_at"])
    pending_offers = [a for a in views if a["offer"] and a["offer"]["offer_status"] == "pending"]
    stats = {
        "total": len(views),
        "review": sum(1 for a in views if a["status"] in ("applied", "shortlisted")),
        "interviews": len(interviews),
        "offers": len(pending_offers),
        "avg": round(sum(a["match"]["total_score"] for a in views) / len(views)) if views else 0,
    }
    notes = query("""SELECT notification_id, application_id, message, is_read, sent_at FROM notification
                     WHERE user_id=%s ORDER BY sent_at DESC LIMIT 4""", (session["user_id"],))
    return render_template("module3/dashboard.html", views=views[:5], recs=recs, interviews=interviews,
                           pending_offers=pending_offers, stats=stats, notes=notes,

                                                      qual=qual, qual_levels=qualification.LEVELS,
                           completeness=profile_completion.check(g.student),
                           profile=profile_summary(g.student))


# ---------- vacancies and matching ----------
@bp.route("/vacancies")
@student_only
def vacancies():
    q = request.args.get("q", "").strip().lower()
    loc = request.args.get("location", "")
    city = request.args.get("city", "").strip().lower()
    postcode = request.args.get("postcode", "").strip()
    max_weeks = request.args.get("max_weeks", "").strip()
    min_allowance = request.args.get("min_allowance", "").strip()
    sort = request.args.get("sort", "match")
    applied = {a["vacancy_id"]: a for a in load_applications(g.student)}
    qual = qualification.of_student(g.student["student_id"], g.student["programme"])
    # The filter is in the query, not hidden with JavaScript, so a vacancy a
    # student cannot apply to is never sent to the page at all.
    eligible_vacancies = load_vacancies(published_only=True,
                                         qualification_level=qual["level"])
    vacancy_matches = cached_compute_matches(g.student, eligible_vacancies)
    all_rows = [vacancy_row(v, applied, vacancy_matches.get(v["vacancy_id"]))
                for v in eligible_vacancies]
    rows = all_rows
    if q:
        rows = [
            r for r in rows
            if q in r["v"]["title"].lower()
            or q in r["v"]["company_name"].lower()
            or q in (r["v"].get("city") or "").lower()
            or q in (r["v"].get("postcode") or "")
        ]
    if loc:
        rows = [r for r in rows if r["v"]["location"] == loc]
    if city:
        rows = [r for r in rows if city in (r["v"].get("city") or "").lower()]
    if postcode:
        # A prefix finds every postcode in one district, a full one finds a town.
        rows = [r for r in rows if (r["v"].get("postcode") or "").startswith(postcode)]
    if max_weeks.isdigit():
        limit = int(max_weeks)
        rows = [r for r in rows if _weeks(r["v"]) is not None
                and _weeks(r["v"]) <= limit]
    else:
        max_weeks = ""
    if min_allowance.isdigit():
        minimum = int(min_allowance)
        rows = [r for r in rows if (r["v"].get("allowance") or 0) >= minimum]
    else:
        min_allowance = ""
    keys = {"match": lambda r: -r["match"]["total_score"], "allowance": lambda r: -r["v"]["allowance"],
            "newest": lambda r: -(r["v"]["published_at"].timestamp() if r["v"]["published_at"] else 0)}
    rows = sorted(rows, key=keys.get(sort, keys["match"]))
    locations = sorted({r["v"]["location"] for r in all_rows})
    pg = paging.paginate(
        rows, request.args.get("page"),
        paging.per_page(request.args.get("per_page")),
    )
    return render_template("module3/vacancies.html", rows=pg["items"], pg=pg,
                           q=request.args.get("q", ""),
                           loc=loc, sort=sort, locations=locations, qual=qual,
                           city=request.args.get("city", ""),
                           postcode=request.args.get("postcode", ""),
                           max_weeks=max_weeks, min_allowance=min_allowance,
                           cities=sorted({r["v"].get("city") for r in all_rows if r["v"].get("city")}),
                           placed=accepted_offer(g.student["student_id"]))



@bp.route("/vacancies/<int:vacancy_id>")
@student_only
def vacancy(vacancy_id):
    found = load_vacancies([vacancy_id], include_deleted=True)
    applied = {a["vacancy_id"]: a for a in load_applications(g.student)}
    if not found or (found[0]["status"] != "published" and found[0].get("deleted_at") is None and vacancy_id not in applied) or found[0].get("deleted_at"):
        abort(404)
    v = found[0]
    row = vacancy_row(v, applied)
    reqs = [{"name": s["name"], "required": s["required"], "level": g.student["skills"].get(s["skill_id"])}
            for s in v["skills"]]
    qual = qualification.of_student(g.student["student_id"], g.student["programme"])
    allowed = qualification.eligible(v["eligible_qualification"], qual["level"])
    return render_template("module3/vacancy.html", row=row, v=v, reqs=reqs, cvs=g.student["cvs"],
                           qual=qual, allowed=allowed,
                           placed=accepted_offer(g.student["student_id"]),
                           ineligible=qualification.ineligible_message(
                               v["eligible_qualification"], qual["label"]))


# ---------- CVs ----------
@bp.route("/cvs", methods=["POST"])
@student_only
def upload_cv():
    """Store a CV a student uploads, and make it the active one."""
    path, error = store_cv(g.student["student_id"], request.files.get("cv"))

    if error:
        flash(error, "error")
    else:
        # Clearing the old flag and inserting the new row is one transaction,
        # under the same per-student lock the Module 1 upload takes, so two
        # simultaneous uploads cannot both leave a CV marked active.
        with connection() as conn, conn.cursor() as cur:
            lock_active_cv(cur, g.student["student_id"])
            cur.execute("UPDATE student_cv SET is_active=FALSE WHERE student_id=%s",
                        (g.student["student_id"],))
            cur.execute(
                """
                INSERT INTO student_cv (student_id, file_path, file_type,
                                        parse_status, is_active, uploaded_at)
                VALUES (%s, %s, %s, 'pending', TRUE, now())
                RETURNING cv_id
                """,
                (g.student["student_id"], path,
                 "DOCX" if path.endswith(".docx") else "PDF"),
            )
            saved = cur.fetchone()
        # Read the CV now, so the employer's evidence panel can quote it.
        cvtext.parse_and_store(saved["cv_id"], cv_full_path(path))
        flash("CV uploaded. You can now use it on your applications.", "success")

    back = request.form.get("next") or ""

    # Only a path on this site, never a full address someone typed into the form.
    if not back.startswith("/") or back.startswith("//"):
        back = url_for("module3.dashboard")

    return redirect(back)


@bp.route("/cvs/<int:cv_id>")
@student_only
def cv_file(cv_id):
    """Open one of the signed-in student's own CVs."""
    row = next((c for c in g.student["cvs"] if c["cv_id"] == cv_id), None)
    full = cv_full_path(row["file_path"]) if row else None

    if not full:
        flash("That CV file is no longer stored on the server.", "error")
        return redirect(url_for("module3.dashboard"))

    return send_file(full, download_name=row["file_name"])


@bp.route("/vacancies/<int:vacancy_id>/apply", methods=["POST"])
@student_only
def apply(vacancy_id):
    found = load_vacancies([vacancy_id])
    if not found:
        abort(404)
    v = found[0]
    back = redirect(url_for("module3.vacancy", vacancy_id=vacancy_id))
    if v["status"] != "published":
        flash("This vacancy is closed and no longer accepts applications.", "error")
        return back
    existing = query("SELECT application_id FROM application WHERE student_id=%s AND vacancy_id=%s",
                     (g.student["student_id"], vacancy_id), one=True)
    if existing:
        flash("You have already applied for this vacancy.", "notice")
        return redirect(url_for("module3.application", application_id=existing["application_id"]))

    # A confirmed placement is the end of the search: no new application may
    # be started behind it. The check is here as well as on the pages because
    # the route can be called directly.
    placed = accepted_offer(g.student["student_id"])
    if placed:
        flash('You have already accepted the offer for "%s", so new applications '
              'are closed. Decline that placement first if you want to apply '
              'again.' % placed["title"], "error")
        return redirect(url_for("module3.applications"))

    # The qualification check is repeated here, on the server, because the
    # vacancy URL can be typed by hand and the form is not a guarantee. An
    # ineligible application is never inserted.
    qual = qualification.of_student(g.student["student_id"], g.student["programme"])

    if not qualification.eligible(v["eligible_qualification"], qual["level"]):
        flash(qualification.ineligible_message(v["eligible_qualification"], qual["label"]), "error")
        return back
    cv_id = request.form.get("cv_id", type=int)
    if cv_id not in {c["cv_id"] for c in g.student["cvs"]}:
        flash("Please choose one of your CVs." if g.student["cvs"] else
              "Upload a CV to your profile before applying.", "error")
        return back

    match = cached_compute_match(g.student, v)

    def save(cur):
        cur.execute("""INSERT INTO application (student_id, vacancy_id, cv_id, status, applied_at, updated_at)
                       VALUES (%s,%s,%s,'applied', now(), now()) RETURNING application_id""",
                    (g.student["student_id"], vacancy_id, cv_id))
        aid = cur.fetchone()["application_id"]
        cur.execute("""INSERT INTO match_result (application_id, total_score, skill_score, cgpa_score,
                           programme_score, experience_score, matched_skills, missing_skills, computed_at)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s, now())""",
                    (aid, match["total_score"], match["skill_score"], match["cgpa_score"],
                     match["programme_score"], match["experience_score"],
                     Json(match["matched_skills"]), Json(match["missing_skills"])))
        cur.execute("""INSERT INTO application_status_log (application_id, old_status, new_status, changed_by)
                       VALUES (%s, NULL, 'applied', %s)""", (aid, session["user_id"]))
        notify(cur, session["user_id"], aid,
               'Your application for "%s" was submitted. Match score: %.0f%%.' % (v["title"], match["total_score"]))
        return aid

    try:
        aid = transaction(save)
    except Exception as e:
        flash("Could not submit the application: " + str(e).splitlines()[0], "error")
        return back
    flash("Application submitted. Your match score is %.0f%%." % match["total_score"], "success")
    return redirect(url_for("module3.application", application_id=aid))


# ---------- applications ----------
@bp.route("/applications")
@student_only
def applications():
    group = request.args.get("group", "all")
    views = load_applications(g.student)
    counts = {"all": len(views)}
    for k in ("active", "offers", "closed"):
        counts[k] = sum(1 for a in views if group_of(a) == k)
    if group in counts and group != "all":
        views = [a for a in views if group_of(a) == group]
    q = (request.args.get("q") or "").strip().lower()
    if q:
        views = [
            a for a in views
            if q in (a["vacancy"]["title"] or "").lower()
            or q in (a["vacancy"]["company_name"] or "").lower()
        ]

    sort = request.args.get("sort") or "recent"
    if sort == "score":
        views = sorted(views, key=lambda a: -(a["match"]["total_score"] or 0))
    elif sort == "oldest":
        views = sorted(views, key=lambda a: (a["applied_at"] is None, a["applied_at"]))
    else:
        sort = "recent"
        # load_applications already returns the newest application first.

    pg = paging.paginate(
        views, request.args.get("page"),
        paging.per_page(request.args.get("per_page")),
    )
    return render_template("module3/applications.html", views=pg["items"], pg=pg,
                           q=request.args.get("q", ""), sort=sort,
                           group=group, counts=counts)



def own_application(application_id):
    found = load_applications(g.student, application_id)
    return found[0] if found else abort(404)


@bp.route("/applications/<int:application_id>")
@student_only
def application(application_id):
    a = own_application(application_id)
    cv = next((c for c in g.student["cvs"] if c["cv_id"] == a["cv_id"]), None)
    return render_template("module3/application.html", a=a, v=a["vacancy"], cv=cv,
                           events=sorted(timeline(a), key=lambda e: e["when"]), interviews=a["interviews"])


# The statuses a student may withdraw from. An offer, an accepted
# placement, a rejection and a closure are not withdrawn by the student:
# an offer is answered (decline), and the rest are already finished.
WITHDRAWABLE = {"applied", "shortlisted", "interview"}


@bp.route("/applications/<int:application_id>/withdraw", methods=["POST"])
@student_only
def withdraw_application(application_id):
    """Withdraw one of this student's own applications.

    The rules match the rest of the system: only an application the
    employer has not decided on can be withdrawn, the change is written
    to the same status log as every other change, a scheduled interview
    is cancelled, and the employer is told who ended it.
    """
    a = own_application(application_id)
    back = redirect(url_for("module3.application", application_id=application_id))

    if a["status"] not in WITHDRAWABLE:
        if a["status"] == "offered":
            message = ("You have an offer for this vacancy. Decline the "
                       "offer instead of withdrawing.")
        elif a["status"] == "withdrawn":
            message = "You have already withdrawn this application."
        elif a["status"] == "accepted":
            message = ("You accepted this offer, so this application can no "
                       "longer be withdrawn.")
        else:
            message = ("This application is finished and can no longer be "
                       "withdrawn.")
        flash(message, "error")
        return back

    title = a["vacancy"]["title"]
    who = g.student["full_name"]
    company_user = a["vacancy"].get("company_user")
    me = session["user_id"]

    def save(cur):
        # Lock the row: two withdrawals at once, or a withdrawal that
        # races an employer decision, must not both win.
        cur.execute(
            "SELECT status FROM application WHERE application_id=%s FOR UPDATE",
            (application_id,))
        current = cur.fetchone()

        if not current or current["status"] not in WITHDRAWABLE:
            return current["status"] if current else None

        cur.execute(
            """UPDATE application
               SET status='withdrawn', updated_at=now()
               WHERE application_id=%s""", (application_id,))

        cur.execute(
            """INSERT INTO application_status_log
                   (application_id, old_status, new_status, changed_by)
               VALUES (%s,%s,'withdrawn',%s)""",
            (application_id, current["status"], me))

        # An interview already booked cannot happen any more.
        cur.execute(
            """UPDATE interview SET interview_status='cancelled'
               WHERE application_id=%s AND interview_status='scheduled'""",
            (application_id,))

        notify(cur, me, application_id,
               'You withdrew your application for "%s".' % title,
               "withdrawn-student:%d" % application_id)

        if company_user:
            notify(cur, company_user, application_id,
                   '%s withdrew their application for "%s".'
                   % (who, title),
                   "withdrawn-employer:%d" % application_id)

        return "withdrawn"

    outcome = transaction(save)

    if outcome != "withdrawn":
        flash("This application changed while you were on the page. "
              "Check its status and try again.", "error")
        return back

    flash('Your application for "%s" was withdrawn.' % title, "success")
    return redirect(url_for("module3.applications"))


@bp.route("/applications/<int:application_id>/offer", methods=["POST"])
@student_only
def respond_offer(application_id):
    a = own_application(application_id)
    offer, v = a["offer"], a["vacancy"]
    choice = request.form.get("response")
    accept = choice == "accept"
    if a["status"] != "offered" or not offer or offer["offer_status"] != "pending" or choice not in ("accept", "decline"):
        message = "This offer has already been answered."
        if not offer:
            message = "There is no offer for this application."
        elif offer["offer_status"] == "expired":
            message = "This offer has expired."
        elif choice not in ("accept", "decline"):
            message = "Choose accept or decline."
        flash(message, "error")
        return redirect(url_for("module3.application", application_id=application_id))
    if offer["expiry_date"] and offer["expiry_date"] < date.today():
        flash("This offer has expired.", "error")
        return redirect(url_for("module3.application", application_id=application_id))
    who = g.student["full_name"]

    def save(cur):
        # Lock the vacancy, not only this student's offers: accepting the
        # last position must not race with another student accepting one at
        # the same moment. The second transaction waits here, then sees the
        # positions are filled.
        cur.execute(
            "SELECT quota, title FROM vacancy WHERE vacancy_id=%s FOR UPDATE",
            (v["vacancy_id"],))
        vacancy_row = cur.fetchone()

        if accept and vacancy_row and vacancy_row["quota"]:
            cur.execute(
                """SELECT COUNT(*) AS n FROM offer o
                   JOIN application a2 ON a2.application_id = o.application_id
                   WHERE a2.vacancy_id=%s AND o.offer_status='accepted'""",
                (v["vacancy_id"],))
            filled_count = cur.fetchone()["n"]

            if filled_count >= vacancy_row["quota"]:
                raise ValueError(
                    'All %d position%s for "%s" are filled, so this offer '
                    'can no longer be accepted. Contact the employer.'
                    % (vacancy_row["quota"],
                       '' if vacancy_row["quota"] == 1 else 's',
                       vacancy_row["title"]))
        if accept:
            # One accepted placement per student: accepting a second offer
            # would leave the student placed twice. The earlier placement
            # has to be declined first, so every record stays truthful.
            # Lock this student's offer rows first so concurrent acceptances
            # serialize: the second transaction waits behind the first and then
            # sees the accepted offer the first committed.
            cur.execute(
                """SELECT o.offer_id FROM offer o
                          JOIN application a ON a.application_id = o.application_id
                          WHERE a.student_id=%s FOR UPDATE""",
                (g.student["student_id"],))
            # Read on this transaction's own cursor. query() borrowed a second
            # pooled connection while the write transaction was still open: on a
            # busy pool that waits for a connection it does not need, and a
            # refusal would abort an accept whose rows were already locked.
            cur.execute(
                """SELECT v.title FROM application a2
                          JOIN offer o2 ON o2.application_id = a2.application_id
                          JOIN vacancy v ON v.vacancy_id = a2.vacancy_id
                          WHERE a2.student_id=%s AND a2.application_id<>%s
                            AND o2.offer_status='accepted' LIMIT 1""",
                (g.student["student_id"], application_id),
            )
            placed = cur.fetchone()
            if placed:
                raise ValueError('You have already accepted the offer for "%s". '
                                 'Decline that placement before accepting another.' % placed["title"])

        cur.execute("""UPDATE offer SET offer_status=%s, responded_at=now()
                       WHERE application_id=%s AND offer_status='pending'""",
                    ("accepted" if accept else "declined", application_id))
        if cur.rowcount != 1:                       # answered already (e.g. double click)
            raise ValueError("This offer has already been answered.")
        if accept:
            cur.execute("UPDATE application SET status='accepted', updated_at=now() WHERE application_id=%s",
                        (application_id,))
            cur.execute("""INSERT INTO application_status_log (application_id, old_status, new_status, changed_by)
                           VALUES (%s,'offered','accepted',%s)""", (application_id, session["user_id"]))
            # An accepted offer is a placement. The committee member comes
            # from the student record and the dates from the offer. One row
            # per offer, so a retried request adds none.
            cur.execute(
                """INSERT INTO placement (offer_id, committee_id, start_date, end_date)
                   SELECT o.offer_id, s.committee_id, o.start_date, o.end_date
                   FROM offer o
                   JOIN application a3 ON a3.application_id = o.application_id
                   JOIN student s ON s.student_id = a3.student_id
                   WHERE o.application_id=%s
                     AND NOT EXISTS (SELECT 1 FROM placement p WHERE p.offer_id=o.offer_id)""",
                (application_id,))
        notify(cur, session["user_id"], application_id,
               'Your offer from %s for "%s" was %s.'
               % (v["company_name"], v["title"],
                  "accepted" if accept else "declined"),
               "offer-response:%d" % offer["offer_id"])
        if v["company_user"]:
            notify(cur, v["company_user"], application_id,
                   '%s %s your offer for "%s".'
                   % (who, "accepted" if accept else "declined", v["title"]),
                   "offer-answer:%d" % offer["offer_id"])

    try:
        transaction(save)
    except ValueError as e:
        flash(str(e), "error")
    else:
        flash("Offer accepted. Congratulations!" if accept else "Offer declined.", "success" if accept else "notice")
    return redirect(url_for("module3.application", application_id=application_id))


# ---------- notifications ----------
@bp.route("/notifications")
@student_only
def notifications():

    notes = query(
        """SELECT n.notification_id, n.application_id, n.message, n.is_read, n.sent_at,
                  co.company_name
           FROM notification n
           LEFT JOIN application a ON a.application_id = n.application_id
           LEFT JOIN vacancy v ON v.vacancy_id = a.vacancy_id
           LEFT JOIN company co ON co.company_id = v.company_id
           WHERE n.user_id=%s
           ORDER BY n.sent_at DESC LIMIT 500""",
        (session["user_id"],),
    )
    unread_count = sum(1 for n in notes if not n["is_read"])
    unread = request.args.get("unread") == "1"
    if unread:
        notes = [n for n in notes if not n["is_read"]]
    pg = paging.paginate(
        notes, request.args.get("page"),
        paging.per_page(request.args.get("per_page")),
    )
    return render_template("module3/notifications.html", notes=pg["items"], pg=pg,
                           unread=unread, unread_count=unread_count)



@bp.route("/notifications/read", methods=["POST"])
@student_only
def read_notifications():
    query("UPDATE notification SET is_read=TRUE WHERE user_id=%s AND NOT is_read", (session["user_id"],))
    return redirect(url_for("module3.notifications"))
