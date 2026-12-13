"""A student withdraws their own application, and the employer sees it.

Creates its own students, company, vacancy and applications, and removes every
row it made, including notifications, interviews and the status log.

Run from Code/:  python _withdraw_test.py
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
from db import connection, query

app = application.app
app.config["TESTING"] = True

TOKEN_RE = re.compile(r'name="csrf_token" value="([^"]+)"')
PASSED, FAILED = [], []
stamp = str(int(time.time()))
created_users, created_companies, created_vacancies = [], [], []


def check(name, ok, detail=""):
    (PASSED if ok else FAILED).append(name)
    print(("  ok   " if ok else "  FAIL ") + name +
          (("  <- " + str(detail)) if detail and not ok else ""))
    return bool(ok)


def token_of(html):
    found = TOKEN_RE.findall(html)
    return found[0] if found else ""


def make_student(label):
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO users (email, password_hash, role, account_status,
                                  must_change_password)
               VALUES (%s, %s, 'student', 'active', FALSE) RETURNING user_id""",
            ("wd.%s.%s@li-match.test" % (label, stamp),
             generate_password_hash("Test@12345")),
        )
        user_id = cur.fetchone()["user_id"]
        cur.execute(
            """INSERT INTO student (user_id, full_name, matric_no, programme,
                                    cgpa, phone, profile_status)
               VALUES (%s, %s, %s, 'Software Engineering', 3.20, '012-3456789',
                       'incomplete') RETURNING student_id""",
            (user_id, "Withdraw %s Student" % label,
             ("WD-%s-%s" % (label.upper(), stamp[-5:]))),
        )
        student_id = cur.fetchone()["student_id"]
        cur.execute(
            """INSERT INTO student_cv (student_id, file_path, file_type,
                                       parsed_text, parse_status, is_active,
                                       uploaded_at)
               VALUES (%s, '/tmp/wd.pdf', 'PDF', 'Withdraw Student', 'parsed',
                       TRUE, now()) RETURNING cv_id""",
            (student_id,),
        )
        cv_id = cur.fetchone()["cv_id"]
    created_users.append(user_id)
    return {"user_id": user_id, "student_id": student_id, "cv_id": cv_id}


def make_employer(title):
    ssm = "WDSSM-%s-%s" % (stamp, title.replace(" ", "")[:6])
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO users (email, password_hash, role, account_status,
                                  must_change_password)
               VALUES (%s, %s, 'employer', 'active', FALSE) RETURNING user_id""",
            ("wd.emp.%s.%s@li-match.test" % (title.replace(" ", ""), stamp),
             generate_password_hash("Test@12345")),
        )
        user_id = cur.fetchone()["user_id"]
        cur.execute(
            """INSERT INTO company (user_id, company_name, ssm_no, industry,
                                    verification_status)
               VALUES (%s, %s, %s, 'Information Technology', 'approved')
               RETURNING company_id""",
            (user_id, "Withdraw Company " + title, ssm),
        )
        company_id = cur.fetchone()["company_id"]
        cur.execute(
            """INSERT INTO vacancy (company_id, title, description, programme,
                                    location, duration_months, allowance, quota,
                                    status, published_at, eligible_qualification)
               VALUES (%s, %s, 'Test vacancy', 'Software Engineering', 'Melaka',
                       4, 800, 3, 'published', now(), 'degree')
               RETURNING vacancy_id""",
            (company_id, title),
        )
        vacancy_id = cur.fetchone()["vacancy_id"]
    created_users.append(user_id)
    created_companies.append(company_id)
    created_vacancies.append(vacancy_id)
    return {"user_id": user_id, "company_id": company_id, "vacancy_id": vacancy_id}


def make_application(student, vacancy, status="applied"):
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO application (student_id, vacancy_id, cv_id, status)
               VALUES (%s, %s, %s, %s) RETURNING application_id""",
            (student["student_id"], vacancy["vacancy_id"], student["cv_id"],
             status),
        )
        application_id = cur.fetchone()["application_id"]
        cur.execute(
            """INSERT INTO application_status_log
                   (application_id, old_status, new_status, changed_by)
               VALUES (%s, NULL, 'applied', %s)""",
            (application_id, student["user_id"]),
        )
    return application_id


def make_interview(application_id):
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO interview (application_id, scheduled_at, mode,
                                      interview_status)
               VALUES (%s, now() + interval '3 days', 'online', 'scheduled')
               RETURNING interview_id""",
            (application_id,),
        )
        return cur.fetchone()["interview_id"]


def cleanup():
    if not created_users:
        return
    with connection() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM notification WHERE user_id = ANY(%s)",
                    (created_users,))
        cur.execute(
            """DELETE FROM placement WHERE offer_id IN (
                   SELECT o.offer_id FROM offer o
                   JOIN application a ON a.application_id = o.application_id
                   WHERE a.student_id IN (SELECT student_id FROM student
                                          WHERE user_id = ANY(%s)))""",
            (created_users,))
        for table in ("offer", "interview", "match_result", "application_status_log"):
            cur.execute(
                "DELETE FROM " + table + " WHERE application_id IN "
                "(SELECT application_id FROM application WHERE student_id IN "
                "(SELECT student_id FROM student WHERE user_id = ANY(%s)))",
                (created_users,))
        cur.execute(
            "DELETE FROM application WHERE student_id IN "
            "(SELECT student_id FROM student WHERE user_id = ANY(%s))",
            (created_users,))
        if created_vacancies:
            cur.execute("DELETE FROM vacancy WHERE vacancy_id = ANY(%s)",
                        (created_vacancies,))
        if created_companies:
            cur.execute("DELETE FROM company WHERE company_id = ANY(%s)",
                        (created_companies,))
        for table in ("student_skill", "student_education", "student_experience",
                      "student_project", "student_certification", "student_cv",
                      "li_preference"):
            cur.execute("DELETE FROM " + table + " WHERE student_id IN "
                        "(SELECT student_id FROM student WHERE user_id = ANY(%s))",
                        (created_users,))
        cur.execute("DELETE FROM student WHERE user_id = ANY(%s)", (created_users,))
        cur.execute("DELETE FROM user_profile WHERE user_id = ANY(%s)",
                    (created_users,))
        cur.execute("DELETE FROM users WHERE user_id = ANY(%s)", (created_users,))


def status_of(application_id):
    row = query("SELECT status::text AS s FROM application WHERE application_id=%s",
                (application_id,), one=True)
    return row["s"] if row else None


def session_client(user_id):
    client = app.test_client()
    with client.session_transaction() as session:
        session["user_id"] = user_id
    return client


try:
    # The migration must be applied before this suite can run.
    labels = {row["v"] for row in query(
        "SELECT e.enumlabel AS v FROM pg_enum e JOIN pg_type t "
        "ON t.oid = e.enumtypid WHERE t.typname='application_status_t'")}
    check("the database accepts a withdrawn application",
          "withdrawn" in labels,
          "apply migrations/2026-12-14_application_withdrawn.sql")
    if "withdrawn" not in labels:
        raise SystemExit(1)

    alice = make_student("alice")
    bob = make_student("bob")
    vac = make_employer("Vacancy One")
    app_id = make_application(alice, vac, status="applied")
    other_id = make_application(bob, vac, status="applied")

    student = session_client(alice["user_id"])
    employer = session_client(vac["user_id"])

    # ---------------------------------------------------- 1. the page offers it
    page = student.get("/module3/applications/%d" % app_id)
    html = page.get_data(as_text=True)
    check("the application page offers to withdraw", page.status_code == 200 and
          "Withdraw application" in html, page.status_code)
    token = token_of(html)

    # ------------------------------------- 2. another student's application
    hijack = student.post("/module3/applications/%d/withdraw" % other_id,
                          data={"csrf_token": token})
    check("another student's application cannot be withdrawn",
          hijack.status_code == 404, hijack.status_code)
    check("that application is untouched", status_of(other_id) == "applied")

    # ------------------------------------------------- 3. an employer cannot use it
    as_employer = employer.post("/module3/applications/%d/withdraw" % app_id,
                                data={"csrf_token": token})
    check("an employer cannot use the student route",
          as_employer.status_code == 403, as_employer.status_code)

    # ------------------------------------------------ 4. no CSRF token, no change
    no_token = student.post("/module3/applications/%d/withdraw" % app_id, data={})
    check("a request without the CSRF token is refused",
          no_token.status_code == 400 and status_of(app_id) == "applied",
          (no_token.status_code, status_of(app_id)))

    # ------------------------------------------------------- 5. withdraw it
    done = student.post("/module3/applications/%d/withdraw" % app_id,
                        data={"csrf_token": token}, follow_redirects=True)
    body = done.get_data(as_text=True)
    check("withdrawing succeeds", done.status_code == 200, done.status_code)
    check("the page says the application was withdrawn",
          "was withdrawn" in body)
    check("the stored status is withdrawn", status_of(app_id) == "withdrawn",
          status_of(app_id))

    log = query(
        """SELECT old_status::text AS old, new_status::text AS new, changed_by
           FROM application_status_log WHERE application_id=%s
           ORDER BY log_id DESC LIMIT 1""", (app_id,), one=True)
    check("the change is in the status history",
          log and log["old"] == "applied" and log["new"] == "withdrawn"
          and log["changed_by"] == alice["user_id"], log)

    employer_note = query(
        """SELECT message FROM notification
           WHERE user_id=%s AND application_id=%s""",
        (vac["user_id"], app_id))
    check("the employer is told who withdrew",
          len(employer_note) == 1 and "withdrew" in employer_note[0]["message"]
          and "Withdraw alice" in employer_note[0]["message"],
          employer_note)
    student_note = query(
        "SELECT message FROM notification WHERE user_id=%s AND application_id=%s",
        (alice["user_id"], app_id))
    check("the student gets one confirmation",
          len(student_note) == 1 and "withdrew" in student_note[0]["message"],
          student_note)

    # ------------------------------------------- 6. the student cannot repeat it
    again = student.post("/module3/applications/%d/withdraw" % app_id,
                         data={"csrf_token": token}, follow_redirects=True)
    check("a second withdrawal is refused with a sentence",
          "already withdrawn" in again.get_data(as_text=True))
    check("the status is still withdrawn", status_of(app_id) == "withdrawn")

    # ------------------------------------- 7. the employer sees who ended it
    emp_page = employer.get("/employer/vacancies/%d/applicants" % vac["vacancy_id"])
    emp_html = emp_page.get_data(as_text=True)
    check("the employer applicant list opens", emp_page.status_code == 200,
          emp_page.status_code)
    check("the employer sees 'Withdrawn by student'",
          "Withdrawn by student" in emp_html)
    employer_token = token_of(emp_html)

    detail = employer.get("/employer/applications/%d" % app_id)
    check("the employer applicant page shows the withdrawal",
          detail.status_code == 200 and
          "Withdrawn by student" in detail.get_data(as_text=True),
          detail.status_code)

    # --------------------------------- 8. the employer cannot move it after that
    for action in ("shortlisted", "rejected"):
        moved = employer.post("/employer/applications/%d/status" % app_id,
                              data={"csrf_token": employer_token,
                                    "status": action})
        check("the employer cannot mark a withdrawn application %s" % action,
              moved.status_code == 400, moved.status_code)
    check("the status is still withdrawn", status_of(app_id) == "withdrawn")

    # --------------------------------------- 9. an offer is declined, not withdrawn
    offered_id = make_application(alice, vac, status="offered")
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO offer (application_id, start_date, end_date,
                                  allowance, expiry_date, offer_status)
               VALUES (%s, '2027-01-01', '2027-04-30', 800, '2027-12-31',
                       'pending')""", (offered_id,))
    refused = student.post("/module3/applications/%d/withdraw" % offered_id,
                           data={"csrf_token": token}, follow_redirects=True)
    check("an application with an offer cannot be withdrawn",
          "Decline the offer instead" in refused.get_data(as_text=True))
    check("the offered application keeps its status",
          status_of(offered_id) == "offered", status_of(offered_id))

    accepted_id = make_application(alice, vac, status="accepted")
    accepted = student.post("/module3/applications/%d/withdraw" % accepted_id,
                            data={"csrf_token": token}, follow_redirects=True)
    check("an accepted placement cannot be withdrawn",
          "can no longer be withdrawn" in accepted.get_data(as_text=True))
    check("the accepted application keeps its status",
          status_of(accepted_id) == "accepted", status_of(accepted_id))

    # -------------------------------------------- 10. the interview is cancelled
    interviewed = make_application(alice, vac, status="interview")
    interview_id = make_interview(interviewed)
    student.post("/module3/applications/%d/withdraw" % interviewed,
                 data={"csrf_token": token})
    interview = query("SELECT interview_status::text AS s FROM interview "
                      "WHERE interview_id=%s", (interview_id,), one=True)
    check("a scheduled interview is cancelled by the withdrawal",
          interview and interview["s"] == "cancelled", interview)

    # ----------------------------------------- 11. the pages still work
    listing = student.get("/module3/applications")
    check("the student application list opens", listing.status_code == 200,
          listing.status_code)
    closed = student.get("/module3/applications?group=closed")
    check("a withdrawn application is listed as closed",
          closed.status_code == 200 and "withdrawn" in
          closed.get_data(as_text=True).lower(), closed.status_code)
    dashboard = employer.get("/employer/")
    check("the employer dashboard opens", dashboard.status_code == 200,
          dashboard.status_code)
    every = employer.get("/employer/applicants?status=withdrawn")
    check("the employer can filter for withdrawals",
          every.status_code == 200 and
          "Withdrawn by student" in every.get_data(as_text=True),
          every.status_code)
    timeline = student.get("/module3/applications/%d" % interviewed)
    check("the student timeline names the withdrawal",
          timeline.status_code == 200 and
          "You withdrew this application" in timeline.get_data(as_text=True),
          timeline.status_code)
except SystemExit:
    pass
except Exception as error:  # show which check line died instead of a bare trace
    import traceback
    traceback.print_exc()
    check("the suite ran without an unexpected error", False, error)
finally:
    cleanup()

print("\n%d passed, %d failed" % (len(PASSED), len(FAILED)))
if FAILED:
    print("failed:", "; ".join(FAILED))
sys.exit(1 if FAILED else 0)
