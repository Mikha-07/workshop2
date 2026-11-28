import re

from flask import Blueprint, render_template, request, session, redirect, url_for
from psycopg2 import IntegrityError
from werkzeug.security import check_password_hash, generate_password_hash

import options
from db import connection, query
from uploads import discard_ssm_document, store_ssm_document

bp = Blueprint("login", __name__)

# Each role goes to its own module's first page. Add a line when a module is ready.
HOME = {
    "student": "module3.dashboard",
    "employer": "employer.dashboard",
    "admin": "admin.dashboard",
    "committee": "committee.dashboard",
}

EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def valid_email(email):
    return bool(EMAIL_PATTERN.match(email or ""))


def transaction(work):
    """Run work(cursor) in one transaction."""
    with connection() as conn, conn.cursor() as cur:
        return work(cur)


def sign_in(user_id):
    """Start a session for a user who has already been checked."""
    session.clear()
    session["user_id"] = user_id


@bp.route("/login", methods=["GET", "POST"])
def login():
    error = None
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        user = None
        if email and password:
            user = query("SELECT * FROM users WHERE email=%s", (email,), one=True)
        password_hash = user.get("password_hash") if user else None
        try:
            password_matches = isinstance(password_hash, str) and check_password_hash(password_hash, password)
        except ValueError:
            password_matches = False

        if not password_matches:
            error = "Email or password is incorrect."
        elif user["account_status"] in ("disabled", "locked"):
            error = "This account is not active. Contact the administrator."
        elif user["role"] not in HOME:
            error = "This account type is not available yet."
        else:
            query("UPDATE users SET last_login=now() WHERE user_id=%s", (user["user_id"],))
            sign_in(user["user_id"])

            if user.get("must_change_password"):
                return redirect(url_for("login.change_password"))

            return redirect(url_for(HOME[user["role"]]))
    return render_template("login.html", error=error)


@bp.route("/register/employer", methods=["GET", "POST"])
def register_employer():
    """Public sign-up for a company. An administrator still reviews the SSM."""
    error = None
    form = request.form
    ssm_path = None

    if request.method == "POST":
        # A field hidden from people, so only bots fill it in.
        if (form.get("website") or "").strip():
            return redirect(url_for("login.login"))

        full_name = (form.get("full_name") or "").strip()
        email = (form.get("email") or "").strip().lower()
        phone = (form.get("phone") or "").strip() or None
        password = form.get("password") or ""
        confirm = form.get("confirm_password") or ""
        company_name = (form.get("company_name") or "").strip()
        ssm_no = (form.get("ssm_no") or "").strip().upper()
        industry = (form.get("industry") or "").strip()
        address = (form.get("address") or "").strip() or None

        if not full_name:
            error = "Enter the name of the person we should contact."
        elif not valid_email(email):
            error = "Enter a valid work email address."
        elif query("SELECT 1 FROM users WHERE email=%s", (email,), one=True):
            error = "An account with this email already exists. Try signing in instead."
        elif len(password) < 8:
            error = "Use a password with at least 8 characters."
        elif password != confirm:
            error = "The two passwords do not match."
        elif not company_name:
            error = "Enter the company name."
        elif not ssm_no:
            error = "Enter the company SSM number."
        elif query("SELECT 1 FROM company WHERE ssm_no=%s", (ssm_no,), one=True):
            error = ("That SSM number is already registered. If your company already "
                     "has an account, ask an administrator for access.")
        else:
            ssm_path, ssm_error = store_ssm_document(
                request.files.get("ssm_document")
            )
            if ssm_error:
                error = ssm_error

        if not error:
            def save(cur):
                cur.execute(
                    """
                    INSERT INTO users (email, password_hash, role, account_status, must_change_password)
                    VALUES (%s, %s, 'employer', 'active', FALSE)
                    RETURNING user_id
                    """,
                    (email, generate_password_hash(password)),
                )
                user_id = cur.fetchone()["user_id"]

                cur.execute(
                    """
                    INSERT INTO company (user_id, company_name, ssm_no, ssm_doc_path,
                                         industry, address, contact_person)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    (user_id, company_name, ssm_no, ssm_path,
                     industry if industry in options.INDUSTRIES else None,
                     address, full_name),
                )

                # Put the registration in front of every administrator.
                cur.execute(
                    """
                    INSERT INTO notification (user_id, application_id, message)
                    SELECT user_id, NULL, %s FROM users WHERE role='admin'
                    """,
                    ('New employer registration: "%s" is waiting for SSM review.' % company_name,),
                )
                return user_id

            try:
                user_id = transaction(save)
            except IntegrityError:
                discard_ssm_document(ssm_path)
                error = "That email or SSM number is already registered."
            except Exception:
                discard_ssm_document(ssm_path)
                error = "The account could not be created. Please try again."
            else:
                sign_in(user_id)
                return redirect(url_for("employer.dashboard"))

    return render_template(
        "register_employer.html",
        error=error,
        values=form,
        industries=options.INDUSTRIES,
    )


@bp.route("/change-password", methods=["GET", "POST"])
def change_password():
    """Choose a new password, either voluntarily or because an admin asked."""
    user_id = session.get("user_id")

    if not user_id:
        return redirect(url_for("login.login"))

    user = query("SELECT * FROM users WHERE user_id=%s", (user_id,), one=True)

    if not user:
        session.clear()
        return redirect(url_for("login.login"))

    error = None

    if request.method == "POST":
        current = request.form.get("current_password", "")
        new = request.form.get("new_password", "")
        confirm = request.form.get("confirm_password", "")

        try:
            matches = check_password_hash(user["password_hash"], current)
        except ValueError:
            matches = False

        if not matches:
            error = "Your current password is incorrect."
        elif len(new) < 8:
            error = "Use at least 8 characters."
        elif new != confirm:
            error = "The new passwords do not match."
        elif new == current:
            error = "Choose a password that is different from your current one."
        else:
            query(
                """
                UPDATE users
                SET password_hash=%s,
                    must_change_password=FALSE,
                    failed_attempts=0,
                    locked_until=NULL
                WHERE user_id=%s
                """,
                (generate_password_hash(new), user_id),
            )
            home = HOME.get(user["role"])
            return redirect(url_for(home) if home else url_for("login.login"))

    return render_template(
        "change_password.html",
        error=error,
        forced=bool(user["must_change_password"]),
    )


@bp.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("login.login"))
