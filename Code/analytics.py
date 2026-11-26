"""Analytics area - Module 4.

One blueprint serves three different dashboards, picked by the role of the
signed-in account, so a single "Analytics" entry in Settings works for every
account type:

    /analytics/            send the person to their own dashboard
    /analytics/admin       platform-wide view (administrator)
    /analytics/employer    recruitment view for one company
    /analytics/committee   supervision view for one committee member

Every page only reads the existing tables. Nothing is written and no schema
change is needed.
"""

import calendar
from datetime import date
from functools import wraps

from flask import (Blueprint, abort, g, redirect, render_template, session,
                   url_for)

from db import query

bp = Blueprint("analytics", __name__, url_prefix="/analytics")


# ---------- labels ----------
APPLICATION_STATUS = {
    "applied": "Applied",
    "shortlisted": "Shortlisted",
    "interview": "Interview",
    "offered": "Offer made",
    "accepted": "Accepted",
    "declined": "Declined",
    "rejected": "Not selected",
    "withdrawn": "Withdrawn",
}

PLACEMENT_STATUS = {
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
    "verified": "Verified",
    "rejected": "Rejected",
}

VACANCY_STATUS = {
    "draft": "Draft",
    "published": "Published",
    "closed": "Closed",
    "archived": "Archived",
}

DASHBOARDS = {
    "admin": "analytics.admin_dashboard",
    "employer": "analytics.employer_dashboard",
    "committee": "analytics.committee_dashboard",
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

    today = date.today()
    items = []
    for back in range(5, -1, -1):
        month, year = today.month - back, today.year
        while month <= 0:
            month, year = month + 12, year - 1
        items.append({
            "label": calendar.month_abbr[month],
            "value": counts.get((year, month), 0),
        })

    peak = max([item["value"] for item in items] or [0])
    for item in items:
        item["pct"] = round(item["value"] * 100 / peak) if peak else 0
    return items


def score_column(value):
    """A match score as text, or a dash when nothing has been scored."""
    return "-" if value is None else "{:.1f}%".format(float(value))


# ---------- chart shapes ----------
# Bars run from the deepest colour for the biggest value down to the palest for
# the smallest, so the ranking is readable without looking at the numbers.
RANK_COLORS = (
    "#172554", "#1e3a8a", "#1d4ed8", "#2563eb",
    "#3b82f6", "#60a5fa", "#93c5fd", "#bfdbfe",
)

# Pie slices need hues that stay apart from each other, but the biggest slice
# still gets the heaviest one.
SLICE_COLORS = (
    "#1d4ed8", "#0ea5e9", "#14b8a6", "#f59e0b",
    "#ef4444", "#a855f7", "#84cc16", "#64748b",
)


def _rank_paint(items):
    """Give the biggest item the deepest colour and the smallest the palest."""
    order = sorted(range(len(items)), key=lambda index: -items[index]["value"])
    for rank, index in enumerate(order):
        items[index]["color"] = RANK_COLORS[min(rank, len(RANK_COLORS) - 1)]
    return items


def build_panel(title, items, kind="columns", unit=""):
    """One chart panel.

    kind decides the drawing: `line` (area chart over months), `donut` (share
    of a total), `hbars` (ranked horizontal bars) or `columns` (vertical bars).
    """
    panel = {"title": title, "kind": kind, "data": items, "unit": unit}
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


# ---------- administrator ----------
@bp.route("/admin")
@role_required("admin")
def admin_dashboard():
    """Platform-wide activity: accounts, companies, vacancies, applications."""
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
        {"label": "Accounts", "value": "{:,}".format(totals["accounts"])},
        {"label": "Companies", "value": "{:,}".format(totals["companies"])},
        {"label": "Vacancies", "value": "{:,}".format(totals["vacancies"])},
        {"label": "Applications", "value": "{:,}".format(totals["applications"])},
        {"label": "Offers", "value": "{:,}".format(totals["offers"])},
        {"label": "Placements", "value": "{:,}".format(totals["placements"])},
        {"label": "Average match score", "value": score_column(totals["avg_match"])},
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

    panels = [
        build_panel(
            "Applications received each month", monthly_series(), kind="line"
        ),
        build_panel(
            "Applications by status",
            bars(applications, APPLICATION_STATUS),
            kind="donut", unit="applications",
        ),
        build_panel("Accounts by role", bars(accounts, ROLE_LABELS), kind="hbars"),
        build_panel(
            "Accounts by status", bars(statuses, ACCOUNT_STATUS), kind="columns"
        ),
        build_panel(
            "Company verification", bars(companies, VERIFICATION),
            kind="donut", unit="companies",
        ),
        build_panel(
            "Vacancies by status", bars(vacancies, VACANCY_STATUS), kind="hbars"
        ),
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

    pending_count = query(
        """
        SELECT COUNT(*) AS n FROM company WHERE verification_status='pending'
        """,
        one=True,
    )["n"]

    return render_template(
        "analytics/admin.html",
        admin=g.analytics_user,
        pending_count=pending_count,
        cards=cards,
        panels=panels,
        lists=lists,
    )


# ---------- employer ----------
@bp.route("/employer")
@role_required("employer")
def employer_dashboard():
    """Recruitment activity for the signed-in company only."""
    company = query(
        "SELECT * FROM company WHERE user_id=%s", (g.analytics_user["user_id"],), one=True
    )
    if not company:
        abort(403)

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
        {"label": "Vacancies", "value": "{:,}".format(totals["vacancies"])},
        {"label": "Applications", "value": "{:,}".format(totals["applications"])},
        {"label": "Offers made", "value": "{:,}".format(totals["offers"])},
        {"label": "Placements", "value": "{:,}".format(totals["placements"])},
        {"label": "Average match score", "value": score_column(totals["avg_match"])},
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

    panels = [
        build_panel(
            "Applications received each month",
            monthly_series(scope, params), kind="line",
        ),
        build_panel(
            "Applications by status",
            bars(applications, APPLICATION_STATUS),
            kind="donut", unit="applications",
        ),
        build_panel(
            "Your vacancies by status", bars(vacancies, VACANCY_STATUS),
            kind="hbars",
        ),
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

    return render_template(
        "analytics/employer.html",
        company=company,
        cards=cards,
        panels=panels,
        lists=lists,
    )


# ---------- committee ----------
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
        {"label": "Students supervised", "value": "{:,}".format(totals["students"])},
        {"label": "Applications", "value": "{:,}".format(totals["applications"])},
        {"label": "Offers", "value": "{:,}".format(totals["offers"])},
        {"label": "Placements", "value": "{:,}".format(totals["placements"])},
        {"label": "Average match score", "value": score_column(totals["avg_match"])},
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

    panels = [
        build_panel(
            "Applications from your students each month",
            monthly_series(scope, params), kind="line",
        ),
        build_panel(
            "Applications by status",
            bars(applications, APPLICATION_STATUS),
            kind="donut", unit="applications",
        ),
        build_panel(
            "Student profiles", bars(profiles, PROFILE_STATUS), kind="hbars"
        ),
        build_panel(
            "Placements", bars(placements, PLACEMENT_STATUS), kind="columns"
        ),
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

    return render_template(
        "analytics/committee.html",
        committee=committee,
        cards=cards,
        panels=panels,
        lists=lists,
    )
