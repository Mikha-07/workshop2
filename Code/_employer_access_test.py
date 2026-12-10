"""Employer vacancy ownership, applicant visibility and interview scheduling.

Creates its own users, company, vacancy, application and student rows, and
removes them again. Run from Code/: python _employer_access_test.py

Every check runs against the real Flask app and the real database, the same way
the portal does. Nothing outside the rows created here is touched.
"""
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from dotenv import load_dotenv

load_dotenv()

from werkzeug.security import generate_password_hash

import app as application
import db
from db import connection, query

app = application.app
app.config["TESTING"] = True

TOKEN_RE = re.compile(r'name="csrf_token" value="([^"]+)"')
PASSED, FAILED = [], []
stamp = str(int(time.time()))
created_users, created_companies, created_vacancies = [], [], []
employer_count = 0


def check(name, ok, detail=""):
    (PASSED if ok else FAILED).append(name)
    print(("  ok   " if ok else "  FAIL ") + name +
          (("  <- " + str(detail)) if detail and not ok else ""))


def token_of(html):
    found = TOKEN_RE.findall(html)
    return found[0] if found else ""


def make_student(label):
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO users (email, password_hash, role, account_status,
                                  must_change_password)
               VALUES (%s, %s, 'student', 'active', FALSE) RETURNING user_id""",
            ("flow.stu.%s.%s@li-match.test" % (label, stamp),
             generate_password_hash("Test@12345")),
        )
        user_id = cur.fetchone()["user_id"]
        cur.execute(
            """INSERT INTO student (user_id, full_name, matric_no, programme, cgpa,
                                    phone, profile_status)
               VALUES (%s, %s, %s, 'Software Engineering', 3.40,
                       '012-3456789', 'incomplete')
               RETURNING student_id""",
            (user_id, "Flow %s Student" % label,
             "FE-%s-%s" % (label.upper(), stamp[-5:])),
        )
        student_id = cur.fetchone()["student_id"]
        cur.execute(
            """INSERT INTO student_cv (student_id, file_path, file_type, parsed_text,
                                       parse_status, is_active, uploaded_at)
               VALUES (%s, '/tmp/flow.pdf', 'PDF',
                       'Flow Student\nCGPA 3.40\nSkills: Python, SQL\n',
                       'parsed', TRUE, now())
               RETURNING cv_id""",
            (student_id,),
        )
        cv_id = cur.fetchone()["cv_id"]
    created_users.append(user_id)
    return {"user_id": user_id, "student_id": student_id, "cv_id": cv_id}


def make_employer_and_vacancy(label, published=True):
    global employer_count
    employer_count += 1
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO users (email, password_hash, role, account_status,
                                  must_change_password)
               VALUES (%s, %s, 'employer', 'active', FALSE) RETURNING user_id""",
            ("flow.acc.%s.%s@li-match.test" % (label, stamp),
             generate_password_hash("Test@12345")),
        )
        user_id = cur.fetchone()["user_id"]
        cur.execute(
            """INSERT INTO company (user_id, company_name, ssm_no, industry,
                                    verification_status)
               VALUES (%s, %s, %s, 'Information Technology', 'approved')
               RETURNING company_id""",
            (user_id, "Flow Access Co " + label,
             "SSM-%s-%d" % (stamp, employer_count)),
        )
        company_id = cur.fetchone()["company_id"]
        cur.execute(
            """INSERT INTO vacancy (company_id, title, description, programme,
                                    location, duration_months, allowance, quota,
                                    status, published_at, eligible_qualification)
               VALUES (%s, %s, 'Ownership test vacancy', 'Software Engineering',
                       'Melaka', 4, 800, 3, %s, now(), 'degree')
               RETURNING vacancy_id""",
            (company_id, "Access Vacancy " + label,
             "published" if published else "draft"),
        )
        vacancy_id = cur.fetchone()["vacancy_id"]
    created_users.append(user_id)
    created_companies.append(company_id)
    created_vacancies.append(vacancy_id)
    return {"user_id": user_id, "company_id": company_id, "vacancy_id": vacancy_id}


def make_application(student, vacancy, status="shortlisted"):
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO application (student_id, vacancy_id, cv_id, status)
               VALUES (%s, %s, %s, %s) RETURNING application_id""",
            (student["student_id"], vacancy["vacancy_id"],
             student["cv_id"], status),
        )
        return cur.fetchone()["application_id"]


def cleanup():
    if not created_users:
        return
    with connection() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM notification WHERE user_id = ANY(%s)", (created_users,))
        for table in ("offer", "interview", "match_result", "application_status_log"):
            cur.execute(
                "DELETE FROM " + table + " WHERE application_id IN "
                "(SELECT application_id FROM application WHERE student_id IN "
                "(SELECT student_id FROM student WHERE user_id = ANY(%s)))",
                (created_users,),
            )
        cur.execute(
            "DELETE FROM application WHERE student_id IN "
            "(SELECT student_id FROM student WHERE user_id = ANY(%s))",
            (created_users,),
        )
        if created_vacancies:
            cur.execute("DELETE FROM vacancy WHERE vacancy_id = ANY(%s)", (created_vacancies,))
        if created_companies:
            cur.execute("DELETE FROM company WHERE company_id = ANY(%s)", (created_companies,))
        for table in ("student_skill", "student_education", "student_experience",
                      "student_project", "student_certification", "student_cv",
                      "li_preference"):
            cur.execute("DELETE FROM " + table + " WHERE student_id IN "
                        "(SELECT student_id FROM student WHERE user_id = ANY(%s))",
                        (created_users,))
        cur.execute("DELETE FROM student WHERE user_id = ANY(%s)", (created_users,))
        cur.execute("DELETE FROM user_profile WHERE user_id = ANY(%s)", (created_users,))
        cur.execute("DELETE FROM users WHERE user_id = ANY(%s)", (created_users,))


def client_for(user_id):
    c = app.test_client()
    with c.session_transaction() as session:
        session["user_id"] = user_id
    return c


def post(client, url, data):
    page = client.get(url)
    payload = dict(data)
    payload["csrf_token"] = token_of(page.get_data(as_text=True))
    return client.post(url, data=payload)


try:
    # ------------------------------------------------------- 1. ownership
    print("\nEmployer vacancy ownership")
    student = make_student("applicant")
    mine = make_employer_and_vacancy("mine")
    theirs = make_employer_and_vacancy("theirs")
    application_id = make_application(student, mine)
    other_application = make_application(student, theirs)

    owner = client_for(mine["user_id"])
    stranger = client_for(theirs["user_id"])

    page = owner.get("/employer/vacancies/%d/applicants" % mine["vacancy_id"])
    check("owner opens its own vacancy applicants", page.status_code == 200,
          page.status_code)
    check("applicant list shows the application",
          ("/employer/applications/%d" % application_id) in
          page.get_data(as_text=True), page.status_code)

    page = owner.get("/employer/applications/%d" % application_id)
    check("owner opens the applicant detail page", page.status_code == 200,
          page.status_code)

    page = stranger.get("/employer/vacancies/%d/applicants" % mine["vacancy_id"])
    check("another company gets 404 for that vacancy", page.status_code == 404,
          page.status_code)
    page = stranger.get("/employer/applications/%d" % application_id)
    check("another company gets 404 for that application", page.status_code == 404,
          page.status_code)
    page = stranger.get("/employer/applications/%d/interview" % other_application)
    check("another company cannot book on its own other vacancy's application",
          page.status_code == 200, page.status_code)

    page = owner.get("/employer/vacancies/999999999/applicants")
    check("missing vacancy is 404", page.status_code == 404, page.status_code)

    page = app.test_client().get("/employer/vacancies/%d/applicants" % mine["vacancy_id"])
    check("signed-out request is refused", page.status_code == 403, page.status_code)

    # ------------------------------------------------------- 2. interviews
    print("\nInterview scheduling")
    url = "/employer/applications/%d/interview" % application_id

    def rows():
        return query("""SELECT scheduled_at, mode, venue_or_link, notes, interview_status
                        FROM interview WHERE application_id=%s ORDER BY interview_id""",
                     (application_id,))

    def notes_sent():
        return query("""SELECT message FROM notification WHERE application_id=%s
                        ORDER BY notification_id""", (application_id,))

    response = post(owner, url, {"scheduled_at": "2027-06-15T10:30",
                                 "mode": "online", "venue_or_link": "", "notes": ""})
    check("missing venue/link is rejected", response.status_code == 400,
          response.status_code)
    check("nothing was stored for the rejected request", rows() == [], rows())

    response = post(owner, url, {"scheduled_at": "15/06/2027 10:30",
                                 "mode": "online", "venue_or_link": "x"})
    check("invalid datetime is rejected", response.status_code == 400,
          response.status_code)

    response = post(owner, url, {"scheduled_at": "2027-06-15T10:30",
                                 "mode": "carrier pigeon", "venue_or_link": "x"})
    check("invalid mode is rejected", response.status_code == 400,
          response.status_code)

    response = post(owner, url, {"scheduled_at": "2027-06-15T10:30", "mode": "online",
                                 "venue_or_link": "https://meet.example/abc", "notes": ""})
    check("online interview with empty notes is saved", response.status_code == 302,
          response.status_code)
    saved = rows()
    check("exactly one interview exists", len(saved) == 1, len(saved))
    if saved:
        check("venue and mode are stored",
              saved[0]["venue_or_link"] == "https://meet.example/abc"
              and saved[0]["mode"] == "online", dict(saved[0]))
        check("empty notes are stored as NULL", saved[0]["notes"] is None,
              repr(saved[0]["notes"]))
        check("10:30 Malaysia time is stored as 02:30 UTC",
              saved[0]["scheduled_at"].strftime("%Y-%m-%d %H:%M") == "2027-06-15 02:30",
              saved[0]["scheduled_at"])
    status = query("SELECT status FROM application WHERE application_id=%s",
                   (application_id,), one=True)["status"]
    check("application moves to the interview stage", status == "interview", status)
    messages = notes_sent()
    check("the student receives one interview notification", len(messages) == 1,
          [m["message"] for m in messages])
    check("the notification names the Malaysia time",
          messages and "15 Jun 2027, 10:30 AM" in messages[0]["message"],
          messages)

    response = post(owner, url, {"scheduled_at": "2027-06-16T14:00", "mode": "onsite",
                                 "venue_or_link": "Block A, Room 12",
                                 "notes": "Bring your portfolio."})
    check("onsite interview with notes is saved", response.status_code == 302,
          response.status_code)
    saved = rows()
    check("a second interview exists", len(saved) == 2, len(saved))
    if len(saved) == 2:
        check("notes are stored",
              saved[1]["notes"] == "Bring your portfolio.", saved[1]["notes"])
        check("14:00 Malaysia time is stored as 06:00 UTC",
              saved[1]["scheduled_at"].strftime("%Y-%m-%d %H:%M") == "2027-06-16 06:00",
              saved[1]["scheduled_at"])
    check("a second interview adds one notification", len(notes_sent()) == 2,
          len(notes_sent()))

    before = len(rows())
    duplicate = {"scheduled_at": "2027-06-17T09:00", "mode": "online",
                 "venue_or_link": "https://meet.example/double", "notes": ""}
    post(owner, url, duplicate)
    post(owner, url, duplicate)
    check("a double submission books one interview", len(rows()) == before + 1,
          "before=%d after=%d" % (before, len(rows())))

    employer_page = owner.get("/employer/applications/%d" % application_id) \
        .get_data(as_text=True)
    student_page = client_for(student["user_id"]) \
        .get("/module3/applications/%d" % application_id).get_data(as_text=True)
    check("employer page shows the Malaysia time",
          "15 Jun 2027, 10:30 AM" in employer_page, "employer page")
    check("student page shows the same Malaysia time",
          "15 Jun 2027, 10:30 AM" in student_page, "student page")

    # The stranger cannot even load this form, so its token comes from a page it
    # may open. That way the request reaches the ownership check instead of
    # stopping at CSRF.
    stranger_token = token_of(stranger.get(
        "/employer/applications/%d/interview" % other_application
    ).get_data(as_text=True))
    stranger_response = stranger.post(url, data={
        "csrf_token": stranger_token, "scheduled_at": "2027-06-18T09:00",
        "mode": "online", "venue_or_link": "x",
    })
    check("another company cannot book on this application",
          stranger_response.status_code == 404, stranger_response.status_code)
    check("no interview was created by the stranger",
          all(r["scheduled_at"].strftime("%Y-%m-%d") != "2027-06-18" for r in rows()),
          rows())

    # ------------------------------------------------------- 3. outage
    print("\nDatabase outage")
    import MODULE2

    real_db_query = db.query
    real_module2_query = MODULE2.query

    def broken(*args, **kwargs):
        raise db.DatabaseUnavailable("simulated outage")

    db.query = broken
    MODULE2.query = broken
    try:
        page = client_for(mine["user_id"]).get("/employer/")
        check("outage answers 503", page.status_code == 503, page.status_code)
    finally:
        db.query = real_db_query
        MODULE2.query = real_module2_query
finally:
    cleanup()
    print("cleanup: test rows removed")

print("\n%d passed, %d failed" % (len(PASSED), len(FAILED)))
sys.exit(1 if FAILED else 0)
