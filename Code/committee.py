"""Committee area.

A committee member supervises the students the administrator assigns to them.
They see each student's profile, skills, experience, CVs, applications (with the
match score stored when the student applied) and placements.

Scoring stays in the matching engine; this module only reads it.
"""

import csv
import io
import os
from collections import defaultdict
from datetime import date, datetime
from functools import wraps

from flask import (Blueprint, Response, abort, flash, g, redirect,
                   render_template, request, send_file, session, url_for)

import options
import paging
import qualification
from db import query
from uploads import cv_full_path

bp = Blueprint("committee", __name__, url_prefix="/committee")

# Database values shown to people as readable labels.
PROFILE_STATUS = {
    "incomplete": "Incomplete",
    "pending_confirmation": "Waiting for confirmation",
    "confirmed": "Confirmed",
}

PROFICIENCY = {
    "basic": "Basic",
    "inter": "Intermediate",
    "adv": "Advanced",
}

APPLICATION_STATUS = {
    "applied": "Applied",
    "shortlisted": "Shortlisted",
    "interview": "Interview",
    "offered": "Offered",
    "accepted": "Accepted",
    "rejected": "Not selected",
    "closed": "Vacancy closed",
}

PLACEMENT_STATUS = {
    "ongoing": "Ongoing",
    "completed": "Completed",
    "terminated": "Terminated",
}


# ---------- helpers ----------
def committee_only(f):
    """Signed in (through login.py) and has a committee profile."""
    @wraps(f)
    def wrapper(*args, **kwargs):
        if "user_id" not in session:
            return redirect(url_for("login.login"))

        g.committee = query(
            """
            SELECT m.committee_id, m.full_name, m.staff_no, m.department, m.phone,
                   u.email, u.role, u.account_status
            FROM committee m
            JOIN users u ON u.user_id = m.user_id
            WHERE m.user_id=%s
            """,
            (session["user_id"],),
            one=True,
        )

        if not g.committee or g.committee["role"] != "committee":
            abort(403)

        return f(*args, **kwargs)

    return wrapper


def page(template, **ctx):
    """Render a committee page, with the status labels every page may use."""
    return render_template(
        "committee/" + template,
        committee=g.committee,
        profile_statuses=PROFILE_STATUS,
        proficiencies=PROFICIENCY,
        application_statuses=APPLICATION_STATUS,
        placement_statuses=PLACEMENT_STATUS,
        **ctx,
    )


# The placement stages, in the order a student moves through them. The stage
# is worked out from the records that already exist (applications, interviews,
# offers, placements) instead of being stored a second time, so the committee
# list and the student's own profile cannot disagree.
PLACEMENT_STAGES = (
    ("none", "Not Yet Placed"),
    ("progress", "Application in Progress"),
    ("interview", "Interview Scheduled"),
    ("received", "Offer Received"),
    ("accepted", "Offer Accepted"),
    ("confirmed", "Placement Confirmed"),
)
PLACEMENT_LABELS = dict(PLACEMENT_STAGES)

MY_STUDENTS_SQL = """
    SELECT s.student_id, s.full_name, s.matric_no, s.programme, s.cgpa,
           s.phone, s.profile_status,
           (SELECT COUNT(*) FROM application a
             WHERE a.student_id = s.student_id) AS applications,
           (SELECT COUNT(*) FROM offer o
              JOIN application a ON a.application_id = o.application_id
             WHERE a.student_id = s.student_id AND o.offer_status = 'accepted') AS offers,
           (SELECT COUNT(*) FROM offer o
              JOIN application a ON a.application_id = o.application_id
             WHERE a.student_id = s.student_id AND o.offer_status = 'pending') AS pending_offers,
           (SELECT COUNT(*) FROM student_cv c
             WHERE c.student_id = s.student_id) AS cvs,
           (SELECT COUNT(*) FROM student_skill ss
             WHERE ss.student_id = s.student_id AND ss.is_confirmed) AS skill_count,
           (SELECT COUNT(*) FROM student_education e
             WHERE e.student_id = s.student_id) AS education_count,
           (SELECT COUNT(*) FROM interview i
              JOIN application a ON a.application_id = i.application_id
             WHERE a.student_id = s.student_id
               AND i.interview_status = 'scheduled') AS interviews,
           (SELECT COUNT(*) FROM placement p
              JOIN offer o ON o.offer_id = p.offer_id
              JOIN application a ON a.application_id = o.application_id
             WHERE a.student_id = s.student_id) AS placements,
           (SELECT MAX(m.total_score) FROM match_result m
              JOIN application a ON a.application_id = m.application_id
             WHERE a.student_id = s.student_id) AS best_match,
           (SELECT v.title FROM offer o
              JOIN application a ON a.application_id = o.application_id
              JOIN vacancy v ON v.vacancy_id = a.vacancy_id
             WHERE a.student_id = s.student_id AND o.offer_status = 'accepted'
             ORDER BY o.responded_at DESC NULLS LAST LIMIT 1) AS placement_title,
           (SELECT c.company_name FROM offer o
              JOIN application a ON a.application_id = o.application_id
              JOIN vacancy v ON v.vacancy_id = a.vacancy_id
              JOIN company c ON c.company_id = v.company_id
             WHERE a.student_id = s.student_id AND o.offer_status = 'accepted'
             ORDER BY o.responded_at DESC NULLS LAST LIMIT 1) AS placement_company,
           (SELECT v.location FROM offer o
              JOIN application a ON a.application_id = o.application_id
              JOIN vacancy v ON v.vacancy_id = a.vacancy_id
             WHERE a.student_id = s.student_id AND o.offer_status = 'accepted'
             ORDER BY o.responded_at DESC NULLS LAST LIMIT 1) AS placement_location,
           (SELECT pref_location FROM li_preference
             WHERE student_id = s.student_id) AS pref_location,
           (s.resume_share_token IS NOT NULL) AS resume_shared
    FROM student s
    WHERE s.committee_id = %s
"""


def placement_stage(row):
    """The furthest stage this student's records show."""
    if row["placements"]:
        return "confirmed"
    if row["offers"]:
        return "accepted"
    if row["pending_offers"]:
        return "received"
    if row["interviews"]:
        return "interview"
    if row["applications"]:
        return "progress"
    return "none"


def completion_percent(row):
    """The same five essential items the matching penalty uses, as a percentage."""
    filled = [
        row["cgpa"] is not None,
        bool((row["programme"] or "").strip()),
        bool((row["phone"] or "").strip()),
        row["skill_count"] > 0,
        row["education_count"] > 0,
    ]
    return round(sum(1 for item in filled if item) * 100 / len(filled))


def number_arg(name, cast=float):
    """A numeric filter from the query string, or None when it is empty."""
    raw = (request.args.get(name) or "").strip()

    if not raw:
        return None

    try:
        return cast(raw)
    except (TypeError, ValueError):
        return None


# ---------- pages ----------
@bp.route("/")
@committee_only
def dashboard():
    cid = g.committee["committee_id"]

    stats = query(
        """
        SELECT
            (SELECT COUNT(*) FROM student WHERE committee_id=%s) AS students,
            (SELECT COUNT(*) FROM application a
               JOIN student s ON s.student_id = a.student_id
              WHERE s.committee_id=%s) AS applications,
            (SELECT COUNT(*) FROM offer o
               JOIN application a ON a.application_id = o.application_id
               JOIN student s ON s.student_id = a.student_id
              WHERE s.committee_id=%s AND o.offer_status='accepted') AS offers,
            (SELECT COUNT(*) FROM placement p
              WHERE p.committee_id=%s
                AND p.placement_status IN ('upcoming', 'ongoing')) AS placements
        """,
        (cid, cid, cid, cid),
        one=True,
    )

    students = query(MY_STUDENTS_SQL + " ORDER BY s.full_name", (cid,))

    # Everything the filters need, in four queries for the whole list instead of
    # one per student. Only this committee member's own students are read.
    ids = [s["student_id"] for s in students]
    levels = qualification.levels_for(ids) if ids else {}

    statuses = defaultdict(set)
    skills = defaultdict(list)

    if ids:
        for row in query(
            """SELECT a.student_id, a.status
               FROM application a
               WHERE a.student_id = ANY(%s)""",
            (ids,),
        ):
            statuses[row["student_id"]].add(row["status"])

        for row in query(
            """SELECT ss.student_id, sk.skill_name
               FROM student_skill ss JOIN skill sk USING (skill_id)
               WHERE ss.student_id = ANY(%s) AND ss.is_confirmed
               ORDER BY sk.skill_name""",
            (ids,),
        ):
            skills[row["student_id"]].append(row["skill_name"])

    for row in students:
        row["level"] = levels.get(row["student_id"]) or "degree"
        row["completion"] = completion_percent(row)
        row["placement"] = placement_stage(row)
        row["skill_names"] = skills.get(row["student_id"], [])
        row["status_set"] = statuses.get(row["student_id"], set())

    q = request.args.get("q", "").strip().lower()
    programme = request.args.get("programme", "")
    level = request.args.get("level", "")
    skill = request.args.get("skill", "").strip().lower()
    cv = request.args.get("cv", "")
    placement = request.args.get("placement", "")
    application = request.args.get("application", "")
    interview = request.args.get("interview", "")
    company = request.args.get("company", "").strip().lower()
    location = request.args.get("location", "").strip().lower()
    cgpa_min = number_arg("cgpa_min")
    cgpa_max = number_arg("cgpa_max")
    match_min = number_arg("match_min")
    completion_min = number_arg("completion_min", int)

    if q:
        students = [
            s for s in students
            if q in (s["full_name"] or "").lower()
            or q in (s["matric_no"] or "").lower()
            or q in (s["programme"] or "").lower()
        ]

    if programme:
        students = [s for s in students if s["programme"] == programme]

    if level:
        students = [s for s in students if s["level"] == level]

    if cgpa_min is not None:
        students = [s for s in students if s["cgpa"] is not None and s["cgpa"] >= cgpa_min]

    if cgpa_max is not None:
        students = [s for s in students if s["cgpa"] is not None and s["cgpa"] <= cgpa_max]

    if skill:
        students = [
            s for s in students
            if any(skill in name.lower() for name in s["skill_names"])
        ]

    if match_min is not None:
        students = [
            s for s in students
            if s["best_match"] is not None and float(s["best_match"]) >= match_min
        ]

    if completion_min is not None:
        students = [s for s in students if s["completion"] >= completion_min]

    if cv == "yes":
        students = [s for s in students if s["cvs"]]
    elif cv == "no":
        students = [s for s in students if not s["cvs"]]

    if placement:
        students = [s for s in students if s["placement"] == placement]

    if application:
        students = [s for s in students if application in s["status_set"]]

    if interview == "scheduled":
        students = [s for s in students if s["interviews"]]
    elif interview == "none":
        students = [s for s in students if not s["interviews"]]

    if company:
        students = [
            s for s in students
            if company in (s["placement_company"] or "").lower()
        ]

    if location:
        # A student may not be placed yet, so the preferred location counts too.
        students = [
            s for s in students
            if location in (s["placement_location"] or "").lower()
            or location in (s["pref_location"] or "").lower()
        ]

    sort = request.args.get("sort") or "name"
    if sort == "cgpa":
        students.sort(key=lambda s: (s["cgpa"] is None, -(s["cgpa"] or 0)))
    elif sort == "applications":
        students.sort(key=lambda s: -s["applications"])
    elif sort == "match":
        students.sort(key=lambda s: (s["best_match"] is None,
                                     -(float(s["best_match"]) if s["best_match"] is not None else 0)))
    elif sort == "completion":
        students.sort(key=lambda s: -s["completion"])
    elif sort == "placement":
        order = [key for key, _ in PLACEMENT_STAGES]
        students.sort(key=lambda s: -order.index(s["placement"]))
    else:
        sort = "name"

    filters = {
        "q": request.args.get("q", ""),
        "programme": programme,
        "level": level,
        "cgpa_min": request.args.get("cgpa_min", ""),
        "cgpa_max": request.args.get("cgpa_max", ""),
        "skill": request.args.get("skill", ""),
        "match_min": request.args.get("match_min", ""),
        "completion_min": request.args.get("completion_min", ""),
        "cv": cv,
        "placement": placement,
        "application": application,
        "interview": interview,
        "company": request.args.get("company", ""),
        "location": request.args.get("location", ""),
        "sort": sort,
    }

    pg = paging.paginate(
        students, request.args.get("page"),
        paging.per_page(request.args.get("per_page")),
    )

    hour = datetime.now().hour
    greeting = (
        "Good morning" if hour < 12
        else "Good afternoon" if hour < 18
        else "Good evening"
    )

    return page(
        "dashboard.html",
        stats=stats,
        students=pg["items"],
        pg=pg,
        q=request.args.get("q", ""),
        sort=sort,
        filters=filters,
        total=len(students),
        programmes=options.ALL_PROGRAMMES,
        levels=(qualification.DIPLOMA, qualification.DEGREE),
        level_labels=qualification.LEVELS,
        placement_stages=PLACEMENT_STAGES,
        placement_labels=PLACEMENT_LABELS,
        application_choices=APPLICATION_STATUS,
        greeting=greeting,
        today=date.today().strftime("%A, %d %B %Y"),
    )


@bp.route("/students/<int:student_id>")
@committee_only
def student(student_id):
    cid = g.committee["committee_id"]

    student = query(
        "SELECT * FROM student WHERE student_id=%s AND committee_id=%s",
        (student_id, cid),
        one=True,
    )

    if not student:
        abort(404)

    skills = query(
        """
        SELECT sk.skill_name, ss.proficiency
        FROM student_skill ss
        JOIN skill sk ON sk.skill_id = ss.skill_id
        WHERE ss.student_id=%s AND ss.is_confirmed
        ORDER BY sk.skill_name
        """,
        (student_id,),
    )

    education = query(
        """
        SELECT institution, qualification, qualification_level, field_of_study,
               start_date, end_date, description
        FROM student_education
        WHERE student_id=%s AND is_confirmed
        ORDER BY start_date DESC NULLS LAST, education_id
        """,
        (student_id,),
    )

    experience = query(
        """
        SELECT title, organisation, start_date, end_date, description
        FROM student_experience
        WHERE student_id=%s AND is_confirmed
        ORDER BY start_date DESC NULLS LAST
        """,
        (student_id,),
    )

    projects = query(
        """
        SELECT project_name, role, technologies, description, project_url,
               start_date, end_date
        FROM student_project
        WHERE student_id=%s AND is_confirmed
        ORDER BY start_date DESC NULLS LAST, project_id
        """,
        (student_id,),
    )

    certifications = query(
        """
        SELECT certification_name, issuing_organisation, issue_date, expiry_date,
               credential_id, credential_url, description
        FROM student_certification
        WHERE student_id=%s AND is_confirmed
        ORDER BY issue_date DESC NULLS LAST, certification_id
        """,
        (student_id,),
    )

    cvs = query(
        """
        SELECT cv_id, file_path, file_type, is_active, uploaded_at
        FROM student_cv
        WHERE student_id=%s
        ORDER BY is_active DESC, uploaded_at DESC
        """,
        (student_id,),
    )

    applications = query(
        """
        SELECT a.application_id, a.status, a.applied_at,
               v.title, c.company_name, m.total_score
        FROM application a
        JOIN vacancy v ON v.vacancy_id = a.vacancy_id
        JOIN company c ON c.company_id = v.company_id
        LEFT JOIN match_result m ON m.application_id = a.application_id
        WHERE a.student_id=%s
        ORDER BY a.applied_at DESC
        """,
        (student_id,),
    )

    placements = query(
        """
        SELECT p.placement_id, p.start_date, p.end_date, p.placement_status,
               v.title, c.company_name
        FROM placement p
        JOIN offer o ON o.offer_id = p.offer_id
        JOIN application a ON a.application_id = o.application_id
        JOIN vacancy v ON v.vacancy_id = a.vacancy_id
        JOIN company c ON c.company_id = v.company_id
        WHERE a.student_id=%s
        ORDER BY p.start_date DESC NULLS LAST
        """,
        (student_id,),
    )

    return page(
        "student.html",
        s=student,
        skills=skills,
        education=education,
        experience=experience,
        projects=projects,
        certifications=certifications,
        cvs=[{**c, "file_name": os.path.basename(c["file_path"] or "") or "CV"} for c in cvs],
        applications=applications,
        placements=placements,
    )


@bp.route("/students/<int:student_id>/cv/<int:cv_id>")
@committee_only
def student_cv(student_id, cv_id):
    """Open a CV belonging to a student this committee member supervises."""
    owned = query(
        "SELECT student_id FROM student WHERE student_id=%s AND committee_id=%s",
        (student_id, g.committee["committee_id"]),
        one=True,
    )
    if not owned:
        abort(404)

    row = query(
        "SELECT file_path FROM student_cv WHERE cv_id=%s AND student_id=%s",
        (cv_id, student_id),
        one=True,
    )
    full = cv_full_path(row["file_path"]) if row else None

    if not full:
        flash("That CV file is not stored on the server.", "error")
        return redirect(url_for("committee.student", student_id=student_id))

    return send_file(full)


SETTINGS_SECTIONS = ("appearance", "account", "contact", "about")


@bp.route("/settings", defaults={"section": "appearance"})
@bp.route("/settings/<section>")
@committee_only
def settings(section):
    """Committee settings, using the same layout as the employer settings."""
    if section not in SETTINGS_SECTIONS:
        abort(404)

    students = query(
        "SELECT COUNT(*) AS n FROM student WHERE committee_id=%s",
        (g.committee["committee_id"],),
        one=True,
    )["n"]

    return page("settings.html", section=section, students=students)


@bp.route("/export/students.csv")
@committee_only
def export_students():
    rows = query(MY_STUDENTS_SQL + " ORDER BY s.full_name", (g.committee["committee_id"],))

    columns = [
        ("full_name", "Student"),
        ("matric_no", "Matric no"),
        ("programme", "Programme"),
        ("cgpa", "CGPA"),
        ("profile_status", "Profile status"),
        ("applications", "Applications"),
        ("offers", "Accepted offers"),
    ]

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow([label for _, label in columns])

    for row in rows:
        writer.writerow(["" if row.get(key) is None else row.get(key) for key, _ in columns])

    return Response(
        buffer.getvalue(),
        mimetype="text/csv",
        headers={
            "Content-Disposition": 'attachment; filename="li-match-my-students-%s.csv"' % date.today()
        },
    )
