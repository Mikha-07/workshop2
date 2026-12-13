"""Module 1 - Student Profile & CV Intelligence.

The student half of LI-Match AI: the structured profile that the matching
engine scores, the CV that fills it in, and the shareable portfolio built from
it.

Everything is stored in the shared database (student, student_skill,
student_education, student_experience, student_project, student_certification,
li_preference, student_cv, cv_extraction), so a profile entered on one computer
is the same one an employer or committee member sees. Sign-in is the single
login page; these pages render inside the student workspace and use the same
design tokens as the rest of the system.

CV text is read with cvtext.py, which already handles PDF and DOCX without any
extra packages. The extraction below turns that text into the same dictionary
of fields the profile form edits, so nothing is invented: a field that cannot
be found stays empty for the student to complete.
"""

import hashlib
import json
import logging
import math
import os
import re
import secrets
from datetime import date, datetime
from functools import wraps

from flask import (Blueprint, abort, flash, g, make_response, redirect,
                   render_template, request, send_file, session, url_for)
from psycopg2 import IntegrityError
from psycopg2.extras import Json

import cvtext
import cv_evidence
import committee_assignment
import options
import profile_completion
import qualification
import validation
from db import connection, lock_active_cv, query
from uploads import (store_cv as module1_store_cv, cv_full_path as module1_cv_full_path,
                     send_private, discard_cv)

# spaCy is an optional enhancement. The CV extractor works without it (regex +
# rules), so a missing model or an unsupported Python never breaks uploads.
_SPACY_NLP = None
_SPACY_CHECKED = False

log = logging.getLogger(__name__)


def spacy_nlp():
    """Load the English model once. Returns None when spaCy or the model is missing."""
    global _SPACY_NLP, _SPACY_CHECKED

    if _SPACY_CHECKED:
        return _SPACY_NLP

    _SPACY_CHECKED = True

    try:
        import spacy
    except Exception:
        return None

    for name in ("en_core_web_sm", "en_core_web_md", "en_core_web_lg"):
        try:
            _SPACY_NLP = spacy.load(name)
        except Exception as exc:
            log.info("spaCy model %s is not usable here: %s", name, exc)
            continue
        log.info("CV extraction uses the spaCy model %s", name)
        return _SPACY_NLP

    log.warning("No spaCy English model is installed; the rule-based "
                "extractor is used on its own. Install one with "
                "'python -m spacy download en_core_web_sm'.")
    return None


def spacy_entities(text):
    """Return (label, text) pairs from spaCy, or an empty list when unavailable."""
    nlp = spacy_nlp()
    if not nlp or not text:
        return []

    try:
        doc = nlp(text[:20000])
    except Exception:
        return []

    return [(ent.label_, ent.text.strip()) for ent in doc.ents if ent.text.strip()]


def spacy_person(text):
    for label, value in spacy_entities(text):
        if label == "PERSON" and 1 <= len(value.split()) <= 5 and len(value) <= 60:
            return value.title() if value.isupper() else value
    return ""


def spacy_orgs(text):
    return [value for label, value in spacy_entities(text) if label == "ORG"]


def spacy_places(text):
    return [value for label, value in spacy_entities(text)
            if label in ("GPE", "LOC")]

from profiles import forget_person, person

bp = Blueprint("module1", __name__)

PROFICIENCIES = {"basic": "Basic", "inter": "Intermediate", "adv": "Advanced"}
PROFILE_STATUS = {
    "incomplete": "Incomplete",
    "pending_confirmation": "Waiting for confirmation",
    "confirmed": "Confirmed",
}

# Any change to the profile sends it back for review. A student confirms a
# particular version of their details, so what they confirmed must not silently
# grow afterwards. The two columns already exist on the student table.
PROFILE_REVIEW_SQL = """
    UPDATE student
    SET profile_status='pending_confirmation', profile_confirmed_at=NULL
    WHERE student_id=%s AND profile_status IN ('incomplete', 'confirmed')
"""


def mark_profile_changed(cur, student_id):
    """Invalidate confirmation after an edit; a new profile waits for review."""
    cur.execute(PROFILE_REVIEW_SQL, (student_id,))

# Every editable list on the profile page, with the table behind it.
ENTRY_SPECS = {
    "education": {
        "table": "student_education",
        "key": "education_id",
        "label": "Education",
        # qualification_level is the structured Diploma/Degree level of this
        # record. It sits beside the free-text qualification, which is kept
        # exactly as the student wrote it.
        "fields": ("institution", "qualification", "qualification_level",
                   "field_of_study", "start_date", "end_date", "description"),
        "required": "institution",
        "dates": ("start_date", "end_date"),
        "prefix": "edu_",
    },
    "experience": {
        "table": "student_experience",
        "key": "experience_id",
        "label": "Work experience",
        "fields": ("title", "organisation", "contact_person", "start_date",
                   "end_date", "description"),
        "required": "title",
        "dates": ("start_date", "end_date"),
        "prefix": "exp_",
    },
    "projects": {
        "table": "student_project",
        "key": "project_id",
        "label": "Project",
        "fields": ("project_name", "role", "technologies", "project_url",
                   "description"),
        "required": "project_name",
        "dates": (),
        "prefix": "proj_",
    },
    "certifications": {
        "table": "student_certification",
        "key": "certification_id",
        "label": "Certification",
        "fields": ("certification_name", "issuing_organisation", "issue_date",
                   "credential_id", "credential_url", "description"),
        "required": "certification_name",
        "dates": ("issue_date",),
        "prefix": "cert_",
    },
}

# The fields that identify a record, used to notice that the CV repeats one the
# student already typed. A duplicate is skipped, never merged, so a hand-entered
# record is never overwritten by an extracted copy of itself.
DUPLICATE_KEYS = {
    "education": ("institution", "qualification"),
    "experience": ("title", "organisation"),
    "projects": ("project_name",),
    "certifications": ("certification_name",),
}


# A CV often says "Git" or "NLP" where the taxonomy says "Git & GitHub" or
# "Natural Language Processing", so each of those skills also answers to the
# short form. Tokens shorter than three letters are left out on purpose: they
# match too much ordinary prose.
SKILL_ALIASES = {
    10: ("git", "github"),
    24: ("html", "css", "html5", "css3"),
    27: ("nodejs", "node.js"),
    34: ("excel", "microsoft excel", "ms excel"),
    36: ("statistics", "statistical analysis"),
    41: ("nlp",),
    70: ("microsoft office", "ms office", "powerpoint"),
    76: ("html", "html5"),
    77: ("css", "css3"),
    84: ("nlp",),
    87: ("github",),
}

# The seed skill list keeps a few near-duplicates ("HTML" next to "HTML &
# CSS"); a CV that matches the pair should not also produce the single ones.
SKIP_IF_FOUND = {76: (24,), 77: (24,), 87: (10,), 84: (41,)}

PROGRAMME_HINTS = (
    ("Artificial Intelligence", r"artificial intelligence"),
    ("Data Science", r"data science|data analytics"),
    ("Cyber Security", r"cyber\s?security|information security"),
    ("Computer Networking", r"computer networking|networking"),
    ("Multimedia / Interactive Media", r"multimedia|interactive media"),
    ("Database Management", r"database management"),
    ("Information Systems", r"information systems?"),
    ("Software Engineering", r"software engineering"),
    ("Computer Science", r"computer science|computer sciences"),
)

SECTION_HEADINGS = {
    "education": {
        "education", "educational background", "academic background",
        "academic qualification", "qualifications", "education background",
        "academic qualifications",
    },
    "experience": {
        "experience", "work experience", "working experience", "internship",
        "internships", "employment history", "professional experience",
        "work history", "industrial training",
    },
    "projects": {
        "projects", "project", "academic projects", "personal projects",
        "university projects", "selected projects",
    },
    "certifications": {
        "certifications", "certification", "certificates", "licenses",
        "professional certifications", "courses and certifications",
    },
}

OTHER_STOPS = {
    "skills", "technical skills", "soft skills", "languages", "references",
    "interests", "achievements", "awards", "co-curricular", "activities",
    "summary", "profile", "professional summary", "career objective",
    "objective", "relevant knowledge", "publications", "volunteer",
    "volunteering", "additional information", "personal details",
    "personal information", "contact", "contact details",
}

DATE_RE = re.compile(
    r"(?:(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s*)?"
    r"((?:19|20)\d{2})",
    re.IGNORECASE,
)
MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}

INSTITUTION_RE = re.compile(
    r"universiti|university|college|polytechnic|institute|academy|sekolah",
    re.IGNORECASE,
)
QUALIFICATION_RE = re.compile(
    r"bachelor|degree|diploma|foundation|matriculation|\bspm\b|\bstpm\b|"
    r"master|doctor|phd",
    re.IGNORECASE,
)

MAX_TEXT = 1200
MAX_ROW = 200

# The widest value each text column actually holds. The forms used to accept up
# to MAX_ROW characters while the database rejected anything wider with
# "value too long for type character varying(...)", which aborted the whole
# save and reached the student as an HTTP 500 - most often when a long line
# read from a CV filled a 100-character column. Text is trimmed to the column
# instead, so what is stored is always what fits.
COLUMN_LIMITS = {
    # student / user_profile
    "full_name": 100, "matric_no": 20, "programme": 50, "phone": 20,
    "location": 120, "headline": 120, "portfolio_url": 255,
    # education
    "institution": 150, "qualification": 100, "field_of_study": 150,
    # work experience
    "title": 100, "organisation": 100, "contact_person": 120,
    # projects
    "project_name": 150, "role": 100, "project_url": 255,
    # certifications
    "certification_name": 150, "issuing_organisation": 150,
    "credential_id": 100, "credential_url": 255,
    # skill
    "skill_name": 80,
}

# How many names one free-text skills field may add at a time.
MAX_SKILLS_PER_SAVE = 20


def clip(column, value):
    """Trimmed text cut to the width of the column it is written to."""
    return (value or "").strip()[:COLUMN_LIMITS.get(column, MAX_ROW)]


# ===================================================================
#  Small helpers
# ===================================================================
def as_date(value):
    """A form date (YYYY-MM-DD), or a bare year, as a date; else None.

    Education uses a year-only input, so "2021" is stored as 1 January
    2021 and shown back as the year.
    """
    raw = (value or "").strip()
    try:
        return datetime.strptime(raw, "%Y-%m-%d").date()
    except ValueError:
        pass
    if raw.isdigit() and len(raw) == 4:
        year = int(raw)
        if 1900 <= year <= 2100:
            return date(year, 1, 1)
    return None


def as_cgpa(value):
    """A CGPA from the form, or None when it is empty or out of range."""
    try:
        number = float((value or "").strip())
    except ValueError:
        return None
    return round(number, 2) if 0 <= number <= 4 else None


def as_tuah_score(value):
    """A non-negative student-reported TUAH score, or None when empty/invalid."""
    if value is None or not str(value).strip():
        return None
    try:
        number = float(str(value).strip())
    except (TypeError, ValueError):
        return None
    return round(number, 2) if math.isfinite(number) and 0 <= number <= 100000 else None


def as_money(value):
    try:
        number = float((value or "").strip())
    except ValueError:
        return None
    return round(number, 2) if number >= 0 else None


def text(value, limit=MAX_ROW):
    """Trimmed form text, cut to a sensible length."""
    return (value or "").strip()[:limit]


def profile_values(student, preference):
    """The profile form filled from the database."""
    row = student["row"]
    pref = preference or {}

    def number(value):
        return "" if value is None else "%.2f" % float(value)

    return {
        "full_name": row["full_name"] or "",
        "matric_no": row["matric_no"] or "",
        "programme": row["programme"] or "",
        "cgpa": number(row["cgpa"]),
        "tuah_score": number(row.get("tuah_score")),
        "phone": row["phone"] or "",
        "pref_location": pref.get("pref_location") or "",
        "pref_industry": pref.get("pref_industry") or "",
        "pref_duration_months": pref.get("pref_duration_months") or "",
        "pref_duration_weeks": pref.get("pref_duration_weeks") or "",
        "min_allowance": number(pref.get("min_allowance")),
    }


# Import-time skill-taxonomy cache. The skill table is fetched once at import
# time and reused across every request, so the forms no longer open a pooled
# connection per page load. The cache is read-only after import and shared by
# all worker processes. Mirrors matching.py's `_cache_lock`.
import threading
_cache_lock = threading.Lock()

_SKILL_ROWS = None



def _load_skill_taxonomy():
    """Fetch the skill table once; reused on every call after the first."""
    global _SKILL_ROWS
    if _SKILL_ROWS is not None:
        return _SKILL_ROWS
    with _cache_lock:
        if _SKILL_ROWS is not None:
            return _SKILL_ROWS
        _SKILL_ROWS = query("SELECT skill_id, skill_name, category FROM skill "
                            "ORDER BY category, skill_name")
    return _SKILL_ROWS



def skill_taxonomy():
    rows = _load_skill_taxonomy()
    groups = {}
    for row in rows:
        groups.setdefault(row["category"], []).append(row)

    ordered = []
    for code in options.SKILL_CATEGORIES:
        if code in groups:
            ordered.append((options.SKILL_CATEGORIES[code], groups.pop(code)))
    for code in sorted(groups):
        ordered.append((code, groups[code]))
    return ordered


def skill_maps():
    """skill_id -> name, and lower-case name -> skill_id.

    Read from the shared taxonomy cache instead of querying the skill table
    again, so the CV review page does not pay two extra round trips.
    """
    rows = _load_skill_taxonomy()
    return {r["skill_id"]: r["skill_name"] for r in rows}, {
        r["skill_name"].strip().lower(): r["skill_id"] for r in rows
    }


def split_skill_names(raw, limit=MAX_SKILLS_PER_SAVE):
    """The skill names in a free-text field, one per comma or semicolon.

    A name is trimmed to the width of the skill table's own column and a repeat
    is dropped, so "Python, python" adds one skill rather than two.
    """
    names = []

    for part in re.split(r"[,;\n]+", raw or ""):
        name = " ".join(part.split())[:COLUMN_LIMITS["skill_name"]]
        if name and name.lower() not in [seen.lower() for seen in names]:
            names.append(name)
        if len(names) >= limit:
            break

    return names


def find_skills(cur, names):
    """(ids already in the taxonomy, the names it does not have yet).

    Matching ignores case and surrounding spaces, so a skill added as "Git"
    answers to "git" and is never stored twice.
    """
    if not names:
        return [], []

    cur.execute("SELECT skill_id, skill_name FROM skill")
    by_name = {row["skill_name"].strip().lower(): row["skill_id"]
               for row in cur.fetchall()}

    ids, unknown = [], []

    for name in names:
        skill_id = by_name.get(name.strip().lower())
        if skill_id:
            if skill_id not in ids:
                ids.append(skill_id)
        elif name not in unknown:
            unknown.append(name)

    return ids, unknown


def create_skills(cur, names):
    """Store skill names the taxonomy does not have yet.

    A student may have a skill the LI-Match AI list has never heard of; it is
    kept as a normal skill row under the "OTHER" category, so it is shown,
    counted and scored like every other skill instead of being dropped.
    Returns (skill_ids, created_anything).
    """
    ids, created = [], False

    for name in names:
        # DO UPDATE rather than DO NOTHING so the statement always returns the
        # row: a name another request inserted a moment earlier still has an id.
        cur.execute(
            """
            INSERT INTO skill (skill_name, category)
            VALUES (%s, 'OTHER')
            ON CONFLICT (skill_name) DO UPDATE SET skill_name=EXCLUDED.skill_name
            RETURNING skill_id, (xmax = 0) AS inserted
            """,
            (name,),
        )
        row = cur.fetchone()
        if row:
            if row["skill_id"] not in ids:
                ids.append(row["skill_id"])
            created = created or bool(row["inserted"])

    return ids, created


def forget_skill_caches():
    """Drop the per-process skill caches after the taxonomy has grown.

    One is kept here, one in matching.py and one in skillmatch.py; a new skill
    is invisible to each of them until it is emptied, which would make the
    skill look unsaved straight after it was added.
    """
    global _SKILL_ROWS

    with _cache_lock:
        _SKILL_ROWS = None

    try:
        import skillmatch
        skillmatch.clear_cache()
    except Exception:  # the matcher is optional; never break a save for it
        log.warning("could not clear the skill matcher cache", exc_info=True)

    try:
        import matching
        matching.clear_skill_cache()
    except Exception:
        log.warning("could not clear the matching cache", exc_info=True)


def load_student(student_id):
    """One student and everything Module 1 edits about them."""
    row = query("SELECT * FROM student WHERE student_id=%s",
                (student_id,), one=True)
    if not row:
        return None

    return {
        "row": row,
        "education": query(
            "SELECT * FROM student_education WHERE student_id=%s "
            "ORDER BY (start_date IS NULL), start_date DESC, education_id",
            (student_id,),
        ),
        "experience": query(
            "SELECT * FROM student_experience WHERE student_id=%s "
            "ORDER BY (start_date IS NULL), start_date DESC, experience_id",
            (student_id,),
        ),
        "projects": query(
            "SELECT * FROM student_project WHERE student_id=%s "
            "ORDER BY project_id",
            (student_id,),
        ),
        "certifications": query(
            "SELECT * FROM student_certification WHERE student_id=%s "
            "ORDER BY (issue_date IS NULL), issue_date DESC, certification_id",
            (student_id,),
        ),
        "skills": query(
            "SELECT ss.skill_id, ss.proficiency, ss.is_confirmed, ss.source, "
            "       sk.skill_name, sk.category "
            "FROM student_skill ss JOIN skill sk USING (skill_id) "
            "WHERE ss.student_id=%s ORDER BY sk.category, sk.skill_name",
            (student_id,),
        ),
        "preference": query(
            "SELECT * FROM li_preference WHERE student_id=%s",
            (student_id,), one=True,
        ),
        "cvs": query(
            """
            SELECT c.cv_id, c.file_path, c.file_type, c.parse_status,
                   c.is_active, c.uploaded_at, e.review_status
            FROM student_cv c
            LEFT JOIN LATERAL (
                SELECT review_status FROM cv_extraction x
                WHERE x.cv_id = c.cv_id
                ORDER BY extraction_id DESC LIMIT 1
            ) e ON TRUE
            WHERE c.student_id=%s
            ORDER BY c.uploaded_at DESC
            """,
            (student_id,),
        ),
    }


def student_required(view):
    """Signed in through login.py and holding a student record."""
    @wraps(view)
    def wrapper(*args, **kwargs):
        me = person(session.get("user_id"))

        if not me:
            session.clear()
            return redirect(url_for("login.login"))

        if me["role"] != "student" or not me["student_id"]:
            abort(403)

        student = load_student(me["student_id"])

        if not student:
            abort(403)

        g.me = me
        g.student = student["row"]
        g.unread = query(
            "SELECT count(*) AS n FROM notification "
            "WHERE user_id=%s AND NOT is_read",
            (me["user_id"],), one=True,
        )["n"]
        return view(*args, student=student, **kwargs)

    return wrapper


@bp.context_processor
def inject_student():
    """The workspace layout shows the signed-in student and the unread badge."""
    student = getattr(g, "student", None)
    if not student:
        return {}
    return {"student": student, "unread": getattr(g, "unread", 0)}


def own_cv(student_id, cv_id):
    return query(
        "SELECT * FROM student_cv WHERE cv_id=%s AND student_id=%s",
        (cv_id, student_id), one=True,
    )


def form_rows(form, prefix, fields):
    """Repeatable form rows: same name many times, read with getlist()."""
    columns = {field: form.getlist(prefix + field) for field in fields}
    count = max((len(values) for values in columns.values()), default=0)
    rows = []

    for index in range(count):
        row = {
            field: text(columns[field][index] if index < len(columns[field]) else "")
            for field in fields
        }
        if any(row.values()):
            rows.append(row)

    return rows


# ===================================================================
#  Profile
# ===================================================================
# ===================================================================
#  Overview dashboard
# ===================================================================
def completion(student):
    """Profile completion, counted from what is actually in the database."""
    row = student["row"]
    pref = student["preference"] or {}
    items = [
        ("Full name", bool(row["full_name"])),
        ("Matric number", bool(row["matric_no"])),
        ("Programme", bool(row["programme"])),
        ("CGPA", row["cgpa"] is not None),
        ("Phone number", bool(row["phone"])),
        ("Skills", bool(student["skills"])),
        ("Education", bool(student["education"])),
        ("TUAH Index", row.get("tuah_score") is not None),
        ("Work experience", bool(student["experience"])),
        ("Projects", bool(student["projects"])),
        ("Preferred location", bool(pref.get("pref_location"))),
        ("Preferred industry", bool(pref.get("pref_industry"))),
        ("Minimum allowance", pref.get("min_allowance") is not None),
    ]
    done = sum(1 for _, filled in items if filled)
    return {
        "checklist": items,
        "done": done,
        "total": len(items),
        "percent": round(done * 100 / len(items)) if items else 0,
    }


def matching_completeness(student):
    """The six essential items the matching engine penalises, from a loaded profile.

    profile_completion.check() reads the flat dict matching.load_students()
    builds. Module 1 keeps the same values under "row", so they are lifted into
    that shape here instead of duplicating the rules.
    """
    row = student["row"]
    return profile_completion.check({
        "cgpa_value": row["cgpa"],
        "programme": row["programme"],
        "phone": row["phone"],
        "tuah_score": row.get("tuah_score"),
        "skills": student["skills"],
        "education": student["education"],
    })


def latest_cv(student):
    """The CV the profile currently uses, or the most recent upload."""
    cvs = student["cvs"] or []
    active = [cv for cv in cvs if cv["is_active"]]
    return (active or cvs or [None])[0]


def next_profile_step(student, latest):
    """One clear action that will improve this student's profile the most."""
    row = student["row"]
    missing = matching_completeness(student)["missing"]

    if not student["cvs"]:
        return {
            "title": "Upload your first CV",
            "text": "A CV fills in your skills, education and experience automatically.",
            "label": "Upload a CV",
            "url": url_for("module1.cv"),
            "guide": "Upload a PDF or DOCX of your CV. The system reads it and proposes your skills, education and experience.",
        }
    if latest and latest["review_status"] and latest["review_status"] != "confirmed":
        return {
            "title": "Confirm the details read from your CV",
            "text": "Check each value before it becomes part of your profile.",
            "label": "Review CV",
            "url": url_for("module1.cv_review", cv_id=latest["cv_id"]),
            "guide": "Read each value and confirm the ones that look right. Fix the ones that do not before they go into your profile.",
        }
    if missing:
        return {
            "title": "Complete the details that lower your match",
            "text": "Add: " + ", ".join(missing) + ".",
            "label": "Edit profile",
            "url": url_for("module1.profile"),
            "guide": "Open your profile and fill in the missing details. Your match score goes up once these essentials are saved.",
        }
    if row.get("tuah_score") is None:
        return {
            "title": "Report your TUAH Index",
            "text": "Your TUAH band adds up to 20 points to each match.",
            "label": "Add TUAH",
            "url": url_for("module1.profile") + "#tuah",
            "guide": "Add the TUAH score you calculated outside LI-Match. It is self-reported and helps raise your match score.",
        }
    if not student["skills"]:
        return {
            "title": "Add your skills",
            "text": "Skills are the largest part of the match score.",
            "label": "Add skills",
            "url": url_for("module1.profile") + "#skills",
            "guide": "Pick the skills you have from the list, or type one by hand. Skills are the biggest part of each match score.",
        }
    return {
        "title": "Your profile is ready",
        "text": "Browse internships and apply to the ones that fit you.",
        "label": "Browse vacancies",
        "url": url_for("module3.vacancies"),
        "guide": "Your profile is ready. Open vacancies, shortlist the ones that fit, and apply to the best match.",
    }


@bp.route("/student/")
@student_required
def dashboard(student):
    """Everything Module 1 knows about this student, from the database only."""
    skills = student["skills"] or []
    cvs = student["cvs"] or []
    latest = latest_cv(student)

    categories = sorted({row["category"] for row in skills})

    return render_template(
        "module1/dashboard.html",
        s=student,
        active_tab="overview",
        completion=completion(student),
        completeness=matching_completeness(student),
        latest_cv=latest,
        cv_count=len(cvs),
        parsed_count=sum(1 for cv in cvs if cv["parse_status"] == "parsed"),
        confirmed_count=sum(1 for cv in cvs if cv["review_status"] == "confirmed"),
        pending_review=sum(
            1 for cv in cvs
            if cv["review_status"] and cv["review_status"] != "confirmed"
        ),
        next_step=next_profile_step(student, latest),
        skill_count=len(skills),
        skill_categories=[
            (options.SKILL_CATEGORIES.get(code, code),
             sum(1 for row in skills if row["category"] == code))
            for code in categories
        ],
        education_count=len(student["education"] or []),
        experience_count=len(student["experience"] or []),
        project_count=len(student["projects"] or []),
        certification_count=len(student["certifications"] or []),
        status_labels=PROFILE_STATUS,
        extraction_engine="spaCy + rules" if spacy_nlp() else "rules only",
        spacy_available=bool(spacy_nlp()),
        levels=PROFICIENCIES,
        qual=qualification.of_student(student["row"]["student_id"],
                                      student["row"]["programme"]),
    )

PLACEMENT_STAGES = (
    ("none", "Not Yet Placed"),
    ("progress", "Application in Progress"),
    ("interview", "Interview Scheduled"),
    ("received", "Offer Received"),
    ("accepted", "Offer Accepted"),
    ("confirmed", "Placement Confirmed"),
)

def placement_status(student_id):
    """The one placement stage this student is at, read from the records.

    The stage is not stored a second time: it is the furthest of the
    events that already exist, so removing the separate Placement page
    cannot lose a placement. Applications, interviews, offers and
    placements are only read here.
    """
    confirmed = query(
        """SELECT p.placement_status AS stage, p.start_date, p.end_date,
                  v.title, c.company_name
           FROM placement p
           JOIN offer o ON o.offer_id = p.offer_id
           JOIN application a ON a.application_id = o.application_id
           JOIN vacancy v ON v.vacancy_id = a.vacancy_id
           JOIN company c ON c.company_id = v.company_id
           WHERE a.student_id=%s
           ORDER BY p.placement_id DESC LIMIT 1""",
        (student_id,), one=True)

    if confirmed:
        return {**dict(confirmed), "key": "confirmed",
                "label": "Placement Confirmed",
                "detail": "%s at %s" % (confirmed["title"],
                                        confirmed["company_name"])}

    accepted = query(
        """SELECT v.title, c.company_name, o.start_date, o.end_date
           FROM offer o
           JOIN application a ON a.application_id = o.application_id
           JOIN vacancy v ON v.vacancy_id = a.vacancy_id
           JOIN company c ON c.company_id = v.company_id
           WHERE a.student_id=%s AND o.offer_status='accepted'
           ORDER BY o.responded_at DESC NULLS LAST LIMIT 1""",
        (student_id,), one=True)

    if accepted:
        return {**dict(accepted), "key": "accepted",
                "label": "Offer Accepted",
                "detail": "%s at %s" % (accepted["title"],
                                        accepted["company_name"])}

    pending = query(
        """SELECT v.title, c.company_name, o.expiry_date
           FROM offer o
           JOIN application a ON a.application_id = o.application_id
           JOIN vacancy v ON v.vacancy_id = a.vacancy_id
           JOIN company c ON c.company_id = v.company_id
           WHERE a.student_id=%s AND o.offer_status='pending'
           ORDER BY o.issued_at DESC LIMIT 1""",
        (student_id,), one=True)

    if pending:
        return {**dict(pending), "key": "received",
                "label": "Offer Received",
                "detail": "%s at %s" % (pending["title"],
                                        pending["company_name"])}

    booked = query(
        """SELECT v.title, c.company_name, i.scheduled_at
           FROM interview i
           JOIN application a ON a.application_id = i.application_id
           JOIN vacancy v ON v.vacancy_id = a.vacancy_id
           JOIN company c ON c.company_id = v.company_id
           WHERE a.student_id=%s AND i.interview_status='scheduled'
             AND i.scheduled_at >= now()
           ORDER BY i.scheduled_at LIMIT 1""",
        (student_id,), one=True)

    if booked:
        return {**dict(booked), "key": "interview",
                "label": "Interview Scheduled",
                "detail": "%s at %s" % (booked["title"],
                                        booked["company_name"])}

    applied = query(
        "SELECT COUNT(*) AS n FROM application WHERE student_id=%s",
        (student_id,), one=True)

    if applied and applied["n"]:
        return {"key": "progress", "label": "Application in Progress",
                "detail": "%d application%s so far"
                % (applied["n"], "" if applied["n"] == 1 else "s")}

    return {"key": "none", "label": "Not Yet Placed",
            "detail": "Apply to a vacancy to start"}


def profile_page(student, values, error=None, saved=False):
    # Offers the employer sent this student, newest first, so the profile
    # shows the same placement record the application page does.
    offers = query(
        """
        SELECT o.offer_id, o.start_date, o.end_date, o.allowance, o.expiry_date,
               o.offer_status, v.title AS vacancy_title, c.company_name
        FROM offer o
        JOIN application a ON a.application_id = o.application_id
        JOIN vacancy v ON v.vacancy_id = a.vacancy_id
        JOIN company c ON c.company_id = v.company_id
        WHERE a.student_id=%s
        ORDER BY o.issued_at DESC
        """,
        (student["row"]["student_id"],),
    )

    return render_template(
        "module1/profile.html",
        s=student,
        offers=offers,
        placement=placement_status(student["row"]["student_id"]),
        v=values,
        error=error,
        saved=saved,
        taxonomy=skill_taxonomy(),
        saved_skills=student["skills"],
        categories=options.SKILL_CATEGORIES,
        levels=PROFICIENCIES,
        programme_groups=options.programme_groups(),
        locations=options.LOCATIONS,
        industries=options.INDUSTRIES,
        weeks=options.WEEKS,
        status_labels=PROFILE_STATUS,
        qualification_levels=qualification.LEVELS,
        options_known_programme=options.is_programme(values.get("programme") or ""),
    )


@bp.route("/student/profile", methods=["GET", "POST"])
@student_required
def profile(student):
    row = student["row"]
    error = None

    if request.method == "POST":
        form = request.form
        values = {
            "full_name": clip("full_name", form.get("full_name")),
            "matric_no": clip("matric_no", form.get("matric_no")),
            "programme": clip("programme", form.get("programme")),
            "cgpa": text(form.get("cgpa"), 10),
            "tuah_score": text(form.get("tuah_score"), 16),
            "phone": clip("phone", form.get("phone")),
            "pref_location": clip("location", form.get("pref_location")),
            "pref_industry": text(form.get("pref_industry"), 80),
            "pref_duration_months": text(form.get("pref_duration_months"), 4),
            "pref_duration_weeks": text(form.get("pref_duration_weeks"), 4),
            "min_allowance": text(form.get("min_allowance"), 12),
        }
        cgpa = as_cgpa(values["cgpa"])
        tuah_score = as_tuah_score(values["tuah_score"])
        allowance = as_money(values["min_allowance"])
        duration_weeks = values["pref_duration_weeks"]
        duration_weeks = (int(duration_weeks)
                          if duration_weeks.isdigit()
                          and 1 <= int(duration_weeks) <= options.MAX_WEEKS
                          else None)
        duration = (max(1, round(duration_weeks / 4.345))
                    if duration_weeks else None)

        # The same rules the form's pattern attributes show, applied again
        # here: a request posted straight to the route is checked too.
        name_problem = validation.name_error(values["full_name"])
        matric_problem = validation.matric_error(values["matric_no"])
        phone_problem = validation.phone_error(values["phone"])

        values["matric_no"] = validation.normalise_matric(values["matric_no"])
        values["phone"] = validation.normalise_phone(values["phone"]) or ""

        if name_problem:
            error = name_problem
        elif matric_problem:
            error = matric_problem
        elif phone_problem:
            error = phone_problem
        elif not values["full_name"]:

            error = "Enter your full name."
        elif not values["matric_no"]:
            error = "Enter your matric number."
        elif values["programme"] and not options.is_programme(values["programme"]):
            error = "Choose one of the listed programmes."
        elif values["cgpa"] and cgpa is None:
            error = "The CGPA must be a number between 0.00 and 4.00."
        elif values["tuah_score"] and tuah_score is None:
            error = "Enter a valid non-negative TUAH Index score, or leave it empty."
        elif values["min_allowance"] and allowance is None:
            error = "The minimum allowance must be a number, or left empty."
        elif values["pref_location"] and values["pref_location"] not in options.LOCATIONS:
            error = "Choose one of the listed locations."
        elif values["pref_industry"] and values["pref_industry"] not in options.INDUSTRIES:
            error = "Choose one of the listed industries."
        else:
            try:
                with connection() as conn, conn.cursor() as cur:
                    cur.execute(
                        """
                        UPDATE student
                        SET full_name=%s, matric_no=%s, programme=%s,
                            cgpa=%s, tuah_score=%s, phone=%s
                        WHERE student_id=%s
                        """,
                        (values["full_name"], values["matric_no"],
                         values["programme"] or None, cgpa, tuah_score,
                         values["phone"] or None,
                         row["student_id"]),
                    )
                    if row.get("committee_id") is None or row.get("committee_assignment_source") == "automatic":
                        committee_id = committee_assignment.find_committee_id(
                            cur, values["programme"]
                        )
                        if committee_id != row.get("committee_id"):
                            cur.execute(
                                """
                                UPDATE student
                                SET committee_id=%s, committee_assignment_source=%s
                                WHERE student_id=%s
                                  AND (committee_id IS NULL OR committee_assignment_source='automatic')
                                RETURNING user_id
                                """,
                                (committee_id,
                                 "automatic" if committee_id is not None else None,
                                 row["student_id"]),
                            )
                            assigned = cur.fetchone()
                            if assigned:
                                committee_assignment.sync_student_placements(
                                    cur, row["student_id"], committee_id
                                )
                                message = (
                                    "You were automatically assigned to your programme's committee group."
                                    if committee_id is not None else
                                    "Your previous automatic committee assignment was cleared because your programme has no unique mapped committee account."
                                )
                                cur.execute(
                                    "INSERT INTO notification (user_id, application_id, message) "
                                    "VALUES (%s, NULL, %s)",
                                    (assigned["user_id"], message),
                                )

                    cur.execute(
                        """
                        INSERT INTO li_preference
                            (student_id, pref_location, pref_industry,
                             pref_duration_months, pref_duration_weeks,
                             min_allowance)
                        VALUES (%s, %s, %s, %s, %s, %s)
                        ON CONFLICT (student_id) DO UPDATE SET
                            pref_location=EXCLUDED.pref_location,
                            pref_industry=EXCLUDED.pref_industry,
                            pref_duration_months=EXCLUDED.pref_duration_months,
                            pref_duration_weeks=EXCLUDED.pref_duration_weeks,
                            min_allowance=EXCLUDED.min_allowance
                        """,
                        (row["student_id"], values["pref_location"] or None,
                         values["pref_industry"] or None, duration,
                         duration_weeks, allowance),
                    )
                    # Keep the shared profile card's phone in step with the
                    # one on the student record.
                    cur.execute(
                        """
                        INSERT INTO user_profile (user_id, phone)
                        VALUES (%s, %s)
                        ON CONFLICT (user_id) DO UPDATE SET
                            phone=EXCLUDED.phone, updated_at=now()
                        """,
                        (row["user_id"], values["phone"] or None),
                    )
                    # A student who fills in the profile is ready for the
                    # committee member to check it. Editing a profile that was
                    # already confirmed sends it back for review.
                    mark_profile_changed(cur, row["student_id"])
            except IntegrityError:
                error = ("That matric number is already used by another "
                         "student. Check it and try again.")
            else:
                forget_person(g.me["user_id"])
                flash("Your profile has been saved.", "success")
                return redirect(url_for("module1.profile", saved=1))
    else:
        values = profile_values(student, student["preference"])

    return profile_page(
        student, values, error=error, saved=request.args.get("saved") == "1"
    )


@bp.route("/student/profile/skills", methods=["POST"])
@student_required
def profile_skills(student):
    """Save the level of each skill already on the profile.

    Only the skills the page listed are touched (plus any ticked for
    removal). A skill added by the CV review, the administrator or the Add
    skills form is never deleted from here.
    """
    student_id = student["row"]["student_id"]
    saved = 0

    with connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT skill_id FROM student_skill WHERE student_id=%s",
                    (student_id,))
        known = [row["skill_id"] for row in cur.fetchall()]

        for skill_id in known:
            if request.form.get("remove_%d" % skill_id):
                cur.execute(
                    "DELETE FROM student_skill WHERE student_id=%s AND skill_id=%s",
                    (student_id, skill_id),
                )
                continue

            level = request.form.get("skill_%d" % skill_id)
            if level in PROFICIENCIES:
                cur.execute(
                    "UPDATE student_skill SET proficiency=%s "
                    "WHERE student_id=%s AND skill_id=%s",
                    (level, student_id, skill_id),
                )
                saved += 1

            mark_profile_changed(cur, student_id)

    flash("%d skill%s saved." % (saved, "" if saved == 1 else "s"), "success")
    return redirect(url_for("module1.profile") + "#skills")


@bp.route("/student/profile/skills/add", methods=["POST"])
@student_required
def add_skills(student):
    """Add one or more skills in one operation.

    Skills can be picked from the list and typed by hand in the same save. A
    typed name the list does not have yet is added to it, so a custom skill is
    stored instead of being silently ignored. A skill already on the profile
    only has its level changed, so adding a batch never removes an earlier one.
    """
    valid = {row["skill_id"] for _, rows in skill_taxonomy() for row in rows}
    level = request.form.get("proficiency")
    if level not in PROFICIENCIES:
        level = "basic"

    chosen = []
    for raw in request.form.getlist("skill_id"):
        if raw.isdigit() and int(raw) in valid and int(raw) not in chosen:
            chosen.append(int(raw))

    typed = split_skill_names(request.form.get("new_skills"))

    if not chosen and not typed:
        flash("Choose a skill, or type one, to add.", "error")
        return redirect(url_for("module1.profile") + "#skills")

    created = False

    with connection() as conn, conn.cursor() as cur:
        if typed:
            known, unknown = find_skills(cur, typed)
            for skill_id in known:
                if skill_id not in chosen:
                    chosen.append(skill_id)
            if unknown:
                new_ids, created = create_skills(cur, unknown)
                for skill_id in new_ids:
                    if skill_id not in chosen:
                        chosen.append(skill_id)

        for skill_id in chosen:
            cur.execute(
                """
                INSERT INTO student_skill
                    (student_id, skill_id, proficiency, source, is_confirmed)
                VALUES (%s, %s, %s, 'manual', TRUE)
                ON CONFLICT (student_id, skill_id)
                DO UPDATE SET proficiency=EXCLUDED.proficiency, is_confirmed=TRUE
                """,
                (student["row"]["student_id"], skill_id, level),
            )
        mark_profile_changed(cur, student["row"]["student_id"])

    if created:
        forget_skill_caches()

    flash("%d skill%s saved." % (len(chosen), "" if len(chosen) == 1 else "s"),
          "success")
    return redirect(url_for("module1.profile") + "#skills")


@bp.route("/student/profile/<kind>/add", methods=["POST"])
@student_required
def add_entry(student, kind):
    spec = ENTRY_SPECS.get(kind)

    if not spec:
        abort(404)

    values = {field: text(request.form.get(field)) for field in spec["fields"]}
    values["description"] = text(request.form.get("description"), MAX_TEXT)

    if kind == "education" and values.get("qualification_level") not in qualification.LEVELS:
        # An unstated level is read from the qualification text; when that says
        # nothing either the record keeps its level unset, and the student can
        # pick it on the education card instead of retyping the record.
        values["qualification_level"] = qualification.from_text(values.get("qualification"))

    if not values[spec["required"]]:
        flash("Add the %s first." % spec["required"].replace("_", " "), "error")
        return redirect(url_for("module1.profile") + "#" + kind)

    columns = list(spec["fields"])
    params = [student["row"]["student_id"]]

    for field in columns:
        value = clip(field, values[field])
        params.append(as_date(value) if field in spec["dates"] else
                      (value or None))

    placeholders = ", ".join(["%s"] * len(columns))
    names = ", ".join(columns)

    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            "INSERT INTO %s (student_id, %s, source, is_confirmed) "
            "VALUES (%%s, %s, 'manual', TRUE)" % (spec["table"], names, placeholders),
            params,
        )
        mark_profile_changed(cur, student["row"]["student_id"])

    flash("%s added." % spec["label"], "success")
    return redirect(url_for("module1.profile") + "#" + kind)


@bp.route("/student/profile/education/<int:education_id>/level", methods=["POST"])
@student_required
def set_education_level(student, education_id):
    """Set the Diploma/Degree level of one education record.

    The level decides which vacancies the student is eligible for, so it is
    editable on its own instead of requiring the record to be deleted and
    typed again.
    """
    level = (request.form.get("qualification_level") or "").strip()

    if level not in qualification.LEVELS:
        flash("Choose Diploma or Degree.", "error")
        return redirect(url_for("module1.profile") + "#education")

    query(
        "UPDATE student_education SET qualification_level=%s::qualification_level_t "
        "WHERE education_id=%s AND student_id=%s",
        (level, education_id, student["row"]["student_id"]),
    )
    query(PROFILE_REVIEW_SQL, (student["row"]["student_id"],))
    flash("Qualification level saved.", "success")
    return redirect(url_for("module1.profile") + "#education")


@bp.route("/student/profile/<kind>/<int:entry_id>/delete", methods=["POST"])
@student_required
def delete_entry(student, kind, entry_id):
    spec = ENTRY_SPECS.get(kind)

    if not spec:
        abort(404)

    removed = query(
        "DELETE FROM %s WHERE %s=%%s AND student_id=%%s RETURNING 1"
        % (spec["table"], spec["key"]),
        (entry_id, student["row"]["student_id"]),
        one=True,
    )
    if not removed:
        # A stale tab or an address typed by hand asked for a record that is
        # not this student's (or is already gone). Saying "removed" would be
        # a lie, so the page says what happened.
        flash("That %s record is no longer there." % spec["label"].lower(), "error")
        return redirect(url_for("module1.profile") + "#" + kind)
    query(PROFILE_REVIEW_SQL, (student["row"]["student_id"],))
    flash("%s removed." % spec["label"], "success")
    return redirect(url_for("module1.profile") + "#" + kind)


@bp.route("/student/profile/<kind>/<int:entry_id>/edit", methods=["POST"])
@student_required
def edit_entry(student, kind, entry_id):
    """Correct one saved record in place.

    Before this, the only way to fix a typo in an education or experience
    record was to remove it and type it again, which lost the CV/manual
    source of the row and any confirmation.
    """
    spec = ENTRY_SPECS.get(kind)

    if not spec:
        abort(404)

    values = {field: text(request.form.get(field)) for field in spec["fields"]}
    values["description"] = text(request.form.get("description"), MAX_TEXT)

    if kind == "education" and values.get("qualification_level") not in qualification.LEVELS:
        values["qualification_level"] = qualification.from_text(values.get("qualification"))

    if not values[spec["required"]]:
        flash("Add the %s first." % spec["required"].replace("_", " "), "error")
        return redirect(url_for("module1.profile") + "#" + kind)

    assignments = ", ".join(
        "%s=%%s::qualification_level_t" % field
        if field == "qualification_level" else "%s=%%s" % field
        for field in spec["fields"]
    )
    params = [as_date(clip(field, values[field])) if field in spec["dates"] else
              (clip(field, values[field]) or None)
              for field in spec["fields"]]
    params.extend([entry_id, student["row"]["student_id"]])

    changed = query(
        "UPDATE %s SET %s WHERE %s=%%s AND student_id=%%s RETURNING 1"
        % (spec["table"], assignments, spec["key"]),
        params,
        one=True,
    )
    if not changed:
        # The record belongs to another student or was removed in another tab.
        # Nothing was written, so the page must not claim it was.
        flash("That %s record is no longer there." % spec["label"].lower(), "error")
        return redirect(url_for("module1.profile") + "#" + kind)
    query(PROFILE_REVIEW_SQL, (student["row"]["student_id"],))
    flash("%s updated." % spec["label"], "success")
    return redirect(url_for("module1.profile") + "#" + kind)


# ===================================================================
#  Profile review and confirmation
# ===================================================================
def profile_gaps(student):
    """What still has to be there before the profile can be confirmed."""
    row = student["row"]
    gaps = []
    if not row["full_name"]:
        gaps.append("full name")
    if not row["matric_no"]:
        gaps.append("matric number")
    if not row["programme"]:
        gaps.append("programme")
    if not student["skills"]:
        gaps.append("at least one skill")
    return gaps


@bp.route("/student/profile/review")
@student_required
def profile_review(student):
    """Everything about the profile in one place, with where each field came
    from, so the student can check it and confirm it as accurate."""
    row = student["row"]
    return render_template(
        "module1/profile_review.html",
        s=student,
        active="review",
        gaps=profile_gaps(student),
        status_labels=PROFILE_STATUS,
        levels=PROFICIENCIES,
        taxonomy=skill_taxonomy(),
        programme_groups=options.programme_groups(),
        confirmed_cv=next((cv for cv in student["cvs"]
                           if cv["review_status"] == "confirmed"), None),
        qual=qualification.of_student(row["student_id"], row["programme"]),
    )


@bp.route("/student/profile/confirm", methods=["POST"])
@student_required
def confirm_profile(student):
    """The student states that the profile is accurate.

    Only the student's own confirmation is recorded here; the committee has
    its own view of the same profile and is not touched.
    """
    gaps = profile_gaps(student)
    if gaps:
        flash("Before confirming, complete your " + ", ".join(gaps) + ".", "error")
        return redirect(url_for("module1.profile_review"))

    query(
        "UPDATE student SET profile_status='confirmed', "
        "profile_confirmed_at=now() WHERE student_id=%s",
        (student["row"]["student_id"],),
    )
    flash("Your profile is confirmed as accurate. Thank you.", "success")
    return redirect(url_for("module1.profile"))


# ===================================================================
#  CV upload and review
# ===================================================================
def json_safe(value):
    """Dates cannot go straight into a JSONB column; send them as ISO text."""
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, dict):
        return {key: json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(item) for item in value]
    return value


def store_extraction(cv_id, data):
    """Save one extraction, so the review page can be reopened later.

    Returns the row that was written, so the caller can render it straight
    away. Re-reading it in the same GET would hit the per-request statement
    memo, which still holds the "no extraction yet" answer from before this
    write - that is what made a first review page look empty.
    """
    query("DELETE FROM cv_extraction WHERE cv_id=%s", (cv_id,))
    return query(
        """
        INSERT INTO cv_extraction
            (cv_id, extracted_name, extracted_cgpa, extracted_skills,
             extracted_experience, review_status)
        VALUES (%s, %s, %s, %s, %s, 'pending_review')
        RETURNING *
        """,
        (
            cv_id,
            clip("full_name", data.get("name")) or None,
            as_cgpa(data.get("cgpa")) if data.get("cgpa") else None,
            Json(json_safe(data.get("skills") or [])),
            Json(json_safe({
                "matric_no": data.get("matric_no") or "",
                "email": data.get("email") or "",
                "phone": data.get("phone") or "",
                "location": data.get("location") or "",
                "programme": data.get("programme") or "",
                "education": data.get("education") or [],
                "experience": data.get("experience") or [],
                "projects": data.get("projects") or [],
                "certifications": data.get("certifications") or [],
            })),
        ),
        one=True,
    )


def extraction_data(extraction, student, me):
    """The review form filled from a stored extraction."""
    blob = extraction["extracted_experience"] or {}

    if isinstance(blob, str):
        try:
            blob = json.loads(blob)
        except ValueError:
            blob = {}

    # Older rows stored {"items": [...]} for experience only.
    if blob.get("items") is not None and not blob.get("experience"):
        blob = {"experience": [{"title": item, "organisation": "",
                                "start_date": None, "end_date": None,
                                "description": ""}
                               for item in blob.get("items") or []]}

    names, ids = skill_maps()
    skills = []
    seen = set()

    for item in extraction["extracted_skills"] or []:
        if isinstance(item, dict):
            skill_id = item.get("skill_id")
            name = item.get("name") or ""
        else:
            name = str(item)
            skill_id = ids.get(name.strip().lower())
        if skill_id and skill_id not in seen:
            seen.add(skill_id)
            skills.append({
                "skill_id": skill_id,
                "name": names.get(skill_id, name),
                "proficiency": item.get("proficiency") if isinstance(item, dict) else None,
                "checked": True,
            })

    def rows(key, fields):
        return [{field: row.get(field) or "" for field in fields}
                for row in (blob.get(key) or [])]

    return {
        "name": extraction["extracted_name"] or student["row"]["full_name"],
        "matric_no": blob.get("matric_no") or student["row"]["matric_no"] or "",
        # Only a listed programme can be shown and re-submitted by the form.
        # A CV wording such as "Bachelor of Computer Science (Hons)" is
        # not one, and carrying it here made the save fail with a message
        # about a field the student never touched.
        "programme": (blob.get("programme")
                      if options.is_programme(blob.get("programme")) else
                      (student["row"]["programme"] or "")) or "",
        "cgpa": ("%.2f" % float(extraction["extracted_cgpa"])
                 if extraction["extracted_cgpa"] is not None else
                 ("" if student["row"]["cgpa"] is None
                  else "%.2f" % float(student["row"]["cgpa"]))),
        "phone": blob.get("phone") or student["row"]["phone"] or "",
        "location": blob.get("location") or (me.get("location") or ""),
        "skills": skills,
        "education": rows("education", ("institution", "qualification",
                                        "field_of_study", "start_date",
                                        "end_date", "description")),
        "experience": rows("experience", ("title", "organisation",
                                          "contact_person", "start_date",
                                          "end_date", "description")),
        "projects": rows("projects", ("project_name", "role", "technologies",
                                      "project_url", "description")),
        "certifications": rows("certifications", ("certification_name",
                                                  "issuing_organisation",
                                                  "issue_date", "description")),
        # Where each personal field came from, so the review page can say so.
        "sources": {
            "name": "cv" if extraction["extracted_name"] else "profile",
            "matric_no": "cv" if blob.get("matric_no") else "profile",
            "programme": "cv" if blob.get("programme") else "profile",
            "cgpa": "cv" if extraction["extracted_cgpa"] is not None else "profile",
            "phone": "cv" if blob.get("phone") else "profile",
                        "location": "cv" if blob.get("location") else "profile",
        },
    }


def empty_review_data(student, me):
    """What the review page shows for a CV whose text could not be read."""
    return {
        "name": student["row"]["full_name"] or "",
        "matric_no": student["row"]["matric_no"] or "",
        "programme": student["row"]["programme"] or "",
        "cgpa": "" if student["row"]["cgpa"] is None else "%.2f" % float(student["row"]["cgpa"]),
        "phone": student["row"]["phone"] or "",
        "location": me.get("location") or "",
        "skills": [{"skill_id": s["skill_id"], "name": s["skill_name"],
                    "checked": True} for s in student["skills"]],
        "education": [], "experience": [], "projects": [], "certifications": [],
        "sources": {"name": "profile", "matric_no": "profile",
                    "programme": "profile", "cgpa": "profile",
                    "phone": "profile", "location": "profile"},
    }


def review_from_form(form, student, me):
    """Read the review form back, so a validation error keeps the edits."""
    names, ids = skill_maps()
    chosen = []
    for raw in form.getlist("skills"):
        if raw.isdigit() and int(raw) in names:
            chosen.append(int(raw))

    # Skills are typed by hand here. A name that is on the LI-Match AI list is
    # used straight away; one that is not is kept as a custom skill and created
    # only when the section is saved, so a rejected form writes nothing.
    custom = []
    for item in split_skill_names(form.get("extra_skills")):
        skill_id = ids.get(item.lower())
        if skill_id:
            if skill_id not in chosen:
                chosen.append(skill_id)
        elif item.lower() not in [name.lower() for name in custom]:
            custom.append(item)

    data = {
        "name": clip("full_name", form.get("name")),
        "matric_no": clip("matric_no", form.get("matric_no")),
        "programme": clip("programme", form.get("programme")),
        "cgpa": text(form.get("cgpa"), 10),
        "phone": clip("phone", form.get("phone")),
        "location": clip("location", form.get("location")),
        "skills": [{
            "skill_id": skill_id,
            "name": names[skill_id],
            "proficiency": (form.get("skill_level_%d" % skill_id)
                            if form.get("skill_level_%d" % skill_id) in PROFICIENCIES
                            else None),
            "checked": True,
        } for skill_id in chosen],
        "custom_skills": custom,
        # Echoed back when the page has to be shown again, so a rejected save
        # never loses the names that were typed.
        "extra_skills": text(form.get("extra_skills"), 400),
        "education": form_rows(form, "edu_", ("institution", "qualification",
                                             "field_of_study", "start_date",
                                             "end_date", "description")),
        "experience": form_rows(form, "exp_", ("title", "organisation",
                                               "contact_person", "start_date",
                                               "end_date", "description")),
        "projects": form_rows(form, "proj_", ("project_name", "role",
                                              "technologies", "project_url",
                                              "description")),
        "certifications": form_rows(form, "cert_", ("certification_name",
                                                    "issuing_organisation",
                                                    "issue_date",
                                                    "description")),
        # The level saved with the education entries this review writes, and
        # the student's level until they choose another one.
        "profile": text(form.get("profile"), 20),
        "sources": {field: "cv" for field in
                    ("name", "matric_no", "programme", "cgpa", "phone", "location")},
    }
    return data


@bp.route("/student/cv", methods=["GET", "POST"], endpoint="cv")
@student_required
def cv_page(student):
    if request.method == "POST":
        student_id = student["row"]["student_id"]
        path, error = module1_store_cv(student_id, request.files.get("cv"))

        if error:
            flash(error, "error")
            return redirect(url_for("module1.cv"))

        full = module1_cv_full_path(path)
        parsed = cvtext.extract(full) if full else None

        with connection() as conn, conn.cursor() as cur:
            # One upload at a time per student, so two requests cannot both
            # leave their CV marked as the active one.
            lock_active_cv(cur, student_id)
            cur.execute("UPDATE student_cv SET is_active=FALSE WHERE student_id=%s",
                        (student_id,))
            cur.execute(
                """
                INSERT INTO student_cv
                    (student_id, file_path, file_type, parsed_text,
                     parse_status, is_active, uploaded_at)
                VALUES (%s, %s, %s, %s, %s, TRUE, now())
                RETURNING cv_id
                """,
                (student_id, path,
                 "DOCX" if path.endswith(".docx") else "PDF",
                 parsed, "parsed" if parsed else "failed"),
            )
            cv_id = cur.fetchone()["cv_id"]

        if parsed:
            store_extraction(cv_id, extract_cv(parsed))
            flash("CV uploaded and read. Check the details below.", "success")
        else:
            flash("CV uploaded, but no readable text was found in it. "
                  "You can still fill in the details by hand.", "notice")

        return redirect(url_for("module1.cv_review", cv_id=cv_id))

    return render_template(
        "module1/cv.html",
        s=student,
        active_tab="cv",
        extraction_engine="spaCy + rules" if spacy_nlp() else "rules only",
        spacy_available=bool(spacy_nlp()),
    )


@bp.route("/student/cv/<int:cv_id>")
@student_required
def cv_file(student, cv_id):
    from db import query

    row = own_cv(student["row"]["student_id"], cv_id)
    if not row:
        abort(404)

    if row["student_id"] != student["row"]["student_id"]:
        abort(403)

    full = module1_cv_full_path(row["file_path"])
    if not full:
        flash("That CV file is no longer stored on the server.", "error")
        return redirect(url_for("module1.cv"))

    return send_file(full, download_name=os.path.basename(row["file_path"]))


@bp.route("/student/cv/<int:cv_id>/review", methods=["GET", "POST"])
@student_required
def cv_review(student, cv_id):
    cv = own_cv(student["row"]["student_id"], cv_id)

    if not cv:
        abort(404)

    error = None
    extraction = query(
        "SELECT * FROM cv_extraction WHERE cv_id=%s "
        "ORDER BY extraction_id DESC LIMIT 1",
        (cv_id,), one=True,
    )

    if request.method == "POST":
        # Each section has its own button (name="section"). The whole-form
        # Confirm button sends no value and saves everything.
        section = (request.form.get("section") or "all").strip()
        if section not in ({"all", "personal", "skills"} | set(ENTRY_SPECS)):
            section = "all"
        sections = None if section == "all" else {section}

        data = review_from_form(request.form, student, g.me)
        cgpa = as_cgpa(data["cgpa"])

        if section in ("all", "personal"):
            if not data["name"]:
                error = "Enter your full name."
            elif not data["matric_no"]:
                error = "Enter your matric number."
            elif data["programme"] and not options.is_programme(data["programme"]):
                error = "Choose one of the listed programmes."
            elif data["cgpa"] and cgpa is None:
                error = "The CGPA must be a number between 0.00 and 4.00."

        if (not error and section in ("all", "education")
                and data["profile"]
                and data["profile"] not in qualification.LEVELS):
            error = ("Choose Secondary School, Diploma or Degree for the "
                     "profile level.")

        if not error:
            try:
                notes = save_review(student, cv, data, cgpa, sections)
            except IntegrityError:
                # The matric number is unique. A number another student already
                # has is the student's mistake, so it is explained instead of
                # ending in the 500 page, and the transaction is rolled back.
                error = ("That matric number is already used by another student. "
                         "Check it and try again.")
            else:
                forget_person(g.me["user_id"])
                for note in notes:
                    flash(note, "notice")
                if sections is None:
                    flash("CV details confirmed and saved to your profile.",
                          "success")
                    return redirect(url_for("module1.profile", saved=1))
                flash("That section was saved. The other sections are unchanged.",
                      "success")
                return redirect(url_for("module1.cv_review", cv_id=cv_id) + "#" + section)

    else:
        if not extraction and cv["parsed_text"]:
            # The row that was just written is used directly: a re-read in the
            # same GET can be answered from the statement memo with the older
            # "nothing yet" result.
            extraction = store_extraction(cv_id, extract_cv(cv["parsed_text"]))

        data = (extraction_data(extraction, student, g.me) if extraction
                else empty_review_data(student, g.me))
        # The level the education records add up to, read with the same rule as
        # the dashboard, so reopening the review is not a blank box.
        data["profile"] = data.get("profile") or qualification.student_level(
            student["row"]["student_id"], student["row"]["programme"])
        # Show what is actually saved for the records this review wrote, so
        # a correction made in one section is still there when the page is
        # reopened instead of snapping back to the CV's first guess.
        def shown(value):
            if hasattr(value, "isoformat"):
                return value.isoformat()
            return "" if value is None else value

        student_id = student["row"]["student_id"]

        # Only the CV the profile currently uses shows the rows saved from it.
        # Another upload starts from its own extraction, so opening it can
        # never look like this CV's details belong to it.
        current = bool(cv["is_active"])

        for kind, spec in ENTRY_SPECS.items():
            saved = query(
                "SELECT * FROM %s WHERE student_id=%%s AND source='cv' "
                "ORDER BY %s" % (spec["table"], spec["key"]),
                (student_id,),
            ) if current else []
            if saved:
                data[kind] = [{field: shown(row.get(field))
                               for field in spec["fields"]} for row in saved]

        saved_skills = query(
            """SELECT ss.skill_id, ss.proficiency, sk.skill_name
               FROM student_skill ss JOIN skill sk USING (skill_id)
               WHERE ss.student_id=%s AND ss.source='cv'
               ORDER BY sk.skill_name""",
            (student_id,),
        )
        if saved_skills:
            data["skills"] = []
            for row in saved_skills:
                data["skills"].append({
                    "skill_id": row["skill_id"],
                    "name": row["skill_name"],
                    "proficiency": row.get("proficiency"),
                    "checked": True,
                })

    # Suggest only catalogue skills explicitly named in the CV through
    # conservative aliases the initial extractor does not recognise.
    data["suggested_skills"] = []
    if cv.get("parsed_text"):
        try:
            raw_extracted = extract_skills(
                cv["parsed_text"], skill_rows(), include_suppressed=True
            )
            excluded_ids = {int(item["skill_id"]) for item in raw_extracted
                            if item.get("skill_id")}
            excluded_ids.update(int(item["skill_id"]) for item in data["skills"]
                                if item.get("skill_id"))
            catalogue_rows = [row for _label, rows in skill_taxonomy()
                              for row in rows]
            data["suggested_skills"] = cv_evidence.suggest_missing_skills(
                cv["parsed_text"], excluded_ids, catalogue_rows
            )
        except Exception as exc:
            log.warning("CV missing-skill suggestions unavailable: %s", exc)

    return render_template(
        "module1/cv_review.html",
        s=student,
        cv=cv,
        data=data,
        error=error,
        taxonomy=skill_taxonomy(),
        options_known_programme=options.is_programme(data.get("programme") or ""),
        programme_groups=options.programme_groups(),
        qualification_levels=qualification.LEVELS,
        locations=options.LOCATIONS,
        extraction_engine="spaCy + rules" if spacy_nlp() else "rules only",
        spacy_available=bool(spacy_nlp()),
        review_status=(extraction["review_status"] if extraction else None),
        found={
            "skills": len(data["skills"]),
            "education": len(data["education"]),
            "experience": len(data["experience"]),
            "projects": len(data["projects"]),
            "certifications": len(data["certifications"]),
        },
    )


def save_review(student, cv, data, cgpa, sections=None):
    """Copy the reviewed fields into the structured profile.

    ``sections`` names the parts that were submitted. Only those are written,
    so saving one section cannot overwrite another. None means all of them,
    which is what the whole-form Confirm button sends.
    """
    every = {"personal", "skills"} | set(ENTRY_SPECS)
    sections = every if sections is None else set(sections)

    student_id = student["row"]["student_id"]
    user_id = student["row"]["user_id"]
    notes = []
    created_skill = False
    skipped = []
    duplicates = 0

    with connection() as conn, conn.cursor() as cur:
        if "personal" in sections:
            cur.execute(
                """
                UPDATE student
                SET full_name=%s, matric_no=%s, programme=%s, cgpa=%s, phone=%s
                WHERE student_id=%s
                """,
                (data["name"], data["matric_no"], data["programme"] or None,
                 cgpa, data["phone"] or None,
                 student_id),
            )
            cur.execute(
                "SELECT committee_id, committee_assignment_source FROM student WHERE student_id=%s",
                (student_id,),
            )
            current_committee = cur.fetchone()
            if current_committee and (current_committee["committee_id"] is None or current_committee["committee_assignment_source"] == "automatic"):
                committee_id = committee_assignment.find_committee_id(
                    cur, data["programme"]
                )
                if committee_id != current_committee["committee_id"]:
                    cur.execute(
                        """
                        UPDATE student
                        SET committee_id=%s, committee_assignment_source=%s
                        WHERE student_id=%s
                          AND (committee_id IS NULL OR committee_assignment_source='automatic')
                        RETURNING user_id
                        """,
                        (committee_id,
                         "automatic" if committee_id is not None else None,
                         student_id),
                    )
                    assigned = cur.fetchone()
                    if assigned:
                        committee_assignment.sync_student_placements(
                            cur, student_id, committee_id
                        )
                        message = (
                            "You were automatically assigned to your programme's committee group."
                            if committee_id is not None else
                            "Your previous automatic committee assignment was cleared because your programme has no unique mapped committee account."
                        )
                        cur.execute(
                            "INSERT INTO notification (user_id, application_id, message) "
                            "VALUES (%s, NULL, %s)",
                            (assigned["user_id"], message),
                        )
            cur.execute(
                """
                INSERT INTO user_profile (user_id, location, phone)
                VALUES (%s, %s, %s)
                ON CONFLICT (user_id) DO UPDATE SET
                    location=EXCLUDED.location, phone=EXCLUDED.phone,
                    updated_at=now()
                """,
                (user_id, data["location"] or None, data["phone"] or None),
            )
            # The review page reads the personal fields from this CV's own
            # extraction, so a correction kept only in the student row was
            # invisible: the page showed the CV's first guess again, and the
            # next confirmation saved that guess back over the correction.
            # Writing the correction into the extraction of this CV - and only
            # this one - makes the page show what was saved.
            cur.execute(
                """
                UPDATE cv_extraction
                SET extracted_name=%s,
                    extracted_cgpa=%s,
                    extracted_experience =
                        (CASE WHEN jsonb_typeof(extracted_experience) = 'object'
                              THEN extracted_experience ELSE '{}'::jsonb END)
                        || %s::jsonb
                WHERE cv_id=%s
                """,
                (data["name"] or None, cgpa,
                 Json({"matric_no": data["matric_no"] or "",
                       "phone": data["phone"] or "",
                       "location": data["location"] or "",
                       "programme": data["programme"] or ""}),
                 cv["cv_id"]),
            )

        if "skills" in sections:
            # CV-sourced skills are replaced; skills added by hand keep their level.
            cur.execute("DELETE FROM student_skill "
                        "WHERE student_id=%s AND source='cv'", (student_id,))

            skill_ids = [skill["skill_id"] for skill in data["skills"]]

            # A typed name the catalogue does not have is added to it, so a
            # custom skill is stored rather than dropped.
            if data.get("custom_skills"):
                new_ids, created = create_skills(cur, data["custom_skills"])
                created_skill = created_skill or created
                for skill_id in new_ids:
                    if skill_id not in skill_ids:
                        skill_ids.append(skill_id)

            for skill_id in skill_ids:
                item = next(
                    (row for row in data["skills"]
                     if row.get("skill_id") == skill_id), {}
                )
                cur.execute(
                    """
                    INSERT INTO student_skill
                        (student_id, skill_id, proficiency, source, is_confirmed)
                    VALUES (%s, %s, %s, 'cv', TRUE)
                    ON CONFLICT (student_id, skill_id) DO NOTHING
                    """,
                    (student_id, skill_id,
                     item.get("proficiency") if item.get("proficiency") in PROFICIENCIES
                     else "inter"),
                )

            # Store student review metadata with the CV extraction only.
            # This is separate from student_skill and cannot affect matching.
            cur.execute(
                "SELECT skill_id, skill_name FROM skill WHERE skill_id = ANY(%s)",
                (skill_ids,),
            )
            skill_names = {row["skill_id"]: row["skill_name"] for row in cur.fetchall()}
            skill_records = []
            for skill_id in skill_ids:
                item = next(
                    (row for row in data["skills"]
                     if row.get("skill_id") == skill_id), {}
                )
                skill_records.append({
                    "skill_id": skill_id,
                    "name": skill_names.get(skill_id, item.get("name", "")),
                    "proficiency": (item.get("proficiency")
                                    if item.get("proficiency") in PROFICIENCIES
                                    else None),
                })
            cur.execute(
                "UPDATE cv_extraction SET extracted_skills=%s WHERE cv_id=%s",
                (Json(json_safe(skill_records)), cv["cv_id"]),
            )

        for kind, spec in ENTRY_SPECS.items():
            if kind not in sections:
                continue
            cur.execute("DELETE FROM %s WHERE student_id=%%s AND source='cv'"
                        % spec["table"], (student_id,))
            seen = set()
            keys = DUPLICATE_KEYS.get(kind, ())

            for row in data[kind]:
                columns = list(spec["fields"])
                params = [student_id]
                for field in columns:
                    if field == "qualification_level":
                        # The level chosen on the review page wins; otherwise
                        # it is read from the qualification wording, and stays
                        # unset when that says nothing either.
                        params.append(data.get("profile")
                                      or qualification.from_text(row.get("qualification")))
                        continue
                    value = clip(field, row.get(field))
                    params.append(as_date(value) if field in spec["dates"]
                                  else (value or None))
                if not params[1 + columns.index(spec["required"])]:
                    skipped.append(spec["required"].replace("_", " "))
                    continue

                # The same line twice in one CV is one record, not two.
                marker = tuple(params[1 + columns.index(key)] for key in keys)

                if keys:
                    if marker in seen:
                        duplicates += 1
                        continue
                    seen.add(marker)

                # A CV row that repeats one the student typed is not added a
                # second time. The manual record stays exactly as written.
                if keys and all(marker):
                    where = " AND ".join("%s=%%s" % key for key in keys)
                    cur.execute(
                        "SELECT 1 FROM %s WHERE student_id=%%s AND source='manual' "
                        "AND %s LIMIT 1" % (spec["table"], where),
                        [student_id] + list(marker),
                    )
                    if cur.fetchone():
                        duplicates += 1
                        continue

                cur.execute(
                    "INSERT INTO %s (student_id, %s, source, is_confirmed) "
                    "VALUES (%%s, %s, 'cv', TRUE)"
                    % (spec["table"], ", ".join(columns),
                       ", ".join(["%s"] * len(columns))),
                    params,
                )

        # Only a complete review is marked confirmed; a single section saved
        # early leaves the CV waiting for the rest.
        if sections >= every:
            cur.execute(
                "UPDATE cv_extraction SET review_status='confirmed', "
                "confirmed_at=now() WHERE cv_id=%s",
                (cv["cv_id"],),
            )
            # The profile now holds this CV's details, so this is the CV in use.
            # A second upload stays separate: reopening its review shows that
            # CV's own extraction instead of re-saving these rows as its own.
            cur.execute(
                "UPDATE student_cv SET is_active=(cv_id=%s) WHERE student_id=%s",
                (cv["cv_id"], student_id),
            )
            mark_profile_changed(cur, student_id)

    if created_skill:
        forget_skill_caches()

    if duplicates:
        notes.append("%d duplicate %s skipped." % (
            duplicates, "entry was" if duplicates == 1 else "entries were"))

    if skipped:
        notes.append("%d %s skipped: the %s %s required." % (
            len(skipped),
            "entry was" if len(skipped) == 1 else "entries were",
            " or ".join(sorted(set(skipped))),
            "is" if len(skipped) == 1 else "are",
        ))

    return notes


# ===================================================================
#  Digital portfolio
# ===================================================================
PORTFOLIO_SQL = """
    SELECT s.student_id, s.user_id, s.full_name, s.matric_no, s.programme,
           s.cgpa, s.phone, s.portfolio_url, s.resume_share_token,
           s.profile_status,
           u.email, p.headline, p.bio, p.location,
           (p.avatar_data IS NOT NULL) AS has_photo,
           pref.pref_location, pref.pref_industry,
           pref.pref_duration_months, pref.pref_duration_weeks, pref.min_allowance
    FROM student s
    JOIN users u ON u.user_id = s.user_id
    LEFT JOIN user_profile p ON p.user_id = s.user_id
    LEFT JOIN li_preference pref ON pref.student_id = s.student_id
"""


def portfolio_data(student_id):
    person_row = query(PORTFOLIO_SQL + " WHERE s.student_id=%s",
                       (student_id,), one=True)

    if not person_row:
        return None

    def rows(table, order):
        return query(
            "SELECT * FROM %s WHERE student_id=%%s AND is_confirmed "
            "ORDER BY %s" % (table, order),
            (student_id,),
        )

    return {
        "person": person_row,
        "education": rows("student_education",
                          "(start_date IS NULL), start_date DESC, education_id"),
        "experience": rows("student_experience",
                           "(start_date IS NULL), start_date DESC, experience_id"),
        "projects": rows("student_project", "project_id"),
        "certifications": rows("student_certification",
                               "(issue_date IS NULL), issue_date DESC, certification_id"),
        "skills": query(
            "SELECT sk.skill_name, sk.category, ss.proficiency "
            "FROM student_skill ss JOIN skill sk USING (skill_id) "
            "WHERE ss.student_id=%s AND ss.is_confirmed "
            "ORDER BY sk.category, sk.skill_name",
            (student_id,),
        ),
    }


def hash_share_token(raw):
    """The value stored for a share link.

    The link itself is never stored. Only its SHA-256 hash is kept, so a copy
    of the database cannot be used to open somebody's Digital Resume. The
    token is 32 random bytes, so an attacker cannot guess it or build a useful
    table of hashes.
    """
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def share_token_hash(student_id):
    """The stored hash, or None when sharing is off."""
    row = query(
        "SELECT resume_share_token FROM student WHERE student_id=%s",
        (student_id,),
        one=True,
    )
    return row["resume_share_token"] if row else None


RESUME_SECTIONS = (
    ("skills", "Skills and preferences"),
    ("education", "Education"),
    ("experience", "Work experience"),
    ("projects", "Projects"),
    ("certifications", "Certifications"),
)


def resume_sections(student_id):
    """Which parts of the Digital Resume the student shares. Default: all."""
    row = query(
        "SELECT resume_share_sections FROM student WHERE student_id=%s",
        (student_id,),
        one=True,
    )
    saved = (row["resume_share_sections"] if row else None) or ""
    chosen = {part.strip() for part in saved.split(",") if part.strip()}
    if not chosen:
        return {key: True for key, _ in RESUME_SECTIONS}
    return {key: key in chosen for key, _ in RESUME_SECTIONS}


@bp.route("/student/portfolio")
@student_required
def portfolio(student):
    student_id = student["row"]["student_id"]
    data = portfolio_data(student_id)
    token_hash = share_token_hash(student_id)
    return render_template("module1/portfolio.html", s=student, p=data,
                           share_url=None, sharing_on=bool(token_hash),
                           new_link=False, levels=PROFICIENCIES,
                           status_labels=PROFILE_STATUS,
                           sections=resume_sections(student_id),
                           section_options=RESUME_SECTIONS)


@bp.route("/student/portfolio/share", methods=["POST"])
@student_required
def share_portfolio(student):
    """Turn sharing on, or replace the link with a new, unguessable one.

    The raw link is shown only in this response. Later visits know that
    sharing is on, but cannot rebuild the link because only its hash is
    stored. Creating a new link replaces the old one immediately.
    """
    student_id = student["row"]["student_id"]
    token = secrets.token_urlsafe(32)
    share_url = url_for("module1.resume_public", token=token, _external=True)

    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """
            UPDATE student
            SET resume_share_token=%s, portfolio_url=NULL
            WHERE student_id=%s
            """,
            (hash_share_token(token), student_id),
        )

    data = portfolio_data(student_id)
    return render_template("module1/portfolio.html", s=student, p=data,
                           share_url=share_url, sharing_on=True,
                           new_link=True, levels=PROFICIENCIES,
                           status_labels=PROFILE_STATUS,
                           sections=resume_sections(student_id),
                           section_options=RESUME_SECTIONS)


@bp.route("/student/portfolio/sections", methods=["POST"])
@student_required
def save_portfolio_sections(student):
    """Choose which confirmed sections a shared Digital Resume shows."""
    student_id = student["row"]["student_id"]
    chosen = [
        key for key, _ in RESUME_SECTIONS
        if request.form.get(key) == "on"
    ]

    if not chosen:
        flash("Keep at least one section in your Digital Resume.", "error")
        return redirect(url_for("module1.portfolio"))

    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE student SET resume_share_sections=%s WHERE student_id=%s",
            ("".join(key + "," for key in chosen), student_id),
        )

    flash("Digital Resume sections saved.", "success")
    return redirect(url_for("module1.portfolio"))


@bp.route("/student/portfolio/share/revoke", methods=["POST"])
@student_required
def revoke_portfolio(student):
    """Turn sharing off. The old link stops working immediately."""
    student_id = student["row"]["student_id"]

    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """
            UPDATE student
            SET resume_share_token=NULL, portfolio_url=NULL
            WHERE student_id=%s
            """,
            (student_id,),
        )

    flash("Sharing is off. The old Digital Resume link no longer works.",
          "success")
    return redirect(url_for("module1.portfolio"))


@bp.route("/cvs/<int:cv_id>")
@student_required
def serve_student_cv(student, cv_id):
    """Open one of the signed-in student's own CVs through a private route.

    The student id comes from the session, never from the record, so a student
    cannot open somebody else's CV by guessing a cv_id.
    """
    from db import query

    student_id = student["row"]["student_id"]

    row = query(
        "SELECT file_path FROM student_cv WHERE cv_id=%s AND student_id=%s",
        (cv_id, student_id),
        one=True,
    )
    if not row:
        abort(404)

    full = module1_cv_full_path(row["file_path"])
    if not full:
        abort(404)

    return send_private(full, os.path.basename(row["file_path"]))


@bp.route("/resume/<token>")
def resume_public(token):
    """Open a shared Digital Resume without a login.

    The token is the only way in. It is random, long, and can be revoked, so a
    student's resume is not public until they choose to share it. Only the
    confirmed profile records are read; CV files, login details and
    applications are never part of this page.
    """
    if not re.fullmatch(r"[A-Za-z0-9_-]{32,64}", token or ""):
        abort(404)

    row = query(
        "SELECT student_id FROM student WHERE resume_share_token=%s",
        (hash_share_token(token),),
        one=True,
    )
    if not row:
        abort(404)

    data = portfolio_data(row["student_id"])
    if not data:
        abort(404)

    page = make_response(render_template(
        "module1/portfolio_public.html",
        p=data,
        levels=PROFICIENCIES,
        public=True,
        sections=resume_sections(row["student_id"]),
    ))
    page.headers["Cache-Control"] = "private, no-store"
    page.headers["X-Robots-Tag"] = "noindex, nofollow"
    page.headers["Referrer-Policy"] = "no-referrer"
    return page


@bp.route("/portfolio/<int:student_id>")
def portfolio_public(student_id):
    """Old portfolio URL. It no longer serves a resume without a share token."""
    me_user_id = session.get("user_id")
    if me_user_id is None:
        abort(404)

    data = portfolio_data(student_id)
    if not data or me_user_id != data["person"]["user_id"]:
        abort(404)

    return redirect(url_for("module1.portfolio"))


# ===================================================================
#  CV extraction (NLP)
#
#  The rules below are deliberately conservative: a value is only filled in
#  when the CV actually shows it. The student reviews every field afterwards,
#  so a missed value costs one typing step, while an invented value would be
#  worse than an empty one.
# ===================================================================
def normalise(line):
    return re.sub(r"[^a-z0-9 ]", "", line.lower()).strip()


def split_segments(line):
    """The comma/semicolon/pipe separated parts of one CV line.

    A single line often holds a whole record ("Diploma in IT, Manual College,
    2021 - 2024"). Splitting it lets each part reach its own field instead of
    putting the qualification into the institution box.
    """
    parts = re.split(r"\s*[,;|]\s*|\s+[–—]\s+", line or "")
    return [part.strip(" -–—") for part in parts if part.strip(" -–—")]


def is_heading(line, headings):
    clean = normalise(line)
    return any(clean == heading or clean.startswith(heading + " ")
               for heading in headings)


def section_blocks(text, kind):
    """The lines under a CV heading, split into blank-line separated blocks."""
    headings = SECTION_HEADINGS[kind]
    stops = OTHER_STOPS | {h for kind_heads in SECTION_HEADINGS.values()
                           for h in kind_heads if h not in headings}
    blocks, current, collecting = [], [], False

    for raw in (text or "").splitlines():
        line = " ".join(raw.split())

        if not line:
            if collecting and current:
                blocks.append(current)
                current = []
            continue

        if is_heading(line, headings):
            if collecting and current:
                blocks.append(current)
                current = []
            collecting = True
            continue

        if collecting and is_heading(line, stops):
            break

        if collecting:
            current.append(line.strip("•●▪◦-–— \t"))

    if collecting and current:
        blocks.append(current)

    return blocks


def parse_dates(line):
    """The first two dates written in a line, with the month when shown."""
    found = []

    for match in DATE_RE.finditer(line):
        month = MONTHS.get((match.group(1) or "")[:3].lower(), 1)
        found.append(date(int(match.group(2)), month, 1))
        if len(found) == 2:
            break

    return found


def before_date(line):
    match = DATE_RE.search(line)
    return line[:match.start()].strip(" |,–—-") if match else line.strip()


def extract_name(text):
    blocked = {"resume", "curriculum vitae", "cv", "email", "phone", "mobile",
               "address", "linkedin", "portfolio", "summary", "profile",
               "professional summary", "objective", "skills", "experience",
               "education", "references"}

    # Regex/rule pass first (reliable on CV headers).
    for raw in (text or "").splitlines()[:12]:
        line = " ".join(raw.split())

        if not line or len(line) > 60:
            continue
        if any(word in line.lower() for word in blocked):
            continue
        if "@" in line or re.search(r"\d{4,}", line):
            continue
        if len(line.split()) > 5:
            continue
        if not re.fullmatch(r"[A-Za-z][A-Za-z .'\-]*", line):
            continue

        return line.title() if line.isupper() else line

    # Fall back to spaCy's PERSON entity when the rules found nothing.
    candidate = spacy_person(text or "")
    if candidate:
        low = candidate.lower()
        if not any(word in low for word in blocked):
            return candidate

    return ""


def extract_email(text):
    match = re.search(
        r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b", text or ""
    )
    return match.group(0) if match else ""


def extract_phone(text):
    match = re.search(
        r"(?:\+?60|0)\s?\d{1,2}[- ]?\d{3,4}[- ]?\d{4}", text or ""
    )
    return match.group(0) if match else ""


def extract_cgpa(text):
    match = re.search(
        r"\b(?:CGPA|PNGK|CUMULATIVE\s+GPA)\b\s*[:\-]?\s*([0-4](?:\.\d{1,2})?)",
        text or "", re.IGNORECASE,
    )

    if not match:
        return ""

    value = float(match.group(1))
    return "%.2f" % value if 0 <= value <= 4 else ""


def extract_matric(text):
    match = re.search(r"\b[B-D]\d{7,10}\b", text or "")
    return match.group(0) if match else ""


def extract_location(text):
    for line in (text or "").splitlines():
        clean = " ".join(line.split())
        match = re.match(
            r"^(?:Current\s+)?(?:Location|Address|Based\s+in|City)\s*[:\-]\s*(.+)$",
            clean, re.IGNORECASE,
        )
        if match:
            return match.group(1).strip()[:80]

    low = (text or "").lower()
    for place in options.LOCATIONS:
        if re.search(r"\b" + re.escape(place.lower()) + r"\b", low):
            return place

    # Fall back to spaCy's GPE/LOC entities, matched against known locations.
    for place in spacy_places(text or ""):
        for known in options.LOCATIONS:
            if place.lower() == known.lower() or place.lower() in known.lower():
                return known

    return ""


def header_text(text):
    """The top of a CV, before the first section heading.

    Programme names are stated in the header; searching the whole document
    would pick up a skill line such as "Networking" and claim a programme the
    student never wrote.
    """
    headings = {h for heads in SECTION_HEADINGS.values() for h in heads} | OTHER_STOPS
    kept = []

    for raw in (text or "").splitlines():
        line = " ".join(raw.split())
        if not line:
            continue
        if is_heading(line, headings):
            break
        kept.append(line)
        if len(kept) >= 15:
            break

    return "\n".join(kept)


def extract_programme(text):
    low = header_text(text).lower()

    for programme, pattern in PROGRAMME_HINTS:
        if re.search(pattern, low):
            return programme

    return ""


def extract_skills(text, skills, include_suppressed=False):
    """Find explicit skill names; optionally retain overlapping taxonomy matches.

    The normal review list suppresses near-duplicate entries such as HTML and
    CSS when HTML & CSS is recognised. Missing-skill filtering must inspect
    those suppressed matches too, otherwise it can suggest them again.
    """
    low = (text or "").lower()
    found = []

    for row in skills:
        tokens = [row["skill_name"], *SKILL_ALIASES.get(row["skill_id"], ())]

        for token in tokens:
            pattern = (r"(?<![a-z0-9+#])" + re.escape(token.lower())
                       + r"(?![a-z0-9+#])")
            if re.search(pattern, low):
                found.append({"skill_id": row["skill_id"],
                              "name": row["skill_name"],
                              "proficiency": cv_evidence.extract_skill_proficiency(
                                  text, tokens
                              )})
                break

    if include_suppressed:
        return found

    found_ids = {item["skill_id"] for item in found}
    return [item for item in found
            if not any(other in found_ids
                       for other in SKIP_IF_FOUND.get(item["skill_id"], ()))]

def education_entries(blocks):
    entries = []

    for block in blocks:
        entry = {"institution": "", "qualification": "", "field_of_study": "",
                 "start_date": None, "end_date": None, "description": ""}
        rest = []

        for index, line in enumerate(block):
            dates = parse_dates(line)
            if dates and not entry["start_date"]:
                entry["start_date"] = dates[0]
                entry["end_date"] = dates[1] if len(dates) > 1 else None

            # One line can hold the whole record: "Diploma in Information
            # Technology, Manual College, 2021 - 2024". Split it so the
            # qualification is not stored as the institution.
            segments = split_segments(before_date(line))
            if (dates or index == 0) and len(segments) > 1:
                for segment in segments:
                    if not entry["qualification"] and QUALIFICATION_RE.search(segment):
                        entry["qualification"] = segment[:120]
                    elif not entry["institution"] and INSTITUTION_RE.search(segment):
                        entry["institution"] = segment[:120]
                if entry["institution"] or entry["qualification"]:
                    rest.extend(
                        segment for segment in segments
                        if segment not in (entry["institution"], entry["qualification"])
                    )
                    continue

            if INSTITUTION_RE.search(line) and not entry["institution"]:
                entry["institution"] = before_date(line)[:120]
            elif QUALIFICATION_RE.search(line) and not entry["qualification"]:
                entry["qualification"] = before_date(line)[:120]
            else:
                rest.append(line)

        if not entry["institution"] and block:
            entry["institution"] = before_date(block[0])[:120]

        # spaCy fallback: an organisation/institution entity in the block.
        if not entry["institution"]:
            orgs = spacy_orgs("\n".join(block))
            if orgs:
                entry["institution"] = orgs[0][:120]

        entry["description"] = "\n".join(rest)[:MAX_TEXT]
        entries.append(entry)

    return entries


def experience_entries(blocks):
    entries = []

    for block in blocks:
        entry = {"title": "", "organisation": "", "start_date": None,
                 "end_date": None, "description": ""}
        date_line = next((line for line in block if parse_dates(line)), None)
        rest = [line for line in block if line is not date_line]

        if date_line:
            dates = parse_dates(date_line)
            entry["start_date"] = dates[0]
            entry["end_date"] = dates[1] if len(dates) > 1 else None
            before = before_date(date_line)
            parts = split_segments(before)
            entry["organisation"] = before[:120]
            # "Intern, Example Sdn Bhd, 2024 - 2024" has both the title and
            # the employer on the dated line, so they are kept apart instead
            # of the same text filling both fields.
            if len(parts) >= 2:
                entry["title"] = parts[0][:120]
                entry["organisation"] = parts[1][:120]

        if not entry["title"]:
            entry["title"] = (rest[0] if rest else entry["organisation"] or
                              "Experience")[:120]

        # "Intern at Telekom Malaysia" holds both fields on one line.
        split = re.match(r"^(.+?)\s+(?:at|@)\s+(.+)$", entry["title"], re.IGNORECASE)
        if split and not entry["organisation"]:
            entry["title"] = split.group(1)[:120]
            entry["organisation"] = split.group(2)[:120]

        if not entry["organisation"] and len(rest) > 1 and len(rest[1]) <= 80:
            entry["organisation"] = rest[1]

        # spaCy is intentionally NOT used for the employer name: it frequently
        # mislabels skill names as organisations, which would invent data.

        body = rest[1:]
        if entry["organisation"] and rest[1:2] == [entry["organisation"]]:
            body = rest[2:]
        entry["description"] = "\n".join(body)[:MAX_TEXT]
        entries.append(entry)

    return entries


def project_entries(blocks):
    entries = []

    label_re = re.compile(
        r"^(role|technologies|tech stack|tools|link)\s*[:\-]\s*(.+)$",
        re.IGNORECASE,
    )

    for block in blocks:
        entry = {"project_name": "", "role": "", "technologies": "",
                 "project_url": "", "description": ""}

        # The name is the first line that is not a "Role:"/"Tech:" label.
        labelled = [line for line in block if label_re.match(line)]
        named = [line for line in block if not label_re.match(line)]
        source = named or block
        entry["project_name"] = re.sub(
            r"^\d+[.)]\s*", "", source[0]
        )[:120]
        # "Final Year Project, Flask and PostgreSQL, 2024": the name is the
        # first part; the stack is picked up below from the skills found in
        # the block, so the name is not a whole sentence.
        name_parts = split_segments(before_date(entry["project_name"]))
        if len(name_parts) > 1:
            entry["project_name"] = name_parts[0][:120]
        rest = []

        for line in block:
            if line is source[0] and source[0] not in labelled:
                continue
            match = re.match(
                r"^(role|technologies|tech stack|tools|link)\s*[:\-]\s*(.+)$",
                line, re.IGNORECASE,
            )
            if match and match.group(1).lower() == "role" and not entry["role"]:
                entry["role"] = match.group(2)[:120]
            elif match and match.group(1).lower() == "link":
                entry["project_url"] = match.group(2)[:200]
            elif match and not entry["technologies"]:
                entry["technologies"] = match.group(2)[:200]
            else:
                rest.append(line)

        # spaCy fallback for the language/stack, only when the rules missed it.
        if not entry["technologies"]:
            found = extract_skills("\n".join(block), skill_rows())
            if found:
                entry["technologies"] = ", ".join(
                    item["name"] for item in found
                )[:200]

        entry["description"] = "\n".join(rest)[:MAX_TEXT]
        entries.append(entry)

    return entries


def certification_entries(blocks):
    entries = []

    for block in blocks:
        for line in block:
            parts = re.split(r"\s+[|–—]\s+|\s+-\s+", line)
            dates = parse_dates(line)
            entries.append({
                "certification_name": parts[0].strip()[:120],
                "issuing_organisation": (parts[1].strip()[:120]
                                         if len(parts) > 1 else ""),
                "issue_date": dates[0] if dates else None,
                "description": "",
            })

    return entries[:20]


def skill_rows():
    """The skill taxonomy, as the rows the matcher expects.

    Served from the same process-wide cache as the profile's taxonomy. The
    table is reference data that only an administrator changes, and every row
    read is a network round trip: reading it again for each project while one
    CV was parsed cost seconds per upload, and it is the same list every time.
    """
    return _load_skill_taxonomy()


def extract_cv(text):
    """Turn CV text into the fields the review page shows."""
    skills = skill_rows()

    return {
        "name": extract_name(text),
        "email": extract_email(text),
        "phone": extract_phone(text),
        "location": extract_location(text),
        "cgpa": extract_cgpa(text),
        "matric_no": extract_matric(text),
        "programme": extract_programme(text),
        "skills": extract_skills(text, skills),
        "education": education_entries(section_blocks(text, "education")),
        "experience": experience_entries(section_blocks(text, "experience")),
        "projects": project_entries(section_blocks(text, "projects")),
        "certifications": certification_entries(
            section_blocks(text, "certifications")
        ),
    }
