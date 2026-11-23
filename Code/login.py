from flask import Blueprint, render_template, request, session, redirect, url_for
from werkzeug.security import check_password_hash, generate_password_hash
from db import query

bp = Blueprint("login", __name__)

# Each role goes to its own module's first page. Add a line when a module is ready.
HOME = {
    "employer": "employer.dashboard",
    "admin": "admin.dashboard",
    "committee": "committee.dashboard",
}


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
            session.clear()
            session["user_id"] = user["user_id"]

            if user.get("must_change_password"):
                return redirect(url_for("login.change_password"))

            return redirect(url_for(HOME[user["role"]]))
    return render_template("login.html", error=error)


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