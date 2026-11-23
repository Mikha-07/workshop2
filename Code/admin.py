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
import os
import re
import secrets
from datetime import date, datetime
from functools import wraps

from flask import (Blueprint, Response, abort, current_app, flash, g, redirect,
                   render_template, request, send_file, session, url_for)
from psycopg2 import IntegrityError
from werkzeug.security import generate_password_hash

import options
from db import connection, query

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

SSM_EXTENSIONS = (".pdf", ".png", ".jpg", ".jpeg")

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
    row = query(
        "SELECT COUNT(*) AS n FROM company WHERE verification_status='pending'",
        one=True,
    )
    return row["n"]


def tell(cur, user_id, message):
    """Leave an in-app notification for a user."""
    cur.execute(
        "INSERT INTO notification (user_id, application_id, message) VALUES (%s,NULL,%s)",
        (user_id, message),
    )


def temporary_password():
    """A short password the administrator passes on to a new user."""
    alphabet = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKMNPQRSTUVWXYZ23456789"
    return "".join(secrets.choice(alphabet) for _ in range(10))


def valid_email(email):
    return bool(re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email or ""))


def store_ssm_document(file):
    """Save an employer's SSM certificate. Returns (relative path, error)."""
    if not file or not file.filename:
        return None, "Upload the company SSM certificate (PDF, PNG or JPG)."

    ext = os.path.splitext(file.filename)[1].lower()

    if ext not in SSM_EXTENSIONS:
        return None, "The SSM certificate must be a PDF, PNG or JPG file."

    data = file.read()

    if not data:
        return None, "The uploaded SSM certificate is empty."

    if len(data) > 2 * 1024 * 1024:
        return None, "The SSM certificate must be smaller than 2 MB."

    if ext == ".pdf":
        valid = data.startswith(b"%PDF")
    elif ext == ".png":
        valid = data.startswith(b"\x89PNG\r\n\x1a\n")
    else:
        valid = data.startswith(b"\xff\xd8\xff")

    if not valid:
        return None, "That file does not look like a valid PDF or image."

    folder = os.path.join(current_app.static_folder, "uploads", "ssm")
    os.makedirs(folder, exist_ok=True)

    name = "ssm_%s_%s%s" % (date.today().strftime("%Y%m%d"),
                             secrets.token_hex(6), ext)

    with open(os.path.join(folder, name), "wb") as out:
        out.write(data)

    return "uploads/ssm/" + name, None


def discard_ssm_document(path):
    """Remove a stored certificate when the account could not be created."""
    if path and path.startswith("uploads/ssm/"):
        try:
            os.remove(os.path.join(current_app.static_folder, path))
        except OSError:
            pass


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
           (SELECT COUNT(*) FROM application a WHERE a.student_id = s.student_id) AS applications
    FROM student s
    LEFT JOIN committee m ON m.committee_id = s.committee_id
"""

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
    stats = overview()

    hour = datetime.now().hour
    greeting = (
        "Good morning" if hour < 12
        else "Good afternoon" if hour < 18
        else "Good evening"
    )

    pending = query(
        """
        SELECT company_id, company_name, industry, contact_person
        FROM company
        WHERE verification_status='pending'
        ORDER BY company_id
        LIMIT 5
        """
    )

    recent = query(
        ACCOUNTS_SQL + " ORDER BY u.created_at DESC NULLS LAST, u.user_id DESC LIMIT 6"
    )

    return page(
        "dashboard.html",
        stats=stats,
        pending=pending,
        recent=recent,
        greeting=greeting,
        today=date.today().strftime("%A, %d %B %Y"),
    )


# ---------- profile ----------
@bp.route("/profile", methods=["GET", "POST"])
@admin_only
def profile():
    """The administrator's own details. The sign-in email stays read-only."""
    error = None

    if request.method == "POST":
        full_name = (request.form.get("full_name") or "").strip()
        phone = (request.form.get("phone") or "").strip()

        if not full_name:
            error = "Your name cannot be empty."
        elif len(full_name) > 100:
            error = "Keep your name under 100 characters."
        elif len(phone) > 30:
            error = "Keep your phone number under 30 characters."
        else:
            query(
                "UPDATE admin SET full_name=%s, phone=%s WHERE admin_id=%s",
                (full_name, phone or None, g.admin["admin_id"]),
            )
            return redirect(url_for("admin.profile", saved=1))

    reviewed = query(
        "SELECT COUNT(*) AS n FROM company WHERE verified_by=%s",
        (session["user_id"],),
        one=True,
    )["n"]

    return page(
        "profile.html",
        form=request.form if request.method == "POST" else g.admin,
        error=error,
        saved=request.args.get("saved"),
        reviewed=reviewed,
    )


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

    rows = query(sql + " ORDER BY c.company_name", params)

    return page("companies.html", rows=rows, status=status, term=term)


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

    rows = query(sql + " ORDER BY u.role, u.email", params)

    return page("accounts.html", rows=rows, role=role, status=status, term=term)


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
        elif len(password) < 8:
            error = "The temporary password needs at least 8 characters."

        if not error and role == "student":
            details["matric_no"] = (form.get("matric_no") or "").strip().upper()
            details["programme"] = (form.get("programme") or "").strip() or None
            details["committee_id"] = form.get("committee_id", type=int)
            cgpa = (form.get("cgpa") or "").strip()

            if not details["matric_no"]:
                error = "Enter the student's matric number."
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
                    cur.execute(
                        """
                        INSERT INTO student (user_id, committee_id, full_name, matric_no,
                                             programme, cgpa, phone)
                        VALUES (%s, %s, %s, %s, %s, %s, %s)
                        """,
                        (user_id, details["committee_id"], full_name, details["matric_no"],
                         details["programme"], details["cgpa"], phone),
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
        programmes=options.pairs(options.PROGRAMMES),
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
        programmes=options.PROGRAMMES,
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
    headers = {(name or "").strip().lower() for name in (reader.fieldnames or [])}
    missing = [label for key, label, required in IMPORT_COLUMNS[role]
               if required and key not in headers]

    if missing:
        return None, "The CSV is missing these columns: %s." % ", ".join(missing)

    rows = []
    for raw in reader:
        rows.append({(key or "").strip().lower(): (value or "").strip()
                     for key, value in raw.items() if key})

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
        elif len(password) < 8:
            error = "Could not generate a temporary password."

        if not error and role == "student":
            details["matric_no"] = (row.get("matric_no") or "").upper()
            details["programme"] = row.get("programme") or None
            details["committee_id"] = None
            staff_no = (row.get("committee_staff_no") or "").strip().upper()

            if not details["matric_no"]:
                error = "Matric number is missing."
            elif details["matric_no"] in matric:
                error = "That matric number is already registered."
            elif details["programme"] and details["programme"] not in options.PROGRAMMES:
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
                cur.execute(
                    """
                    INSERT INTO student (user_id, committee_id, full_name, matric_no,
                                         programme, cgpa, phone)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    (user_id, details["committee_id"], full_name, details["matric_no"],
                     details["programme"], details["cgpa"], phone),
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

    path = (row or {}).get("ssm_doc_path") if row else None

    if not path or not path.startswith("uploads/ssm/"):
        abort(404)

    full = os.path.join(current_app.static_folder, path)

    if not os.path.isfile(full):
        abort(404)

    return send_file(full)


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

    return page("committee.html", members=members, students=students)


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
        """UPDATE student SET committee_id=%s WHERE student_id=%s
           RETURNING user_id, full_name""",
        (committee_id, student_id),
        one=True,
    )

    if not row:
        abort(404)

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
