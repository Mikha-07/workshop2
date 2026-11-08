from flask import Blueprint, render_template, request, session, redirect, url_for
from werkzeug.security import check_password_hash
from db import query

bp = Blueprint("login", __name__)

# Each role goes to its own module's first page. Add a line when a module is ready.
HOME = {
    "employer": "employer.dashboard",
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
            return redirect(url_for(HOME[user["role"]]))
    return render_template("login.html", error=error)


@bp.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("login.login"))