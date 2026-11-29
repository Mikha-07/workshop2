"""A personal profile for every signed-in account.

The photo is stored as bytes in user_profile.avatar_data instead of a file under
static/uploads. A file would only exist on the machine that uploaded it; the
database is shared, so a picture set on one laptop shows up for everyone.

The helpers here (person, page, signed_in) keep every workspace page consistent
about how a person is looked up and which page wraps it.
"""

import os
import threading
import time
from functools import wraps

from flask import (Blueprint, Response, abort, g, redirect, render_template,
                   request, session, url_for)

from db import connection, query

bp = Blueprint("profiles", __name__)

ROLE_LABELS = {
    "student": "Student",
    "employer": "Employer",
    "committee": "Committee member",
    "admin": "Administrator",
}

STATUS_LABELS = {
    "active": "Active",
    "pending": "Pending",
    "locked": "Locked",
    "disabled": "Disabled",
}

MAX_PHOTO_BYTES = 2 * 1024 * 1024

# extension -> (content type, the bytes every such file starts with)
PHOTO_SIGNATURES = {
    ".png": ("image/png", b"\x89PNG\r\n\x1a\n"),
    ".jpg": ("image/jpeg", b"\xff\xd8\xff"),
    ".jpeg": ("image/jpeg", b"\xff\xd8\xff"),
    ".webp": ("image/webp", b"RIFF"),
}

MAX_NAME = 100
MAX_HEADLINE = 120
MAX_LOCATION = 120
MAX_PHONE = 30
MAX_BIO = 1000

# One person, whatever their role: the name and the record come from the table
# that matches the role, so a committee member and a student look the same here.
PERSON_SQL = """
    SELECT u.user_id, u.email, u.role, u.account_status, u.last_login, u.created_at,
           COALESCE(a.full_name, c.full_name, s.full_name, co.contact_person,
                    split_part(u.email, '@', 1)) AS full_name,
           CASE u.role
               WHEN 'student'   THEN s.programme
               WHEN 'committee' THEN c.department
               WHEN 'employer'  THEN co.company_name
           END AS subtitle,
           s.student_id, s.committee_id AS student_committee_id,
           s.matric_no, s.programme, s.cgpa,
           a.admin_id,
           c.committee_id, c.staff_no, c.department,
           co.company_id, co.company_name, co.ssm_no, co.verification_status,
           co.logo_path,
           (p.avatar_data IS NOT NULL) AS has_photo,
           p.headline, p.bio, p.location, p.phone
    FROM users u
    LEFT JOIN admin a ON a.user_id = u.user_id
    LEFT JOIN committee c ON c.user_id = u.user_id
    LEFT JOIN student s ON s.user_id = u.user_id
    LEFT JOIN company co ON co.user_id = u.user_id
    LEFT JOIN user_profile p ON p.user_id = u.user_id
"""


# ---------- helpers ----------
# Every page starts by looking the signed-in account up again, which is one
# round trip to a database in another region. The same person is therefore
# remembered for a few seconds, so clicking between pages stays instant.
PERSON_TTL = 15.0
_people = {}
_people_lock = threading.Lock()


def person(user_id):
    """Everything known about one account, or None."""
    if not user_id:
        return None

    now = time.monotonic()

    with _people_lock:
        cached = _people.get(user_id)
        if cached and now - cached[0] < PERSON_TTL:
            return cached[1]

    row = query(PERSON_SQL + " WHERE u.user_id=%s", (user_id,), one=True)

    with _people_lock:
        _people[user_id] = (now, row)

    return row


def forget_person(user_id):
    """Throw away a remembered account after it has changed."""
    with _people_lock:
        _people.pop(user_id, None)


def display_name(row):
    """The name to show for a person: their record name, else their email."""
    return (row["full_name"] or row["email"]) if row else "Unknown"


def role_label(role):
    return ROLE_LABELS.get(role, (role or "").title())


def layout_for(row):
    """The workspace a person belongs to, so their page sits inside it."""
    if row["role"] == "admin":
        return "admin/layout.html", {"admin": row}
    if row["role"] == "committee":
        return "committee/layout.html", {"committee": row}
    if row["role"] == "employer":
        return "employer/layout.html", {"company": row}
    return "plain/layout.html", {}


def signed_in(view):
    """Signed in through login.py, with g.me holding the person's row."""
    @wraps(view)
    def wrapper(*args, **kwargs):
        row = person(session.get("user_id"))
        if not row:
            session.clear()
            return redirect(url_for("login.login"))
        g.me = row
        return view(*args, **kwargs)

    return wrapper


PENDING_TTL = 20.0
_pending = (0.0, 0)


def pending_companies():
    """The number the admin sidebar shows, asked at most once per request."""
    global _pending

    if not hasattr(g, "pending_companies"):
        stamp, value = _pending

        if time.monotonic() - stamp < PENDING_TTL:
            g.pending_companies = value
        else:
            value = query(
                "SELECT count(*) AS n FROM company "
                "WHERE verification_status='pending'",
                one=True,
            )["n"]
            _pending = (time.monotonic(), value)
            g.pending_companies = value

    return g.pending_companies


def page(template, person_row, **context):
    """Render a page inside the person's own workspace."""
    layout, layout_context = layout_for(person_row)
    context.update(layout_context)

    # setdefault() would run the count even when the caller already passed it.
    if person_row["role"] == "admin" and "pending_count" not in context:
        context["pending_count"] = pending_companies()
    return render_template(
        template,
        layout=layout,
        me=person_row,
        role_labels=ROLE_LABELS,
        status_labels=STATUS_LABELS,
        display_name=display_name,
        **context,
    )


def read_photo(file):
    """Check an uploaded photo. Returns (bytes, content type, error)."""
    if not file or not file.filename:
        return None, None, None

    ext = os.path.splitext(file.filename)[1].lower()

    if ext not in PHOTO_SIGNATURES:
        return None, None, "Choose a PNG, JPG or WEBP image."

    data = file.read()

    if not data:
        return None, None, "That image is empty."

    if len(data) > MAX_PHOTO_BYTES:
        return None, None, "The photo must be smaller than 2 MB."

    mime, signature = PHOTO_SIGNATURES[ext]

    if not data.startswith(signature):
        return None, None, "That file does not look like a valid image."

    return data, mime, None


def save_name(row, name):
    """Administrators and committee members keep their name in their own record."""
    if row["role"] == "admin" and row["admin_id"]:
        query("UPDATE admin SET full_name=%s WHERE admin_id=%s", (name, row["admin_id"]))
    elif row["role"] == "committee" and row["committee_id"]:
        query("UPDATE committee SET full_name=%s WHERE committee_id=%s", (name, row["committee_id"]))


def save_profile(user_id, values, photo=None, mime=None, remove_photo=False):
    """Write the text details, then the photo if one came with the form."""
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            "INSERT INTO user_profile (user_id) VALUES (%s) "
            "ON CONFLICT (user_id) DO NOTHING",
            (user_id,),
        )
        cur.execute(
            """
            UPDATE user_profile
            SET headline=%s, bio=%s, location=%s, phone=%s, updated_at=now()
            WHERE user_id=%s
            """,
            (values["headline"] or None, values["bio"] or None,
             values["location"] or None, values["phone"] or None, user_id),
        )
        # A student's phone lives on the student record (it is shown to
        # employers and committee members there), so keep both copies equal.
        cur.execute(
            "UPDATE student SET phone=%s WHERE user_id=%s",
            (values["phone"] or None, user_id),
        )

        if photo:
            cur.execute(
                "UPDATE user_profile SET avatar_data=%s, avatar_mime=%s WHERE user_id=%s",
                (photo, mime, user_id),
            )
        elif remove_photo:
            cur.execute(
                "UPDATE user_profile SET avatar_data=NULL, avatar_mime=NULL WHERE user_id=%s",
                (user_id,),
            )


# ---------- pages ----------
@bp.route("/profile", methods=["GET", "POST"])
@signed_in
def profile():
    me = g.me

    if me["role"] == "employer":
        # An employer workspace has a company profile, not a personal one.
        return redirect(url_for("employer.profile"), code=303)

    error = None

    values = {
        "full_name": me["full_name"] or "",
        "headline": me["headline"] or "",
        "bio": me["bio"] or "",
        "location": me["location"] or "",
        "phone": me["phone"] or "",
    }

    if request.method == "POST":
        name_field = request.form.get("full_name")

        values = {
            "full_name": (me["full_name"] or "" if name_field is None else name_field).strip(),
            "headline": (request.form.get("headline") or "").strip(),
            "bio": (request.form.get("bio") or "").strip(),
            "location": (request.form.get("location") or "").strip(),
            "phone": (request.form.get("phone") or "").strip(),
        }
        photo, mime, photo_error = read_photo(request.files.get("photo"))
        remove_photo = request.form.get("remove_photo") == "1"

        if me["role"] in ("admin", "committee") and not values["full_name"]:
            error = "Your name cannot be empty."
        elif len(values["full_name"]) > MAX_NAME:
            error = "Keep your name under %d characters." % MAX_NAME
        elif len(values["headline"]) > MAX_HEADLINE:
            error = "Keep the headline under %d characters." % MAX_HEADLINE
        elif len(values["location"]) > MAX_LOCATION:
            error = "Keep the location under %d characters." % MAX_LOCATION
        elif len(values["phone"]) > MAX_PHONE:
            error = "Keep the phone number under %d characters." % MAX_PHONE
        elif len(values["bio"]) > MAX_BIO:
            error = "Keep the introduction under %d characters." % MAX_BIO
        elif photo_error:
            error = photo_error
        else:
            if me["role"] in ("admin", "committee"):
                save_name(me, values["full_name"])
            save_profile(me["user_id"], values, photo, mime, remove_photo)
            forget_person(me["user_id"])
            return redirect(url_for("profiles.profile", saved=1))

    reviewed = None

    if me["role"] == "admin":
        reviewed = query(
            "SELECT count(*) AS n FROM company WHERE verified_by=%s",
            (me["user_id"],),
            one=True,
        )["n"]

    return page(
        "profile.html",
        me,          # already loaded by signed_in; no second lookup
        values=values,
        error=error,
        reviewed=reviewed,
        saved=request.args.get("saved") == "1",
    )


@bp.route("/avatar/<int:user_id>")
@signed_in
def avatar(user_id):
    """Serve a stored photo. Signed-in people may see each other's picture."""
    row = query(
        "SELECT avatar_data, avatar_mime FROM user_profile "
        "WHERE user_id=%s AND avatar_data IS NOT NULL",
        (user_id,),
        one=True,
    )

    if not row:
        abort(404)

    response = Response(bytes(row["avatar_data"]), mimetype=row["avatar_mime"] or "image/png")
    response.headers["Cache-Control"] = "private, max-age=300"
    return response
