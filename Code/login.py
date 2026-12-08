import os
import re
from datetime import datetime, timezone

from flask import Blueprint, render_template, request, session, redirect, url_for
from psycopg2 import IntegrityError
from werkzeug.security import check_password_hash, generate_password_hash

import options
import committee_assignment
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

# ---- failed sign-in lockout -------------------------------------------
#
# An account is locked for a while after this many wrong passwords in a row.
# Both numbers can be changed by an environment variable without touching the
# code. The lock is stored on the user row (failed_attempts, locked_until), so
# it survives a restart and applies however many processes serve the site.
MAX_FAILED_ATTEMPTS = max(1, int(os.environ.get("LOGIN_MAX_ATTEMPTS", "5")))
LOCK_MINUTES = max(1, int(os.environ.get("LOGIN_LOCK_MINUTES", "15")))

# One generic sentence for every failed sign-in, whether the address exists or
# not: a different message would tell an attacker which emails are registered.
SIGN_IN_FAILED = "Email or password is incorrect."

# Checked against when the email is unknown, so a missing account costs the
# same password-hash work as an existing one and the response time does not
# give the answer away either.
_DUMMY_HASH = generate_password_hash("li-match-not-a-real-password")


def valid_email(email):
    return bool(EMAIL_PATTERN.match(email or ""))


def password_problem(password):
    """The first rule a chosen password breaks, or None.

    The same five rules the password pages list, checked on the server so the
    browser hint is not the only thing enforcing them.
    """
    password = password or ""

    if len(password) < 8:
        return "Use at least 8 characters."
    if not re.search(r"[A-Z]", password):
        return "Add an uppercase letter."
    if not re.search(r"[a-z]", password):
        return "Add a lowercase letter."
    if not re.search(r"[0-9]", password):
        return "Add a number."
    if not re.search(r"[^A-Za-z0-9]", password):
        return "Add a special character, for example ! @ # $ % ^ & *."
    return None


def transaction(work):
    """Run work(cursor) in one transaction."""
    with connection() as conn, conn.cursor() as cur:
        return work(cur)


def assign_committee_on_first_login(user_id):
    """Assign only an unassigned student when a unique active group exists."""
    def assign(cur):
        cur.execute(
            """
            SELECT student_id, programme, committee_id, committee_assignment_source
            FROM student
            WHERE user_id=%s
            FOR UPDATE
            """,
            (user_id,),
        )
        student = cur.fetchone()
        if not student:
            return False
        if student["committee_id"] is not None and student["committee_assignment_source"] != "automatic":
            return False

        committee_id = committee_assignment.find_committee_id(
            cur, student["programme"]
        )
        if committee_id == student["committee_id"]:
            return False

        cur.execute(
            """
            UPDATE student
            SET committee_id=%s,
                committee_assignment_source=%s
            WHERE student_id=%s
              AND (committee_id IS NULL OR committee_assignment_source='automatic')
            RETURNING student_id
            """,
            (committee_id, "automatic" if committee_id is not None else None,
             student["student_id"]),
        )
        if not cur.fetchone():
            return False

        committee_assignment.sync_student_placements(
            cur, student["student_id"], committee_id
        )
        message = (
            "You were automatically assigned to your programme's committee group."
            if committee_id is not None else
            "Your previous automatic committee assignment was cleared because your programme has no unique mapped committee account."
        )
        cur.execute(
            """
            INSERT INTO notification (user_id, application_id, message)
            VALUES (%s, NULL, %s)
            """,
            (user_id, message),
        )
        return True

    return transaction(assign)


def sign_in(user_id):
    """Start a session for a user who has already been checked.

    Everything from any earlier session is dropped except the CSRF token. The
    token is not a credential - it only proves a form was rendered by this
    browser - and keeping it means a page that was already open when the person
    signed in again can still submit instead of failing as "expired".
    """
    token = session.get("csrf_token")

    session.clear()
    session["user_id"] = user_id

    if token:
        session["csrf_token"] = token


def is_locked(user, now):
    """True when the account's lock is still running."""
    locked_until = user.get("locked_until")
    return bool(locked_until and locked_until > now)


def clear_expired_lock(user, now):
    """Release a lock whose time has passed, and zero the counter with it."""
    locked_until = user.get("locked_until")

    if locked_until and locked_until <= now:
        query(
            "UPDATE users SET failed_attempts=0, locked_until=NULL WHERE user_id=%s",
            (user["user_id"],),
        )
        user["failed_attempts"] = 0
        user["locked_until"] = None


def record_failure(user):
    """Count one wrong password and lock the account at the threshold."""
    attempts = (user.get("failed_attempts") or 0) + 1

    if attempts >= MAX_FAILED_ATTEMPTS:
        query(
            """
            UPDATE users
            SET failed_attempts=%s,
                locked_until = now() + make_interval(mins => %s)
            WHERE user_id=%s
            """,
            (attempts, LOCK_MINUTES, user["user_id"]),
        )
    else:
        query(
            "UPDATE users SET failed_attempts=%s WHERE user_id=%s",
            (attempts, user["user_id"]),
        )

    user["failed_attempts"] = attempts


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
            password_matches = check_password_hash(
                password_hash if isinstance(password_hash, str) else _DUMMY_HASH,
                password or "",
            )
        except ValueError:
            password_matches = False

        now = datetime.now(timezone.utc)

        if user:
            clear_expired_lock(user, now)

        if password_matches:
            # A correct password still cannot sign in while a lock is running.
            # The wording stays generic so it does not confirm the address.
            if is_locked(user, now):
                error = SIGN_IN_FAILED
            elif user["account_status"] in ("disabled", "locked"):
                error = "This account is not active. Contact the administrator."
            elif user["role"] not in HOME:
                error = "This account type is not available yet."
            else:
                query(
                    """
                    UPDATE users
                    SET last_login=now(), failed_attempts=0, locked_until=NULL
                    WHERE user_id=%s
                    """,
                    (user["user_id"],),
                )
                sign_in(user["user_id"])

                if user["role"] == "student":
                    assign_committee_on_first_login(user["user_id"])

                if user.get("must_change_password"):
                    return redirect(url_for("login.change_password"))

                return redirect(url_for(HOME[user["role"]]))
        else:
            # One wrong password for an existing account; nothing at all for an
            # address that is not registered, so both cases look the same.
            if user and not is_locked(user, now):
                record_failure(user)

            error = SIGN_IN_FAILED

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
        elif password_problem(password):
            error = password_problem(password)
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
        elif password_problem(new):
            error = password_problem(new)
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
