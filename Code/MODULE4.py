
from flask import Blueprint, render_template, session, redirect, url_for
from db import query

bp = Blueprint("coordinator", __name__, url_prefix="/coordinator")


def coordinator_login_required():
    """Temporary login check for the prototype."""
    if "user_id" not in session:
        return False
    return True


@bp.route("/")
def dashboard():

    # Require an authenticated user
    if not coordinator_login_required():
        return redirect(url_for("login.login"))

    # 1. Dashboard summary
    stats = query("""
        SELECT
            (SELECT COUNT(*) FROM student) AS total_students,
            (SELECT COUNT(*) FROM company) AS total_companies,
            (SELECT COUNT(*) FROM vacancy) AS total_vacancies,
            (SELECT COUNT(*) FROM application) AS total_applications,
            (SELECT COUNT(*) FROM application
             WHERE status = 'offered') AS total_offers
    """, one=True)

    # 2. Application status analytics
    status_rows = query("""
        SELECT status, COUNT(*) AS total
        FROM application
        GROUP BY status
        ORDER BY status
    """)

    # 3. Vacancy distribution by industry
    industry_rows = query("""
        SELECT
            COALESCE(c.industry, 'Not specified') AS industry,
            COUNT(v.vacancy_id) AS total
        FROM vacancy v
        JOIN company c ON c.company_id = v.company_id
        GROUP BY c.industry
        ORDER BY total DESC
    """)

    return render_template(
        "coordinator/dashboard.html",
        stats=stats,
        status_rows=status_rows,
        industry_rows=industry_rows
    )
