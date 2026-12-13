import calendar
import os
import time
from datetime import date, datetime, timedelta, timezone
from functools import wraps

from flask import (
    Blueprint, render_template, request, session, redirect,
    url_for, g, abort, current_app, send_file, flash
)

import matching
import MODULE3
import explain
import options
import paging
import qualification
import tuah
from db import query, connection
from uploads import (cv_full_path, discard_logo, logo_full_path, store_logo)

bp = Blueprint("employer", __name__, url_prefix="/employer")

# A deleted vacancy and its applications are kept this long, so both sides can
# still point at what happened, and are then removed for good.
HISTORY_DAYS = 30


# ---------- helpers ----------
def employer_only(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if "user_id" not in session:
            return redirect(url_for("login.login"))

        g.company = query(
            "SELECT * FROM company WHERE user_id=%s",
            (session["user_id"],),
            one=True
        )

        if not g.company:
            abort(403)

        # An offer past its expiry date must not keep showing as pending on
        # the employer's side: the student pages used to be the only trigger.
        try:
            MODULE3.expire_offers_soon()
        except Exception:  # noqa: BLE001 - housekeeping must never break a page
            current_app.logger.exception("offer expiry could not start")

        return f(*args, **kwargs)

    return wrapper


def page(template, **ctx):
    """Render an employer page (the header needs the company)."""
    return render_template(
        "employer/" + template,
        company=g.company,
        **ctx
    )


def transaction(work):
    """Run work(cursor) in one transaction."""
    with connection() as conn, conn.cursor() as cur:
        return work(cur)


def add_months(d, months):
    m = d.month - 1 + months
    y, m = d.year + m // 12, m % 12 + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def get_application(application_id):
    """Load an application only if it belongs to this company's vacancy."""
    row = query(
        """
        SELECT
            a.application_id,
            a.status,
            a.vacancy_id,
            a.cv_id,
            a.applied_at,
            s.user_id AS student_user,
            s.student_id,
            s.full_name,
            s.matric_no,
            s.programme,
            s.cgpa,
            p.location AS student_location,
            p.phone AS student_phone,
            v.title,
            v.allowance,
            v.start_date,
            v.end_date
        FROM application a
        JOIN vacancy v ON v.vacancy_id = a.vacancy_id
        JOIN student s ON s.student_id = a.student_id
        LEFT JOIN user_profile p ON p.user_id = s.user_id
        WHERE a.application_id=%s
          AND v.company_id=%s
        """,
        (application_id, g.company["company_id"]),
        one=True
    )

    return row or abort(404)


def change_status(cur, a, new_status, message):
    """Update status, write the history log and notify the student."""
    # An application only becomes "offered" once an offer row exists.
    # Without this, a status change alone could tell a student they had
    # an offer that was never sent.
    if new_status == "offered":
        cur.execute("SELECT 1 FROM offer WHERE application_id=%s",
                    (a["application_id"],))
        if cur.fetchone() is None:
            raise ValueError("Send the offer before marking it offered.")

    cur.execute(
        """
        UPDATE application
        SET status=%s, updated_at=now()
        WHERE application_id=%s
        """,
        (new_status, a["application_id"])
    )

    cur.execute(
        """
        INSERT INTO application_status_log
            (application_id, old_status, new_status, changed_by)
        VALUES (%s,%s,%s,%s)
        """,
        (
            a["application_id"],
            a["status"],
            new_status,
            session["user_id"]
        )
    )

    # The student must be able to tell which employer a message is about,
    # so every status notice starts with the company name. The dedupe key
    # makes the notice once-per-transition even when the form is submitted
    # twice or two requests race: delivery is enforced by the unique index,
    # not by the page.

    cur.execute(
        """
        INSERT INTO notification
            (user_id, application_id, message, dedupe_key)
        VALUES (%s,%s,%s,%s)
        ON CONFLICT (user_id, dedupe_key) WHERE dedupe_key IS NOT NULL
        DO NOTHING
        """,
        (
            a["student_user"],
            a["application_id"],
            "%s: %s" % (g.company["company_name"], message),
            "status:%d:%s" % (a["application_id"], new_status)
        )
    )


# ---------- dashboard ----------
@bp.route("/")
@employer_only
def dashboard():
    cid = g.company["company_id"]

    stats = query(
        """
        SELECT
            (
                SELECT COUNT(*)
                FROM vacancy
                WHERE company_id=%s
                  AND status='published'
                  AND deleted_at IS NULL
            ) AS open_count,

            COUNT(*) FILTER (
                WHERE a.status = 'applied'
            ) AS new_applicants,

            COUNT(*) FILTER (
                WHERE a.status = 'shortlisted'
            ) AS shortlisted,

            COUNT(*) FILTER (
                WHERE a.status = 'interview'
            ) AS interviews,

            COUNT(*) FILTER (
                WHERE a.status = 'offered'
            ) AS offers

        FROM application a
        JOIN vacancy v ON v.vacancy_id = a.vacancy_id
        WHERE v.company_id=%s
        """,
        (cid, cid),
        one=True
    )

    interviews = query(
        """
        SELECT
            i.scheduled_at,
            i.mode,
            s.full_name,
            v.title,
            v.vacancy_id
        FROM interview i
        JOIN application a
            ON a.application_id = i.application_id
        JOIN vacancy v
            ON v.vacancy_id = a.vacancy_id
        JOIN student s
            ON s.student_id = a.student_id
        WHERE v.company_id=%s
          AND i.interview_status='scheduled'
          AND i.scheduled_at >= now()
        ORDER BY i.scheduled_at
        LIMIT 5
        """,
        (cid,)
    )

    recent = query(
        """
        SELECT
            s.full_name,
            v.title,
            v.vacancy_id,
            a.status,
            m.total_score
        FROM application a
        JOIN vacancy v
            ON v.vacancy_id = a.vacancy_id
        JOIN student s
            ON s.student_id = a.student_id
        LEFT JOIN match_result m
            ON m.application_id = a.application_id
        WHERE v.company_id=%s
        ORDER BY a.applied_at DESC
        LIMIT 5
        """,
        (cid,)
    )

    return page(
        "dashboard.html",
        stats=stats,
        interviews=interviews,
        recent=recent,
        history_days=HISTORY_DAYS,
    )


# ---------- vacancies ----------
@bp.route("/vacancies")
@employer_only
def vacancies():
    cid = g.company["company_id"]

    # Deleted vacancies stay listed (and filterable) for HISTORY_DAYS, so the
    # employer can still see the history before it is purged.
    vacancies = query(
        """
        SELECT
            v.vacancy_id,
            v.title,
            v.programme,
            v.location,
            v.status,
            v.quota,
            v.end_date,
            v.deleted_at,
            COUNT(a.application_id) AS applicants
        FROM vacancy v
        LEFT JOIN application a
            ON a.vacancy_id = v.vacancy_id
        WHERE v.company_id=%s
          AND (
              v.deleted_at IS NULL
              OR v.deleted_at > now() - make_interval(days => %s)
          )
        GROUP BY v.vacancy_id
        ORDER BY v.vacancy_id DESC
        """,
        (cid, HISTORY_DAYS)
    )

    q = (request.args.get("q") or "").strip().lower()
    status_filter = request.args.get("status") or "all"
    if q:
        vacancies = [v for v in vacancies if q in (v["title"] or "").lower()]

    if status_filter == "deleted":
        vacancies = [v for v in vacancies if v["deleted_at"]]
    else:
        vacancies = [v for v in vacancies if not v["deleted_at"]]
        if status_filter != "all":
            vacancies = [v for v in vacancies if v["status"] == status_filter]

    sort = request.args.get("sort") or "newest"
    if sort == "title":
        vacancies.sort(key=lambda v: (v["title"] or "").lower())
    elif sort == "applicants":
        vacancies.sort(key=lambda v: (-v["applicants"], (v["title"] or "").lower()))
    else:
        sort = "newest"
        vacancies.sort(key=lambda v: -v["vacancy_id"])

    pg = paging.paginate(
        vacancies,
        request.args.get("page"),
        paging.per_page(request.args.get("per_page")),
    )

    return page(
        "vacancies.html",
        vacancies=pg["items"],
        pg=pg,
        sort=sort,
        q=request.args.get("q", ""),
        status_filter=status_filter,
        deleted=request.args.get("deleted"),
        history_days=HISTORY_DAYS,
    )
# ---------- employer settings ----------
@bp.route("/settings", defaults={"section": "appearance"})
@bp.route("/settings/<section>")
@employer_only
def settings(section):
    """
    Employer settings.
    Appearance is saved in the browser.
    No database schema changes are required.
    """

    if section == "insights":
        # Recruitment insights now live on the Analytics page.
        return redirect(url_for("analytics.employer_dashboard"))

    allowed_sections = {
        "appearance",
        "contact",
        "about"
    }

    if section not in allowed_sections:
        abort(404)

    context = {
        "section": section
    }

    return page("settings.html", **context)


# ---------- profile ----------
def save_logo(file):
    """Validate and store an uploaded logo. Returns (path, error).

    The file goes to the private folder through uploads.py; the only way to
    read it back is the authenticated /employer/company-logo route.
    """
    return store_logo(file)


def remove_logo(path):
    """Remove the logo file that is being replaced."""
    discard_logo(path)


@bp.route("/profile", methods=["GET", "POST"])
@employer_only
def profile():
    error = None

    if request.method == "POST":
        f = request.form

        industry = (
            f.get("industry")
            if f.get("industry") in options.INDUSTRIES
            else None
        )

        logo_path = g.company.get("logo_path")
        file = request.files.get("logo")

        if file and file.filename:
            new_path, error = save_logo(file)

            if new_path:
                remove_logo(logo_path)
                logo_path = new_path

        if not error:
            query(
                """
                UPDATE company
                SET industry=%s,
                    address=%s,
                    contact_person=%s,
                    logo_path=%s
                WHERE company_id=%s
                """,
                (
                    industry,
                    f.get("address", "").strip() or None,
                    f.get("contact_person", "").strip() or None,
                    logo_path,
                    g.company["company_id"]
                )
            )

            return redirect(
                url_for("employer.profile", saved=1)
            )

    form = request.form if request.method == "POST" else g.company

    return page(
        "profile.html",
        form=form,
        error=error,
        saved=request.args.get("saved"),
        industries=options.pairs(options.INDUSTRIES)
    )


# ---------- vacancies ----------

# Import-time skill cache. The skill table is fetched once at import time
# and reused across every request, so an employer's vacancy form no longer
# opens a pooled connection per page load.
import threading
_cache_lock = threading.Lock()

_SKILL_ROWS = None


def _ensure_skills():
    """Fetch the skill table once; every later call returns the module-global."""
    global _SKILL_ROWS
    if _SKILL_ROWS is not None:
        return _SKILL_ROWS
    with _cache_lock:
        if _SKILL_ROWS is not None:
            return _SKILL_ROWS
        _SKILL_ROWS = query(
            """
            SELECT skill_id, skill_name, category
            FROM skill
            ORDER BY category, skill_name
            """
        )
    return _SKILL_ROWS


def load_skills():
    return _ensure_skills()

def digits(raw):
    """A whole number posted as text, or '' when it is not one."""
    raw = (raw or '').strip()
    return raw if raw.isdigit() else ''

def months_from_weeks(weeks):
    """The old month column, kept in step with the weeks the form now asks for."""
    return max(1, round(weeks / 4.345)) if weeks else None

def save_vacancy_programmes(cur, vacancy_id, programmes):
    """Replace the programmes one vacancy accepts. No row means any programme."""
    cur.execute('DELETE FROM vacancy_programme WHERE vacancy_id=%s', (vacancy_id,))
    for programme in programmes or []:
        cur.execute(
            'INSERT INTO vacancy_programme (vacancy_id, programme) VALUES (%s,%s)'
            ' ON CONFLICT DO NOTHING',
            (vacancy_id, programme))

def offer_capacity(vacancy_id):
    """(offers allowed at once, offers outstanding, positions filled)."""
    row = query(
        """SELECT v.quota, v.offer_limit,
                  (SELECT COUNT(*) FROM offer o
                     JOIN application ap ON ap.application_id = o.application_id
                    WHERE ap.vacancy_id = v.vacancy_id
                      AND o.offer_status IN ('pending', 'accepted')) AS outstanding,
                  (SELECT COUNT(*) FROM offer o
                     JOIN application ap ON ap.application_id = o.application_id
                    WHERE ap.vacancy_id = v.vacancy_id
                      AND o.offer_status = 'accepted') AS accepted
           FROM vacancy v WHERE v.vacancy_id=%s""",
        (vacancy_id,), one=True)
    if not row:
        return 1, 0, 0
    limit = row['offer_limit'] or row['quota'] or 1
    return limit, row['outstanding'], row['accepted']


def vacancy_data(form, current_weights=None):
    """Read and validate the vacancy form. Returns (data, error).

    Both dates are mandatory and are checked here, on the server: the browser's
    ``required`` attribute is a convenience, not a guarantee, and the form can
    be posted without it.
    """
    start_raw = (form.get("start_date") or "").strip()
    end_raw = (form.get("end_date") or "").strip()

    if not start_raw:
        return None, "Choose the start date of the internship."

    if not end_raw:
        return None, "Choose the end date of the internship."

    try:
        start = date.fromisoformat(start_raw)
    except ValueError:
        return None, "The start date is not a valid date."

    try:
        end = date.fromisoformat(end_raw)
    except ValueError:
        return None, "The end date is not a valid date."

    if end <= start:
        return None, "The end date must be later than the start date."

    weeks_raw = digits(form.get('duration_weeks'))
    weeks = int(weeks_raw) if weeks_raw else None

    if weeks is not None and not 1 <= weeks <= options.MAX_WEEKS:
        return None, ('Enter the internship duration in weeks, between 1 and %d.'
                      % options.MAX_WEEKS)

    city = (form.get('city') or '').strip()[:80]
    postcode = (form.get('postcode') or '').strip().replace(' ', '')

    if postcode and not (len(postcode) == 5 and postcode.isdigit()):
        return None, ('Enter a 5-digit Malaysian postcode, for example 75450, '
                      'or leave it empty.')

    if postcode and not city:
        return None, 'Enter the city or town for this postcode.'

    programmes = []

    for value in form.getlist('programmes'):
        value = (value or '').strip()

        if not value:
            continue

        if not options.is_programme(value):
            return None, '%s is not one of the listed programmes.' % value

        if value not in programmes:
            programmes.append(value)

    quota = digits(form.get('quota'))
    quota = int(quota) if quota and 1 <= int(quota) <= 1000 else None

    if (form.get('quota') or '').strip() and quota is None:
        return None, ('Enter the number of positions as a whole number between '
                      '1 and 1000, or leave it empty.')

    limit_raw = digits(form.get('offer_limit'))
    offer_limit = int(limit_raw) if limit_raw else (quota or None)

    if offer_limit is not None:
        if not 1 <= offer_limit <= 300:
            return None, 'The offer limit must be between 1 and 300.'
        if quota is not None and offer_limit < quota:
            return None, ('The offer limit cannot be lower than the number of '
                          'positions. Set it to %d or more.' % quota)
        if quota is not None and offer_limit > quota * 3:
            return None, ('The offer limit may be at most three times the number '
                          'of positions (%d).' % (quota * 3))


    title = (form.get("title") or "").strip()
    description = (form.get("description") or "").strip()

    if not title or not description:
        return None, "Title and description are required."

    # Which students may apply. A post without the field keeps Degree only,
    # which is what every vacancy meant before Diploma students could apply.
    eligible = (form.get("eligible_qualification") or "").strip() or qualification.DEGREE

    if eligible not in qualification.VACANCY_CHOICES:
        return None, "Choose which students this vacancy is open to."

    level_error = qualification.vacancy_level_error(eligible, programmes)

    if level_error:
        return None, level_error

    # The drag-and-drop ranking wins. When it is left untouched the vacancy
    # keeps the weights it already has, or falls back to the default preset.
    groups = options.parse_ranking(form.get("ranking"))

    if groups is None:
        return None, (
            "That ranking could not be read. "
            "Drag the factors into place again."
        )

    if form.get("ranking_changed") == "1":
        if not groups:
            return None, (
                "Pick at least one factor that matters for this vacancy."
            )

        weights = options.weights_from_groups(groups)

        if not weights:
            return None, (
                "That ranking could not be read. "
                "Drag the factors into place again."
            )

    elif current_weights:
        weights = current_weights

    else:
        weights = options.PRIORITIES[options.DEFAULT_PRIORITY]["weights"]

    return {
        "title": title,
        "description": description,
        # The first selected programme stays in the single column older
        # pages and reports read; every selected programme is stored in
        # vacancy_programme and scored.
        "programme": (programmes[0] if programmes else (
            form.get("programme")
            if options.is_programme(form.get("programme"))
            else None
        )),
        "location": (
            form.get("location")
            if form.get("location") in options.LOCATIONS
            else None
        ),
        "min_cgpa": (
            form.get("min_cgpa")
            if form.get("min_cgpa") in options.CGPA_OPTIONS
            else None
        ),
        "programmes": programmes,
        "weeks": weeks,
        "start": start,
        "end": end,
        "allowance": form.get("allowance") or None,
        "quota": quota,
        "offer_limit": offer_limit,
        "city": city or None,
        "postcode": postcode or None,
        "eligible": eligible,
        "weights": weights,
        "publish": form.get("action") == "publish",
    }, None


def save_vacancy(cur, form, data, skills, vacancy_id=None):
    """Insert a new vacancy, or update one owned by this company."""
    cid = g.company["company_id"]

    if vacancy_id is None:
        cur.execute(
            """
            INSERT INTO vacancy (
                company_id,
                title,
                description,
                programme,
                min_cgpa,
                location,
                city,
                postcode,
                duration_weeks,
                duration_months,
                start_date,
                end_date,
                allowance,
                quota,
                offer_limit,
                eligible_qualification,
                status,
                published_at
            )
            VALUES (
                %s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                %s::vacancy_qualification_t,%s,
                CASE WHEN %s THEN now() END
            )
            RETURNING vacancy_id
            """,
            (
                cid,
                data["title"],
                data["description"],
                data["programme"],
                data["min_cgpa"],
                data["location"],
                data["city"],
                data["postcode"],
                data["weeks"],
                months_from_weeks(data["weeks"]),
                data["start"],
                data["end"],
                data["allowance"],
                data["quota"],
                data["offer_limit"],
                data["eligible"],
                "published" if data["publish"] else "draft",
                data["publish"]
            )
        )

        vid = cur.fetchone()["vacancy_id"]
        save_vacancy_programmes(cur, vid, data["programmes"])

    else:
        cur.execute(
            """
            UPDATE vacancy
            SET title=%s,
                description=%s,
                programme=%s,
                min_cgpa=%s,
                location=%s,
                city=%s,
                postcode=%s,
                duration_weeks=%s,
                duration_months=%s,
                start_date=%s,
                end_date=%s,
                allowance=%s,
                quota=%s,
                offer_limit=%s,
                eligible_qualification=%s::vacancy_qualification_t,
                published_at = CASE
                    WHEN %s AND published_at IS NULL
                    THEN now()
                    ELSE published_at
                END
            WHERE vacancy_id=%s
              AND company_id=%s
            RETURNING vacancy_id
            """,
            (
                data["title"],
                data["description"],
                data["programme"],
                data["min_cgpa"],
                data["location"],
                data["city"],
                data["postcode"],
                data["weeks"],
                months_from_weeks(data["weeks"]),
                data["start"],
                data["end"],
                data["allowance"],
                data["quota"],
                data["offer_limit"],
                data["eligible"],
                data["publish"],
                vacancy_id,
                cid
            )
        )

        if not cur.fetchone():
            return None

        vid = vacancy_id

        save_vacancy_programmes(cur, vid, data["programmes"])

        # Delete then re-insert, so editing never duplicates skill rows.
        cur.execute(
            "DELETE FROM vacancy_skill WHERE vacancy_id=%s",
            (vid,)
        )

    for s in skills:
        level = form.get("skill_%s" % s["skill_id"])

        if level in ("must", "nice"):
            cur.execute(
                """
                INSERT INTO vacancy_skill (
                    vacancy_id,
                    skill_id,
                    is_required,
                    weight
                )
                VALUES (%s,%s,%s,%s)
                """,
                (
                    vid,
                    s["skill_id"],
                    level == "must",
                    1.00 if level == "must" else 0.50
                )
            )

    cur.execute(
        """
        UPDATE match_config
        SET cgpa_weight=%s,
            skill_weight=%s,
            programme_weight=%s,
            experience_weight=%s,
            updated_at=now()
        WHERE vacancy_id=%s
        """,
        (*data["weights"], vid)
    )

    if cur.rowcount == 0:
        cur.execute(
            """
            INSERT INTO match_config (
                vacancy_id,
                cgpa_weight,
                skill_weight,
                programme_weight,
                experience_weight
            )
            VALUES (%s,%s,%s,%s,%s)
            """,
            (vid, *data["weights"])
        )

    return vid

def posted_programmes(form):
    """The programmes on a posted form, or the ones held in a filled form dict."""
    if hasattr(form, "getlist"):
        return [value for value in form.getlist("programmes") if value]

    stored = form.get("programmes")
    return list(stored) if isinstance(stored, (list, tuple)) else []


def form_context(form, skills, error=None, vacancy=None,
                 application_count=0, ranking=""):
    if "ranking" in form:
        ranking = form.get("ranking") or ""

    groups = options.parse_ranking(ranking) or []
    picked = [key for group in groups for key in group]

    return dict(
        skills=skills,
        form=form,
        error=error,
        categories=options.SKILL_CATEGORIES,
        programmes=options.pairs(options.ALL_PROGRAMMES),
        programme_groups=options.programme_groups(),
        faix_programmes=options.FAIX_PROGRAMMES,
        faix_values=[code for code, _label in options.FAIX_PROGRAMMES],
        chosen_programmes=posted_programmes(form),
        locations=options.pairs(options.LOCATIONS),
        max_weeks=options.MAX_WEEKS,
        cgpas=options.pairs(options.CGPA_OPTIONS),
        ranking=ranking,
        # Always four rows, so there is always somewhere to drop a factor.
        rank_lanes=groups + [[] for _ in range(4 - len(groups))],
        rank_available=[
            (key, label, desc)
            for key, label, desc in options.FACTORS
            if key not in picked
        ],
        factor_labels={key: label for key, label, _ in options.FACTORS},
        quick_starts=options.QUICK_STARTS,
        qualifications=[(code, qualification.VACANCY_CHOICES[code])
                        for code in qualification.VACANCY_ORDER],
        vacancy=vacancy,
        application_count=application_count
    )


@bp.route("/vacancies/new", methods=["GET", "POST"])
@employer_only
def new_vacancy():
    skills = load_skills()
    form, error = request.form, None

    if request.method == "POST":
        if g.company["verification_status"] != "approved":
            error = (
                "Your company must be approved by an admin "
                "before you can post vacancies."
            )

        else:
            data, error = vacancy_data(form)

            if data:
                try:
                    transaction(
                        lambda cur: save_vacancy(cur, form, data, skills)
                    )
                    return redirect(url_for("employer.dashboard"))

                except Exception as e:
                    error = (
                        "Could not save the vacancy: "
                        + str(e).splitlines()[0]
                    )

    return page(
        "vacancy_form.html",
        **form_context(form, skills, error)
    )


@bp.route("/vacancies/<int:vacancy_id>/edit", methods=["GET", "POST"])
@employer_only
def edit_vacancy(vacancy_id):
    vacancy = query(
        """
        SELECT *
        FROM vacancy
        WHERE vacancy_id=%s
          AND company_id=%s
          AND deleted_at IS NULL
        """,
        (vacancy_id, g.company["company_id"]),
        one=True
    )

    if not vacancy:
        abort(404)

    count = query(
        """
        SELECT COUNT(*) AS total
        FROM application
        WHERE vacancy_id=%s
        """,
        (vacancy_id,),
        one=True
    )

    application_count = count["total"]

    config = query(
        "SELECT * FROM match_config WHERE vacancy_id=%s",
        (vacancy_id,),
        one=True
    )

    current_weights = (
        (
            config["cgpa_weight"],
            config["skill_weight"],
            config["programme_weight"],
            config["experience_weight"]
        )
        if config
        else None
    )

    skills = load_skills()

    if request.method == "POST":
        form = request.form
        data, error = vacancy_data(form, current_weights)

        if data:
            try:
                saved = transaction(
                    lambda cur: save_vacancy(
                        cur, form, data, skills, vacancy_id
                    )
                )

                if saved:
                    try:
                        matching.refresh_stored_matches(vacancy_id)
                    except Exception as e:
                        error = (
                            "Vacancy saved, but the applicant scores could not "
                            "be recalculated: " + str(e).splitlines()[0]
                        )

                        return page(
                            "vacancy_form.html",
                            **form_context(
                                form,
                                skills,
                                error,
                                vacancy,
                                application_count
                            )
                        )

                    return redirect(
                        url_for(
                            "employer.edit_vacancy",
                            vacancy_id=vacancy_id,
                            saved=1
                        )
                    )

                error = "This vacancy no longer belongs to your company."

            except Exception as e:
                error = (
                    "Could not save the vacancy: "
                    + str(e).splitlines()[0]
                )

        return page(
            "vacancy_form.html",
            **form_context(
                form,
                skills,
                error,
                vacancy,
                application_count
            )
        )

    # Fill the form from what is already stored.
    form = dict(vacancy)
    form["programmes"] = [
        row["programme"] for row in query(
            "SELECT programme FROM vacancy_programme WHERE vacancy_id=%s"
            " ORDER BY programme",
            (vacancy_id,),
        )
    ]

    if vacancy["start_date"]:
        form["start_date"] = vacancy["start_date"].isoformat()

    if vacancy["end_date"]:
        form["end_date"] = vacancy["end_date"].isoformat()

    rows = query(
        """
        SELECT skill_id, is_required
        FROM vacancy_skill
        WHERE vacancy_id=%s
        """,
        (vacancy_id,)
    )

    for row in rows:
        form["skill_%s" % row["skill_id"]] = (
            "must" if row["is_required"] else "nice"
        )

    weights = (
        current_weights
        or options.PRIORITIES[options.DEFAULT_PRIORITY]["weights"]
    )

    return page(
        "vacancy_form.html",
        **form_context(
            form,
            skills,
            vacancy=vacancy,
            application_count=application_count,
            ranking=options.ranking_string(
                options.groups_from_weights(weights)
            )
        )
    )


@bp.route("/vacancies/<int:vacancy_id>/status", methods=["POST"])
@employer_only
def vacancy_status(vacancy_id):
    new_status = request.form.get("status")

    if new_status not in ("published", "closed"):
        abort(400)

    if (
        new_status == "published"
        and g.company["verification_status"] != "approved"
    ):
        abort(403)

    row = query(
        """
        UPDATE vacancy
        SET status=%s,
            published_at = CASE
                WHEN %s AND published_at IS NULL
                THEN now()
                ELSE published_at
            END
        WHERE vacancy_id=%s
          AND company_id=%s
          AND deleted_at IS NULL
        RETURNING vacancy_id
        """,
        (
            new_status,
            new_status == "published",
            vacancy_id,
            g.company["company_id"]
        ),
        one=True
    )

    if not row:
        abort(404)

    return redirect(url_for("employer.dashboard"))


# ---------- deleting a vacancy ----------
def notify_applicants_of_removal(cur, vacancy_id, message):
    """Tell everyone who applied that the vacancy is gone."""
    cur.execute(
        """
        INSERT INTO notification (user_id, application_id, message)
        SELECT s.user_id, a.application_id, %s
        FROM application a
        JOIN student s ON s.student_id = a.student_id
        WHERE a.vacancy_id=%s
        """,
        (message, vacancy_id)
    )


def withdraw_vacancy(vacancy_id, user_id, message):
    """Close and soft-delete a vacancy, notifying the applicants.

    The row and every application on it are kept so both sides keep their
    history; run_maintenance() removes them for good after HISTORY_DAYS.
    ``user_id`` is None when the system does it, not the employer.
    Returns True when the vacancy was actually withdrawn.
    """
    def work(cur):
        cur.execute(
            """
            UPDATE vacancy
            SET status='closed',
                deleted_at=now(),
                deleted_by=%s
            WHERE vacancy_id=%s
              AND deleted_at IS NULL
            """,
            (user_id, vacancy_id)
        )

        if cur.rowcount == 0:
            return False

        # Applicants still in the pipeline cannot progress any more: close the
        # application, keep the history, and cancel interviews already booked.
        cur.execute(
            """
            INSERT INTO application_status_log
                (application_id, old_status, new_status, changed_by)
            SELECT application_id, status::text, 'closed', %s
            FROM application
            WHERE vacancy_id=%s
              AND status IN ('applied', 'shortlisted', 'interview', 'offered')
            """,
            (user_id, vacancy_id)
        )

        cur.execute(
            """
            UPDATE application
            SET status='closed', updated_at=now()
            WHERE vacancy_id=%s
              AND status IN ('applied', 'shortlisted', 'interview', 'offered')
            """,
            (vacancy_id,)
        )

        cur.execute(
            """
            UPDATE interview
            SET interview_status='cancelled'
            WHERE interview_status='scheduled'
              AND application_id IN (
                  SELECT application_id FROM application WHERE vacancy_id=%s
              )
            """,
            (vacancy_id,)
        )

        # A pending offer on a closed application can no longer be answered.
        cur.execute(
            """
            UPDATE offer o
            SET offer_status='expired', responded_at=now()
            FROM application a
            WHERE o.application_id = a.application_id
              AND a.vacancy_id=%s
              AND a.status='closed'
              AND o.offer_status='pending'
            """,
            (vacancy_id,)
        )

        notify_applicants_of_removal(cur, vacancy_id, message)
        return True

    return transaction(work)


@bp.route("/vacancies/<int:vacancy_id>/delete", methods=["POST"])
@employer_only
def delete_vacancy(vacancy_id):
    """Delete (not just close) a vacancy this company owns."""
    vacancy = query(
        """
        SELECT vacancy_id, title, deleted_at
        FROM vacancy
        WHERE vacancy_id=%s
          AND company_id=%s
        """,
        (vacancy_id, g.company["company_id"]),
        one=True
    )

    if not vacancy:
        abort(404)

    if vacancy["deleted_at"]:
        return redirect(url_for("employer.dashboard"))

    withdraw_vacancy(
        vacancy_id,
        session["user_id"],
        (
            'The vacancy "%s" was removed by the employer. '
            "Your application is closed, but it stays in your history."
            % vacancy["title"]
        )
    )

    return redirect(url_for("employer.dashboard", deleted=1))


# ---------- housekeeping ----------
def expire_finished_vacancies():
    """Withdraw published vacancies whose internship end date has passed."""
    rows = query(
        """
        SELECT vacancy_id, title
        FROM vacancy
        WHERE deleted_at IS NULL
          AND status='published'
          AND end_date IS NOT NULL
          AND end_date < current_date
        """
    )

    withdrawn = 0

    for row in rows:
        if withdraw_vacancy(
            row["vacancy_id"],
            None,
            (
                'The vacancy "%s" reached its end date and was closed.'
                % row["title"]
            )
        ):
            withdrawn += 1

    return withdrawn


def purge_old_vacancies(days=HISTORY_DAYS):
    """Delete vacancies withdrawn more than ``days`` ago, with their history.

    The applications and everything hanging off them (interviews, offers,
    placements, matches, status log) go with the vacancy through the foreign
    keys, so nothing is left half-deleted.
    """
    rows = query(
        """
        SELECT vacancy_id
        FROM vacancy
        WHERE deleted_at IS NOT NULL
          AND deleted_at <= now() - make_interval(days => %s)
        """,
        (days,)
    )

    ids = [row["vacancy_id"] for row in rows]

    if not ids:
        return 0

    with connection() as conn, conn.cursor() as cur:
        # placement does not cascade from offer on every deployment, so clear it
        # explicitly before the applications are removed.
        cur.execute(
            """
            DELETE FROM placement
            WHERE offer_id IN (
                SELECT o.offer_id
                FROM offer o
                JOIN application a ON a.application_id = o.application_id
                WHERE a.vacancy_id = ANY(%s)
            )
            """,
            (ids,)
        )

        cur.execute(
            "DELETE FROM vacancy WHERE vacancy_id = ANY(%s)",
            (ids,)
        )

    return len(ids)


def run_maintenance():
    """Housekeeping run from app.py: expire finished vacancies, then purge."""
    try:
        expired = expire_finished_vacancies()
        purged = purge_old_vacancies()
    except Exception:
        # Never break a page because housekeeping could not run.
        current_app.logger.exception("Vacancy housekeeping failed")
        return

    if expired or purged:
        current_app.logger.info(
            "Vacancy housekeeping: %d expired, %d purged", expired, purged
        )


# ---------- applicants ----------
# Status tabs on the applicant list, in the order an application moves.
APPLICANT_FILTERS = (
    ("all", "All"),
    ("applied", "Applied"),
    ("shortlisted", "Shortlisted"),
    ("interview", "Interview"),
    ("offered", "Offers sent"),
    ("withdrawn", "Withdrawn"),
)

@bp.route("/applicants")
@employer_only
def all_applicants():
    """Every applicant across this company's vacancies, by status.

    The dashboard counters link here, so "New applicants" and the rest open the
    people behind the number instead of just printing it.
    """
    wanted = request.args.get("status", "all")
    if wanted not in {key for key, _ in APPLICANT_FILTERS}:
        wanted = "all"

    rows = query(
        """
        SELECT
            a.application_id,
            a.status,
            a.applied_at,
            s.student_id,
            s.full_name,
            s.matric_no,
            s.programme,
            v.vacancy_id,
            v.title,
            s.tuah_score,
            m.total_score,
            m.matched_skills,
            m.missing_skills
        FROM application a
        JOIN vacancy v ON v.vacancy_id = a.vacancy_id
        JOIN student s ON s.student_id = a.student_id
        LEFT JOIN match_result m ON m.application_id = a.application_id
        WHERE v.company_id=%s
          AND v.deleted_at IS NULL
        ORDER BY a.applied_at DESC
        """,
        (g.company["company_id"],)
    )

    levels = qualification.levels_for(row["student_id"] for row in rows)

    for row in rows:
        row["category"] = explain.category(row["total_score"])
        row["qualification"] = qualification.LEVELS[levels[row["student_id"]]]
        row["tuah_band"] = (
            tuah.star_rating(row["tuah_score"])
            if row["tuah_score"] is not None else None
        )

    counts = {"all": len(rows)}
    for row in rows:
        counts[row["status"]] = counts.get(row["status"], 0) + 1

    shown = rows if wanted == "all" else [r for r in rows if r["status"] == wanted]

    q = (request.args.get("q") or "").strip().lower()
    if q:
        shown = [
            r for r in shown
            if q in (r["full_name"] or "").lower()
            or q in (r["matric_no"] or "").lower()
            or q in (r["title"] or "").lower()
        ]

    sort = request.args.get("sort") or "recent"
    if sort == "name":
        shown = sorted(shown, key=lambda r: (r["full_name"] or "").lower())
    elif sort == "score":
        shown = sorted(shown, key=lambda r: (r["total_score"] is None, -(r["total_score"] or 0)))
    else:
        sort = "recent"
        # The SQL already returns newest first, and filtering keeps that order.

    pg = paging.paginate(
        shown,
        request.args.get("page"),
        paging.per_page(request.args.get("per_page")),
    )

    return page(
        "applicant_list.html",
        applicants=pg["items"],
        pg=pg,
        q=request.args.get("q", ""),
        sort=sort,
        counts=counts,
        wanted=wanted,
        filters=APPLICANT_FILTERS,
        total_applicants=len(rows),
    )


@bp.route("/vacancies/<int:vacancy_id>/applicants")
@employer_only
def applicants(vacancy_id):
    """One vacancy's applicants, ranked by score."""
    vacancy = query(
        """
        SELECT vacancy_id, title
        FROM vacancy
        WHERE vacancy_id=%s
          AND company_id=%s
        """,
        (vacancy_id, g.company["company_id"]),
        one=True
    )

    if not vacancy:
        abort(404)

    rows = query(
        """
        SELECT
            a.application_id,
            a.status,
            a.applied_at,
            s.student_id,
            s.full_name,
            s.matric_no,
            s.programme,
            s.cgpa
        FROM application a
        JOIN student s
            ON s.student_id = a.student_id
        WHERE a.vacancy_id=%s
        """,
        (vacancy_id,)
    )

    # Score from the profiles as they are now, so a skill confirmed after
    # applying is not shown as missing and the list matches the detail page.
    found = matching.load_vacancies([vacancy_id], published_only=False)
    vacancy_row = found[0] if found else None
    students = {
        s["student_id"]: s
        for s in matching.load_students({r["student_id"] for r in rows})
    } if rows else {}

    levels = qualification.levels_for(row["student_id"] for row in rows)

    for row in rows:
        student = students.get(row["student_id"])
        row["qualification"] = qualification.LEVELS[levels[row["student_id"]]]
        match = matching.score(student, vacancy_row) if student and vacancy_row else {}
        row["total_score"] = match.get("total_score")
        row["matched_skills"] = match.get("matched_skills", [])
        row["missing_skills"] = match.get("missing_skills", [])
        row["match"] = match
        row["category"] = explain.category(row["total_score"])
        row["tuah_raw"] = student.get("tuah_score") if student else None
        row["tuah_band"] = (
            tuah.star_rating(row["tuah_raw"])
            if row["tuah_raw"] is not None else None
        )

    rows.sort(key=lambda r: (
        r["total_score"] is None,
        -(r["total_score"] or 0),
        r["full_name"] or "",
        r["matric_no"] or "",
    ))

    # Equal scores share a rank (1, 1, 3). Applicants still pending have none.
    rank, previous = 0, None

    for position, row in enumerate(rows, start=1):
        score = row["total_score"]

        if score is None:
            row["rank"] = None
            continue

        if previous is None or score != previous:
            rank, previous = position, score

        row["rank"] = rank

    # Counts come from every applicant, so a tab always shows the real total
    # even while another status is being shown. Rank stays the overall rank.
    counts = {"all": len(rows)}
    for row in rows:
        counts[row["status"]] = counts.get(row["status"], 0) + 1

    wanted = request.args.get("status", "all")
    if wanted not in {key for key, _ in APPLICANT_FILTERS}:
        wanted = "all"

    shown = rows if wanted == "all" else [r for r in rows if r["status"] == wanted]

    q = (request.args.get("q") or "").strip().lower()
    if q:
        shown = [
            r for r in shown
            if q in (r["full_name"] or "").lower()
            or q in (r["matric_no"] or "").lower()
        ]

    sort = request.args.get("sort") or "score"
    if sort == "name":
        shown = sorted(shown, key=lambda r: (r["full_name"] or "").lower())
    elif sort == "applied":
        shown = sorted(
            shown,
            key=lambda r: -(r["applied_at"].timestamp() if r["applied_at"] else 0),
        )
    else:
        sort = "score"
        # The ranked order built above is already best score first.

    pg = paging.paginate(
        shown,
        request.args.get("page"),
        paging.per_page(request.args.get("per_page")),
    )

    return page(
        "applicants.html",
        vacancy=vacancy,
        applicants=pg["items"],
        pg=pg,
        q=request.args.get("q", ""),
        sort=sort,
        total_applicants=len(rows),
        counts=counts,
        wanted=wanted,
        filters=APPLICANT_FILTERS,
        shortlisted_count=counts.get("shortlisted", 0),
    )


# ---------- compare applicants ----------
@bp.route("/compare")
@employer_only
def compare():
    """Compare two or three applicants side by side.

    The page uses the same live match calculation as the applicant list, so
    the numbers and missing skills agree with the individual pages.
    """
    ids = []
    for value in request.args.getlist("ids") + request.args.getlist("application_ids"):
        for part in value.split(","):
            part = part.strip()
            if part.isdigit() and int(part) not in ids:
                ids.append(int(part))

    if not 2 <= len(ids) <= 3:
        # Reached by typing the address or by an old bookmark, with no
        # selection to compare. A sentence and the applicant list help more
        # than the bare 400 page.
        flash("Choose two or three applicants to compare.", "notice")
        return redirect(url_for("employer.all_applicants"))

    rows = query(
        """
        SELECT a.application_id, a.status, a.vacancy_id,
               s.student_id, s.full_name, s.matric_no, s.programme, s.cgpa,
               v.title
        FROM application a
        JOIN vacancy v ON v.vacancy_id = a.vacancy_id
        JOIN student s ON s.student_id = a.student_id
        WHERE a.application_id = ANY(%s)
          AND v.company_id=%s
          AND v.deleted_at IS NULL
        """,
        (ids, g.company["company_id"]),
    )

    if len(rows) != len(ids):
        abort(404)
    if len({row["vacancy_id"] for row in rows}) != 1:
        abort(400)

    vacancy_id = rows[0]["vacancy_id"]
    found = matching.load_vacancies([vacancy_id], published_only=False)
    vacancy = found[0] if found else None
    students = {
        s["student_id"]: s
        for s in matching.load_students({row["student_id"] for row in rows})
    }
    levels = qualification.levels_for(row["student_id"] for row in rows)

    for row in rows:
        student = students.get(row["student_id"])
        match = matching.score(student, vacancy) if student and vacancy else {}
        row["match"] = match
        row["total_score"] = match.get("total_score")
        row["matched_skills"] = match.get("matched_skills", [])
        row["missing_skills"] = match.get("missing_skills", [])
        row["qualification"] = qualification.LEVELS[levels[row["student_id"]]]
        row["tuah"] = student.get("tuah_score") if student else None
        row["tuah_band"] = tuah.star_rating(row["tuah"]) if row["tuah"] is not None else None

    rows.sort(key=lambda row: (row["total_score"] is None,
                               -(row["total_score"] or 0)))

    return page("compare.html", rows=rows, vacancy=vacancy, ids=ids)


# ---------- one applicant ----------
@bp.route("/applications/<int:application_id>")
@employer_only
def application_detail(application_id):
    """Everything about one applicant: profile, CV and why the score is what it is."""
    a = get_application(application_id)
    vid = a["vacancy_id"]

    student = matching.load_student(a["student_id"])
    found = matching.load_vacancies([vid], published_only=False)
    vacancy = found[0] if found else None

    stored = query(
        "SELECT * FROM match_result WHERE application_id=%s",
        (application_id,),
        one=True,
    )

    parts, total = matching.breakdown(student, vacancy, stored)

    match = None
    if student and vacancy:
        match = matching.score(student, vacancy)
    elif stored:
        match = {
            "matched_skills": stored["matched_skills"] or [],
            "missing_skills": stored["missing_skills"] or [],
            "weights_used": {},
        }

    skills = query(
        """
        SELECT sk.skill_name, ss.proficiency
        FROM student_skill ss
        JOIN skill sk ON sk.skill_id = ss.skill_id
        WHERE ss.student_id=%s AND ss.is_confirmed
        ORDER BY sk.skill_name
        """,
        (a["student_id"],),
    )

    education = query(
        """
        SELECT institution, qualification, qualification_level, field_of_study,
               start_date, end_date, description
        FROM student_education
        WHERE student_id=%s AND is_confirmed
        ORDER BY start_date DESC NULLS LAST, education_id
        """,
        (a["student_id"],),
    )

    experience = query(
        """
        SELECT title, organisation, start_date, end_date, description
        FROM student_experience
        WHERE student_id=%s AND is_confirmed
        ORDER BY start_date DESC NULLS LAST
        """,
        (a["student_id"],),
    )

    projects = query(
        """
        SELECT project_name, role, technologies, description, project_url,
               start_date, end_date
        FROM student_project
        WHERE student_id=%s AND is_confirmed
        ORDER BY start_date DESC NULLS LAST, project_id
        """,
        (a["student_id"],),
    )

    certifications = query(
        """
        SELECT certification_name, issuing_organisation, issue_date, expiry_date,
               credential_id, credential_url, description
        FROM student_certification
        WHERE student_id=%s AND is_confirmed
        ORDER BY issue_date DESC NULLS LAST, certification_id
        """,
        (a["student_id"],),
    )

    email = query(
        "SELECT email FROM users WHERE user_id=%s",
        (a["student_user"],),
        one=True,
    )

    cv = query(
        "SELECT cv_id, file_path, file_type, parsed_text, uploaded_at "
        "FROM student_cv WHERE cv_id=%s",
        (a["cv_id"],),
        one=True,
    )

    log = query(
        """
        SELECT old_status, new_status, changed_at
        FROM application_status_log
        WHERE application_id=%s
        ORDER BY changed_at
        """,
        (application_id,),
    )

    interviews = query(
        "SELECT * FROM interview WHERE application_id=%s ORDER BY scheduled_at",
        (application_id,),
    )

    required = {s["name"] for s in (vacancy["skills"] if vacancy else []) if s["required"]}
    cv_available = bool(cv and cv_full_path(cv["file_path"]))

    # Skill by skill, so the skills part of the score can be read line by line.
    skills_detail = matching.skill_breakdown(student, vacancy, match, parts)
    skill_points = next(
        (p["points"] for p in parts if p["key"] == "skill_score"), None
    )

    # Evidence-backed reasons, built from the CV text and the parts already scored.
    why = explain.build(
        student, vacancy, match, parts, total,
        cv_text=(cv["parsed_text"] if cv else None),
        experience=experience,
    ) if student and vacancy else None

    return page(
        "applicant.html",
        a=a,
        vacancy=vacancy,
        match=match,
        cv_available=cv_available,
        explanation=matching.explain(parts, total, match, vacancy, student),
        parts=parts,
        total=total,
        why=why,
        applicant_qualification=qualification.LEVELS[
            qualification.student_level(a["student_id"], student.get("programme") if student else None)
        ],
        skills_detail=skills_detail,
        skill_points=skill_points,
        skills=skills,
        education=education,
        projects=projects,
        certifications=certifications,
        experience=experience,
        email=email["email"] if email else None,
        cv=cv,
        log=log,
        interviews=interviews,
        required=required,
        tuah_raw=student.get("tuah_score") if student else None,
        tuah_band=(
            tuah.star_rating(student.get("tuah_score"))
            if student and student.get("tuah_score") is not None else None
        ),
        proficiency={"basic": "Basic", "inter": "Intermediate", "adv": "Advanced"},
    )


@bp.route("/company/logo")
@employer_only
def company_logo():
    """The signed-in employer's own company logo, from the private folder."""
    path = g.company.get("logo_path")
    full = logo_full_path(path) if path else None

    if not full:
        abort(404)

    return send_file(full, download_name=os.path.basename(path))


@bp.route("/applications/<int:application_id>/cv")
@employer_only
def applicant_cv(application_id):
    """Open the CV attached to an application this company received."""
    a = get_application(application_id)

    row = query(
        "SELECT file_path, file_type FROM student_cv WHERE cv_id=%s",
        (a["cv_id"],),
        one=True,
    ) if a["cv_id"] else None

    full = cv_full_path(row["file_path"]) if row else None

    if not full:
        return (
            '<p>This applicant\'s CV file is not stored on the server. '
            'Ask the student to upload it again.</p>'
            '<p><a href="%s">Back to the applicant</a></p>'
            % url_for("employer.application_detail", application_id=application_id)
        ), 404

    return send_file(full)


@bp.route("/applications/<int:application_id>/status", methods=["POST"])
@employer_only
def set_status(application_id):
    a = get_application(application_id)
    new_status = request.form.get("status")

    allowed = {
        "shortlisted": ["applied"],
        "rejected": ["applied", "shortlisted", "interview"]
    }

    if (
        new_status not in allowed
        or a["status"] not in allowed[new_status]
    ):
        abort(400)

    message = (
        f'Your application for "{a["title"]}" '
        f'was {new_status}.'
    )

    transaction(
        lambda cur: change_status(cur, a, new_status, message)
    )

    return redirect(
        url_for(
            "employer.applicants",
            vacancy_id=a["vacancy_id"]
        )
    )


@bp.route("/applications/bulk-status", methods=["POST"])
@employer_only
def bulk_status():
    """Shortlist or reject several applicants in one step."""
    new_status = request.form.get("status")
    allowed = {
        "shortlisted": ["applied"],
        "rejected": ["applied", "shortlisted", "interview"],
    }

    ids = []
    for value in request.form.getlist("application_ids"):
        if value.isdigit() and int(value) not in ids:
            ids.append(int(value))

    if new_status not in allowed or not ids or len(ids) > 100:
        abort(400)

    applications = [get_application(application_id) for application_id in ids]
    if any(a["status"] not in allowed[new_status] for a in applications):
        abort(400)

    def work(cur):
        for a in applications:
            message = (
                f'Your application for "{a["title"]}" '
                f'was {new_status}.'
            )
            change_status(cur, a, new_status, message)

    transaction(work)
    suffix = "" if len(applications) == 1 else "s"
    flash(f"{len(applications)} application{suffix} {new_status}.", "success")

    back = request.form.get("next") or ""
    if not back.startswith("/") or back.startswith("//"):
        back = url_for("employer.all_applicants")
    return redirect(back)


# ---------- interviews ----------
# Interviews are arranged in Malaysia time: that is what the employer types into
# the form and what every page shows. They are stored as UTC like every other
# timestamp (MODULE3.fdt converts them back for display).
PORTAL_TZ = timezone(timedelta(hours=8), "Asia/Kuala_Lumpur")

# Advisory-lock namespace for "these two submissions are one interview".
# Distinct from db.ACTIVE_CV_LOCK.
INTERVIEW_LOCK = 7302


@bp.route(
    "/applications/<int:application_id>/interview",
    methods=["GET", "POST"]
)
@employer_only
def schedule_interview(application_id):
    a = get_application(application_id)

    if a["status"] not in ("shortlisted", "interview"):
        abort(400)

    if request.method == "POST":
        f = request.form
        scheduled_at = (f.get("scheduled_at") or "").strip()
        mode = (f.get("mode") or "").strip()
        venue = (f.get("venue_or_link") or "").strip()

        def invalid(message):
            return page("interview_form.html", a=a, error=message), 400

        if not scheduled_at or not mode:
            return invalid("Choose a date, a time and an interview mode.")

        try:
            entered = datetime.fromisoformat(scheduled_at)
        except ValueError:
            return invalid("Enter a valid interview date and time.")

        if mode not in ("online", "onsite"):
            return invalid("Choose either an online or an on-site interview.")

        # The venue field is required in the form; check it here too, because a
        # request can arrive without the browser's own validation.
        if not venue:
            return invalid("Enter the venue or the meeting link.")

        # A value from datetime-local carries no zone. It is Malaysia time.
        if entered.tzinfo is None:
            when_dt = entered.replace(tzinfo=PORTAL_TZ).astimezone(timezone.utc)
        else:
            when_dt = entered.astimezone(timezone.utc)

        when = when_dt.astimezone(PORTAL_TZ).strftime("%d %b %Y, %I:%M %p")

        def save(cur):
            notes = (f.get("notes") or "").strip() or None

            # A double click, or a form submitted again by the browser, must
            # not book the same interview twice. The transaction-scoped lock
            # serialises two submissions for this application, so the second
            # one sees the row the first one committed.
            cur.execute("SELECT pg_advisory_xact_lock(%s, %s)",
                        (INTERVIEW_LOCK, int(application_id)))
            cur.execute(
                """
                SELECT 1 FROM interview
                WHERE application_id=%s
                  AND scheduled_at=%s
                  AND mode=%s
                  AND COALESCE(venue_or_link, '')=%s
                  AND interview_status='scheduled'
                """,
                (application_id, when_dt, mode, venue)
            )
            if cur.fetchone() is not None:
                return

            cur.execute(
                """
                INSERT INTO interview (
                    application_id,
                    scheduled_at,
                    mode,
                    venue_or_link,
                    notes
                )
                VALUES (%s,%s,%s,%s,%s)
                """,
                (application_id, when_dt, mode, venue, notes)
            )

            if a["status"] == "shortlisted":
                change_status(
                    cur,
                    a,
                    "interview",
                    (
                        f'An interview was scheduled for "{a["title"]}" '
                        f'on {when}.'
                    )
                )
            else:
                # The student already has at least one interview, so this is a
                # quieter "another interview" notice.
                cur.execute(
                    """
                    INSERT INTO notification (
                        user_id,
                        application_id,
                        message
                    )
                    VALUES (%s,%s,%s)
                    """,
                    (
                        a["student_user"],
                        application_id,
                        (
                            f'{g.company["company_name"]}: another interview was scheduled for '
                            f'"{a["title"]}" on {when}.'
                        )
                    )
                )

        transaction(save)

        return redirect(
            url_for(
                "employer.applicants",
                vacancy_id=a["vacancy_id"]
            )
        )

    return page("interview_form.html", a=a)


# ---------- offers ----------
APPLICATION_STATUS_LABELS = {
    "applied": "Applied",
    "shortlisted": "Shortlisted",
    "interview": "Interview",
    "offered": "Offer Pending",
    "offer_pending": "Offer Pending",
    "offer_accepted": "Offer Accepted",
    "offer_rejected": "Offer Rejected",
    "accepted": "Accepted",
    "rejected": "Rejected",
    "closed": "Vacancy Closed",
    "withdrawn": "Withdrawn by student",
}


def list_offers():
    """Every offer this company can see, with its application and student."""
    cid = g.company["company_id"]
    rows = query(
        """
        SELECT o.offer_id, o.application_id, o.start_date, o.end_date,
               o.allowance, o.expiry_date, o.offer_status, o.responded_at,
               a.student_id, a.vacancy_id, a.status AS application_status,
               s.full_name AS student_name, s.matric_no AS student_matric,
               v.title AS vacancy_title
        FROM offer o
        JOIN application a ON a.application_id = o.application_id
        JOIN student s ON s.student_id = a.student_id
        JOIN vacancy v ON v.vacancy_id = a.vacancy_id
        WHERE a.vacancy_id IN (
            SELECT vacancy_id FROM vacancy WHERE company_id=%s
        )
        ORDER BY o.offer_id DESC
        """, (cid,)
    )
    for row in rows:
        row["application_status_label"] = APPLICATION_STATUS_LABELS.get(
            row["application_status"], row["application_status"].replace("_", " ").title()
        )
    return rows


@bp.route(
    "/applications/<int:application_id>/offer",
    methods=["GET", "POST"]
)
@employer_only
def make_offer(application_id):
    a = get_application(application_id)

    # A single offer per application: an offered applicant (Path A) and an
    # interviewed applicant who has already been offered (Path B) cannot be
    # offered again. The unique index on offer.application_id enforces this,
    # and we check it here so the action fails cleanly instead of raising.
    if a["status"] == "offered" and query(
        "SELECT 1 FROM offer WHERE application_id=%s", (application_id,), one=True
    ):
        abort(400)

    if a["status"] not in ("shortlisted", "interview", "offered"):
        abort(400)

    # More offers than positions are allowed on purpose: some students
    # decline. The limit keeps that bounded, and acceptance is still capped
    # by the number of positions.
    limit, outstanding, accepted = offer_capacity(a["vacancy_id"])
    full = outstanding >= limit

    if request.method == "POST" and full:
        return page(
            "offer_form.html",
            a=a,
            full=True,
            capacity=(limit, outstanding, accepted),
            error=(
                'You already have %d offer%s out for this vacancy, which is '
                'the limit you set. Withdraw an offer or wait for a reply '
                'before sending another.'
                % (outstanding, "" if outstanding == 1 else "s")
            ),
        ), 400

    if request.method == "POST":
        f = request.form
        required = ("start_date", "end_date", "expiry_date")

        if any(not (f.get(key) or "").strip() for key in required):
            return page(
                "offer_form.html",
                a=a,
                error="Fill in the start date, the end date and the expiry date.",
            ), 400

        try:
            start_date = date.fromisoformat(f["start_date"].strip())
            end_date = date.fromisoformat(f["end_date"].strip())
            expiry_date = date.fromisoformat(f["expiry_date"].strip())
        except ValueError:
            return page(
                "offer_form.html",
                a=a,
                error="Enter valid dates for the start, end and expiry.",
            ), 400

        allowance_raw = (f.get("allowance") or "").strip().replace(",", "")
        allowance = None

        if allowance_raw:
            try:
                allowance = float(allowance_raw)
            except ValueError:
                allowance = None

            if allowance is None or allowance < 0:
                return page(
                    "offer_form.html",
                    a=a,
                    error="The allowance must be a positive number, or left empty.",
                ), 400

        if end_date < start_date:
            return page(
                "offer_form.html",
                a=a,
                error="The end date cannot be before the start date.",
            ), 400

        if expiry_date < date.today():
            return page(
                "offer_form.html",
                a=a,
                error="The offer expiry date cannot be in the past.",
            ), 400

        def save(cur):
            cur.execute(
                """
                INSERT INTO offer (
                    application_id,
                    start_date,
                    end_date,
                    allowance,
                    expiry_date
                )
                VALUES (%s,%s,%s,%s,%s)
                """,
                (
                    application_id,
                    start_date,
                    end_date,
                    allowance,
                    expiry_date
                )
            )

            # A shortlisted applicant now moves to offered so a single offer
            # path works for both recruitment paths. The interview stage is
            # optional and is only a label on the application record.
            change_status(
                cur,
                a,
                "offered",
                (
                    f'You received an offer for "{a["title"]}". '
                    f'Please respond before {f["expiry_date"]}.'
                )
            )

        transaction(save)

        return redirect(
            url_for(
                "employer.applicants",
                vacancy_id=a["vacancy_id"]
            )
        )

    return page("offer_form.html", a=a, full=full,
                capacity=(limit, outstanding, accepted))

@bp.route("/offers/<int:offer_id>/withdraw", methods=["POST"])
@employer_only
def withdraw_offer(offer_id):
    """Take back a pending offer, so the position can go to someone else."""
    row = query(
        """SELECT o.offer_id, o.application_id, o.offer_status,
                  a.status AS application_status, a.vacancy_id,
                  s.user_id AS student_user, s.full_name AS student_name,
                  v.title, v.vacancy_id, c.company_name
           FROM offer o
           JOIN application a ON a.application_id = o.application_id
           JOIN vacancy v ON v.vacancy_id = a.vacancy_id
           JOIN company c ON c.company_id = v.company_id
           JOIN student s ON s.student_id = a.student_id
           WHERE o.offer_id=%s AND v.company_id=%s""",
        (offer_id, g.company["company_id"]), one=True)

    if not row:
        abort(404)

    if row["offer_status"] != "pending":
        return redirect(url_for("employer.offers"))

    message = (
        '%s withdrew the offer for "%s". The position may be offered to '
        'another student.' % (row["company_name"], row["title"])
    )

    def save(cur):
        cur.execute(
            """UPDATE offer SET offer_status='withdrawn', responded_at=now()
               WHERE offer_id=%s AND offer_status='pending'""",
            (offer_id,))

        if cur.rowcount != 1:
            return False

        cur.execute(
            """UPDATE application SET status='rejected', updated_at=now()
               WHERE application_id=%s""",
            (row["application_id"],))
        cur.execute(
            """INSERT INTO application_status_log
                   (application_id, old_status, new_status, changed_by)
               VALUES (%s,%s,'rejected',%s)""",
            (row["application_id"], row["application_status"], session["user_id"]))
        cur.execute(
            """INSERT INTO notification
                   (user_id, application_id, message, dedupe_key)
               VALUES (%s,%s,%s,%s)
               ON CONFLICT (user_id, dedupe_key) WHERE dedupe_key IS NOT NULL
               DO NOTHING""",
            (row["student_user"], row["application_id"], message,
             "offer-withdrawn:%d" % offer_id))
        return True

    if transaction(save):
        flash("Offer withdrawn. The position is free again.", "success")

    return redirect(url_for("employer.offers"))



@bp.route("/offers")
@employer_only
def offers():
    """Every offer this company has issued, past and present."""
    return page(
        "offers.html",
        offers=list_offers(),
    )
