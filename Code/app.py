import os
import secrets
import threading
import time
from urllib.parse import urlsplit

from flask import (Flask, jsonify, redirect, render_template, request,
                   session, url_for)
from dotenv import load_dotenv

from db import DatabaseUnavailable

load_dotenv()
app = Flask(__name__)


def generate_csrf_token():
    """A per-session CSRF token reused for every form on the page.

    One secure random value with a generous length beats a new one for every
    form button, because a portal user submits several at once and each is
    checked against the same token.
    """
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_urlsafe(32)
    return session["csrf_token"]


app.jinja_env.globals["csrf_token"] = generate_csrf_token


# A stylesheet URL carries a version taken from the file's own modification
# time. Browsers and phone caches keep a CSS file for a long time, so a deploy
# could change the layout while a visitor still saw the old rules - that is how
# a phone fix once looked like it had not been deployed. Editing the file changes
# the version by itself, so nobody has to remember to bump a number.
_ASSET_URLS = {}


@app.template_global("static_url")
def static_url(filename):
    """``url_for('static')`` with a version query taken from the file's mtime."""
    try:
        stamp = int(os.path.getmtime(os.path.join(app.static_folder, filename)))
    except OSError:
        stamp = 0
    cached = _ASSET_URLS.get(filename)
    if cached and cached[0] == stamp:
        return cached[1]
    url = "%s?v=%s" % (url_for("static", filename=filename), stamp)
    _ASSET_URLS[filename] = (stamp, url)
    return url


# The words a person reads for an application status. "withdrawn" is the
# student's own action, so the employer sees who ended the application instead
# of a bare word that looks like a system state.
APPLICATION_STATUS_TEXT = {
    "applied": "Applied",
    "shortlisted": "Shortlisted",
    "interview": "Interview",
    "offered": "Offer sent",
    "accepted": "Offer accepted",
    "rejected": "Not selected",
    "closed": "Vacancy closed",
    "withdrawn": "Withdrawn by student",
}


@app.template_filter("application_status")
def application_status_text(value):
    """A readable label for one application status."""
    return APPLICATION_STATUS_TEXT.get(
        value, (value or "").replace("_", " ").title()
    )


@app.template_filter("tuah_stars")
def tuah_stars(value):
    """The official 0-5 star band for a student-reported TUAH total.

    Templates use it to label the stored total, so the number a student
    entered is shown next to the band the matching engine actually uses.
    """
    if value is None:
        return None
    try:
        return tuah.star_rating(value)
    except (TypeError, ValueError):
        return None


def env_flag(name, default=False):
    """A true/false environment variable, read the way people write them."""
    raw = os.environ.get(name)

    if raw is None or not raw.strip():
        return default

    return raw.strip().lower() not in ("0", "false", "no", "off")


# Debug mode is a local development switch; never set it in production.
DEBUG = env_flag("FLASK_DEBUG", False)

# The session cookie holds the signed-in user, so it is HTTPS-only and
# unreadable from JavaScript by default. A local run over plain HTTP needs the
# Secure flag off, or the browser refuses to store the cookie and every request
# arrives signed out. The default therefore follows the environment: on for a
# normal run, off only when FLASK_DEBUG=1 says this is a development server.
# SESSION_COOKIE_SECURE always wins when it is set, so a deployment can (and
# should) state it explicitly.
SECURE_COOKIES = env_flag("SESSION_COOKIE_SECURE", not DEBUG)

app.config['SESSION_COOKIE_SECURE'] = SECURE_COOKIES
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['REMEMBER_COOKIE_SECURE'] = SECURE_COOKIES

app.secret_key = os.environ.get(
    "SECRET_KEY",
    ""
)
if not app.secret_key:
    raise RuntimeError(
        "SECRET_KEY is not set. Provide it via the environment (or a local "
        ".env file) before starting the server."
    )
app.config["MAX_CONTENT_LENGTH"] = 3 * 1024 * 1024  # uploads up to 3 MB

import psycopg2

import login, MODULE1, MODULE2, MODULE3, admin, committee, profiles, analytics
import options
import schema_check
import tuah

# The codes a programme <select> actually offers. A profile saved before the
# faculty change holds a programme that is no longer offered ("Software
# Engineering"); without this set the select showed no choice at all for that
# student, as if their programme had been erased.
@app.template_global("programme_codes")
def programme_codes():
    return {code for _label, group in options.programme_groups()
            for code, _name in group}


# The TUAH explanation every page shows is built from tuah.py itself, so the
# table a reader sees cannot disagree with the band the engine applies.
app.jinja_env.globals["tuah_bands"] = lambda: tuah.BANDS
app.jinja_env.globals["tuah_examples"] = tuah.worked_examples

app.register_blueprint(login.bp)
app.register_blueprint(MODULE1.bp)
app.register_blueprint(MODULE2.bp)
app.register_blueprint(MODULE3.bp)
app.register_blueprint(admin.bp)
app.register_blueprint(committee.bp)
app.register_blueprint(profiles.bp)
app.register_blueprint(analytics.bp)

# The old coordinator prototype (MODULE4) is retired: it holds hard-coded
# sample students, companies and supervisors, and its URLs belong to no role in
# this portal. It is not imported or registered, so none of its routes resolve.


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
    405: (
        "This page cannot do that",
        "The page only answers a different kind of request. Go back and use "
        "the buttons and links on it.",
    ),
    503: (
        "The system is busy",
        "The database is handling more requests than it can take right now. "
        "Nothing was lost - please try again in a few seconds.",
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


@app.errorhandler(405)
def method_not_allowed(e):
    """A POST-only link was opened as a page, or a form posted to a GET page.

    Without this handler Flask answers with its own white page, which looks
    like a crash to the person who clicked.
    """
    return error_page(405)


@app.errorhandler(500)
def server_error(e):
    return error_page(500)


@app.errorhandler(503)
def service_unavailable(e):
    return error_page(503)


@app.errorhandler(DatabaseUnavailable)
def database_unavailable(e):
    """The connection pool stayed saturated past its bounded wait.

    db.query()/db.connection() raise this only after genuinely waiting
    DB_ACQUIRE_TIMEOUT seconds for a free connection, so a busy moment is
    answered with an honest 503 the person can retry, never a 500 with a
    traceback, and never an empty page that looks like "no data".
    """
    app.logger.error("database unavailable (%s), waited %.2fs",
                     e, getattr(e, "waited", None) or 0.0)
    return error_page(503)


@app.errorhandler(psycopg2.errors.UndefinedColumn)
@app.errorhandler(psycopg2.errors.UndefinedTable)
def missing_schema_object(e):
    """The code asked for a column or table this database does not have.

    That is always an unapplied migration, never a mistake by the person
    using the page, so it is logged with the exact object and the command
    that fixes it while the person still gets the ordinary 500 page. Issue
    #11 lost an hour to this: the traceback named the column but nothing
    said which migration was missing.
    """
    app.logger.error(
        "database schema is behind the code: %s\n%s", e, schema_check.REMEDY
    )
    pending = schema_check.pending_migrations()
    if pending is None:
        app.logger.error("schema check could not run; verify DATABASE_URL")
    elif pending:
        app.logger.error("pending migrations: %s", ", ".join(pending))
    else:
        app.logger.error("pending migrations: none -- re-read the error above")
    return error_page(500)


# ---- Role enforcement -------------------------------------------------

# Pages that must work before anybody has signed in. Every name here must be a
# real endpoint: a stale one silently does nothing and hides a missing page.
OPEN_ENDPOINTS = {
    "home",
    "login.login",
    "login.register_employer",
    "help_page",
    "module1.resume_public",
    "static",
}

# The blueprint a URL belongs to decides which role may open it. This is the
# outer gate: the decorators in each module still do their own checks, but a new
# route cannot escape the role check by forgetting one.
ROLE_FOR_BLUEPRINT = {
    "module1": "student",
    "module3": "student",
    "employer": "employer",
    "committee": "committee",
    "admin": "admin",
    # analytics and profiles check the role themselves, because their pages are
    # shared by more than one account type.
    "analytics": None,
    "profiles": None,
}


def handle_no_access():
    """A plain 403 for a signed-in caller who may not open this URL."""
    return "You do not have access to this page", 403


# The signed-in account row is read on every request, and the database is in
# another region: that is one round trip of about 0.3 s per page for data that
# changes only when the account changes. A short cache removes it from pages
# that follow one another, and every request that is not a GET clears the
# entry, so a sign-in, a password change, a lockout or an administrator's edit
# is seen on the very next page.
SESSION_USER_TTL = 5.0
_SESSION_USER = {"rows": {}, "lock": threading.Lock()}


def forget_session_user(user_id=None):
    """Drop the cached account row for one user (or for everyone)."""
    with _SESSION_USER["lock"]:
        if user_id is None:
            _SESSION_USER["rows"].clear()
        else:
            _SESSION_USER["rows"].pop(user_id, None)


def load_session_user():
    """The signed-in user's row, or None (cached for a few seconds)."""
    from db import query

    user_id = session.get("user_id")
    if not user_id:
        return None

    now = time.monotonic()

    with _SESSION_USER["lock"]:
        hit = _SESSION_USER["rows"].get(user_id)
        if hit and now - hit[0] < SESSION_USER_TTL:
            return hit[1]

    row = query(
        "SELECT user_id, email, account_status, role, last_login, failed_attempts,"
        " locked_until, must_change_password, created_at"
        " FROM users WHERE user_id=%s",
        (user_id,),
        one=True,
    )

    with _SESSION_USER["lock"]:
        _SESSION_USER["rows"][user_id] = (now, row)

    return row


@app.after_request
def forget_changed_account(response):
    """A write may change the account row, so the next page reads it fresh."""
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        forget_session_user(session.get("user_id"))
    return response


# Set once per process so the catalogue is read a single time.
_SCHEMA_CHECKED = {"done": False}


@app.before_request
def warn_about_schema_drift():
    """Log once, on the first request, when migrations are unapplied.

    Startup is the right place to notice, but the application also runs
    under WSGI where module import says nothing about the database. One
    bounded catalogue read per process is cheap next to a 500 that nobody
    can explain; a failure here is logged and never raised. The read runs
    in a daemon thread because a cold database can take seconds to answer
    and no page should wait for a diagnostic.
    """
    if _SCHEMA_CHECKED["done"]:
        return None
    _SCHEMA_CHECKED["done"] = True
    threading.Thread(
        target=schema_check.log_warning,
        args=(app.logger,),
        name="schema-check",
        daemon=True,
    ).start()
    return None


@app.before_request
def enforce_global_role():
    """Every request passes through this once.

    Nobody signed in: only the open pages above are reachable. Signed in: the
    session user is loaded, a forced password change is honoured, and the
    blueprint's role is checked before the view runs.
    """
    from flask import g

    endpoint = request.endpoint

    if not session.get("user_id"):
        if endpoint in OPEN_ENDPOINTS:
            return None
        return handle_no_access()

    user = load_session_user()

    if user is None:
        session.clear()
        return redirect(url_for("login.login"))

    g.user = user
    g.user_id = user["user_id"]
    g.role = user["role"]
    g.failed_attempts = user["failed_attempts"] or 0
    g.locked_until = user["locked_until"]

    if user["role"] not in ("student", "employer", "committee", "admin"):
        session.clear()
        return handle_no_access()

    # A first sign-in (or an administrator's reset) must choose a new password
    # before anything else. The check is here, on the server, so typing another
    # URL does not skip it.
    if user["must_change_password"]:
        allowed = {"login.change_password", "login.logout", "static"}
        if endpoint not in allowed:
            return redirect(url_for("login.change_password"))

    # A shared Digital Resume is readable by anyone who holds the token,
    # including a signed-in person from another role.
    if endpoint == "module1.resume_public":
        return None

    expected = ROLE_FOR_BLUEPRINT.get(request.blueprint)

    if expected and user["role"] != expected:
        return handle_no_access()

    return None


# ---- CSRF protection -------------------------------------------------
#
# Every state-changing request carries a token the template rendered the page
# with. The token lives in the session and matches what the request carried, so
# a page the user did not load cannot be posted to from an attacker's site.
#
# The token is read from the form field every HTML form submits, or from an
# X-CSRF-Token header, so a JavaScript request can send it without changing the
# body (or while sending JSON, which has no form fields at all).

CSRF_EXEMPT = {"static", "favicon.ico"}

# Signing out is the one state change that is allowed through without a valid
# token, and only from this site's own pages.
#
# A page can outlive the session it was rendered in: a tab left open while the
# same person signed in again elsewhere, a page restored from the back/forward
# cache, or a session cookie the browser dropped. The form then carries a token
# that no longer matches, and strict checking answered "this form expired" with
# no way past it, leaving the person stuck inside a session they were trying to
# close. Signing out grants nothing and takes nothing away, so it is carried out
# anyway - but only when the request really came from this site, which is what
# stops another page from signing people out. Every other state-changing
# request still needs a matching token.
CSRF_LOGOUT = "login.logout"

CSRF_FAILED = (
    "This form expired or was submitted twice. "
    "Please go back and try again."
)


def same_origin_request():
    """True when the browser says the form came from this site.

    Origin is sent with every cross-origin POST and with same-origin POSTs in
    current browsers; Referer is the fallback. A request that carries neither
    is left to the token check, which is unchanged for every other endpoint.
    """
    origin = request.headers.get("Origin") or request.headers.get("Referer")

    if not origin:
        return True

    return urlsplit(origin).netloc == request.host


def request_csrf_token():
    token = request.form.get("csrf_token")

    if not token:
        token = request.headers.get("X-CSRF-Token") or request.headers.get("X-CSRFToken")

    return (token or "").strip()


@app.before_request
def validate_csrf():
    """Reject state-changing requests that carry no or the wrong token."""
    if request.method not in ("POST", "PUT", "PATCH", "DELETE"):
        return None

    if request.endpoint in CSRF_EXEMPT:
        return None

    token = request_csrf_token()
    expected = session.get("csrf_token")
    valid = bool(token and expected and secrets.compare_digest(token, expected))

    if not valid:
        if request.endpoint == CSRF_LOGOUT and same_origin_request():
            return None

        # A script gets a script-readable answer; a form gets a sentence.
        if request.is_json or request.headers.get("X-Requested-With") == "XMLHttpRequest":
            return jsonify(error="csrf_failed", message=CSRF_FAILED), 400

        return CSRF_FAILED, 400

    return None


# Vacancy housekeeping: close vacancies whose end date has passed and remove
# vacancies deleted more than 30 days ago. It runs at most once an hour, in the
# request that notices the hour has passed, so no extra process is needed.
_housekeeping = {"at": 0.0}
HOUSEKEEPING_EVERY = 3600


HOUSEKEEPING_LOCK = threading.Lock()


@app.before_request
def housekeeping():
    """Run vacancy housekeeping in the background, never inside a page load.

    It used to run on the first request after each hour, so that visitor waited
    for the expiry and purge statements before their page could render. A
    daemon thread does the same work, one run at a time, and the page returns
    at once.
    """
    now = time.time()

    if now - _housekeeping["at"] < HOUSEKEEPING_EVERY:
        return None

    _housekeeping["at"] = now

    if not HOUSEKEEPING_LOCK.acquire(blocking=False):
        return None

    def run():
        try:
            with app.app_context():
                MODULE2.run_maintenance()
        except Exception:  # noqa: BLE001 - housekeeping must never break a page
            app.logger.exception("Vacancy housekeeping failed")
        finally:
            HOUSEKEEPING_LOCK.release()

    threading.Thread(target=run, name="housekeeping", daemon=True).start()
    return None


@app.route("/")
def home():
    return redirect(url_for("login.login"))


@app.route("/help")
def help_page():
    """One page of answers for every role. It holds no personal data, so it
    works before anybody signs in and can be linked from anywhere."""
    return render_template("help.html")


def warm_models():
    """Load the skill matcher and the skill catalogue once, off the request path.

    The first match of a process used to load the BGE model inside a page load
    (38 s on a cold machine, with a download from the model hub) and to read
    the skill catalogue on the first student page. Both happen here instead, so
    no visitor waits for them.
    """
    try:
        import skillmatch

        skillmatch.backend()
    except Exception:  # noqa: BLE001 - a warm-up must never stop the app
        app.logger.exception("could not warm the skill matcher")

    try:
        import MODULE3

        MODULE3._ensure_skill_taxonomy()
    except Exception:  # noqa: BLE001
        app.logger.exception("could not warm the skill catalogue")


_BACKGROUND = {"started": False, "lock": threading.Lock()}


def start_background_threads():
    """Start the keep-alive and warm-up threads once per process.

    Called from the first request as well as from ``python app.py``, because a
    WSGI server never runs the __main__ block. Before this, gunicorn, waitress,
    ``flask run`` and a container entry point all ran with no pinger, and the
    first visitor after an idle spell paid the database wake-up (10-15 s).
    Set DB_KEEPALIVE=0 or SKILL_WARMUP=0 to switch either one off.
    """
    with _BACKGROUND["lock"]:
        if _BACKGROUND["started"]:
            return
        _BACKGROUND["started"] = True

    if (os.environ.get("DB_KEEPALIVE") or "1").strip() != "0":
        threading.Thread(
            target=keep_database_awake, name="db-keep-alive", daemon=True
        ).start()

    if (os.environ.get("SKILL_WARMUP") or "1").strip() != "0":
        threading.Thread(
            target=warm_models, name="skill-warmup", daemon=True
        ).start()


@app.before_request
def start_background_once():
    """Every serving process starts its own threads, on its first request."""
    start_background_threads()
    return None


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
    # The first request starts the same threads under any server; starting them
    # here as well means the very first visitor does not wait at all.
    start_background_threads()

    # Cloud Run (and most container platforms) pass the port to listen on as
    # PORT; locally the app keeps the familiar 5000.
    port = int(os.environ.get("PORT") or 5000)

    # Debug mode must never be on in production: it exposes the interactive
    # debugger and lets anyone evaluate arbitrary Python on the server.
    app.run(debug=DEBUG, port=port)
