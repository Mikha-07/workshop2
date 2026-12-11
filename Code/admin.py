"""Administrator area.

The administrator oversees the accounts and the data the rest of the platform
depends on:

    * verify employer companies before they may post vacancies
    * activate, disable, lock and unlock accounts
    * assign each student to the committee member who supervises them
    * export the platform's records as CSV

Nothing here scores or matches students - that stays in the matching engine.
"""

import csv
import io
import math
import os
import re
import secrets
from datetime import date, datetime
from functools import wraps

from flask import (Blueprint, Response, abort, current_app, flash, g, redirect,
                   render_template, request, send_file, session, url_for)
from psycopg2 import IntegrityError
from werkzeug.security import generate_password_hash

import matching
import committee_assignment
import options
import validation
import paging
from db import connection, query
from login import password_problem
from uploads import (cv_full_path, discard_ssm_document, ssm_full_path,
                     store_ssm_document)

bp = Blueprint("admin", __name__, url_prefix="/admin")

ROLES = {
    "student": "Student",
    "employer": "Employer",
    "committee": "Committee",
    "admin": "Administrator",
}

STATUSES = {
    "active": "Active",
    "pending": "Pending",
    "locked": "Locked",
    "disabled": "Disabled",
}

VERIFICATIONS = {
    "pending": "Waiting for review",
    "approved": "Approved",
    "rejected": "Rejected",
}

# Settings pages share the employer layout: same navigation, role-specific sections.
SETTINGS_SECTIONS = ("appearance", "account", "security", "data", "about")

# Bulk CSV import is supported for the two profile types that are added in lists.
IMPORT_ROLES = {
    "student": "Students",
    "committee": "Committee members",
}

# column key -> label, required?
IMPORT_COLUMNS = {
    "student": [
        ("full_name", "Full name", True),
        ("email", "Email", True),
        ("matric_no", "Matric number", True),
        ("programme", "Programme", False),
        ("cgpa", "CGPA", False),
        ("phone", "Phone", False),
        ("committee_staff_no", "Committee staff number", False),
    ],
    "committee": [
        ("full_name", "Full name", True),
        ("email", "Email", True),
        ("staff_no", "Staff number", True),
        ("department", "Department", False),
        ("phone", "Phone", False),
    ],
}

# action -> the confirmation shown after it succeeds
ACCOUNT_ACTIONS = {
    "activate": "Account activated. The user can sign in again.",
    "disable": "Account disabled. The user can no longer sign in.",
    "lock": "Account locked. The user can no longer sign in.",
    "unlock": "Account unlocked and failed sign-in attempts cleared.",
    "require_change": "The user must choose a new password at the next sign in.",
}

# ---------- helpers ----------
def admin_only(f):
    """Signed in (through login.py) and has an administrator profile."""
    @wraps(f)
    def wrapper(*args, **kwargs):
        if "user_id" not in session:
            return redirect(url_for("login.login"))

        g.admin = query(
            """
            SELECT a.admin_id, a.full_name, a.phone,
                   u.email, u.role, u.account_status,
                   u.last_login, u.created_at, u.must_change_password
            FROM admin a
            JOIN users u ON u.user_id = a.user_id
            WHERE a.user_id=%s
            """,
            (session["user_id"],),
            one=True,
        )

        if not g.admin or g.admin["role"] != "admin":
            abort(403)

        return f(*args, **kwargs)

    return wrapper

def page(template, **ctx):
    """Render an admin page (the sidebar shows the pending company count)."""
    ctx.setdefault("pending_count", pending_companies())
    return render_template(
        "admin/" + template,
        admin=g.admin,
        roles=ROLES,
        statuses=STATUSES,
        verifications=VERIFICATIONS,
        **ctx,
    )

def transaction(work):
    """Run work(cursor) in one transaction."""
    with connection() as conn, conn.cursor() as cur:
        return work(cur)

def pending_companies():
    """The sidebar count: asked once per request, not on every page()."""
    if not hasattr(g, "pending_companies"):
        g.pending_companies = query(
            "SELECT COUNT(*) AS n FROM company WHERE verification_status='pending'",
            one=True,
        )["n"]
    return g.pending_companies

def tell(cur, user_id, message):
    """Leave an in-app notification for a user."""
    cur.execute(
        "INSERT INTO notification (user_id, application_id, message) VALUES (%s,NULL,%s)",
        (user_id, message),
    )

def temporary_password():
    """A random password that already meets the sign-in password policy.

    One character from each class guarantees the rules hold; the rest come
    from all of them so the value is still random.
    """
    classes = ("abcdefghjkmnpqrstuvwxyz", "ABCDEFGHJKMNPQRSTUVWXYZ",
               "23456789", "!@#$%^&*")
    alphabet = "".join(classes)
    chars = [secrets.choice(group) for group in classes]
    chars += [secrets.choice(alphabet) for _ in range(8)]
    secrets.SystemRandom().shuffle(chars)
    return "".join(chars)

def valid_email(email):
    return bool(re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email or ""))

def overview():
    """One row with every number the dashboard and the overview export need."""
    return query(
        """
        SELECT
            (SELECT COUNT(*) FROM student) AS students,
            (SELECT COUNT(*) FROM student WHERE committee_id IS NULL) AS unassigned_students,
            (SELECT COUNT(*) FROM company WHERE verification_status='approved') AS approved_companies,
            (SELECT COUNT(*) FROM company WHERE verification_status='pending') AS pending_companies,
            (SELECT COUNT(*) FROM company WHERE verification_status='rejected') AS rejected_companies,
            (SELECT COUNT(*) FROM committee) AS committee_members,
            (SELECT COUNT(*) FROM users WHERE account_status='active') AS active_users,
            (SELECT COUNT(*) FROM users) AS total_users,
            (SELECT COUNT(*) FROM vacancy WHERE status='published') AS open_vacancies,
            (SELECT COUNT(*) FROM application) AS applications,
            (SELECT COUNT(*) FROM offer WHERE offer_status='accepted') AS accepted_offers,
            (SELECT COUNT(*) FROM placement WHERE placement_status='ongoing') AS ongoing_placements
        """,
        one=True,
    )

# ---------- SQL shared by lists and exports ----------
ACCOUNTS_SQL = """
    SELECT u.user_id, u.email, u.role, u.account_status, u.must_change_password,
           u.failed_attempts, u.locked_until, u.last_login, u.created_at,
           COALESCE(s.full_name, c.company_name, m.full_name, a.full_name) AS display_name,
           s.matric_no, s.programme, c.industry
    FROM users u
    LEFT JOIN student s ON s.user_id = u.user_id
    LEFT JOIN company c ON c.user_id = u.user_id
    LEFT JOIN committee m ON m.user_id = u.user_id
    LEFT JOIN admin a ON a.user_id = u.user_id
"""

COMPANIES_SQL = """
    SELECT c.company_id, c.company_name, c.industry, c.contact_person, c.ssm_no,
           c.ssm_doc_path, c.verification_status, c.rejection_reason, c.verified_at,
           u.user_id, u.email, u.account_status,
           v.full_name AS verifier,
           (SELECT COUNT(*) FROM vacancy va WHERE va.company_id = c.company_id) AS vacancies
    FROM company c
    JOIN users u ON u.user_id = c.user_id
    LEFT JOIN admin v ON v.user_id = c.verified_by
"""

STUDENTS_SQL = """
    SELECT s.student_id, s.full_name, s.matric_no, s.programme, s.cgpa,
           s.profile_status, m.full_name AS committee_name, m.department,
           (SELECT COUNT(*) FROM application a WHERE a.student_id = s.student_id) AS applications,
           (SELECT ROUND(AVG(mr.total_score)::numeric, 1)
              FROM match_result mr
              JOIN application a ON a.application_id = mr.application_id
             WHERE a.student_id = s.student_id) AS average_score
    FROM student s
    LEFT JOIN committee m ON m.committee_id = s.committee_id
"""

PROFILE_STATUSES = {
    "incomplete": "Incomplete",
    "pending_confirmation": "Waiting for confirmation",
    "confirmed": "Confirmed",
}

PROFICIENCIES = {
    "basic": "Basic",
    "inter": "Intermediate",
    "adv": "Advanced",
}

EXPORTS = {
    "accounts": {
        "sql": ACCOUNTS_SQL + " ORDER BY u.role, u.email",
        "columns": [
            ("display_name", "Name"),
            ("email", "Email"),
            ("role", "Role"),
            ("account_status", "Status"),
            ("must_change_password", "Must change password"),
            ("failed_attempts", "Failed attempts"),
            ("last_login", "Last sign in"),
            ("created_at", "Created"),
        ],
    },
    "companies": {
        "sql": COMPANIES_SQL + " ORDER BY c.company_name",
        "columns": [
            ("company_name", "Company"),
            ("industry", "Industry"),
            ("contact_person", "Contact person"),
            ("email", "Account email"),
            ("ssm_no", "SSM number"),
            ("verification_status", "Verification"),
            ("verified_at", "Verified at"),
            ("rejection_reason", "Rejection reason"),
            ("vacancies", "Vacancies"),
        ],
    },
    "students": {
        "sql": STUDENTS_SQL + " ORDER BY s.full_name",
        "columns": [
            ("full_name", "Student"),
            ("matric_no", "Matric no"),
            ("programme", "Programme"),
            ("cgpa", "CGPA"),
            ("profile_status", "Profile status"),
            ("committee_name", "Committee member"),
            ("applications", "Applications"),
        ],
    },
    "committee": {
        "sql": """
            SELECT m.committee_id, m.full_name, m.staff_no, m.department,
                   u.email, u.account_status,
                   (SELECT COUNT(*) FROM student s WHERE s.committee_id = m.committee_id) AS students,
                   (SELECT COUNT(*) FROM placement p
                     WHERE p.committee_id = m.committee_id AND p.placement_status='ongoing') AS ongoing
            FROM committee m
            JOIN users u ON u.user_id = m.user_id
            ORDER BY m.full_name
        """,
        "columns": [
            ("full_name", "Committee member"),
            ("staff_no", "Staff no"),
            ("department", "Department"),
            ("email", "Email"),
            ("account_status", "Status"),
            ("students", "Assigned students"),
            ("ongoing", "Ongoing placements"),
        ],
    },
}

# ---------- dashboard ----------
@bp.route("/")
@admin_only
def dashboard():
    # Numbers, the approval queue and the newest accounts in one statement: the
    # database is in another region, so a second round trip is half a second.
    data = query(
        """
        WITH numbers AS (
            SELECT
                (SELECT COUNT(*) FROM student) AS students,
                (SELECT COUNT(*) FROM student WHERE committee_id IS NULL) AS unassigned_students,
                (SELECT COUNT(*) FROM company WHERE verification_status='approved') AS approved_companies,
                (SELECT COUNT(*) FROM company WHERE verification_status='pending') AS pending_companies,
                (SELECT COUNT(*) FROM company WHERE verification_status='rejected') AS rejected_companies,
                (SELECT COUNT(*) FROM committee) AS committee_members,
                (SELECT COUNT(*) FROM users WHERE account_status='active') AS active_users,
                (SELECT COUNT(*) FROM users) AS total_users,
                (SELECT COUNT(*) FROM vacancy WHERE status='published') AS open_vacancies,
                (SELECT COUNT(*) FROM application) AS applications,
                (SELECT COUNT(*) FROM offer WHERE offer_status='accepted') AS accepted_offers,
                (SELECT COUNT(*) FROM placement WHERE placement_status='ongoing') AS ongoing_placements
        ), waiting AS (
            SELECT json_agg(row_to_json(waiting_row)) AS rows FROM (
                SELECT company_id, company_name, industry, contact_person
                FROM company
                WHERE verification_status='pending'
                ORDER BY company_id
                LIMIT 5
            ) waiting_row
        ), newest AS (
            SELECT json_agg(row_to_json(newest_row)) AS rows FROM (
        """
        + ACCOUNTS_SQL
        + """
                ORDER BY u.created_at DESC NULLS LAST, u.user_id DESC LIMIT 6
            ) newest_row
        )
        SELECT numbers.*, waiting.rows AS pending, newest.rows AS recent
        FROM numbers, waiting, newest
        """,
        one=True,
    )

    hour = datetime.now().hour
    greeting = (
        "Good morning" if hour < 12
        else "Good afternoon" if hour < 18
        else "Good evening"
    )

    return page(
        "dashboard.html",
        stats=data,
        pending=data["pending"],
        pending_count=data["pending_companies"],
        recent=data["recent"],
        greeting=greeting,
        today=date.today().strftime("%A, %d %B %Y"),
    )

# ---------- profile ----------
@bp.route("/profile", methods=["GET", "POST"])
@admin_only
def profile():
    """Kept for old links: the profile page is shared by every role now."""
    return redirect(url_for("profiles.profile"))

# ---------- companies ----------
@bp.route("/companies")
@admin_only
def companies():
    status = request.args.get("status", "pending")
    term = request.args.get("q", "").strip()

    sql = COMPANIES_SQL + " WHERE TRUE"
    params = []

    if status in ("pending", "approved", "rejected"):
        sql += " AND c.verification_status=%s"
        params.append(status)

    if term:
        sql += " AND (c.company_name ILIKE %s OR c.contact_person ILIKE %s OR u.email ILIKE %s)"
        params.extend(["%" + term + "%"] * 3)

    sort = request.args.get("sort") or "name"
    order = {
        "name": "c.company_name",
        "vacancies": "vacancies DESC, c.company_name",
        "verification": "c.verification_status, c.company_name",
    }
    if sort not in order:
        sort = "name"

    size = paging.per_page(request.args.get("per_page"))
    total = query(
        "SELECT COUNT(*) AS n FROM (" + sql + ") AS filtered", params, one=True
    )["n"]
    pg = paging.page_info(total, request.args.get("page"), size)
    rows = query(
        sql + " ORDER BY " + order[sort] + " LIMIT %s OFFSET %s",
        params + [size, (pg["page"] - 1) * size],
    )

    return page("companies.html", rows=rows, pg=pg, sort=sort, status=status, term=term)

@bp.route("/companies/<int:company_id>/verify", methods=["POST"])
@admin_only
def verify_company(company_id):
    decision = request.form.get("decision")
    reason = (request.form.get("rejection_reason") or "").strip()

    if decision not in ("approved", "rejected", "pending"):
        abort(400)

    if decision == "rejected" and not reason:
        flash("A reason is required when rejecting a company.", "error")
        return redirect(url_for("admin.companies"))

    def save(cur):
        cur.execute(
            """
            UPDATE company
            SET verification_status=%s,
                verified_by = CASE WHEN %s='pending' THEN NULL ELSE %s END,
                verified_at = CASE WHEN %s='pending' THEN NULL ELSE now() END,
                rejection_reason = CASE WHEN %s='rejected' THEN %s ELSE NULL END
            WHERE company_id=%s
            RETURNING user_id, company_name
            """,
            (
                decision,
                decision,
                session["user_id"],
                decision,
                decision,
                reason or None,
                company_id,
            ),
        )
        row = cur.fetchone()
        if not row:
            raise LookupError

        if decision == "approved":
            message = 'Your company "%s" was approved. You can now post vacancies.' % row["company_name"]
        elif decision == "rejected":
            message = 'Your company "%s" was not approved: %s' % (row["company_name"], reason)
        else:
            message = 'Your company "%s" is waiting for admin approval again.' % row["company_name"]

        tell(cur, row["user_id"], message)

    try:
        transaction(save)
    except LookupError:
        abort(404)

    flash("Company %s." % {"approved": "approved", "rejected": "rejected",
                           "pending": "moved back to pending"}[decision],
          "notice" if decision == "pending" else "success")
    return redirect(url_for("admin.companies", status=decision))

# ---------- accounts ----------
@bp.route("/accounts")
@admin_only
def accounts():
    role = request.args.get("role", "all")
    status = request.args.get("status", "all")
    term = request.args.get("q", "").strip()

    sql = ACCOUNTS_SQL + " WHERE TRUE"
    params = []

    if role in ROLES:
        sql += " AND u.role=%s"
        params.append(role)

    if status in STATUSES:
        sql += " AND u.account_status=%s"
        params.append(status)

    if term:
        sql += """ AND (u.email ILIKE %s OR s.full_name ILIKE %s OR c.company_name ILIKE %s
                        OR m.full_name ILIKE %s OR a.full_name ILIKE %s)"""
        params.extend(["%" + term + "%"] * 5)

    sort = request.args.get("sort") or "role"
    order = {
        "role": "u.role, u.email",
        "name": "display_name NULLS LAST, u.email",
        "status": "u.account_status, u.email",
        "signin": "u.last_login DESC NULLS LAST, u.email",
    }
    if sort not in order:
        sort = "role"

    size = paging.per_page(request.args.get("per_page"))
    total = query(
        "SELECT COUNT(*) AS n FROM (" + sql + ") AS filtered", params, one=True
    )["n"]
    pg = paging.page_info(total, request.args.get("page"), size)
    rows = query(
        sql + " ORDER BY " + order[sort] + " LIMIT %s OFFSET %s",
        params + [size, (pg["page"] - 1) * size],
    )

    return page("accounts.html", rows=rows, pg=pg, sort=sort,
                role=role, status=status, term=term)

@bp.route("/accounts/<int:user_id>/status", methods=["POST"])
@admin_only
def account_action(user_id):
    action = request.form.get("action")

    if action not in ACCOUNT_ACTIONS:
        abort(400)

    if user_id == session["user_id"]:
        flash("You cannot change your own account from this page.", "error")
        return redirect(url_for("admin.accounts"))

    target = query(
        "SELECT user_id, email, role FROM users WHERE user_id=%s",
        (user_id,),
        one=True,
    )

    if not target:
        abort(404)

    # Never lock the platform out of its last administrator.
    if target["role"] == "admin" and action in ("disable", "lock"):
        others = query(
            """
            SELECT COUNT(*) AS n
            FROM users u
            JOIN admin a ON a.user_id = u.user_id
            WHERE u.account_status='active' AND u.user_id<>%s
            """,
            (user_id,),
            one=True,
        )["n"]

        if not others:
            flash("This is the only active administrator. Promote another admin first.", "error")
            return redirect(url_for("admin.accounts"))

    if action == "activate":
        query(
            """UPDATE users SET account_status='active', failed_attempts=0, locked_until=NULL
               WHERE user_id=%s""",
            (user_id,),
        )
    elif action == "disable":
        query("UPDATE users SET account_status='disabled' WHERE user_id=%s", (user_id,))
    elif action == "lock":
        query("UPDATE users SET account_status='locked' WHERE user_id=%s", (user_id,))
    elif action == "unlock":
        query(
            """UPDATE users SET account_status='active', failed_attempts=0, locked_until=NULL
               WHERE user_id=%s""",
            (user_id,),
        )
    else:  # require_change
        query("UPDATE users SET must_change_password=TRUE WHERE user_id=%s", (user_id,))

    query(
        "INSERT INTO notification (user_id, application_id, message) VALUES (%s,NULL,%s)",
        (user_id, ACCOUNT_ACTIONS[action]),
    )

    flash(ACCOUNT_ACTIONS[action], "success")
    return redirect(url_for("admin.accounts"))

# ---------- create an account and its profile ----------
@bp.route("/accounts/new", methods=["GET", "POST"])
@admin_only
def new_account():
    """Create a sign-in account together with the profile that role uses."""
    role = request.values.get("role", "student")
    if role not in ROLES:
        role = "student"

    members = query(
        "SELECT committee_id, full_name, department FROM committee ORDER BY full_name"
    )
    error = None
    form = request.form
    ssm_path = None

    if request.method == "POST":
        email = (form.get("email") or "").strip().lower()
        full_name = (form.get("full_name") or "").strip()
        phone = (form.get("phone") or "").strip() or None
        password = (form.get("password") or "").strip() or temporary_password()
        details = {"phone": phone}

        if not valid_email(email):
            error = "Enter a valid email address."
        elif query("SELECT 1 FROM users WHERE email=%s", (email,), one=True):
            error = "An account with this email already exists."
        elif not full_name:
            error = "Enter the person's full name."
        elif password_problem(password):
            error = password_problem(password)

        if not error and role == "student":
            details["matric_no"] = (form.get("matric_no") or "").strip().upper()
            details["programme"] = (form.get("programme") or "").strip() or None
            details["committee_id"] = form.get("committee_id", type=int)
            cgpa = (form.get("cgpa") or "").strip()

            details["matric_no"] = validation.normalise_matric(details["matric_no"])

            if not details["matric_no"]:
                error = "Enter the student's matric number."
            elif validation.matric_error(details["matric_no"]):
                error = validation.matric_error(details["matric_no"])
            elif query("SELECT 1 FROM student WHERE matric_no=%s",
                       (details["matric_no"],), one=True):
                error = "That matric number is already registered."
            else:
                details["cgpa"] = None
                if cgpa:
                    try:
                        details["cgpa"] = float(cgpa)
                    except ValueError:
                        error = "CGPA must be a number between 0.00 and 4.00."
                    else:
                        if not 0 <= details["cgpa"] <= 4:
                            error = "CGPA must be between 0.00 and 4.00."

            if details["committee_id"] not in {m["committee_id"] for m in members}:
                details["committee_id"] = None

        if not error and role == "employer":
            details["company_name"] = (form.get("company_name") or "").strip()
            details["ssm_no"] = (form.get("ssm_no") or "").strip()
            industry = (form.get("industry") or "").strip()
            details["industry"] = industry if industry in options.INDUSTRIES else None
            details["address"] = (form.get("address") or "").strip() or None
            details["contact_person"] = (form.get("contact_person") or "").strip() or None

            if not details["company_name"]:
                error = "Enter the company name."
            elif not details["ssm_no"]:
                error = "Enter the company SSM number."
            elif query("SELECT 1 FROM company WHERE ssm_no=%s",
                       (details["ssm_no"],), one=True):
                error = "That SSM number is already registered."
            else:
                ssm_path, ssm_error = store_ssm_document(
                    request.files.get("ssm_document")
                )
                if ssm_error:
                    error = ssm_error

        if not error and role == "committee":
            details["staff_no"] = (form.get("staff_no") or "").strip()
            details["department"] = (form.get("department") or "").strip() or None

            if not details["staff_no"]:
                error = "Enter the committee member's staff number."
            elif query("SELECT 1 FROM committee WHERE staff_no=%s",
                       (details["staff_no"],), one=True):
                error = "That staff number is already registered."

        if not error:
            def save(cur):
                cur.execute(
                    """
                    INSERT INTO users (email, password_hash, role, account_status, must_change_password)
                    VALUES (%s, %s, %s, 'active', TRUE)
                    RETURNING user_id
                    """,
                    (email, generate_password_hash(password), role),
                )
                user_id = cur.fetchone()["user_id"]

                if role == "student":
                    committee_id, assignment_source = (
                        committee_assignment.resolve_admin_assignment(
                            cur, details["programme"], details["committee_id"]
                        )
                    )
                    cur.execute(
                        """
                        INSERT INTO student (user_id, committee_id,
                                             committee_assignment_source,
                                             full_name, matric_no, programme, cgpa, phone)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        (user_id, committee_id, assignment_source, full_name,
                         details["matric_no"], details["programme"],
                         details["cgpa"], phone),
                    )
                elif role == "employer":
                    cur.execute(
                        """
                        INSERT INTO company (user_id, company_name, ssm_no, ssm_doc_path,
                                             industry, address, contact_person)
                        VALUES (%s, %s, %s, %s, %s, %s, %s)
                        """,
                        (user_id, details["company_name"], details["ssm_no"], ssm_path,
                         details["industry"], details["address"], details["contact_person"]),
                    )
                elif role == "committee":
                    cur.execute(
                        """
                        INSERT INTO committee (user_id, staff_no, full_name, department, phone)
                        VALUES (%s, %s, %s, %s, %s)
                        """,
                        (user_id, details["staff_no"], full_name,
                         details["department"], phone),
                    )
                else:
                    cur.execute(
                        "INSERT INTO admin (user_id, full_name, phone) VALUES (%s, %s, %s)",
                        (user_id, full_name, phone),
                    )

            try:
                transaction(save)
            except IntegrityError:
                discard_ssm_document(ssm_path)
                error = ("That email, matric number, staff number or SSM number "
                         "is already registered.")
            else:
                return page(
                    "account_created.html",
                    created={"email": email, "role": role,
                             "password": password, "full_name": full_name},
                )

    return page(
        "account_form.html",
        role=role,
        form=form,
        error=error,
        members=members,
        industries=options.pairs(options.INDUSTRIES),
        programmes=options.pairs(options.ALL_PROGRAMMES),
    )

# ---------- bulk CSV import ----------
@bp.route("/accounts/import", methods=["GET", "POST"])
@admin_only
def import_accounts():
    """Create many student or committee accounts from one CSV file."""
    role = request.values.get("role", "student")
    if role not in IMPORT_ROLES:
        role = "student"

    error = None
    results = None
    created = 0
    failed = 0

    if request.method == "POST":
        upload = request.files.get("csv_file")
        rows, error = read_import(upload, role)

        if not error:
            results = import_rows(role, rows)
            created = sum(1 for r in results if r["ok"])
            failed = len(results) - created

    return page(
        "account_import.html",
        role=role,
        import_roles=IMPORT_ROLES,
        columns=IMPORT_COLUMNS[role],
        programmes=options.ALL_PROGRAMMES,
        error=error,
        results=results,
        created=created,
        failed=failed,
    )

@bp.route("/accounts/import/<role>.csv")
@admin_only
def import_template(role):
    """Download an empty CSV with the expected column names."""
    if role not in IMPORT_ROLES:
        abort(404)

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow([label for _, label, _ in IMPORT_COLUMNS[role]])

    return Response(
        buffer.getvalue(),
        mimetype="text/csv",
        headers={
            "Content-Disposition": 'attachment; filename="li-match-%s-template.csv"' % role
        },
    )

def read_import(upload, role):
    """Validate the uploaded CSV file and return its rows as dictionaries."""
    if not upload or not upload.filename:
        return None, "Choose a CSV file to upload."

    if os.path.splitext(upload.filename)[1].lower() != ".csv":
        return None, "The file must be a .csv file."

    data = upload.read()

    if not data:
        return None, "The uploaded file is empty."

    if len(data) > 1024 * 1024:
        return None, "Keep the CSV file under 1 MB (about 200 rows)."

    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None, "Save the CSV file as UTF-8 and try again."

    reader = csv.DictReader(io.StringIO(text))

    # The downloadable template has human labels ("Full name"), while a hand
    # written file may use the database keys ("full_name"). Accept both.
    aliases = {key: key for key, _, _ in IMPORT_COLUMNS[role]}
    aliases.update({label.strip().lower(): key
                    for key, label, _ in IMPORT_COLUMNS[role]})

    headers = {aliases.get((name or "").strip().lower())
               for name in (reader.fieldnames or [])}
    missing = [label for key, label, required in IMPORT_COLUMNS[role]
               if required and key not in headers]

    if missing:
        return None, "The CSV is missing these columns: %s." % ", ".join(missing)

    rows = []
    for raw in reader:
        row = {}
        for key, value in raw.items():
            field = aliases.get((key or "").strip().lower())
            if field:
                row[field] = (value or "").strip()
        rows.append(row)

    if not rows:
        return None, "The CSV has a header row but no accounts to add."

    if len(rows) > 200:
        return None, "Add at most 200 accounts per file; split the rest into another file."

    return rows, None

def import_rows(role, rows):
    """Create each row on its own, so one bad line does not stop the rest."""
    members = query("SELECT committee_id, staff_no FROM committee ORDER BY staff_no")
    by_staff = {m["staff_no"].strip().upper(): m["committee_id"] for m in members}

    emails = {r["email"].lower() for r in query("SELECT email FROM users")}
    matric = {r["matric_no"] for r in query("SELECT matric_no FROM student")}
    staff = {r["staff_no"].strip().upper() for r in query("SELECT staff_no FROM committee")}

    results = []

    for line, row in enumerate(rows, start=2):
        email = (row.get("email") or "").lower()
        full_name = row.get("full_name") or ""
        phone = row.get("phone") or None
        password = temporary_password()
        error = None
        details = {}

        if not full_name:
            error = "Full name is missing."
        elif len(full_name) > 100:
            error = "Full name is too long (100 characters maximum)."
        elif not valid_email(email):
            error = "The email address is not valid."
        elif email in emails:
            error = "An account with this email already exists."

        if not error and role == "student":
            details["matric_no"] = (row.get("matric_no") or "").upper()
            details["programme"] = row.get("programme") or None
            details["committee_id"] = None
            staff_no = (row.get("committee_staff_no") or "").strip().upper()

            details["matric_no"] = validation.normalise_matric(details["matric_no"])

            if not details["matric_no"]:
                error = "Matric number is missing."
            elif validation.matric_error(details["matric_no"]):
                error = validation.matric_error(details["matric_no"])
            elif details["matric_no"] in matric:
                error = "That matric number is already registered."
            elif details["programme"] and not options.is_programme(details["programme"]):
                error = "Unknown programme: %s." % details["programme"]
            elif staff_no and staff_no not in by_staff:
                error = "No committee member has staff number %s." % staff_no
            else:
                details["committee_id"] = by_staff.get(staff_no)
                details["cgpa"] = None
                cgpa = row.get("cgpa") or ""
                if cgpa:
                    try:
                        details["cgpa"] = float(cgpa)
                    except ValueError:
                        error = "CGPA must be a number between 0.00 and 4.00."
                    else:
                        if not 0 <= details["cgpa"] <= 4:
                            error = "CGPA must be between 0.00 and 4.00."

        if not error and role == "committee":
            details["staff_no"] = row.get("staff_no") or ""
            details["department"] = row.get("department") or None

            if not details["staff_no"]:
                error = "Staff number is missing."
            elif details["staff_no"].upper() in staff:
                error = "That staff number is already registered."

        if error:
            results.append({"line": line, "name": full_name, "email": email,
                            "ok": False, "message": error})
            continue

        def save(cur):
            cur.execute(
                """
                INSERT INTO users (email, password_hash, role, account_status, must_change_password)
                VALUES (%s, %s, %s, 'active', TRUE)
                RETURNING user_id
                """,
                (email, generate_password_hash(password), role),
            )
            user_id = cur.fetchone()["user_id"]

            if role == "student":
                committee_id, assignment_source = (
                    committee_assignment.resolve_admin_assignment(
                        cur, details["programme"], details["committee_id"]
                    )
                )
                cur.execute(
                    """
                    INSERT INTO student (user_id, committee_id,
                                         committee_assignment_source,
                                         full_name, matric_no, programme, cgpa, phone)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (user_id, committee_id, assignment_source, full_name,
                     details["matric_no"], details["programme"],
                     details["cgpa"], phone),
                )
            else:
                cur.execute(
                    """
                    INSERT INTO committee (user_id, staff_no, full_name, department, phone)
                    VALUES (%s, %s, %s, %s, %s)
                    """,
                    (user_id, details["staff_no"], full_name,
                     details["department"], phone),
                )

        try:
            transaction(save)
        except IntegrityError:
            results.append({"line": line, "name": full_name, "email": email,
                            "ok": False,
                            "message": "That email, matric number or staff number is already registered."})
            continue

        emails.add(email)
        if role == "student":
            matric.add(details["matric_no"])
        else:
            staff.add(details["staff_no"].upper())

        results.append({"line": line, "name": full_name, "email": email,
                        "ok": True, "password": password})

    return results

# ---------- settings ----------
@bp.route("/settings", defaults={"section": "appearance"})
@bp.route("/settings/<section>")
@admin_only
def settings(section):
    """Settings for the administrator, using the same layout as the employer settings."""
    if section not in SETTINGS_SECTIONS:
        abort(404)

    return page("settings.html", section=section)

# ---------- stored documents ----------
@bp.route("/companies/<int:company_id>/ssm")
@admin_only
def company_ssm(company_id):
    """Open the SSM certificate uploaded when the employer account was created."""
    row = query(
        "SELECT ssm_doc_path FROM company WHERE company_id=%s",
        (company_id,),
        one=True,
    )

    path = row["ssm_doc_path"] if row else None

    full = ssm_full_path(path) if path else None

    if not full:
        abort(404)

    return send_file(full, download_name=os.path.basename(path))

# ---------- committee assignment ----------
@bp.route("/committee")
@admin_only
def committee():
    members = query(
        """
        SELECT m.committee_id, m.full_name, m.staff_no, m.department,
               u.email, u.account_status,
               (SELECT COUNT(*) FROM student s WHERE s.committee_id = m.committee_id) AS students,
               (SELECT COUNT(*) FROM placement p
                 WHERE p.committee_id = m.committee_id AND p.placement_status='ongoing') AS ongoing
        FROM committee m
        JOIN users u ON u.user_id = m.user_id
        ORDER BY m.full_name
        """
    )

    term = request.args.get("q", "").strip()
    sort = request.args.get("sort") or "name"

    students = query(
        """
        SELECT s.student_id, s.full_name, s.matric_no, s.programme, s.cgpa,
               s.committee_id, m.full_name AS committee_name,
               (SELECT COUNT(*) FROM application a WHERE a.student_id = s.student_id) AS applications
        FROM student s
        LEFT JOIN committee m ON m.committee_id = s.committee_id
        ORDER BY s.full_name
        """
    )

    if term:
        needle = term.lower()
        students = [
            s for s in students
            if needle in (s["full_name"] or "").lower()
            or needle in (s["matric_no"] or "").lower()
            or needle in (s["programme"] or "").lower()
        ]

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

    return page("committee.html", members=members, students=pg["items"],
                pg=pg, q=term, sort=sort)

@bp.route("/committee/assign", methods=["POST"])
@admin_only
def assign_committee():
    student_id = request.form.get("student_id", type=int)
    raw = (request.form.get("committee_id") or "").strip()

    if not student_id:
        abort(400)

    committee_id = int(raw) if raw.isdigit() else None

    if committee_id is not None:
        member = query(
            "SELECT committee_id, full_name FROM committee WHERE committee_id=%s",
            (committee_id,),
            one=True,
        )
        if not member:
            abort(400)

    row = query(
        """UPDATE student SET committee_id=%s,
           committee_assignment_source=CASE WHEN %s IS NULL THEN NULL ELSE 'manual' END
           WHERE student_id=%s RETURNING user_id, full_name""",
        (committee_id, committee_id, student_id),
        one=True,
    )

    if not row:
        abort(404)

    # Existing placements follow the student's current committee supervisor.
    def sync_placements(cur):
        committee_assignment.sync_student_placements(cur, student_id, committee_id)
    transaction(sync_placements)

    if committee_id is None:
        message = "You no longer have a committee member assigned. Contact the administrator."
        flash("%s is now unassigned." % row["full_name"], "notice")
    else:
        message = "You were assigned to %s, your committee member." % member["full_name"]
        flash("%s is now supervised by %s." % (row["full_name"], member["full_name"]), "success")

    query(
        "INSERT INTO notification (user_id, application_id, message) VALUES (%s,NULL,%s)",
        (row["user_id"], message),
    )

    return redirect(url_for("admin.committee"))

# ---------- students ----------
def rescore_student(student_id, user_id, message):
    """Recalculate this student's stored scores and tell them why."""
    updated = matching.refresh_stored_matches(student_id=student_id)
    query(
        "INSERT INTO notification (user_id, application_id, message) VALUES (%s,NULL,%s)",
        (user_id, message),
    )
    return updated

@bp.route("/students")
@admin_only
def students():
    term = request.args.get("q", "").strip()
    programme = request.args.get("programme", "")
    assigned = request.args.get("committee", "")

    sql = STUDENTS_SQL + " WHERE TRUE"
    params = []

    if term:
        sql += " AND (s.full_name ILIKE %s OR s.matric_no ILIKE %s OR s.programme ILIKE %s)"
        params.extend(["%" + term + "%"] * 3)

    if options.is_programme(programme):
        sql += " AND s.programme=%s"
        params.append(programme)

    if assigned == "none":
        sql += " AND s.committee_id IS NULL"
    elif assigned.isdigit():
        sql += " AND s.committee_id=%s"
        params.append(int(assigned))

    sort = request.args.get("sort") or "name"
    order = {
        "name": "s.full_name",
        "cgpa": "s.cgpa DESC NULLS LAST, s.full_name",
        "applications": "applications DESC, s.full_name",
        "score": "average_score DESC NULLS LAST, s.full_name",
    }
    if sort not in order:
        sort = "name"

    size = paging.per_page(request.args.get("per_page"))
    total = query(
        "SELECT COUNT(*) AS n FROM (" + sql + ") AS filtered", params, one=True
    )["n"]
    pg = paging.page_info(total, request.args.get("page"), size)
    rows = query(
        sql + " ORDER BY " + order[sort] + " LIMIT %s OFFSET %s",
        params + [size, (pg["page"] - 1) * size],
    )

    members = query("SELECT committee_id, full_name FROM committee ORDER BY full_name")

    return page(
        "students.html",
        rows=rows,
        pg=pg,
        sort=sort,
        term=term,
        programme=programme,
        assigned=assigned,
        members=members,
        programmes=options.ALL_PROGRAMMES,
        profile_statuses=PROFILE_STATUSES,
    )

@bp.route("/students/programmes", methods=["POST"])
@admin_only
def student_programmes():
    """Set the programme of several students at once.

    The committee group follows the programme when it maps to exactly one
    committee account, and the stored match scores are recalculated, the same
    as a single correction on the student page.
    """
    programme = (request.form.get("programme") or "").strip()
    ids = sorted({int(value) for value in request.form.getlist("student_ids")
                  if value.isdigit()})
    back = redirect(url_for("admin.students"))

    if programme not in options.ALL_PROGRAMMES:
        flash("Choose one of the listed programmes.", "error")
        return back

    if not ids:
        flash("Tick at least one student first.", "error")
        return back

    rows = query(
        "SELECT student_id, user_id FROM student WHERE student_id = ANY(%s)",
        (ids,),
    )

    if not rows:
        flash("Those students no longer exist.", "error")
        return back

    def save_programmes(cur):
        for row in rows:
            cur.execute(
                "SELECT committee_id FROM student WHERE student_id=%s FOR UPDATE",
                (row["student_id"],),
            )
            current = cur.fetchone()
            if not current:
                continue

            committee_id, source = committee_assignment.resolve_admin_assignment(
                cur, programme, None
            )

            cur.execute(
                """
                UPDATE student
                SET programme=%s, committee_id=%s, committee_assignment_source=%s
                WHERE student_id=%s
                """,
                (programme, committee_id, source, row["student_id"]),
            )

            if committee_id != current["committee_id"]:
                committee_assignment.sync_student_placements(
                    cur, row["student_id"], committee_id
                )

    transaction(save_programmes)

    rescored = 0
    for row in rows:
        try:
            import profiles
            profiles.forget_person(row["user_id"])
        except Exception:
            pass
        rescored += rescore_student(
            row["student_id"], row["user_id"],
            "An administrator set your programme, so your match scores "
            "were recalculated."
        )

    flash("Programme saved for %d student%s; %d score%s recalculated."
          % (len(rows), "" if len(rows) == 1 else "s",
             rescored, "" if rescored == 1 else "s"), "success")
    return back


@bp.route("/students/<int:student_id>")
@admin_only
def student_detail(student_id):
    """One student: profile, CVs, and the full calculation behind every score.

    The administrator only reads here; the forms below are for correcting a
    record that is wrong (a mistyped CGPA, an unconfirmed skill), after which
    the stored scores are recalculated from the corrected facts.
    """
    student = query(
        """
        SELECT s.*, u.email, u.user_id, u.last_login,
               m.full_name AS committee_name
        FROM student s
        JOIN users u ON u.user_id = s.user_id
        LEFT JOIN committee m ON m.committee_id = s.committee_id
        WHERE s.student_id=%s
        """,
        (student_id,),
        one=True,
    )

    if not student:
        abort(404)

    profile = matching.load_student(student_id)

    skills = query(
        """
        SELECT ss.skill_id, sk.skill_name, sk.category, ss.proficiency, ss.is_confirmed
        FROM student_skill ss
        JOIN skill sk ON sk.skill_id = ss.skill_id
        WHERE ss.student_id=%s
        ORDER BY sk.skill_name
        """,
        (student_id,),
    )

    education = query(
        """
        SELECT education_id, institution, qualification, qualification_level,
               field_of_study, start_date, end_date, description, is_confirmed
        FROM student_education
        WHERE student_id=%s
        ORDER BY start_date DESC NULLS LAST, education_id
        """,
        (student_id,),
    )

    experience = query(
        """
        SELECT experience_id, title, organisation, start_date, end_date,
               description, is_confirmed
        FROM student_experience
        WHERE student_id=%s
        ORDER BY start_date DESC NULLS LAST
        """,
        (student_id,),
    )

    projects = query(
        """
        SELECT project_id, project_name, role, technologies, description,
               project_url, start_date, end_date, is_confirmed
        FROM student_project
        WHERE student_id=%s
        ORDER BY start_date DESC NULLS LAST, project_id
        """,
        (student_id,),
    )

    certifications = query(
        """
        SELECT certification_id, certification_name, issuing_organisation,
               issue_date, expiry_date, credential_id, credential_url,
               description, is_confirmed
        FROM student_certification
        WHERE student_id=%s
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
        SELECT a.application_id, a.status, a.applied_at, a.vacancy_id,
               v.title, c.company_name
        FROM application a
        JOIN vacancy v ON v.vacancy_id = a.vacancy_id
        JOIN company c ON c.company_id = v.company_id
        WHERE a.student_id=%s
        ORDER BY a.applied_at DESC
        """,
        (student_id,),
    )

    stored = {}
    if applications:
        stored = {
            r["application_id"]: r
            for r in query(
                "SELECT * FROM match_result WHERE application_id = ANY(%s)",
                ([r["application_id"] for r in applications],),
            )
        }

    vacancies = {
        v["vacancy_id"]: v
        for v in matching.load_vacancies(
            {r["vacancy_id"] for r in applications}, published_only=False
        )
    } if applications else {}

    calculations = []
    for row in sorted(applications,
                      key=lambda r: -(float(stored[r["application_id"]]["total_score"])
                                      if r["application_id"] in stored
                                      and stored[r["application_id"]]["total_score"] is not None
                                      else -1)):
        vacancy = vacancies.get(row["vacancy_id"])
        parts, total = matching.breakdown(
            profile, vacancy, stored.get(row["application_id"])
        )
        calculations.append({
            "app": row,
            "vacancy": vacancy,
            "parts": parts,
            "total": total,
        })

    catalogue = query("SELECT skill_id, skill_name FROM skill ORDER BY skill_name")
    members = query("SELECT committee_id, full_name FROM committee ORDER BY full_name")

    return page(
        "student.html",
        s=student,
        skills=skills,
        education=education,
        experience=experience,
        projects=projects,
        certifications=certifications,
        cvs=[{**c, "file_name": os.path.basename(c["file_path"] or "") or "CV"}
             for c in cvs],
        calculations=calculations,
        catalogue=catalogue,
        members=members,
        programmes=options.ALL_PROGRAMMES,
        profile_statuses=PROFILE_STATUSES,
        proficiencies=PROFICIENCIES,
        has_profile=profile is not None,
    )

@bp.route("/students/<int:student_id>/facts", methods=["POST"])
@admin_only
def student_facts(student_id):
    """Correct the academic facts the score is built from."""
    student = query("SELECT * FROM student WHERE student_id=%s", (student_id,), one=True)
    if not student:
        abort(404)

    form = request.form
    full_name = (form.get("full_name") or "").strip()
    matric = validation.normalise_matric(form.get("matric_no"))
    # A number that is already stored is accepted unchanged: older records were
    # issued before this rule, and an administrator editing the CGPA must not be
    # forced to rewrite the matric number to save the form.
    stored_matric = query("SELECT matric_no FROM student WHERE student_id=%s",
                          (student_id,), one=True)
    matric_kept = (stored_matric and matric
                   and matric == validation.normalise_matric(stored_matric["matric_no"]))
    programme = form.get("programme") if options.is_programme(form.get("programme")) else None
    status = form.get("profile_status")
    committee_id = form.get("committee_id", type=int)
    cgpa_raw = (form.get("cgpa") or "").strip()
    tuah_raw = (form.get("tuah_score") or "").strip()
    back = redirect(url_for("admin.student_detail", student_id=student_id))

    error = None
    cgpa = None
    tuah_score = None

    if not full_name or len(full_name) > 100:
        error = "Enter the student's full name (100 characters maximum)."
    elif not matric:
        error = "The matric number cannot be empty."
    elif query("SELECT 1 FROM student WHERE lower(matric_no)=lower(%s) AND student_id<>%s",
               (matric, student_id), one=True):
        # The comparison is case-insensitive on purpose: the column is unique
        # but it compares case-sensitively, so "AB12" and "ab12" would otherwise
        # pass here and then both exist in the table.
        error = "Another student already has that matric number."
    elif validation.matric_error(matric) and not matric_kept:
        error = validation.matric_error(matric)
    elif status not in PROFILE_STATUSES:
        error = "Choose a valid profile status."
    elif cgpa_raw:
        try:
            cgpa = float(cgpa_raw)
        except ValueError:
            error = "CGPA must be a number between 0.00 and 4.00."
        else:
            if not 0 <= cgpa <= 4:
                error = "CGPA must be between 0.00 and 4.00."

    if not error and tuah_raw:
        # The TUAH Index is the student's reported university total: LI-Match
        # stores it unchanged. The range and the finite check live here, not
        # left to the database, so an out-of-range value gets a sentence
        # instead of a 500 and a failed check constraint.
        try:
            tuah_score = float(tuah_raw)
        except ValueError:
            error = "The TUAH Index must be a non-negative number, or left empty."
        else:
            if (not math.isfinite(tuah_score) or tuah_score < 0
                    or tuah_score > 100000):
                error = "The TUAH Index must be a number from 0 to 100000, or left empty."

    if not error and committee_id is not None:
        if not query("SELECT 1 FROM committee WHERE committee_id=%s", (committee_id,), one=True):
            committee_id = None

    if error:
        flash(error, "error")
        return back

    def save_student_facts(cur):
        # Lock the row so a concurrent login/profile save cannot race this
        # administrator correction or overwrite assignment provenance.
        cur.execute(
            "SELECT committee_id, committee_assignment_source, user_id "
            "FROM student WHERE student_id=%s FOR UPDATE",
            (student_id,),
        )
        current = cur.fetchone()
        if not current:
            raise LookupError

        # Explicit choices are manual; a blank choice refreshes the
        # programme mapping and clears stale/unresolvable automatic assignments.
        final_committee_id, assignment_source = (
            committee_assignment.resolve_admin_assignment(cur, programme, committee_id)
        )

        cur.execute(
            """
            UPDATE student
            SET full_name=%s, matric_no=%s, programme=%s, cgpa=%s,
                tuah_score=%s, profile_status=%s, committee_id=%s,
                committee_assignment_source=%s
            WHERE student_id=%s
            """,
            (full_name, matric, programme, cgpa, tuah_score, status,
             final_committee_id, assignment_source, student_id),
        )

        if final_committee_id != current["committee_id"]:
            committee_assignment.sync_student_placements(
                cur, student_id, final_committee_id
            )
            if final_committee_id is not None and assignment_source == "automatic":
                message = "You were automatically assigned to your programme's committee group."
            elif final_committee_id is None and current["committee_id"] is not None:
                message = "Your previous automatic committee assignment was cleared because your programme no longer has a unique mapped committee account."
            else:
                message = None
            if message:
                cur.execute(
                    "INSERT INTO notification (user_id, application_id, message) "
                    "VALUES (%s, NULL, %s)",
                    (current["user_id"], message),
                )

    try:
        transaction(save_student_facts)
    except LookupError:
        abort(404)

    # The profile cache in profiles.py may still hold the old name for a few seconds.
    try:
        import profiles
        profiles.forget_person(student["user_id"])
    except Exception:
        pass

    updated = rescore_student(
        student_id, student["user_id"],
        "An administrator corrected your academic details, so your match scores "
        "were recalculated.",
    )

    flash("Student details saved; %d application score%s recalculated."
          % (updated, "" if updated == 1 else "s"), "success")
    return back

@bp.route("/students/<int:student_id>/skills", methods=["POST"])
@admin_only
def student_skills(student_id):
    """Confirm, re-level or remove the skills that feed the skills part."""
    student = query("SELECT * FROM student WHERE student_id=%s", (student_id,), one=True)
    if not student:
        abort(404)

    back = redirect(url_for("admin.student_detail", student_id=student_id))
    form = request.form
    known = {r["skill_id"] for r in query("SELECT skill_id FROM student_skill WHERE student_id=%s",
                                          (student_id,))}

    with connection() as conn, conn.cursor() as cur:
        for key, value in form.items():
            if not key.startswith("proficiency_"):
                continue

            try:
                skill_id = int(key.split("_", 1)[1])
            except ValueError:
                continue

            if skill_id not in known:
                continue

            if form.get("remove_%d" % skill_id):
                cur.execute("DELETE FROM student_skill WHERE student_id=%s AND skill_id=%s",
                            (student_id, skill_id))
                continue

            proficiency = value if value in PROFICIENCIES else "basic"
            confirmed = bool(form.get("confirmed_%d" % skill_id))

            cur.execute(
                """
                UPDATE student_skill
                SET proficiency=%s, is_confirmed=%s
                WHERE student_id=%s AND skill_id=%s
                """,
                (proficiency, confirmed, student_id, skill_id),
            )

    updated = rescore_student(
        student_id, student["user_id"],
        "An administrator changed your skills list, so your match scores "
        "were recalculated.",
    )

    flash("Skills saved; %d application score%s recalculated."
          % (updated, "" if updated == 1 else "s"), "success")
    return back

@bp.route("/students/<int:student_id>/skills/add", methods=["POST"])
@admin_only
def add_student_skill(student_id):
    student = query("SELECT * FROM student WHERE student_id=%s", (student_id,), one=True)
    if not student:
        abort(404)

    skill_id = request.form.get("skill_id", type=int)
    proficiency = request.form.get("proficiency")
    back = redirect(url_for("admin.student_detail", student_id=student_id))

    if not skill_id or not query("SELECT 1 FROM skill WHERE skill_id=%s", (skill_id,), one=True):
        flash("Choose a skill to add.", "error")
        return back

    if proficiency not in PROFICIENCIES:
        proficiency = "basic"

    query(
        """
        INSERT INTO student_skill (student_id, skill_id, proficiency, source, is_confirmed)
        VALUES (%s, %s, %s, 'manual', TRUE)
        ON CONFLICT (student_id, skill_id)
        DO UPDATE SET proficiency=EXCLUDED.proficiency, is_confirmed=TRUE
        """,
        (student_id, skill_id, proficiency),
    )

    updated = rescore_student(
        student_id, student["user_id"],
        "An administrator added a skill to your profile, so your match scores "
        "were recalculated.",
    )

    flash("Skill added; %d application score%s recalculated."
          % (updated, "" if updated == 1 else "s"), "success")
    return back

@bp.route("/students/<int:student_id>/experience", methods=["POST"])
@admin_only
def student_experience(student_id):
    """Correct experience dates and confirmation.

    Experience is profile information since the TUAH Index replaced it as a
    matching factor, so saving here does not change any score.
    """
    student = query("SELECT * FROM student WHERE student_id=%s", (student_id,), one=True)
    if not student:
        abort(404)

    back = redirect(url_for("admin.student_detail", student_id=student_id))
    form = request.form
    error = None

    def parse(value):
        value = (value or "").strip()
        return date.fromisoformat(value) if value else None

    rows = query(
        "SELECT experience_id FROM student_experience WHERE student_id=%s",
        (student_id,),
    )

    try:
        with connection() as conn, conn.cursor() as cur:
            for row in rows:
                eid = row["experience_id"]

                if form.get("remove_%d" % eid):
                    cur.execute("DELETE FROM student_experience WHERE experience_id=%s", (eid,))
                    continue

                if "confirmed_%d" % eid not in form and "start_%d" % eid not in form:
                    continue

                start = parse(form.get("start_%d" % eid))
                end = parse(form.get("end_%d" % eid))

                if end and start and end < start:
                    raise ValueError("An experience entry ends before it starts.")

                cur.execute(
                    """
                    UPDATE student_experience
                    SET start_date=%s, end_date=%s, is_confirmed=%s
                    WHERE experience_id=%s
                    """,
                    (start, end, bool(form.get("confirmed_%d" % eid)), eid),
                )
    except ValueError as exc:
        flash(str(exc), "error")
        return back

    updated = rescore_student(
        student_id, student["user_id"],
        "An administrator corrected your experience, so your match scores "
        "were recalculated.",
    )

    flash("Experience saved; %d application score%s recalculated."
          % (updated, "" if updated == 1 else "s"), "success")
    return back

@bp.route("/students/<int:student_id>/experience/add", methods=["POST"])
@admin_only
def add_student_experience(student_id):
    student = query("SELECT * FROM student WHERE student_id=%s", (student_id,), one=True)
    if not student:
        abort(404)

    back = redirect(url_for("admin.student_detail", student_id=student_id))
    form = request.form
    title = (form.get("title") or "").strip()
    organisation = (form.get("organisation") or "").strip() or None

    try:
        start = date.fromisoformat(form.get("start_date") or "")
        end = date.fromisoformat(form["end_date"]) if form.get("end_date") else None
    except ValueError:
        flash("Enter a valid start date (and end date, if any).", "error")
        return back

    if not title:
        flash("Enter what the experience was.", "error")
        return back

    if end and end < start:
        flash("The end date is before the start date.", "error")
        return back

    query(
        """
        INSERT INTO student_experience
            (student_id, title, organisation, start_date, end_date, source, is_confirmed)
        VALUES (%s, %s, %s, %s, %s, 'manual', TRUE)
        """,
        (student_id, title, organisation, start, end),
    )

    updated = rescore_student(
        student_id, student["user_id"],
        "An administrator added experience to your profile, so your match scores "
        "were recalculated.",
    )

    flash("Experience added; %d application score%s recalculated."
          % (updated, "" if updated == 1 else "s"), "success")
    return back

@bp.route("/students/<int:student_id>/cv/<int:cv_id>")
@admin_only
def student_cv(student_id, cv_id):
    """Open a CV belonging to this student (an administrator may check it)."""
    row = query(
        "SELECT file_path FROM student_cv WHERE cv_id=%s AND student_id=%s",
        (cv_id, student_id),
        one=True,
    )

    full = cv_full_path(row["file_path"]) if row else None

    if not full:
        flash("That CV file is not stored on the server.", "error")
        return redirect(url_for("admin.student_detail", student_id=student_id))

    return send_file(full)

# ---------- CSV exports ----------
@bp.route("/export/<kind>.csv")
@admin_only
def export(kind):
    if kind == "overview":
        stats = overview()
        rows = [{"metric": key, "value": stats[key]} for key in stats]
        columns = [("metric", "Metric"), ("value", "Value")]
    else:
        spec = EXPORTS.get(kind)
        if not spec:
            abort(404)
        rows = query(spec["sql"])
        columns = spec["columns"]

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow([label for _, label in columns])

    for row in rows:
        writer.writerow(["" if row.get(key) is None else row.get(key) for key, _ in columns])

    return Response(
        buffer.getvalue(),
        mimetype="text/csv",
        headers={
            "Content-Disposition": 'attachment; filename="li-match-%s-%s.csv"' % (kind, date.today())
        },
    )
