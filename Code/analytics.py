"""Analytics area - Module 4.

One blueprint serves three dashboards, picked by the role of the signed-in
account. Each dashboard has a perspective dropdown that switches whose activity
the page is about, and each role only gets the choices it is allowed to see:

    /analytics/            send the person to their own dashboard
    /analytics/admin       whole platform, students, employers, committee
    /analytics/employer    one company, or the students who applied to it
    /analytics/committee   one committee member's students, or their employers

Every page only reads the existing tables. Nothing is written and no schema
change is needed.
"""

import calendar
import re
from datetime import date
from functools import wraps

from flask import (Blueprint, abort, g, redirect, render_template, request,
                   session, url_for)

from db import query

bp = Blueprint("analytics", __name__, url_prefix="/analytics")


# ---------- labels ----------
APPLICATION_STATUS = {
    "applied": "Applied",
    "shortlisted": "Shortlisted",
    "interview": "Interview",
    "offered": "Offer made",
    "accepted": "Accepted",
    "rejected": "Not selected",
    "closed": "Vacancy closed",
    "withdrawn": "Withdrawn by student",
}

PLACEMENT_STATUS = {
    "upcoming": "Upcoming",
    "ongoing": "Ongoing",
    "completed": "Completed",
    "terminated": "Terminated",
}

PROFILE_STATUS = {
    "incomplete": "Incomplete",
    "pending_confirmation": "Waiting for confirmation",
    "confirmed": "Confirmed",
}

ACCOUNT_STATUS = {
    "active": "Active",
    "pending": "Pending",
    "locked": "Locked",
    "disabled": "Disabled",
}

ROLE_LABELS = {
    "student": "Student",
    "employer": "Employer",
    "committee": "Committee",
    "admin": "Administrator",
}

VERIFICATION = {
    "pending": "Pending review",
    "approved": "Verified",
    "rejected": "Rejected",
}

VACANCY_STATUS = {
    "draft": "Draft",
    "published": "Published",
    "closed": "Closed",
    "archived": "Archived",
}

OFFER_STATUS = {
    "pending": "Awaiting answer",
    "accepted": "Accepted",
    "declined": "Declined",
    "expired": "Expired",
}

DASHBOARDS = {
    "student": "module3.dashboard",
    "admin": "analytics.admin_dashboard",
    "employer": "analytics.employer_dashboard",
    "committee": "analytics.committee_dashboard",
}

# The perspective dropdown. Each role sees only its own entries, and every
# query below is narrowed to the company or committee behind the session.
PERSPECTIVES = {
    "admin": {
        "platform": "Whole platform",
        "students": "Students",
        "employers": "Employers",
        "committee": "Committee members",
    },
    "employer": {
        "company": "My company",
        "applicants": "My applicants",
    },
    "committee": {
        "students": "My students",
        "employers": "Their employers",
    },
}

DEFAULT_PERSPECTIVE = {
    "admin": "platform",
    "employer": "company",
    "committee": "students",
}


# ---------- helpers ----------
def signed_in_user():
    """The account behind this session, or None."""
    user_id = session.get("user_id")
    if not user_id:
        return None
    return query("SELECT * FROM users WHERE user_id=%s", (user_id,), one=True)


def role_required(role):
    """Only let the matching account type open a dashboard."""
    def decorator(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            user = signed_in_user()
            if not user:
                return redirect(url_for("login.login"))
            if user["role"] != role:
                return redirect(url_for("analytics.index"))
            g.analytics_user = user
            return view(*args, **kwargs)
        return wrapper
    return decorator


def bars(rows, labels=None, label_key="label", value_key="n"):
    """Rows -> chart items, with the widest bar scaled to 100%."""
    items = []
    for row in rows:
        raw = row[label_key]
        items.append({
            "label": (labels or {}).get(
                raw, (raw or "Unknown").replace("_", " ").title()
            ),
            "value": row[value_key] or 0,
        })

    peak = max([item["value"] for item in items] or [0])
    for item in items:
        item["pct"] = round(item["value"] * 100 / peak) if peak else 0
    return items


def ranks(rows, labels=None, label_key="label", value_key="n", suffix=""):
    """Rows -> plain ranked rows for the list panels."""
    return [
        {
            "label": (labels or {}).get(
                row[label_key], row[label_key] or "Unknown"
            ),
            "value": "{:,}{}".format(row[value_key] or 0, suffix),
        }
        for row in rows
    ]


def monthly_series(scope="", params=()):
    """Applications per month for the last six months.

    `scope` is extra SQL appended after `application a`, so each dashboard can
    narrow the same query to its own company or committee. Quiet months are
    still returned, so the line keeps six evenly spaced points instead of
    jumping over a month with no applications.
    """
    sql = """
        SELECT date_trunc('month', a.applied_at) AS bucket, COUNT(*) AS n
        FROM application a
        {scope}
        WHERE a.applied_at >= date_trunc('month', now()) - interval '5 months'
        GROUP BY bucket
    """.format(scope=scope)
    counts = {}
    for row in query(sql, params):
        counts[(row["bucket"].year, row["bucket"].month)] = row["n"]

    return month_items(counts)


def score_column(value):
    """A match score as text, or a dash when nothing has been scored."""
    return "-" if value is None else "{:.1f}%".format(float(value))


def month_items(counts):
    """Six monthly points ending this month; quiet months stay at zero."""
    today = date.today()
    items = []
    for back in range(5, -1, -1):
        month, year = today.month - back, today.year
        while month <= 0:
            month, year = month + 12, year - 1
        value = counts.get((year, month), 0)
        items.append({
            "label": calendar.month_abbr[month],
            "value": round(value, 1) if isinstance(value, float) else value,
        })

    peak = max([item["value"] for item in items] or [0])
    for item in items:
        item["pct"] = round(item["value"] * 100 / peak) if peak else 0
    return items


# ---------- response speed ----------
# The employer's first move on an application. Student actions (withdrawing,
# answering an offer) are logged too, but they are not a company response.
FIRST_MOVE = """
    WITH first_move AS (
        SELECT l.application_id, MIN(l.changed_at) AS first_change
        FROM application_status_log l
        WHERE l.new_status IN ('shortlisted', 'interview', 'offered', 'rejected')
        GROUP BY l.application_id
    )
"""


def requested_perspective(role):
    """The perspective picked in the dropdown, or this role's default."""
    allowed = PERSPECTIVES[role]
    picked = request.args.get("view") or DEFAULT_PERSPECTIVE[role]
    return picked if picked in allowed else DEFAULT_PERSPECTIVE[role]


def response_by_company(scope="", params=()):
    """Average hours from an application to the employer's first move, per company."""
    return query(
        FIRST_MOVE + """
        SELECT c.company_name AS label,
               AVG(EXTRACT(EPOCH FROM (f.first_change - a.applied_at)) / 3600) AS hours,
               COUNT(*) AS applications
        FROM application a
        JOIN first_move f ON f.application_id = a.application_id
        JOIN vacancy v ON v.vacancy_id = a.vacancy_id
        JOIN company c ON c.company_id = v.company_id
        {scope}
        GROUP BY c.company_name
        ORDER BY hours
        """.format(scope=scope),
        params,
    )


def response_by_vacancy(where="", params=()):
    """Average hours from an application to the employer's first move, per vacancy."""
    return query(
        FIRST_MOVE + """
        SELECT v.title AS label,
               AVG(EXTRACT(EPOCH FROM (f.first_change - a.applied_at)) / 3600) AS hours,
               COUNT(*) AS applications
        FROM application a
        JOIN first_move f ON f.application_id = a.application_id
        JOIN vacancy v ON v.vacancy_id = a.vacancy_id
        {where}
        GROUP BY v.title
        ORDER BY hours
        """.format(where=where),
        params,
    )


def response_months(scope="", params=()):
    """Average hours to the employer's first move, for each of the last six months."""
    rows = query(
        FIRST_MOVE + """
        SELECT date_trunc('month', a.applied_at) AS bucket,
               AVG(EXTRACT(EPOCH FROM (f.first_change - a.applied_at)) / 3600) AS hours
        FROM application a
        JOIN first_move f ON f.application_id = a.application_id
        {scope}
        WHERE a.applied_at >= date_trunc('month', now()) - interval '5 months'
        GROUP BY bucket
        """.format(scope=scope),
        params,
    )

    counts = {}
    for row in rows:
        if row["hours"] is not None:
            counts[(row["bucket"].year, row["bucket"].month)] = float(row["hours"])

    items = month_items(counts)
    for item in items:
        item["suffix"] = " h"
    return items


def hours_items(rows, limit=None):
    """Ranked bars whose value is a number of hours."""
    items = bars(rows[:limit] if limit else rows, label_key="label", value_key="hours")
    for item in items:
        item["value"] = round(float(item["value"] or 0), 1)
        item["suffix"] = " h"
    return items


def hour_ranks(rows, limit=5, slowest=False):
    """The first (or last) few companies in a response-time ranking."""
    picked = sorted(rows, key=lambda row: row["hours"], reverse=slowest)[:limit]
    return [
        {
            "label": row["label"] or "Unknown",
            "value": "{:,.1f} h".format(float(row["hours"] or 0)),
        }
        for row in picked
    ]


def funnel_rows(scope="", params=()):
    """How many applications ever reached each stage."""
    rows = query(
        """
        SELECT l.new_status AS label, COUNT(DISTINCT l.application_id) AS n
        FROM application_status_log l
        JOIN application a ON a.application_id = l.application_id
        {scope}
        GROUP BY l.new_status
        """.format(scope=scope),
        params,
    )
    counts = {row["label"]: row["n"] for row in rows}

    if not counts.get("applied"):
        counts["applied"] = query(
            "SELECT COUNT(*) AS n FROM application a {scope}".format(scope=scope),
            params,
            one=True,
        )["n"]

    return [
        {"label": label, "n": counts.get(key, 0)}
        for key, label in (
            ("applied", "Applied"),
            ("shortlisted", "Shortlisted"),
            ("interview", "Interview"),
            ("offered", "Offer made"),
            ("accepted", "Accepted"),
        )
    ]


def offer_outcomes(scope="", params=()):
    """Offers by answer, and how long students took to answer them."""
    rows = query(
        """
        SELECT o.offer_status AS label, COUNT(*) AS n
        FROM offer o
        JOIN application a ON a.application_id = o.application_id
        {scope}
        GROUP BY o.offer_status
        ORDER BY n DESC
        """.format(scope=scope),
        params,
    )
    wait = query(
        """
        SELECT AVG(EXTRACT(EPOCH FROM (o.responded_at - o.issued_at)) / 86400) AS days,
               COUNT(*) AS answered
        FROM offer o
        JOIN application a ON a.application_id = o.application_id
        {scope}
        WHERE o.responded_at IS NOT NULL
        """.format(scope=scope),
        params,
        one=True,
    )
    return rows, wait


def answer_list(wait):
    """Rows describing how long students took to answer their offers."""
    rows = []
    if wait and wait["answered"]:
        rows.append({"label": "Offers answered", "value": "{:,}".format(wait["answered"])})
        rows.append({
            "label": "Average time to answer",
            "value": "{:,.1f} days".format(float(wait["days"] or 0)),
        })
    return rows


# ---------- chart shapes ----------
# Bars run from the deepest colour for the biggest value down to the palest for
# the smallest, so the ranking is readable without looking at the numbers.
RANK_COLORS = (
    "#172554", "#1e3a8a", "#1d4ed8", "#2563eb",
    "#3b82f6", "#60a5fa", "#93c5fd", "#bfdbfe",
)

# Pie slices stay inside the brand's blue/slate family so dashboards read as
# one system; contrast between neighbouring slices keeps them distinguishable.
SLICE_COLORS = (
    "#14213D", "#1E3A8A", "#2563EB", "#3B82F6",
    "#60A5FA", "#93C5FD", "#BFDBFE", "#64748B",
)


def _rank_paint(items):
    """Give the biggest item the deepest colour and the smallest the palest."""
    order = sorted(range(len(items)), key=lambda index: -items[index]["value"])
    for rank, index in enumerate(order):
        items[index]["color"] = RANK_COLORS[min(rank, len(RANK_COLORS) - 1)]
    return items


def _slug(value):
    """A stable, URL-safe id for a chart panel."""
    return re.sub(r"[^a-z0-9]+", "-", (value or "").lower()).strip("-") or "chart"


def build_panel(title, items, kind="columns", unit="", description=None):
    """One chart panel.

    kind decides the drawing: `line` (area chart over months), `donut` (share
    of a total), `hbars` (ranked horizontal bars) or `columns` (vertical bars).
    `description` is a short plain-language explanation shown under the title.
    """
    total = sum((item.get("value") or 0) for item in (items or []))
    panel = {"title": title, "kind": kind, "data": items, "unit": unit,
             "description": description, "id": _slug(title), "total": "{:,}".format(total)}
    if not items:
        panel["data"] = []
        return panel

    if kind == "line":
        count = len(items)
        points = []
        for index, item in enumerate(items):
            x = 50.0 if count == 1 else round(100 * index / (count - 1), 2)
            points.append({"x": x, "y": round(100 - item["pct"], 2)})
        panel["points"] = points
        panel["poly"] = " ".join(
            "{}, {}".format(point["x"], point["y"]) for point in points
        )
        panel["area"] = "0, 100 " + panel["poly"] + " 100, 100"
        panel["peak"] = "{:,}".format(max(item["value"] for item in items))
        return panel

    if kind == "donut":
        live = sorted(
            [item for item in items if item["value"]], key=lambda item: -item["value"]
        )
        if not live:
            panel["data"] = []
            return panel

        total = sum(item["value"] for item in live)
        cursor = 0.0
        for index, item in enumerate(live):
            item["color"] = SLICE_COLORS[min(index, len(SLICE_COLORS) - 1)]
            share = item["value"] * 100 / total
            item["share"] = round(share, 1)
            item["dash"] = "{:.3f} {:.3f}".format(share, max(0.0, 100 - share))
            item["offset"] = "{:.3f}".format(-cursor)
            cursor += share
        panel["data"] = live
        panel["total"] = "{:,}".format(total)
        return panel

    _rank_paint(items)
    return panel


def card(label, value):
    return {"label": label, "value": value}


def count_card(label, value):
    return card(label, "{:,}".format(value or 0))


# ---------- entry point ----------
@bp.route("/")
def index():
    """Send whoever clicked "Analytics" to the dashboard for their role."""
    user = signed_in_user()
    if not user:
        return redirect(url_for("login.login"))

    target = DASHBOARDS.get(user["role"])
    if not target:
        abort(403)

    return redirect(url_for(target))


# ---------- administrator: whole platform ----------
def _admin_platform():
    totals = query(
        """
        SELECT
            (SELECT COUNT(*) FROM users)       AS accounts,
            (SELECT COUNT(*) FROM company)     AS companies,
            (SELECT COUNT(*) FROM vacancy)     AS vacancies,
            (SELECT COUNT(*) FROM application) AS applications,
            (SELECT COUNT(*) FROM offer)       AS offers,
            (SELECT COUNT(*) FROM placement)   AS placements,
            (SELECT AVG(total_score) FROM match_result) AS avg_match
        """,
        one=True,
    )

    cards = [
        count_card("Accounts", totals["accounts"]),
        count_card("Companies", totals["companies"]),
        count_card("Vacancies", totals["vacancies"]),
        count_card("Applications", totals["applications"]),
        count_card("Offers", totals["offers"]),
        count_card("Placements", totals["placements"]),
        card("Average match score", score_column(totals["avg_match"])),
    ]

    accounts = query(
        "SELECT role AS label, COUNT(*) AS n FROM users GROUP BY role ORDER BY n DESC"
    )
    statuses = query(
        """
        SELECT account_status AS label, COUNT(*) AS n
        FROM users GROUP BY account_status ORDER BY n DESC
        """
    )
    companies = query(
        """
        SELECT verification_status AS label, COUNT(*) AS n
        FROM company GROUP BY verification_status ORDER BY n DESC
        """
    )
    vacancies = query(
        "SELECT status AS label, COUNT(*) AS n FROM vacancy GROUP BY status ORDER BY n DESC"
    )
    applications = query(
        """
        SELECT status AS label, COUNT(*) AS n
        FROM application GROUP BY status ORDER BY n DESC
        """
    )

    placements = query(
        "SELECT placement_status AS label, COUNT(*) AS n FROM placement GROUP BY placement_status ORDER BY n DESC"
    )
    interviews = query(
        "SELECT interview_status AS label, COUNT(*) AS n FROM interview GROUP BY interview_status ORDER BY n DESC"
    )
    match_bands = query(
        """
        SELECT CASE
                   WHEN total_score >= 85 THEN '85 and above'
                   WHEN total_score >= 70 THEN '70 - 84'
                   WHEN total_score >= 55 THEN '55 - 69'
                   ELSE 'Below 55'
               END AS label,
               COUNT(*) AS n
        FROM match_result
        GROUP BY label
        ORDER BY MIN(total_score) DESC
        """
    )
    vac_programmes = query(
        """
        SELECT COALESCE(NULLIF(programme, ''), 'Unspecified') AS label, COUNT(*) AS n
        FROM vacancy WHERE deleted_at IS NULL GROUP BY label ORDER BY n DESC LIMIT 8
        """
    )

    panels = [
        build_panel("Applications received each month", monthly_series(), kind="line",
                    description="Applications submitted across the whole platform, month by month."),
        build_panel(
            "Applications by status", bars(applications, APPLICATION_STATUS),
            kind="donut", unit="applications",
            description="How every application currently stands.",
        ),
        build_panel("Accounts by role", bars(accounts, ROLE_LABELS), kind="hbars",
                    description="Registered accounts grouped by role."),
        build_panel("Accounts by status", bars(statuses, ACCOUNT_STATUS), kind="columns",
                    description="Account states such as active, pending or locked."),
        build_panel(
            "Company verification", bars(companies, VERIFICATION),
            kind="donut", unit="companies",
            description="Verification progress of registered companies.",
        ),
        build_panel("Vacancies by status", bars(vacancies, VACANCY_STATUS), kind="hbars",
                    description="Vacancy lifecycle stages."),
        build_panel("Placements by status", bars(placements, PLACEMENT_STATUS), kind="donut",
                    unit="placements", description="Outcome of confirmed placements."),
        build_panel("Interviews by status", bars(interviews), kind="hbars",
                    description="Scheduled and completed interviews."),
        build_panel("Match scores", bars(match_bands), kind="columns",
                    description="Distribution of applicant match scores."),
        build_panel("Vacancies by programme", bars(vac_programmes), kind="hbars",
                    description="Vacancies grouped by target programme."),
    ]

    busiest = query(
        """
        SELECT c.company_name AS label, COUNT(a.application_id) AS n
        FROM application a
        JOIN vacancy v ON v.vacancy_id = a.vacancy_id
        JOIN company c ON c.company_id = v.company_id
        GROUP BY c.company_name
        ORDER BY n DESC
        LIMIT 6
        """
    )
    skills = query(
        """
        SELECT s.skill_name AS label, COUNT(*) AS n
        FROM vacancy_skill vs
        JOIN skill s ON s.skill_id = vs.skill_id
        GROUP BY s.skill_name
        ORDER BY n DESC
        LIMIT 8
        """
    )

    lists = [
        {"title": "Companies receiving the most applications", "rows": ranks(busiest)},
        {"title": "Skills most in demand", "rows": ranks(skills)},
    ]
    return cards, panels, lists, "Every account, company, vacancy and application on the platform."


# ---------- administrator: students ----------
def _admin_students():
    totals = query(
        """
        SELECT
            (SELECT COUNT(*) FROM student) AS students,
            (SELECT COUNT(*) FROM student WHERE profile_status='confirmed') AS confirmed,
            (SELECT COUNT(DISTINCT student_id) FROM student_cv WHERE is_active) AS cvs,
            (SELECT COUNT(*) FROM application) AS applications,
            (SELECT COUNT(*) FROM placement) AS placements,
            (SELECT AVG(total_score) FROM match_result) AS avg_match
        """,
        one=True,
    )

    cards = [
        count_card("Students", totals["students"]),
        count_card("Confirmed profiles", totals["confirmed"]),
        count_card("CVs on file", totals["cvs"]),
        count_card("Applications", totals["applications"]),
        count_card("Placements", totals["placements"]),
        card("Average match score", score_column(totals["avg_match"])),
    ]

    programmes = query(
        """
        SELECT programme AS label, COUNT(*) AS n
        FROM student GROUP BY programme ORDER BY n DESC
        """
    )
    profiles = query(
        """
        SELECT profile_status AS label, COUNT(*) AS n
        FROM student GROUP BY profile_status ORDER BY n DESC
        """
    )
    bands = query(
        """
        SELECT CASE
                   WHEN cgpa >= 3.75 THEN '3.75 and above'
                   WHEN cgpa >= 3.50 THEN '3.50 - 3.74'
                   WHEN cgpa >= 3.00 THEN '3.00 - 3.49'
                   ELSE 'Below 3.00'
               END AS label,
               COUNT(*) AS n
        FROM student
        WHERE cgpa IS NOT NULL
        GROUP BY label
        ORDER BY MIN(cgpa) DESC
        """
    )
    match_bands = query(
        """
        SELECT CASE
                   WHEN total_score >= 85 THEN '85 and above'
                   WHEN total_score >= 70 THEN '70 - 84'
                   WHEN total_score >= 55 THEN '55 - 69'
                   ELSE 'Below 55'
               END AS label,
               COUNT(*) AS n
        FROM match_result
        GROUP BY label
        ORDER BY MIN(total_score) DESC
        """
    )
    app_programmes = query(
        """
        SELECT COALESCE(NULLIF(v.programme, ''), 'Unspecified') AS label, COUNT(*) AS n
        FROM application a JOIN vacancy v ON v.vacancy_id = a.vacancy_id
        GROUP BY label ORDER BY n DESC LIMIT 8
        """
    )

    panels = [
        build_panel("Applications from students each month", monthly_series(), kind="line",
                    description="Applications submitted by students over time."),
        build_panel("Students by programme", bars(programmes), kind="hbars",
                    description="Registered students grouped by programme."),
        build_panel(
            "Student profile status", bars(profiles, PROFILE_STATUS),
            kind="donut", unit="students",
            description="Profile confirmation progress.",
        ),
        build_panel("Students by CGPA band", bars(bands), kind="columns",
                    description="CGPA distribution across students."),
        build_panel("Match scores", bars(match_bands), kind="columns",
                    description="Distribution of match scores for applications."),
        build_panel("Applications by programme", bars(app_programmes), kind="hbars",
                    description="Applications grouped by vacancy programme."),
    ]

    active = query(
        """
        SELECT s.full_name AS label, COUNT(a.application_id) AS n
        FROM student s
        LEFT JOIN application a ON a.student_id = s.student_id
        GROUP BY s.full_name
        ORDER BY n DESC
        LIMIT 6
        """
    )
    skills = query(
        """
        SELECT sk.skill_name AS label, COUNT(*) AS n
        FROM student_skill ss
        JOIN skill sk ON sk.skill_id = ss.skill_id
        GROUP BY sk.skill_name
        ORDER BY n DESC
        LIMIT 8
        """
    )

    lists = [
        {"title": "Most active students", "rows": ranks(active)},
        {"title": "Skills across all students", "rows": ranks(skills)},
    ]
    return cards, panels, lists, "Profiles, skills, applications and placements across all students."


# ---------- administrator: employers ----------
def _admin_employers():
    totals = query(
        """
        SELECT
            (SELECT COUNT(*) FROM company) AS companies,
            (SELECT COUNT(*) FROM company WHERE verification_status='approved') AS verified,
            (SELECT COUNT(*) FROM vacancy WHERE status='published') AS open_vacancies,
            (SELECT COUNT(*) FROM application) AS applications,
            (SELECT COUNT(*) FROM offer) AS offers,
            (SELECT COUNT(*) FROM placement) AS placements
        """,
        one=True,
    )

    cards = [
        count_card("Companies", totals["companies"]),
        count_card("Verified companies", totals["verified"]),
        count_card("Open vacancies", totals["open_vacancies"]),
        count_card("Applications", totals["applications"]),
        count_card("Offers", totals["offers"]),
        count_card("Placements", totals["placements"]),
    ]

    companies = query(
        """
        SELECT verification_status AS label, COUNT(*) AS n
        FROM company GROUP BY verification_status ORDER BY n DESC
        """
    )
    vacancies = query(
        "SELECT status AS label, COUNT(*) AS n FROM vacancy GROUP BY status ORDER BY n DESC"
    )
    offers, wait = offer_outcomes()
    ranking = response_by_company()
    industries = query(
        "SELECT COALESCE(NULLIF(industry, ''), 'Unspecified') AS label, COUNT(*) AS n FROM company GROUP BY label ORDER BY n DESC LIMIT 8"
    )
    interviews = query(
        "SELECT interview_status AS label, COUNT(*) AS n FROM interview GROUP BY interview_status ORDER BY n DESC"
    )
    match_bands = query(
        """
        SELECT CASE
                   WHEN total_score >= 85 THEN '85 and above'
                   WHEN total_score >= 70 THEN '70 - 84'
                   WHEN total_score >= 55 THEN '55 - 69'
                   ELSE 'Below 55'
               END AS label,
               COUNT(*) AS n
        FROM match_result
        GROUP BY label
        ORDER BY MIN(total_score) DESC
        """
    )
    vac_programmes = query(
        """
        SELECT COALESCE(NULLIF(programme, ''), 'Unspecified') AS label, COUNT(*) AS n
        FROM vacancy WHERE deleted_at IS NULL GROUP BY label ORDER BY n DESC LIMIT 8
        """
    )

    panels = [
        build_panel("Applications received each month", monthly_series(), kind="line",
                    description="Applications received across all companies."),
        build_panel(
            "Company verification", bars(companies, VERIFICATION),
            kind="donut", unit="companies",
            description="Verification status of companies.",
        ),
        build_panel("Vacancies by status", bars(vacancies, VACANCY_STATUS), kind="hbars",
                    description="Vacancy lifecycle stages."),
        build_panel(
            "Average hours to the employer's first move, by company (lower is better)",
            hours_items(ranking, 8), kind="hbars",
            description="Response speed per company.",
        ),
        build_panel(
            "Offer outcomes", bars(offers, OFFER_STATUS), kind="donut", unit="offers",
            description="Student answers to offers.",
        ),
        build_panel("Companies by industry", bars(industries), kind="hbars",
                    description="Companies grouped by industry."),
        build_panel("Interviews by status", bars(interviews), kind="hbars",
                    description="Interview progress."),
        build_panel("Match scores", bars(match_bands), kind="columns",
                    description="Distribution of match scores."),
        build_panel("Vacancies by programme", bars(vac_programmes), kind="hbars",
                    description="Vacancies grouped by programme."),
    ]

    lists = [
        {"title": "Answers fastest", "rows": hour_ranks(ranking, 5)},
        {"title": "Slowest to answer", "rows": hour_ranks(ranking, 5, slowest=True)},
        {"title": "How quickly students answer offers", "rows": answer_list(wait)},
    ]
    return cards, panels, lists, "Company verification, vacancies, response speed and offers."


# ---------- administrator: committee members ----------
def _admin_committee():
    totals = query(
        """
        SELECT
            (SELECT COUNT(*) FROM committee) AS members,
            (SELECT COUNT(*) FROM student WHERE committee_id IS NOT NULL) AS students,
            (SELECT COUNT(*) FROM application) AS applications,
            (SELECT COUNT(*) FROM offer) AS offers,
            (SELECT COUNT(*) FROM placement) AS placements
        """,
        one=True,
    )

    cards = [
        count_card("Committee members", totals["members"]),
        count_card("Students supervised", totals["students"]),
        count_card("Applications", totals["applications"]),
        count_card("Offers", totals["offers"]),
        count_card("Placements", totals["placements"]),
    ]

    load = query(
        """
        SELECT c.full_name AS label, COUNT(s.student_id) AS n
        FROM committee c
        LEFT JOIN student s ON s.committee_id = c.committee_id
        GROUP BY c.full_name
        ORDER BY n DESC
        """
    )
    placements = query(
        """
        SELECT placement_status AS label, COUNT(*) AS n
        FROM placement GROUP BY placement_status ORDER BY n DESC
        """
    )
    offers, wait = offer_outcomes(
        "JOIN student s ON s.student_id = a.student_id AND s.committee_id IS NOT NULL"
    )
    scope = """
        JOIN student s ON s.student_id = a.student_id
        AND s.committee_id IS NOT NULL
    """
    match_bands = query(
        """
        SELECT CASE
                   WHEN m.total_score >= 85 THEN '85 and above'
                   WHEN m.total_score >= 70 THEN '70 - 84'
                   WHEN m.total_score >= 55 THEN '55 - 69'
                   ELSE 'Below 55'
               END AS label,
               COUNT(*) AS n
        FROM match_result m
        JOIN application a ON a.application_id = m.application_id
        JOIN student s ON s.student_id = a.student_id
        WHERE s.committee_id IS NOT NULL
        GROUP BY label
        ORDER BY MIN(m.total_score) DESC
        """
    )
    interviews = query(
        """
        SELECT i.interview_status AS label, COUNT(*) AS n
        FROM interview i
        JOIN application a ON a.application_id = i.application_id
        JOIN student s ON s.student_id = a.student_id
        WHERE s.committee_id IS NOT NULL
        GROUP BY i.interview_status ORDER BY n DESC
        """
    )

    panels = [
        build_panel(
            "Applications from supervised students each month",
            monthly_series(scope), kind="line",
            description="Applications submitted by supervised students.",
        ),
        build_panel("Students per committee member", bars(load), kind="hbars",
                    description="Supervision load per committee member."),
        build_panel(
            "Placements", bars(placements, PLACEMENT_STATUS),
            kind="donut", unit="placements",
            description="Placement outcomes for supervised students.",
        ),
        build_panel(
            "Offers to supervised students", bars(offers, OFFER_STATUS),
            kind="donut", unit="offers",
            description="Offer answers from supervised students.",
        ),
        build_panel("Match scores", bars(match_bands), kind="columns",
                    description="Match score distribution for supervised students."),
        build_panel("Interviews by status", bars(interviews), kind="hbars",
                    description="Interview progress for supervised students."),
    ]

    companies = query(
        """
        SELECT c.company_name AS label, COUNT(*) AS n
        FROM application a
        JOIN student s ON s.student_id = a.student_id
        JOIN vacancy v ON v.vacancy_id = a.vacancy_id
        JOIN company c ON c.company_id = v.company_id
        WHERE s.committee_id IS NOT NULL
        GROUP BY c.company_name
        ORDER BY n DESC
        LIMIT 6
        """
    )

    lists = [
        {"title": "Committee members by students supervised", "rows": ranks(load)},
        {"title": "Companies students applied to", "rows": ranks(companies)},
        {"title": "How quickly students answer offers", "rows": answer_list(wait)},
    ]
    return cards, panels, lists, "Supervision load and placements for every committee member."


@bp.route("/admin")
@role_required("admin")
def admin_dashboard():
    """Platform-wide activity, or the same analytics narrowed to one group."""
    perspective = requested_perspective("admin")
    builders = {
        "platform": _admin_platform,
        "students": _admin_students,
        "employers": _admin_employers,
        "committee": _admin_committee,
    }
    cards, panels, lists, note = builders[perspective]()

    pending_count = query(
        "SELECT COUNT(*) AS n FROM company WHERE verification_status='pending'",
        one=True,
    )["n"]

    return render_template(
        "analytics/admin.html",
        admin=g.analytics_user,
        pending_count=pending_count,
        cards=cards,
        panels=panels,
        lists=lists,
        views=PERSPECTIVES["admin"],
        view=perspective,
        note=note,
    )


# ---------- employer: my company ----------
def _employer_company(company):
    params = {"cid": company["company_id"]}

    totals = query(
        """
        SELECT
            (SELECT COUNT(*) FROM vacancy v
             WHERE v.company_id=%(cid)s) AS vacancies,
            (SELECT COUNT(*) FROM application a
             JOIN vacancy v ON v.vacancy_id = a.vacancy_id
             WHERE v.company_id=%(cid)s) AS applications,
            (SELECT COUNT(*) FROM offer o
             JOIN application a ON a.application_id = o.application_id
             JOIN vacancy v ON v.vacancy_id = a.vacancy_id
             WHERE v.company_id=%(cid)s) AS offers,
            (SELECT COUNT(*) FROM placement p
             JOIN offer o ON o.offer_id = p.offer_id
             JOIN application a ON a.application_id = o.application_id
             JOIN vacancy v ON v.vacancy_id = a.vacancy_id
             WHERE v.company_id=%(cid)s) AS placements,
            (SELECT AVG(m.total_score) FROM match_result m
             JOIN application a ON a.application_id = m.application_id
             JOIN vacancy v ON v.vacancy_id = a.vacancy_id
             WHERE v.company_id=%(cid)s) AS avg_match
        """,
        params,
        one=True,
    )

    cards = [
        count_card("Vacancies", totals["vacancies"]),
        count_card("Applications", totals["applications"]),
        count_card("Offers made", totals["offers"]),
        count_card("Placements", totals["placements"]),
        card("Average match score", score_column(totals["avg_match"])),
    ]

    scope = """
        JOIN vacancy v ON v.vacancy_id = a.vacancy_id
        AND v.company_id = %(cid)s
    """

    applications = query(
        """
        SELECT a.status AS label, COUNT(*) AS n
        FROM application a
        JOIN vacancy v ON v.vacancy_id = a.vacancy_id
        WHERE v.company_id=%(cid)s
        GROUP BY a.status
        ORDER BY n DESC
        """,
        params,
    )
    vacancies = query(
        """
        SELECT status AS label, COUNT(*) AS n
        FROM vacancy WHERE company_id=%(cid)s
        GROUP BY status ORDER BY n DESC
        """,
        params,
    )
    offers = query(
        """
        SELECT o.offer_status AS label, COUNT(*) AS n
        FROM offer o
        JOIN application a ON a.application_id = o.application_id
        JOIN vacancy v ON v.vacancy_id = a.vacancy_id
        WHERE v.company_id=%(cid)s
        GROUP BY o.offer_status ORDER BY n DESC
        """,
        params,
    )
    interviews = query(
        """
        SELECT i.interview_status AS label, COUNT(*) AS n
        FROM interview i
        JOIN application a ON a.application_id = i.application_id
        JOIN vacancy v ON v.vacancy_id = a.vacancy_id
        WHERE v.company_id=%(cid)s
        GROUP BY i.interview_status ORDER BY n DESC
        """,
        params,
    )
    match_bands = query(
        """
        SELECT CASE
                   WHEN m.total_score >= 85 THEN '85 and above'
                   WHEN m.total_score >= 70 THEN '70 - 84'
                   WHEN m.total_score >= 55 THEN '55 - 69'
                   ELSE 'Below 55'
               END AS label,
               COUNT(*) AS n
        FROM match_result m
        JOIN application a ON a.application_id = m.application_id
        JOIN vacancy v ON v.vacancy_id = a.vacancy_id
        WHERE v.company_id=%(cid)s
        GROUP BY label
        ORDER BY MIN(m.total_score) DESC
        """,
        params,
    )
    vac_programmes = query(
        """
        SELECT COALESCE(NULLIF(programme, ''), 'Unspecified') AS label, COUNT(*) AS n
        FROM vacancy WHERE company_id=%(cid)s GROUP BY label ORDER BY n DESC LIMIT 8
        """,
        params,
    )

    ranking = response_by_vacancy("WHERE v.company_id=%(cid)s", params)
    panels = [
        build_panel(
            "Applications received each month", monthly_series(scope, params), kind="line",
            description="Applications received by your company over time.",
        ),
        build_panel(
            "Applications by status", bars(applications, APPLICATION_STATUS),
            kind="donut", unit="applications",
            description="Status of applications to your vacancies.",
        ),
        build_panel("Your vacancies by status", bars(vacancies, VACANCY_STATUS), kind="hbars",
                    description="Lifecycle of your vacancies."),
        build_panel(
            "Average hours to your first move, by vacancy (lower is better)",
            hours_items(ranking, 8), kind="hbars",
            description="Response speed per vacancy.",
        ),
        build_panel(
            "Average hours to your first move, month by month (lower is better)",
            response_months(scope, params), kind="line",
            description="Your response speed trend.",
        ),
        build_panel("Offer outcomes", bars(offers, OFFER_STATUS), kind="donut", unit="offers",
                    description="Student answers to your offers."),
        build_panel("Interviews by status", bars(interviews), kind="hbars",
                    description="Interview progress for your applicants."),
        build_panel("Match scores", bars(match_bands), kind="columns",
                    description="Match score distribution of your applicants."),
        build_panel("Vacancies by programme", bars(vac_programmes), kind="hbars",
                    description="Your vacancies grouped by programme."),
    ]

    best = query(
        """
        SELECT s.full_name AS label, ROUND(m.total_score::numeric, 1) AS n
        FROM match_result m
        JOIN application a ON a.application_id = m.application_id
        JOIN vacancy v ON v.vacancy_id = a.vacancy_id
        JOIN student s ON s.student_id = a.student_id
        WHERE v.company_id=%(cid)s
        ORDER BY m.total_score DESC
        LIMIT 6
        """,
        params,
    )
    skills = query(
        """
        SELECT sk.skill_name AS label, COUNT(*) AS n
        FROM application a
        JOIN vacancy v ON v.vacancy_id = a.vacancy_id
        JOIN student_skill ss ON ss.student_id = a.student_id
        JOIN skill sk ON sk.skill_id = ss.skill_id
        WHERE v.company_id=%(cid)s
        GROUP BY sk.skill_name
        ORDER BY n DESC
        LIMIT 8
        """,
        params,
    )

    lists = [
        {"title": "Strongest applicants", "rows": ranks(best, suffix="%")},
        {"title": "Skills among your applicants", "rows": ranks(skills)},
        {"title": "Vacancies you answer fastest", "rows": hour_ranks(ranking, 4)},
        {"title": "Vacancies waiting longest", "rows": hour_ranks(ranking, 4, slowest=True)},
    ]
    return cards, panels, lists, (
        "Recruitment activity for {}: vacancies, applications, response speed "
        "and match scores.".format(company["company_name"])
    )


# ---------- employer: my applicants ----------
def _employer_applicants(company):
    params = {"cid": company["company_id"]}

    totals = query(
        """
        SELECT
            (SELECT COUNT(DISTINCT a.student_id) FROM application a
             JOIN vacancy v ON v.vacancy_id = a.vacancy_id
             WHERE v.company_id=%(cid)s) AS applicants,
            (SELECT COUNT(*) FROM application a
             JOIN vacancy v ON v.vacancy_id = a.vacancy_id
             WHERE v.company_id=%(cid)s
               AND a.status IN ('shortlisted','interview','offered','accepted')) AS advanced,
            (SELECT COUNT(*) FROM interview i
             JOIN application a ON a.application_id = i.application_id
             JOIN vacancy v ON v.vacancy_id = a.vacancy_id
             WHERE v.company_id=%(cid)s) AS interviews,
            (SELECT COUNT(*) FROM offer o
             JOIN application a ON a.application_id = o.application_id
             JOIN vacancy v ON v.vacancy_id = a.vacancy_id
             WHERE v.company_id=%(cid)s) AS offers,
            (SELECT AVG(m.total_score) FROM match_result m
             JOIN application a ON a.application_id = m.application_id
             JOIN vacancy v ON v.vacancy_id = a.vacancy_id
             WHERE v.company_id=%(cid)s) AS avg_match
        """,
        params,
        one=True,
    )

    cards = [
        count_card("Applicants", totals["applicants"]),
        count_card("Shortlisted or further", totals["advanced"]),
        count_card("Interviews", totals["interviews"]),
        count_card("Offers", totals["offers"]),
        card("Average match score", score_column(totals["avg_match"])),
    ]

    scope = """
        JOIN vacancy v ON v.vacancy_id = a.vacancy_id
        AND v.company_id = %(cid)s
    """

    programmes = query(
        """
        SELECT s.programme AS label, COUNT(DISTINCT a.student_id) AS n
        FROM application a
        JOIN vacancy v ON v.vacancy_id = a.vacancy_id
        JOIN student s ON s.student_id = a.student_id
        WHERE v.company_id=%(cid)s
        GROUP BY s.programme
        ORDER BY n DESC
        """,
        params,
    )
    bands = query(
        """
        SELECT CASE
                   WHEN m.total_score >= 85 THEN '85%% and above'
                   WHEN m.total_score >= 70 THEN '70 - 84%%'
                   WHEN m.total_score >= 55 THEN '55 - 69%%'
                   ELSE 'Below 55%%'
               END AS label,
               COUNT(*) AS n
        FROM match_result m
        JOIN application a ON a.application_id = m.application_id
        JOIN vacancy v ON v.vacancy_id = a.vacancy_id
        WHERE v.company_id=%(cid)s
        GROUP BY label
        ORDER BY MIN(m.total_score) DESC
        """,
        params,
    )
    cgpa_bands = query(
        """
        SELECT CASE
                   WHEN s.cgpa >= 3.75 THEN '3.75 and above'
                   WHEN s.cgpa >= 3.50 THEN '3.50 - 3.74'
                   WHEN s.cgpa >= 3.00 THEN '3.00 - 3.49'
                   ELSE 'Below 3.00'
               END AS label,
               COUNT(DISTINCT a.student_id) AS n
        FROM application a
        JOIN vacancy v ON v.vacancy_id = a.vacancy_id
        JOIN student s ON s.student_id = a.student_id
        WHERE v.company_id=%(cid)s AND s.cgpa IS NOT NULL
        GROUP BY label
        ORDER BY MIN(s.cgpa) DESC
        """,
        params,
    )
    interviews = query(
        """
        SELECT i.interview_status AS label, COUNT(*) AS n
        FROM interview i
        JOIN application a ON a.application_id = i.application_id
        JOIN vacancy v ON v.vacancy_id = a.vacancy_id
        WHERE v.company_id=%(cid)s
        GROUP BY i.interview_status ORDER BY n DESC
        """,
        params,
    )
    stages = funnel_rows(scope, params)

    panels = [
        build_panel(
            "Applicants each month", monthly_series(scope, params), kind="line",
            description="Applicants to your company over time.",
        ),
        build_panel("Applicants by programme", bars(programmes), kind="hbars",
                    description="Applicants grouped by programme."),
        build_panel("Applicants by match score", bars(bands), kind="columns",
                    description="Match score distribution of applicants."),
        build_panel(
            "How far applicants get", bars(stages, label_key="label", value_key="n"),
            kind="columns",
            description="Funnel from applied to accepted.",
        ),
        build_panel("Applicants by CGPA band", bars(cgpa_bands), kind="columns",
                    description="CGPA distribution of applicants."),
        build_panel("Interviews by status", bars(interviews), kind="hbars",
                    description="Interview progress for applicants."),
    ]

    best = query(
        """
        SELECT s.full_name AS label, ROUND(m.total_score::numeric, 1) AS n
        FROM match_result m
        JOIN application a ON a.application_id = m.application_id
        JOIN vacancy v ON v.vacancy_id = a.vacancy_id
        JOIN student s ON s.student_id = a.student_id
        WHERE v.company_id=%(cid)s
        ORDER BY m.total_score DESC
        LIMIT 6
        """,
        params,
    )
    skills = query(
        """
        SELECT sk.skill_name AS label, COUNT(*) AS n
        FROM application a
        JOIN vacancy v ON v.vacancy_id = a.vacancy_id
        JOIN student_skill ss ON ss.student_id = a.student_id
        JOIN skill sk ON sk.skill_id = ss.skill_id
        WHERE v.company_id=%(cid)s
        GROUP BY sk.skill_name
        ORDER BY n DESC
        LIMIT 8
        """,
        params,
    )

    lists = [
        {"title": "Strongest applicants", "rows": ranks(best, suffix="%")},
        {"title": "Skills among your applicants", "rows": ranks(skills)},
    ]
    return cards, panels, lists, (
        "The students who applied to {}: programmes, match scores, skills "
        "and how far they get.".format(company["company_name"])
    )


@bp.route("/employer")
@role_required("employer")
def employer_dashboard():
    """Recruitment activity for the signed-in company only."""
    company = query(
        "SELECT * FROM company WHERE user_id=%s", (g.analytics_user["user_id"],), one=True
    )
    if not company:
        abort(403)

    perspective = requested_perspective("employer")
    builders = {"company": _employer_company, "applicants": _employer_applicants}
    cards, panels, lists, note = builders[perspective](company)

    return render_template(
        "analytics/employer.html",
        company=company,
        cards=cards,
        panels=panels,
        lists=lists,
        views=PERSPECTIVES["employer"],
        view=perspective,
        note=note,
    )


# ---------- committee: my students ----------
def _committee_students(committee):
    params = {"committee_id": committee["committee_id"]}

    totals = query(
        """
        SELECT
            (SELECT COUNT(*) FROM student s
             WHERE s.committee_id=%(committee_id)s) AS students,
            (SELECT COUNT(*) FROM application a
             JOIN student s ON s.student_id = a.student_id
             WHERE s.committee_id=%(committee_id)s) AS applications,
            (SELECT COUNT(*) FROM offer o
             JOIN application a ON a.application_id = o.application_id
             JOIN student s ON s.student_id = a.student_id
             WHERE s.committee_id=%(committee_id)s) AS offers,
            (SELECT COUNT(*) FROM placement p
             JOIN offer o ON o.offer_id = p.offer_id
             JOIN application a ON a.application_id = o.application_id
             JOIN student s ON s.student_id = a.student_id
             WHERE s.committee_id=%(committee_id)s) AS placements,
            (SELECT AVG(m.total_score) FROM match_result m
             JOIN application a ON a.application_id = m.application_id
             JOIN student s ON s.student_id = a.student_id
             WHERE s.committee_id=%(committee_id)s) AS avg_match
        """,
        params,
        one=True,
    )

    cards = [
        count_card("Students supervised", totals["students"]),
        count_card("Applications", totals["applications"]),
        count_card("Offers", totals["offers"]),
        count_card("Placements", totals["placements"]),
        card("Average match score", score_column(totals["avg_match"])),
    ]

    scope = """
        JOIN student s ON s.student_id = a.student_id
        AND s.committee_id = %(committee_id)s
    """

    profiles = query(
        """
        SELECT profile_status AS label, COUNT(*) AS n
        FROM student WHERE committee_id=%(committee_id)s
        GROUP BY profile_status ORDER BY n DESC
        """,
        params,
    )
    applications = query(
        """
        SELECT a.status AS label, COUNT(*) AS n
        FROM application a
        JOIN student s ON s.student_id = a.student_id
        WHERE s.committee_id=%(committee_id)s
        GROUP BY a.status ORDER BY n DESC
        """,
        params,
    )
    placements = query(
        """
        SELECT p.placement_status AS label, COUNT(*) AS n
        FROM placement p
        JOIN offer o ON o.offer_id = p.offer_id
        JOIN application a ON a.application_id = o.application_id
        JOIN student s ON s.student_id = a.student_id
        WHERE s.committee_id=%(committee_id)s
        GROUP BY p.placement_status ORDER BY n DESC
        """,
        params,
    )
    cgpa_bands = query(
        """
        SELECT CASE
                   WHEN cgpa >= 3.75 THEN '3.75 and above'
                   WHEN cgpa >= 3.50 THEN '3.50 - 3.74'
                   WHEN cgpa >= 3.00 THEN '3.00 - 3.49'
                   ELSE 'Below 3.00'
               END AS label,
               COUNT(*) AS n
        FROM student
        WHERE committee_id=%(committee_id)s AND cgpa IS NOT NULL
        GROUP BY label
        ORDER BY MIN(cgpa) DESC
        """,
        params,
    )
    match_bands = query(
        """
        SELECT CASE
                   WHEN m.total_score >= 85 THEN '85 and above'
                   WHEN m.total_score >= 70 THEN '70 - 84'
                   WHEN m.total_score >= 55 THEN '55 - 69'
                   ELSE 'Below 55'
               END AS label,
               COUNT(*) AS n
        FROM match_result m
        JOIN application a ON a.application_id = m.application_id
        JOIN student s ON s.student_id = a.student_id
        WHERE s.committee_id=%(committee_id)s
        GROUP BY label
        ORDER BY MIN(m.total_score) DESC
        """,
        params,
    )
    interviews = query(
        """
        SELECT i.interview_status AS label, COUNT(*) AS n
        FROM interview i
        JOIN application a ON a.application_id = i.application_id
        JOIN student s ON s.student_id = a.student_id
        WHERE s.committee_id=%(committee_id)s
        GROUP BY i.interview_status ORDER BY n DESC
        """,
        params,
    )

    panels = [
        build_panel(
            "Applications from your students each month",
            monthly_series(scope, params), kind="line",
            description="Applications submitted by your students.",
        ),
        build_panel(
            "Applications by status", bars(applications, APPLICATION_STATUS),
            kind="donut", unit="applications",
            description="Status of your students' applications.",
        ),
        build_panel("Student profiles", bars(profiles, PROFILE_STATUS), kind="hbars",
                    description="Profile confirmation progress."),
        build_panel(
            "Placements", bars(placements, PLACEMENT_STATUS), kind="columns",
            description="Placement outcomes.",
        ),
        build_panel("Students by CGPA band", bars(cgpa_bands), kind="columns",
                    description="CGPA distribution of supervised students."),
        build_panel("Match scores", bars(match_bands), kind="columns",
                    description="Match score distribution."),
        build_panel("Interviews by status", bars(interviews), kind="hbars",
                    description="Interview progress."),
    ]

    skills = query(
        """
        SELECT sk.skill_name AS label, COUNT(*) AS n
        FROM student s
        JOIN student_skill ss ON ss.student_id = s.student_id
        JOIN skill sk ON sk.skill_id = ss.skill_id
        WHERE s.committee_id=%(committee_id)s
        GROUP BY sk.skill_name
        ORDER BY n DESC
        LIMIT 8
        """,
        params,
    )
    employers = query(
        """
        SELECT c.company_name AS label, COUNT(*) AS n
        FROM application a
        JOIN student s ON s.student_id = a.student_id
        JOIN vacancy v ON v.vacancy_id = a.vacancy_id
        JOIN company c ON c.company_id = v.company_id
        WHERE s.committee_id=%(committee_id)s
        GROUP BY c.company_name
        ORDER BY n DESC
        LIMIT 6
        """,
        params,
    )

    lists = [
        {"title": "Skills across your students", "rows": ranks(skills)},
        {"title": "Companies your students applied to", "rows": ranks(employers)},
    ]
    return cards, panels, lists, (
        "Application and placement activity for the students you supervise."
    )


# ---------- committee: their employers ----------
def _committee_employers(committee):
    params = {"committee_id": committee["committee_id"]}

    totals = query(
        FIRST_MOVE + """
        SELECT
            (SELECT COUNT(DISTINCT v.company_id) FROM application a
             JOIN student s ON s.student_id = a.student_id
             JOIN vacancy v ON v.vacancy_id = a.vacancy_id
             WHERE s.committee_id=%(committee_id)s) AS companies,
            (SELECT COUNT(*) FROM application a
             JOIN student s ON s.student_id = a.student_id
             WHERE s.committee_id=%(committee_id)s) AS applications,
            (SELECT COUNT(*) FROM first_move f
             JOIN application a ON a.application_id = f.application_id
             JOIN student s ON s.student_id = a.student_id
             WHERE s.committee_id=%(committee_id)s) AS responses,
            (SELECT COUNT(*) FROM offer o
             JOIN application a ON a.application_id = o.application_id
             JOIN student s ON s.student_id = a.student_id
             WHERE s.committee_id=%(committee_id)s) AS offers,
            (SELECT COUNT(*) FROM placement p
             JOIN offer o ON o.offer_id = p.offer_id
             JOIN application a ON a.application_id = o.application_id
             JOIN student s ON s.student_id = a.student_id
             WHERE s.committee_id=%(committee_id)s) AS placements
        """,
        params,
        one=True,
    )

    cards = [
        count_card("Companies applied to", totals["companies"]),
        count_card("Applications", totals["applications"]),
        count_card("Employer responses", totals["responses"]),
        count_card("Offers", totals["offers"]),
        count_card("Placements", totals["placements"]),
    ]

    scope = """
        JOIN student s ON s.student_id = a.student_id
        AND s.committee_id = %(committee_id)s
    """

    applications = query(
        """
        SELECT a.status AS label, COUNT(*) AS n
        FROM application a
        JOIN student s ON s.student_id = a.student_id
        WHERE s.committee_id=%(committee_id)s
        GROUP BY a.status ORDER BY n DESC
        """,
        params,
    )
    ranking = response_by_company(scope, params)
    offers, wait = offer_outcomes(scope, params)
    match_bands = query(
        """
        SELECT CASE
                   WHEN m.total_score >= 85 THEN '85 and above'
                   WHEN m.total_score >= 70 THEN '70 - 84'
                   WHEN m.total_score >= 55 THEN '55 - 69'
                   ELSE 'Below 55'
               END AS label,
               COUNT(*) AS n
        FROM match_result m
        JOIN application a ON a.application_id = m.application_id
        JOIN student s ON s.student_id = a.student_id
        WHERE s.committee_id=%(committee_id)s
        GROUP BY label
        ORDER BY MIN(m.total_score) DESC
        """,
        params,
    )
    interviews = query(
        """
        SELECT i.interview_status AS label, COUNT(*) AS n
        FROM interview i
        JOIN application a ON a.application_id = i.application_id
        JOIN student s ON s.student_id = a.student_id
        WHERE s.committee_id=%(committee_id)s
        GROUP BY i.interview_status ORDER BY n DESC
        """,
        params,
    )

    panels = [
        build_panel(
            "Applications each month", monthly_series(scope, params), kind="line",
            description="Applications from your students over time.",
        ),
        build_panel(
            "Applications by status", bars(applications, APPLICATION_STATUS),
            kind="donut", unit="applications",
            description="Status of applications.",
        ),
        build_panel(
            "Average hours to the employer's first move, by company "
            "(lower is better)",
            hours_items(ranking, 8), kind="hbars",
            description="Response speed by company.",
        ),
        build_panel(
            "Offer outcomes", bars(offers, OFFER_STATUS), kind="donut", unit="offers",
            description="Offer answers.",
        ),
        build_panel("Match scores", bars(match_bands), kind="columns",
                    description="Match score distribution."),
        build_panel("Interviews by status", bars(interviews), kind="hbars",
                    description="Interview progress."),
    ]

    busiest = query(
        """
        SELECT c.company_name AS label, COUNT(*) AS n
        FROM application a
        JOIN student s ON s.student_id = a.student_id
        JOIN vacancy v ON v.vacancy_id = a.vacancy_id
        JOIN company c ON c.company_id = v.company_id
        WHERE s.committee_id=%(committee_id)s
        GROUP BY c.company_name
        ORDER BY n DESC
        LIMIT 6
        """,
        params,
    )

    lists = [
        {"title": "Companies receiving the most applications", "rows": ranks(busiest)},
        {"title": "Answers fastest", "rows": hour_ranks(ranking, 5)},
        {"title": "Slowest to answer", "rows": hour_ranks(ranking, 5, slowest=True)},
        {"title": "How quickly students answer offers", "rows": answer_list(wait)},
    ]
    return cards, panels, lists, (
        "How the companies your students applied to respond, and what they offer."
    )


@bp.route("/committee")
@role_required("committee")
def committee_dashboard():
    """Supervision activity for the students assigned to this committee member."""
    committee = query(
        "SELECT * FROM committee WHERE user_id=%s",
        (g.analytics_user["user_id"],),
        one=True,
    )
    if not committee:
        abort(403)

    perspective = requested_perspective("committee")
    builders = {"students": _committee_students, "employers": _committee_employers}
    cards, panels, lists, note = builders[perspective](committee)

    return render_template(
        "analytics/committee.html",
        committee=committee,
        cards=cards,
        panels=panels,
        lists=lists,
        views=PERSPECTIVES["committee"],
        view=perspective,
        note=note,
    )
