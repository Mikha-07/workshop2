import calendar
import os
import time
from datetime import date
from functools import wraps

from flask import (
    Blueprint, render_template, request, session, redirect,
    url_for, g, abort, current_app
)

import matching
import options
from db import query, connection

bp = Blueprint("employer", __name__, url_prefix="/employer")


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
            s.user_id AS student_user,
            s.full_name,
            v.title,
            v.allowance,
            v.start_date,
            v.end_date
        FROM application a
        JOIN vacancy v ON v.vacancy_id = a.vacancy_id
        JOIN student s ON s.student_id = a.student_id
        WHERE a.application_id=%s
          AND v.company_id=%s
        """,
        (application_id, g.company["company_id"]),
        one=True
    )

    return row or abort(404)


def change_status(cur, a, new_status, message):
    """Update status, write the history log and notify the student."""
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

    cur.execute(
        """
        INSERT INTO notification
            (user_id, application_id, message)
        VALUES (%s,%s,%s)
        """,
        (
            a["student_user"],
            a["application_id"],
            message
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

    vacancies = query(
        """
        SELECT
            v.vacancy_id,
            v.title,
            v.programme,
            v.location,
            v.status,
            v.quota,
            COUNT(a.application_id) AS applicants
        FROM vacancy v
        LEFT JOIN application a
            ON a.vacancy_id = v.vacancy_id
        WHERE v.company_id=%s
        GROUP BY v.vacancy_id
        ORDER BY v.vacancy_id DESC
        """,
        (cid,)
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
        vacancies=vacancies,
        interviews=interviews,
        recent=recent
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

    allowed_sections = {
        "appearance",
        "insights",
        "contact",
        "about"
    }

    if section not in allowed_sections:
        abort(404)

    context = {
        "section": section
    }

    if section == "insights":
        cid = g.company["company_id"]

        # Vacancy statistics
        vacancy_stats = query(
            """
            SELECT
                COUNT(*) AS total_vacancies,
                COUNT(*) FILTER (
                    WHERE status='published'
                ) AS published_vacancies
            FROM vacancy
            WHERE company_id=%s
            """,
            (cid,),
            one=True
        )

        # Application statistics
        application_stats = query(
            """
            SELECT
                COUNT(*) AS total_applications,

                COUNT(*) FILTER (
                    WHERE a.status='applied'
                ) AS new_applicants,

                COUNT(*) FILTER (
                    WHERE a.status='shortlisted'
                ) AS shortlisted,

                COUNT(*) FILTER (
                    WHERE a.status='interview'
                ) AS interviewing,

                COUNT(*) FILTER (
                    WHERE a.status='offered'
                ) AS offers,

                COUNT(*) FILTER (
                    WHERE a.status='rejected'
                ) AS rejected

            FROM application a
            JOIN vacancy v
                ON v.vacancy_id = a.vacancy_id
            WHERE v.company_id=%s
            """,
            (cid,),
            one=True
        )

        # Average matching score
        match_stats = query(
            """
            SELECT
                AVG(m.total_score) AS average_match_score
            FROM match_result m
            JOIN application a
                ON a.application_id = m.application_id
            JOIN vacancy v
                ON v.vacancy_id = a.vacancy_id
            WHERE v.company_id=%s
            """,
            (cid,),
            one=True
        )

        # Applications over the last six months
        monthly = query(
            """
            SELECT
                TO_CHAR(
                    date_trunc('month', a.applied_at),
                    'Mon YYYY'
                ) AS month_label,

                COUNT(*) AS application_count,

                date_trunc(
                    'month',
                    a.applied_at
                ) AS month_order

            FROM application a
            JOIN vacancy v
                ON v.vacancy_id = a.vacancy_id

            WHERE v.company_id=%s
              AND a.applied_at >=
                  date_trunc('month', CURRENT_DATE)
                  - INTERVAL '5 months'

            GROUP BY date_trunc(
                'month',
                a.applied_at
            )

            ORDER BY month_order
            """,
            (cid,)
        )

        # Generate observations from actual statistics
        total_apps = application_stats["total_applications"] or 0
        new_apps = application_stats["new_applicants"] or 0
        shortlisted = application_stats["shortlisted"] or 0
        interviewing = application_stats["interviewing"] or 0
        published = vacancy_stats["published_vacancies"] or 0

        observations = []

        if not total_apps:
            observations.append(
                "There are no applications yet. Publish a vacancy "
                "to start building your applicant pipeline."
            )

        else:
            if new_apps > shortlisted + interviewing:
                observations.append(
                    "You have more new applications than shortlisted "
                    "or interview-stage applications. Review the new "
                    "applicants to keep your pipeline moving."
                )

            if not published:
                observations.append(
                    "You currently have no published vacancies. "
                    "Publish an approved vacancy if you are ready "
                    "to receive more applications."
                )

            if shortlisted or interviewing:
                observations.append(
                    f"Your pipeline currently has {shortlisted} "
                    f"shortlisted applicant(s) and {interviewing} "
                    "applicant(s) in the interview stage."
                )

            if not observations:
                observations.append(
                    "Your application pipeline has activity across "
                    "its current stages. Continue reviewing applicants "
                    "and updating their statuses."
                )

        max_monthly = max(
            (row["application_count"] for row in monthly),
            default=1
        ) or 1

        context.update({
            "vacancy_stats": vacancy_stats,
            "application_stats": application_stats,
            "match_stats": match_stats,
            "monthly": monthly,
            "max_monthly": max_monthly,
            "observations": observations
        })

    return page("settings.html", **context)


# ---------- profile ----------
def save_logo(file):
    """Validate and store an uploaded logo. Returns (path, error)."""

    ext = os.path.splitext(file.filename)[1].lower()

    if ext not in (".png", ".jpg", ".jpeg", ".webp"):
        return None, "The logo must be a PNG, JPG or WEBP image."

    data = file.read()

    if len(data) > 2 * 1024 * 1024:
        return None, "The logo must be smaller than 2 MB."

    valid = (
        data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    ) if ext == ".webp" else (
        data.startswith(b"\x89PNG\r\n\x1a\n")
        if ext == ".png"
        else data.startswith(b"\xff\xd8\xff")
    )

    if not valid:
        return None, "That file is not a valid image."

    folder = os.path.join(
        current_app.static_folder,
        "uploads",
        "logos"
    )

    os.makedirs(folder, exist_ok=True)

    name = (
        f"company_{g.company['company_id']}_"
        f"{int(time.time())}{ext}"
    )

    with open(os.path.join(folder, name), "wb") as out:
        out.write(data)

    return "uploads/logos/" + name, None


def remove_logo(path):
    if path and path.startswith("uploads/logos/"):
        try:
            os.remove(
                os.path.join(current_app.static_folder, path)
            )
        except OSError:
            pass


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
def load_skills():
    return query(
        """
        SELECT skill_id, skill_name, category
        FROM skill
        ORDER BY category, skill_name
        """
    )


def vacancy_data(form, current_weights=None):
    """Read and validate the vacancy form. Returns (data, error)."""
    start_raw = (form.get("start_date") or "").strip()

    try:
        start = date.fromisoformat(start_raw) if start_raw else None
    except ValueError:
        return None, "The start date is not a valid date."

    months = (
        int(form["duration_months"])
        if form.get("duration_months") in map(str, options.DURATIONS)
        else None
    )

    title = (form.get("title") or "").strip()
    description = (form.get("description") or "").strip()

    if not title or not description:
        return None, "Title and description are required."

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
        "programme": (
            form.get("programme")
            if form.get("programme") in options.PROGRAMMES
            else None
        ),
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
        "months": months,
        "start": start,
        "end": add_months(start, months) if start and months else None,
        "allowance": form.get("allowance") or None,
        "quota": form.get("quota") or None,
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
                duration_months,
                start_date,
                end_date,
                allowance,
                quota,
                status,
                published_at
            )
            VALUES (
                %s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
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
                data["months"],
                data["start"],
                data["end"],
                data["allowance"],
                data["quota"],
                "published" if data["publish"] else "draft",
                data["publish"]
            )
        )

        vid = cur.fetchone()["vacancy_id"]

    else:
        cur.execute(
            """
            UPDATE vacancy
            SET title=%s,
                description=%s,
                programme=%s,
                min_cgpa=%s,
                location=%s,
                duration_months=%s,
                start_date=%s,
                end_date=%s,
                allowance=%s,
                quota=%s,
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
                data["months"],
                data["start"],
                data["end"],
                data["allowance"],
                data["quota"],
                data["publish"],
                vacancy_id,
                cid
            )
        )

        if not cur.fetchone():
            return None

        vid = vacancy_id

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
        programmes=options.pairs(options.PROGRAMMES),
        locations=options.pairs(options.LOCATIONS),
        durations=[
            (str(d), "%d months" % d)
            for d in options.DURATIONS
        ],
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

    if vacancy["start_date"]:
        form["start_date"] = vacancy["start_date"].isoformat()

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


# ---------- applicants ----------
@bp.route("/vacancies/<int:vacancy_id>/applicants")
@employer_only
def applicants(vacancy_id):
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
            s.full_name,
            s.matric_no,
            s.programme,
            s.cgpa,
            m.total_score,
            m.matched_skills,
            m.missing_skills
        FROM application a
        JOIN student s
            ON s.student_id = a.student_id
        LEFT JOIN match_result m
            ON m.application_id = a.application_id
        WHERE a.vacancy_id=%s
        ORDER BY m.total_score DESC NULLS LAST, s.full_name, s.matric_no
        """,
        (vacancy_id,)
    )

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

    return page(
        "applicants.html",
        vacancy=vacancy,
        applicants=rows
    )


@bp.route("/applications/<int:application_id>/status", methods=["POST"])
@employer_only
def set_status(application_id):
    a = get_application(application_id)
    new_status = request.form["status"]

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


# ---------- interviews ----------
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
        when = f["scheduled_at"].replace("T", " ")

        def save(cur):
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
                (
                    application_id,
                    f["scheduled_at"],
                    f["mode"],
                    f["venue_or_link"],
                    f["notes"] or None
                )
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
                            f'Another interview was scheduled for '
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
@bp.route(
    "/applications/<int:application_id>/offer",
    methods=["GET", "POST"]
)
@employer_only
def make_offer(application_id):
    a = get_application(application_id)

    if a["status"] != "interview":
        abort(400)

    if request.method == "POST":
        f = request.form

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
                    f["start_date"],
                    f["end_date"],
                    f["allowance"] or None,
                    f["expiry_date"]
                )
            )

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

    return page("offer_form.html", a=a)