import os
import threading
import time

from flask import Flask, redirect, render_template, url_for
from dotenv import load_dotenv

load_dotenv()
app = Flask(__name__)
app.secret_key = os.environ.get(
    "SECRET_KEY",
    "li-match-ai-development-key-2026"
)
app.config["MAX_CONTENT_LENGTH"] = 3 * 1024 * 1024  # uploads up to 3 MB

import login, MODULE1, MODULE2, MODULE3, MODULE4, admin, committee, profiles, analytics

app.register_blueprint(login.bp)
app.register_blueprint(MODULE1.bp)
app.register_blueprint(MODULE2.bp)
app.register_blueprint(MODULE3.bp)
app.register_blueprint(MODULE4.bp)
app.register_blueprint(admin.bp)
app.register_blueprint(committee.bp)
app.register_blueprint(profiles.bp)
app.register_blueprint(analytics.bp)


# One friendly page for every error a person can actually reach, instead of the
# framework's default white screen.
ERRORS = {
    400: (
        "That request could not be understood",
        "Something in the form or the link was missing or not valid. "
        "Go back, check it and try again.",
    ),
    403: (
        "You do not have access to this page",
        "Your account is not allowed to open this page. "
        "If you think that is wrong, contact the administrator.",
    ),
    404: (
        "Page not found",
        "The page or record you asked for does not exist, or it was removed.",
    ),
    413: (
        "That file is too large",
        "Uploads are limited to 3 MB. Go back and choose a smaller file.",
    ),
    500: (
        "Something went wrong",
        "The page could not be completed. The problem was logged, so please "
        "try again in a moment.",
    ),
}


def error_page(code):
    title, message = ERRORS[code]
    return render_template(
        "error.html", code=code, title=title, message=message
    ), code


@app.errorhandler(400)
def bad_request(e):
    return error_page(400)


@app.errorhandler(403)
def forbidden(e):
    return error_page(403)


@app.errorhandler(404)
def not_found(e):
    return error_page(404)


@app.errorhandler(413)
def too_large(e):
    return error_page(413)


@app.errorhandler(500)
def server_error(e):
    return error_page(500)


# Vacancy housekeeping: close vacancies whose end date has passed and remove
# vacancies deleted more than 30 days ago. It runs at most once an hour, in the
# request that notices the hour has passed, so no extra process is needed.
_housekeeping = {"at": 0.0}
HOUSEKEEPING_EVERY = 3600


@app.before_request
def housekeeping():
    now = time.time()

    if now - _housekeeping["at"] < HOUSEKEEPING_EVERY:
        return None

    _housekeeping["at"] = now
    MODULE2.run_maintenance()
    return None


@app.route("/")
def home():
    return redirect(url_for("login.login"))


def keep_database_awake():
    """Ping an idle database every few minutes.


    Neon suspends its compute after about five idle minutes, and waking it
    again costs several seconds, which the next page load then pays for.
    The ping keeps the pooled connections and the compute warm.
    """
    from db import warm

    warm()

    while True:
        time.sleep(240)
        warm()


if __name__ == "__main__":
    # With the debug reloader Werkzeug serves from a child process; only that
    # one should ping, or every reload would leave another pinger behind.
    if os.environ.get("WERKZEUG_RUN_MAIN") == "true":
        threading.Thread(
            target=keep_database_awake, name="db-keep-alive", daemon=True
        ).start()

    app.run(debug=True)
