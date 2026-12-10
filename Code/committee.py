"""Committee area.

A committee member supervises the students the administrator assigns to them.
They see each student's profile, skills, experience, CVs, applications (with the
match score stored when the student applied) and placements.

Scoring stays in the matching engine; this module only reads it.
"""

import csv
import io
import os
from datetime import date, datetime
from functools import wraps

from flask import (Blueprint, Response, abort, flash, g, redirect,
                   render_template, request, send_file, session, url_for)

import paging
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


MY_STUDENTS_SQL = """
    SELECT s.student_id, s.full_name, s.matric_no, s.programme, s.cgpa,
           s.profile_status,
           (SELECT COUNT(*) FROM application a
             WHERE a.student_id = s.student_id) AS applications,
           (SELECT COUNT(*) FROM offer o
              JOIN application a ON a.application_id = o.application_id
             WHERE a.student_id = s.student_id AND o.offer_status = 'accepted') AS offers
    FROM student s
    WHERE s.committee_id = %s
"""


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
              WHERE p.committee_id=%s AND p.placement_status='ongoing') AS placements
        """,
        (cid, cid, cid, cid),
        one=True,
    )

    students = query(MY_STUDENTS_SQL + " ORDER BY s.full_name", (cid,))

    q = request.args.get("q", "").strip()
    if q:
        needle = q.lower()
        students = [
            s for s in students
            if needle in (s["full_name"] or "").lower()
            or needle in (s["matric_no"] or "").lower()
            or needle in (s["programme"] or "").lower()
        ]

    sort = request.args.get("sort") or "name"
    if sort == "cgpa":
        students.sort(key=lambda s: (s["cgpa"] is None, -(s["cgpa"] or 0)))
    elif sort == "applications":
        students.sort(key=lambda s: -s["applications"])
    else:
        sort = "name"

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
