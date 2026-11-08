from functools import wraps
from flask import Blueprint, render_template, request, session, redirect, url_for, g, abort
from db import query, connect

bp = Blueprint("employer", __name__, url_prefix="/employer")


# ---------- helpers ----------
def employer_only(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if "user_id" not in session:
            return redirect(url_for("login.login"))
        g.company = query("SELECT * FROM company WHERE user_id=%s", (session["user_id"],), one=True)
        if not g.company:
            abort(403)
        return f(*args, **kwargs)
    return wrapper


def transaction(work):
    """Run work(cursor) in one transaction."""
    conn = connect()
    try:
        with conn, conn.cursor() as cur:
            return work(cur)
    finally:
        conn.close()


def get_application(application_id):
    """Load an application only if it belongs to this company's vacancy."""
    row = query(
        """SELECT a.application_id, a.status, a.vacancy_id, s.user_id AS student_user, s.full_name,
                  v.title, v.allowance, v.start_date, v.end_date
           FROM application a
           JOIN vacancy v ON v.vacancy_id = a.vacancy_id
           JOIN student s ON s.student_id = a.student_id
           WHERE a.application_id=%s AND v.company_id=%s""",
        (application_id, g.company["company_id"]), one=True)
    return row or abort(404)


def change_status(cur, a, new_status, message):
    """Update status, write the history log and notify the student."""
    cur.execute("UPDATE application SET status=%s, updated_at=now() WHERE application_id=%s",
                (new_status, a["application_id"]))
    cur.execute("""INSERT INTO application_status_log (application_id, old_status, new_status, changed_by)
                   VALUES (%s,%s,%s,%s)""", (a["application_id"], a["status"], new_status, session["user_id"]))
    cur.execute("INSERT INTO notification (user_id, application_id, message) VALUES (%s,%s,%s)",
                (a["student_user"], a["application_id"], message))


# ---------- vacancies ----------
@bp.route("/")
@employer_only
def dashboard():
    vacancies = query(
        """SELECT v.vacancy_id, v.title, v.status, v.quota, COUNT(a.application_id) AS applicants
           FROM vacancy v LEFT JOIN application a ON a.vacancy_id = v.vacancy_id
           WHERE v.company_id=%s GROUP BY v.vacancy_id ORDER BY v.vacancy_id DESC""",
        (g.company["company_id"],))
    return render_template("employer/dashboard.html", company=g.company, vacancies=vacancies)


@bp.route("/vacancies/new", methods=["GET", "POST"])
@employer_only
def new_vacancy():
    skills = query("SELECT skill_id, skill_name, category FROM skill ORDER BY category, skill_name")
    error = None
    if request.method == "POST":
        f = request.form
        try:
            weights = [float(f[k]) for k in ("cgpa_weight", "skill_weight", "programme_weight", "experience_weight")]
        except ValueError:
            weights = []
        if g.company["verification_status"] != "approved":
            error = "Your company must be approved by an admin before you can post vacancies."
        elif len(weights) != 4 or abs(sum(weights) - 1) > 0.001:
            error = "Match weights must add up to 1.00."
        else:
            publish = f.get("action") == "publish"

            def save(cur):
                cur.execute(
                    """INSERT INTO vacancy (company_id, title, description, programme, min_cgpa, location,
                           duration_months, start_date, end_date, allowance, quota, status, published_at)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s, CASE WHEN %s THEN now() END)
                       RETURNING vacancy_id""",
                    (g.company["company_id"], f["title"], f["description"], f["programme"] or None,
                     f["min_cgpa"] or None, f["location"], f["duration_months"] or None,
                     f["start_date"] or None, f["end_date"] or None, f["allowance"] or None,
                     f["quota"] or None, "published" if publish else "draft", publish))
                vid = cur.fetchone()["vacancy_id"]
                for sid in f.getlist("skills"):
                    cur.execute("""INSERT INTO vacancy_skill (vacancy_id, skill_id, is_required, weight)
                                   VALUES (%s,%s,%s,%s)""",
                                (vid, sid, f.get("req_" + sid) == "on", f.get("weight_" + sid) or None))
                cur.execute("""INSERT INTO match_config (vacancy_id, cgpa_weight, skill_weight,
                                   programme_weight, experience_weight) VALUES (%s,%s,%s,%s,%s)""",
                            (vid, *weights))

            try:
                transaction(save)
                return redirect(url_for("employer.dashboard"))
            except Exception as e:
                error = "Could not save the vacancy: " + str(e).splitlines()[0]
    return render_template("employer/vacancy_form.html", company=g.company, skills=skills, error=error)


# ---------- applicants ----------
@bp.route("/vacancies/<int:vacancy_id>/applicants")
@employer_only
def applicants(vacancy_id):
    vacancy = query("SELECT vacancy_id, title FROM vacancy WHERE vacancy_id=%s AND company_id=%s",
                    (vacancy_id, g.company["company_id"]), one=True)
    if not vacancy:
        abort(404)
    rows = query(
        """SELECT a.application_id, a.status, s.full_name, s.matric_no, s.programme, s.cgpa,
                  m.total_score, m.matched_skills, m.missing_skills
           FROM application a
           JOIN student s ON s.student_id = a.student_id
           LEFT JOIN match_result m ON m.application_id = a.application_id
           WHERE a.vacancy_id=%s ORDER BY m.total_score DESC NULLS LAST""", (vacancy_id,))
    return render_template("employer/applicants.html", company=g.company, vacancy=vacancy, applicants=rows)


@bp.route("/applications/<int:application_id>/status", methods=["POST"])
@employer_only
def set_status(application_id):
    a = get_application(application_id)
    new_status = request.form["status"]
    allowed = {"shortlisted": ["applied"], "rejected": ["applied", "shortlisted", "interview"]}
    if new_status not in allowed or a["status"] not in allowed[new_status]:
        abort(400)
    message = f'Your application for "{a["title"]}" was {new_status}.'
    transaction(lambda cur: change_status(cur, a, new_status, message))
    return redirect(url_for("employer.applicants", vacancy_id=a["vacancy_id"]))


# ---------- interviews ----------
@bp.route("/applications/<int:application_id>/interview", methods=["GET", "POST"])
@employer_only
def schedule_interview(application_id):
    a = get_application(application_id)
    if a["status"] not in ("shortlisted", "interview"):
        abort(400)
    if request.method == "POST":
        f = request.form

        def save(cur):
            cur.execute("""INSERT INTO interview (application_id, scheduled_at, mode, venue_or_link, notes)
                           VALUES (%s,%s,%s,%s,%s)""",
                        (application_id, f["scheduled_at"], f["mode"], f["venue_or_link"], f["notes"] or None))
            if a["status"] == "shortlisted":
                change_status(cur, a, "interview",
                              f'An interview was scheduled for "{a["title"]}" on {f["scheduled_at"].replace("T", " ")}.')
            else:
                cur.execute("""INSERT INTO notification (user_id, application_id, message) VALUES (%s,%s,%s)""",
                            (a["student_user"], application_id,
                             f'Another interview was scheduled for "{a["title"]}" on {f["scheduled_at"].replace("T", " ")}.'))

        transaction(save)
        return redirect(url_for("employer.applicants", vacancy_id=a["vacancy_id"]))
    return render_template("employer/interview_form.html", company=g.company, a=a)


# ---------- offers ----------
@bp.route("/applications/<int:application_id>/offer", methods=["GET", "POST"])
@employer_only
def make_offer(application_id):
    a = get_application(application_id)
    if a["status"] != "interview":
        abort(400)
    if request.method == "POST":
        f = request.form

        def save(cur):
            cur.execute("""INSERT INTO offer (application_id, start_date, end_date, allowance, expiry_date)
                           VALUES (%s,%s,%s,%s,%s)""",
                        (application_id, f["start_date"], f["end_date"], f["allowance"] or None, f["expiry_date"]))
            change_status(cur, a, "offered", f'You received an offer for "{a["title"]}". Please respond before {f["expiry_date"]}.')

        transaction(save)
        return redirect(url_for("employer.applicants", vacancy_id=a["vacancy_id"]))
    return render_template("employer/offer_form.html", company=g.company, a=a)