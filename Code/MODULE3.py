import json
import os
from collections import defaultdict
from datetime import date, datetime
from functools import wraps

from flask import (Blueprint, abort, flash, g, redirect, render_template,
                   request, session, url_for)
from psycopg2.extras import Json

import options
from db import query, connection

bp = Blueprint("module3", __name__, url_prefix="/module3")

PROF_CREDIT = {"basic": 0.60, "inter": 0.85, "adv": 1.00}      # how much a skill counts
PROF_LABEL = {"basic": "Basic", "inter": "Intermediate", "adv": "Advanced"}

# programmes that count as "related" (half marks) for the programme score
RELATED_GROUPS = [
    {"Software Engineering", "Computer Science", "Information Systems", "Database Management"},
    {"Artificial Intelligence", "Data Science", "Computer Science"},
    {"Computer Networking", "Cyber Security", "Computer Science"},
    {"Multimedia / Interactive Media", "Software Engineering"},
]

EVENT_TITLE = {"applied": "Application submitted", "shortlisted": "Shortlisted by the employer",
               "interview": "Moved to the interview stage", "offered": "Offer issued",
               "accepted": "You accepted the offer", "rejected": "Application was not successful"}


# ---------- small helpers ----------
def num(x, default=0.0):
    return float(x) if x is not None else default


def as_list(value):
    """JSON columns come back as lists; tolerate text just in case."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return []
    return list(value) if value else []


def future(dt):
    return dt is not None and dt >= datetime.now(dt.tzinfo)


def months_between(a, b):
    return max(0, (b.year - a.year) * 12 + b.month - a.month)


def transaction(work):
    """Run work(cursor) in one transaction."""
    with connection() as conn, conn.cursor() as cur:
        return work(cur)


def notify(cur, user_id, application_id, message):
    cur.execute("INSERT INTO notification (user_id, application_id, message) VALUES (%s,%s,%s)",
                (user_id, application_id, message))


# ===================================================================
#  LOADING DATA
# ===================================================================
def load_student(user_id):
    s = query("SELECT * FROM student WHERE user_id=%s", (user_id,), one=True)
    if not s:
        return None
    sid = s["student_id"]
    skills = query("SELECT skill_id, proficiency FROM student_skill WHERE student_id=%s AND is_confirmed", (sid,))
    experience = query("""SELECT title, organisation, start_date, end_date, description FROM student_experience
                          WHERE student_id=%s AND is_confirmed ORDER BY start_date DESC NULLS LAST""", (sid,))
    pref = query("SELECT * FROM li_preference WHERE student_id=%s", (sid,), one=True)
    cvs = query("""SELECT cv_id, file_path, file_type, is_active, uploaded_at FROM student_cv
                   WHERE student_id=%s ORDER BY is_active DESC, uploaded_at DESC""", (sid,))
    return {
        "student_id": sid, "user_id": user_id, "full_name": s["full_name"] or "Student",
        "matric_no": s["matric_no"], "programme": s["programme"], "cgpa": num(s["cgpa"]),
        "profile_status": s.get("profile_status"),
        "skills": {r["skill_id"]: r["proficiency"] or "basic" for r in skills},
        "experience": experience,
        "preference": ({"pref_location": pref["pref_location"], "pref_industry": pref["pref_industry"],
                        "pref_duration_months": pref["pref_duration_months"],
                        "min_allowance": num(pref["min_allowance"])} if pref else None),
        "cvs": [{**c, "file_name": os.path.basename(c["file_path"] or "") or "CV"} for c in cvs],
    }


def priority_label(weights):
    for p in options.PRIORITIES.values():
        if all(abs(a - b) < 0.005 for a, b in zip(p["weights"], weights)):
            return p["label"]
    return "Custom"


def load_vacancies(vacancy_ids=None, published_only=False):
    """Vacancies with company, required skills and the employer's match weights."""
    sql = """SELECT v.vacancy_id, v.title, v.description, v.programme, v.min_cgpa, v.location, v.duration_months,
                    v.start_date, v.end_date, v.allowance, v.quota, v.status, v.published_at,
                    c.company_name, c.industry, c.user_id AS company_user
             FROM vacancy v JOIN company c ON c.company_id = v.company_id WHERE TRUE"""
    params = []
    if published_only:
        sql += " AND v.status='published'"
    if vacancy_ids is not None:
        sql += " AND v.vacancy_id = ANY(%s)"
        params.append(list(vacancy_ids))
    rows = query(sql, params)
    if not rows:
        return []
    ids = [r["vacancy_id"] for r in rows]
    skills = defaultdict(list)
    for r in query("""SELECT vs.vacancy_id, vs.skill_id, sk.skill_name, vs.is_required, vs.weight
                      FROM vacancy_skill vs JOIN skill sk ON sk.skill_id = vs.skill_id
                      WHERE vs.vacancy_id = ANY(%s)""", (ids,)):
        wt = num(r["weight"], 1.0 if r["is_required"] else 0.5)
        skills[r["vacancy_id"]].append({"skill_id": r["skill_id"], "name": r["skill_name"],
                                        "required": bool(r["is_required"]), "weight": wt})
    configs = {c["vacancy_id"]: c for c in query("SELECT * FROM match_config WHERE vacancy_id = ANY(%s)", (ids,))}
    out = []
    for r in rows:
        c = configs.get(r["vacancy_id"])
        weights = ((num(c["cgpa_weight"]), num(c["skill_weight"]), num(c["programme_weight"]),
                    num(c["experience_weight"])) if c else (0.25, 0.25, 0.25, 0.25))
        out.append({
            "vacancy_id": r["vacancy_id"], "title": r["title"], "description": r["description"] or "",
            "programme": r["programme"], "min_cgpa": num(r["min_cgpa"]), "location": r["location"] or "-",
            "duration_months": r["duration_months"], "start_date": r["start_date"], "end_date": r["end_date"],
            "allowance": num(r["allowance"]), "quota": r["quota"], "status": r["status"],
            "published_at": r["published_at"], "company_name": r["company_name"],
            "industry": r["industry"] or "-", "company_user": r["company_user"],
            "skills": sorted(skills[r["vacancy_id"]], key=lambda s: (not s["required"], s["name"])),
            "weights": weights, "priority_label": priority_label(weights),
        })
    return out


# ===================================================================
#  MATCHING ENGINE
# ===================================================================
def compute_match(student, vac):
    """Score a student against a vacancy (0-100 per part) and combine with the vacancy's weights."""
    w_cgpa, w_skill, w_prog, w_exp = vac["weights"]

    # skills: each vacancy skill counts by its weight, and the student's skill counts by proficiency
    total_w = got = 0.0
    matched, missing, missing_required = [], [], []
    for s in vac["skills"]:
        total_w += s["weight"]
        level = student["skills"].get(s["skill_id"])
        if level:
            got += s["weight"] * PROF_CREDIT.get(level, 0.6)
            matched.append(s["name"])
        else:
            missing.append(s["name"])
            if s["required"]:
                missing_required.append(s["name"])
    skill = got / total_w * 100 if total_w else 100.0

    # CGPA: 70-100 when it meets the minimum, below 50 when it does not
    c, mn = student["cgpa"], vac["min_cgpa"]
    if c >= mn:
        cgpa = min(100.0, 70 + 30 * (c - mn) / max(4.0 - mn, 0.01))
    else:
        cgpa = 50 * c / mn

    # programme: same = 100, related = 50, other = 0
    if student["programme"] == vac["programme"]:
        prog = 100.0
    elif any(student["programme"] in g_ and vac["programme"] in g_ for g_ in RELATED_GROUPS):
        prog = 50.0
    else:
        prog = 0.0

    # experience: 6 months or more = 100
    months = sum(months_between(e["start_date"], e["end_date"] or date.today())
                 for e in student["experience"] if e["start_date"])
    exp = min(100.0, months / 6 * 100)

    total = w_cgpa * cgpa + w_skill * skill + w_prog * prog + w_exp * exp
    return {
        "total_score": round(total, 1), "skill_score": round(skill, 1), "cgpa_score": round(cgpa, 1),
        "programme_score": round(prog, 1), "experience_score": round(exp, 1),
        "matched_skills": matched, "missing_skills": missing, "missing_required": missing_required,
        "computed_at": datetime.now(),
    }


def match_from_row(m):
    return {"total_score": num(m["total_score"]), "skill_score": num(m["skill_score"]),
            "cgpa_score": num(m["cgpa_score"]), "programme_score": num(m["programme_score"]),
            "experience_score": num(m["experience_score"]), "matched_skills": as_list(m["matched_skills"]),
            "missing_skills": as_list(m["missing_skills"]), "missing_required": [], "computed_at": m["computed_at"]}


def pref_fit(vac, pref):
    """Which of the student's LI preferences this vacancy satisfies."""
    if not pref:
        return {}
    fit = {}
    if pref["pref_location"]:
        fit["Location"] = vac["location"] == pref["pref_location"] or vac["location"].startswith("Remote")
    if pref["pref_industry"]:
        fit["Industry"] = vac["industry"] == pref["pref_industry"]
    if pref["pref_duration_months"]:
        fit["Duration"] = vac["duration_months"] == pref["pref_duration_months"]
    if pref["min_allowance"]:
        fit["Allowance"] = vac["allowance"] >= pref["min_allowance"]
    return fit


# ===================================================================
#  APPLICATIONS
# ===================================================================
def view_app(a, v, m, interviews, offer, student):
    """An application plus what the pages need: vacancy, match, tag text and colour, next interview."""
    match = match_from_row(m) if m else {**compute_match(student, v), "computed_at": None}
    label = cls = a["status"]
    if a["status"] == "offered" and offer:
        if offer["offer_status"] == "declined":
            label, cls = "offer declined", "rejected"
        elif offer["offer_status"] == "expired":
            label, cls = "offer expired", "closed"
    upcoming = [i for i in interviews if i["interview_status"] == "scheduled" and future(i["scheduled_at"])]
    return {**a, "vacancy": v, "match": match, "label": label, "cls": cls, "offer": offer,
            "interviews": interviews, "next_interview": upcoming[0] if upcoming else None}


def load_applications(student, application_id=None):
    """This student's applications (newest first), each with vacancy, match, interviews and offer."""
    sql = """SELECT application_id, vacancy_id, cv_id, status, applied_at, updated_at
             FROM application WHERE student_id=%s"""
    params = [student["student_id"]]
    if application_id is not None:
        sql += " AND application_id=%s"
        params.append(application_id)
    rows = query(sql + " ORDER BY applied_at DESC", params)
    if not rows:
        return []
    ids = [r["application_id"] for r in rows]
    vacs = {v["vacancy_id"]: v for v in load_vacancies({r["vacancy_id"] for r in rows})}
    matches = {m["application_id"]: m for m in query("SELECT * FROM match_result WHERE application_id = ANY(%s)", (ids,))}
    interviews = defaultdict(list)
    for i in query("SELECT * FROM interview WHERE application_id = ANY(%s) ORDER BY scheduled_at", (ids,)):
        interviews[i["application_id"]].append(i)
    offers = {o["application_id"]: o for o in query("SELECT * FROM offer WHERE application_id = ANY(%s)", (ids,))}
    return [view_app(dict(r), vacs[r["vacancy_id"]], matches.get(r["application_id"]),
                     interviews.get(r["application_id"], []), offers.get(r["application_id"]), student)
            for r in rows]


def group_of(view):
    if view["cls"] in ("rejected", "closed"):
        return "closed"
    if view["status"] in ("offered", "accepted"):
        return "offers"
    return "active"


def timeline(a):
    """Status history from application_status_log, plus the student's answer to an offer."""
    log = query("""SELECT old_status, new_status, changed_by, changed_at FROM application_status_log
                   WHERE application_id=%s ORDER BY changed_at""", (a["application_id"],))
    me = g.student["user_id"]
    events = [{"when": e["changed_at"], "title": EVENT_TITLE.get(e["new_status"], e["new_status"].title()),
               "by": "You" if e["changed_by"] == me else (a["vacancy"]["company_name"] if e["changed_by"] else "System"),
               "cls": e["new_status"]} for e in log]
    if not events:
        events = [{"when": a["applied_at"], "title": EVENT_TITLE["applied"], "by": "You", "cls": "applied"}]
    offer = a["offer"]
    if offer and offer["offer_status"] == "declined" and offer["responded_at"]:
        events.append({"when": offer["responded_at"], "title": "You declined the offer", "by": "You", "cls": "rejected"})
    if offer and offer["offer_status"] == "expired" and offer["expiry_date"]:
        events.append({"when": datetime.combine(offer["expiry_date"], datetime.max.time().replace(microsecond=0)),
                       "title": "Offer expired without a response", "by": "System", "cls": "closed"})
    return events


def vacancy_row(v, applications):
    return {"v": v, "match": compute_match(g.student, v), "fit": pref_fit(v, g.student["preference"]),
            "application": applications.get(v["vacancy_id"])}


# ---------- template helpers ----------
@bp.app_template_filter("fdate")
def fdate(d):
    return d.strftime("%d %b %Y") if d else "-"


@bp.app_template_filter("fdt")
def fdt(d):
    return d.strftime("%d %b %Y, %I:%M %p") if d else "-"


@bp.context_processor
def inject():
    student = getattr(g, "student", None)
    return {"student": student, "unread": getattr(g, "unread", 0), "proficiency": PROF_LABEL} if student else {}


def student_only(f):
    """Signed in (through login.py) and has a student profile."""
    @wraps(f)
    def wrapper(*args, **kwargs):
        if "user_id" not in session:
            return redirect(url_for("login.login"))
        g.student = load_student(session["user_id"])
        if not g.student:
            return "Your student profile has not been created yet. Please contact the administrator.", 403
        # a pending offer past its expiry date becomes 'expired'
        query("""UPDATE offer SET offer_status='expired'
                 WHERE offer_status='pending' AND expiry_date < current_date
                   AND application_id IN (SELECT application_id FROM application WHERE student_id=%s)""",
              (g.student["student_id"],))
        g.unread = query("SELECT COUNT(*) AS n FROM notification WHERE user_id=%s AND NOT is_read",
                         (session["user_id"],), one=True)["n"]
        return f(*args, **kwargs)
    return wrapper


# ===================================================================
#  ROUTES
# ===================================================================
@bp.route("/")
@student_only
def dashboard():
    views = load_applications(g.student)
    applied = {a["vacancy_id"]: a for a in views}
    recs = sorted((vacancy_row(v, applied) for v in load_vacancies(published_only=True)
                   if v["vacancy_id"] not in applied),
                  key=lambda r: r["match"]["total_score"], reverse=True)[:3]
    interviews = sorted(({"a": a, "i": a["next_interview"]} for a in views if a["next_interview"]),
                        key=lambda x: x["i"]["scheduled_at"])
    pending_offers = [a for a in views if a["offer"] and a["offer"]["offer_status"] == "pending"]
    stats = {
        "total": len(views),
        "review": sum(1 for a in views if a["status"] in ("applied", "shortlisted")),
        "interviews": len(interviews),
        "offers": len(pending_offers),
        "avg": round(sum(a["match"]["total_score"] for a in views) / len(views)) if views else 0,
    }
    notes = query("""SELECT notification_id, application_id, message, is_read, sent_at FROM notification
                     WHERE user_id=%s ORDER BY sent_at DESC LIMIT 4""", (session["user_id"],))
    return render_template("module3/dashboard.html", views=views[:5], recs=recs, interviews=interviews,
                           pending_offers=pending_offers, stats=stats, notes=notes)


# ---------- vacancies and matching ----------
@bp.route("/vacancies")
@student_only
def vacancies():
    q = request.args.get("q", "").strip().lower()
    loc = request.args.get("location", "")
    sort = request.args.get("sort", "match")
    applied = {a["vacancy_id"]: a for a in load_applications(g.student)}
    all_rows = [vacancy_row(v, applied) for v in load_vacancies(published_only=True)]
    rows = all_rows
    if q:
        rows = [r for r in rows if q in r["v"]["title"].lower() or q in r["v"]["company_name"].lower()]
    if loc:
        rows = [r for r in rows if r["v"]["location"] == loc]
    keys = {"match": lambda r: -r["match"]["total_score"], "allowance": lambda r: -r["v"]["allowance"],
            "newest": lambda r: -(r["v"]["published_at"].timestamp() if r["v"]["published_at"] else 0)}
    rows = sorted(rows, key=keys.get(sort, keys["match"]))
    locations = sorted({r["v"]["location"] for r in all_rows})
    return render_template("module3/vacancies.html", rows=rows, q=request.args.get("q", ""),
                           loc=loc, sort=sort, locations=locations)


@bp.route("/vacancies/<int:vacancy_id>")
@student_only
def vacancy(vacancy_id):
    found = load_vacancies([vacancy_id])
    applied = {a["vacancy_id"]: a for a in load_applications(g.student)}
    if not found or (found[0]["status"] != "published" and vacancy_id not in applied):
        abort(404)
    v = found[0]
    row = vacancy_row(v, applied)
    reqs = [{"name": s["name"], "required": s["required"], "level": g.student["skills"].get(s["skill_id"])}
            for s in v["skills"]]
    return render_template("module3/vacancy.html", row=row, v=v, reqs=reqs, cvs=g.student["cvs"])


@bp.route("/vacancies/<int:vacancy_id>/apply", methods=["POST"])
@student_only
def apply(vacancy_id):
    found = load_vacancies([vacancy_id])
    if not found:
        abort(404)
    v = found[0]
    back = redirect(url_for("module3.vacancy", vacancy_id=vacancy_id))
    if v["status"] != "published":
        flash("This vacancy is closed and no longer accepts applications.", "error")
        return back
    existing = query("SELECT application_id FROM application WHERE student_id=%s AND vacancy_id=%s",
                     (g.student["student_id"], vacancy_id), one=True)
    if existing:
        flash("You have already applied for this vacancy.", "notice")
        return redirect(url_for("module3.application", application_id=existing["application_id"]))
    cv_id = request.form.get("cv_id", type=int)
    if cv_id not in {c["cv_id"] for c in g.student["cvs"]}:
        flash("Please choose one of your CVs." if g.student["cvs"] else
              "Upload a CV to your profile before applying.", "error")
        return back

    match = compute_match(g.student, v)

    def save(cur):
        cur.execute("""INSERT INTO application (student_id, vacancy_id, cv_id, status, applied_at, updated_at)
                       VALUES (%s,%s,%s,'applied', now(), now()) RETURNING application_id""",
                    (g.student["student_id"], vacancy_id, cv_id))
        aid = cur.fetchone()["application_id"]
        cur.execute("""INSERT INTO match_result (application_id, total_score, skill_score, cgpa_score,
                           programme_score, experience_score, matched_skills, missing_skills, computed_at)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s, now())""",
                    (aid, match["total_score"], match["skill_score"], match["cgpa_score"],
                     match["programme_score"], match["experience_score"],
                     Json(match["matched_skills"]), Json(match["missing_skills"])))
        cur.execute("""INSERT INTO application_status_log (application_id, old_status, new_status, changed_by)
                       VALUES (%s, NULL, 'applied', %s)""", (aid, session["user_id"]))
        notify(cur, session["user_id"], aid,
               'Your application for "%s" was submitted. Match score: %.0f%%.' % (v["title"], match["total_score"]))
        return aid

    try:
        aid = transaction(save)
    except Exception as e:
        flash("Could not submit the application: " + str(e).splitlines()[0], "error")
        return back
    flash("Application submitted. Your match score is %.0f%%." % match["total_score"], "success")
    return redirect(url_for("module3.application", application_id=aid))


# ---------- applications ----------
@bp.route("/applications")
@student_only
def applications():
    group = request.args.get("group", "all")
    views = load_applications(g.student)
    counts = {"all": len(views)}
    for k in ("active", "offers", "closed"):
        counts[k] = sum(1 for a in views if group_of(a) == k)
    if group in counts and group != "all":
        views = [a for a in views if group_of(a) == group]
    return render_template("module3/applications.html", views=views, group=group, counts=counts)


def own_application(application_id):
    found = load_applications(g.student, application_id)
    return found[0] if found else abort(404)


@bp.route("/applications/<int:application_id>")
@student_only
def application(application_id):
    a = own_application(application_id)
    cv = next((c for c in g.student["cvs"] if c["cv_id"] == a["cv_id"]), None)
    return render_template("module3/application.html", a=a, v=a["vacancy"], cv=cv,
                           events=sorted(timeline(a), key=lambda e: e["when"]), interviews=a["interviews"])


@bp.route("/applications/<int:application_id>/offer", methods=["POST"])
@student_only
def respond_offer(application_id):
    a = own_application(application_id)
    offer, v = a["offer"], a["vacancy"]
    choice = request.form.get("response")
    if a["status"] != "offered" or not offer or offer["offer_status"] != "pending" or choice not in ("accept", "decline"):
        abort(400)
    if offer["expiry_date"] and offer["expiry_date"] < date.today():
        flash("This offer has expired.", "error")
        return redirect(url_for("module3.application", application_id=application_id))
    accept = choice == "accept"
    who = g.student["full_name"]

    def save(cur):
        cur.execute("""UPDATE offer SET offer_status=%s, responded_at=now()
                       WHERE application_id=%s AND offer_status='pending'""",
                    ("accepted" if accept else "declined", application_id))
        if cur.rowcount != 1:                       # answered already (e.g. double click)
            raise ValueError("This offer has already been answered.")
        if accept:
            cur.execute("UPDATE application SET status='accepted', updated_at=now() WHERE application_id=%s",
                        (application_id,))
            cur.execute("""INSERT INTO application_status_log (application_id, old_status, new_status, changed_by)
                           VALUES (%s,'offered','accepted',%s)""", (application_id, session["user_id"]))
        notify(cur, session["user_id"], application_id,
               'You %s the offer for "%s".' % ("accepted" if accept else "declined", v["title"]))
        if v["company_user"]:
            notify(cur, v["company_user"], application_id,
                   '%s %s your offer for "%s".' % (who, "accepted" if accept else "declined", v["title"]))

    try:
        transaction(save)
    except ValueError as e:
        flash(str(e), "error")
    else:
        flash("Offer accepted. Congratulations!" if accept else "Offer declined.", "success" if accept else "notice")
    return redirect(url_for("module3.application", application_id=application_id))


# ---------- notifications ----------
@bp.route("/notifications")
@student_only
def notifications():
    notes = query("""SELECT notification_id, application_id, message, is_read, sent_at FROM notification
                     WHERE user_id=%s ORDER BY sent_at DESC LIMIT 100""", (session["user_id"],))
    return render_template("module3/notifications.html", notes=notes)


@bp.route("/notifications/read", methods=["POST"])
@student_only
def read_notifications():
    query("UPDATE notification SET is_read=TRUE WHERE user_id=%s AND NOT is_read", (session["user_id"],))
    return redirect(url_for("module3.notifications"))
