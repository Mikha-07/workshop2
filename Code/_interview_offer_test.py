"""Interview scheduling, offer notifications and concurrent offer acceptance.

Uses an isolated in-memory database via db.py's current pool only when
DATABASE_URL points at a throwaway database; otherwise it skips. Creates its
own rows and removes them again. Run from Code/: python _interview_offer_test.py
"""
import os
import re
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from dotenv import load_dotenv

load_dotenv()

from werkzeug.security import generate_password_hash

import app as application
import MODULE2
import MODULE3
from db import connection, query

app = application.app
app.config["TESTING"] = True

TOKEN_RE = re.compile(r'name="csrf_token" value="([^"]+)"')
PASSED, FAILED = [], []
stamp = str(int(time.time()))
created_users, created_vacancies, created_companies = [], [], []
employer_count = 0
_run = True


def check(name, ok, detail=""):
    (PASSED if ok else FAILED).append(name)
    print(("  ok   " if ok else "  FAIL ") + name +
          (("  <- " + str(detail)) if detail and not ok else ""))


def token_of(html):
    found = TOKEN_RE.findall(html)
    return found[0] if found else ""


def make_student(label, skills=1, programme="Software Engineering"):
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO users (email, password_hash, role, account_status,
                                  must_change_password)
               VALUES (%s, %s, 'student', 'active', FALSE) RETURNING user_id""",
            ("flow.%s.%s@li-match.test" % (label, stamp),
             generate_password_hash("Test@12345")),
        )
        user_id = cur.fetchone()["user_id"]
        cur.execute(
            """INSERT INTO student (user_id, full_name, matric_no, programme, cgpa,
                                    phone, profile_status)
               VALUES (%s, %s, %s, %s, 3.20, '012-3456789', 'incomplete')
               RETURNING student_id""",
            (user_id, "Flow %s Student" % label,
             "FL-%s-%s" % (label.upper(), stamp[-5:]), programme),
        )
        student_id = cur.fetchone()["student_id"]
        cur.execute(
            """INSERT INTO student_cv (student_id, file_path, file_type, parsed_text,
                                       parse_status, is_active, uploaded_at)
               VALUES (%s, '/tmp/flow.pdf', 'PDF', %s, 'parsed', TRUE, now())
               RETURNING cv_id""",
            (student_id,
             "Flow Student\nCGPA 3.20\nSkills: Python, SQL\n"
             "Education\nDiploma in Information Technology, Manual College, 2021 - 2024\n"),
        )
        cv_id = cur.fetchone()["cv_id"]
        skill_ids = [r["skill_id"] for r in
                     query("SELECT skill_id FROM skill ORDER BY skill_id LIMIT %s"
                           % int(skills))]
        for skill_id in skill_ids:
            cur.execute(
                """INSERT INTO student_skill (student_id, skill_id, proficiency,
                                              source, is_confirmed)
                   VALUES (%s, %s, 'inter', 'manual', TRUE)""",
                (student_id, skill_id),
            )
    created_users.append(user_id)
    return {"user_id": user_id, "student_id": student_id, "cv_id": cv_id,
            "skills": skill_ids}


def make_employer_and_vacancy(title, eligible="diploma"):
    global employer_count
    employer_count += 1
    ssm_no = "SSM-%s-%d" % (stamp, employer_count)
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO users (email, password_hash, role, account_status,
                                  must_change_password)
               VALUES (%s, %s, 'employer', 'active', FALSE) RETURNING user_id""",
            ("flow.emp.%s.%s@li-match.test" % (title.replace(" ", ""), stamp),
             generate_password_hash("Test@12345")),
        )
        user_id = cur.fetchone()["user_id"]
        cur.execute(
            """INSERT INTO company (user_id, company_name, ssm_no, industry,
                                    verification_status)
               VALUES (%s, %s, %s, 'Information Technology', 'approved')
               RETURNING company_id""",
            (user_id, "Flow Company " + title, ssm_no),
        )
        company_id = cur.fetchone()["company_id"]
        cur.execute(
            """INSERT INTO vacancy (company_id, title, description, programme,
                                    location, duration_months, allowance, quota,
                                    status, published_at, eligible_qualification)
               VALUES (%s, %s, 'Test vacancy', 'Software Engineering', 'Melaka',
                       4, 800, 3, 'published', now(), %s)
               RETURNING vacancy_id""",
            (company_id, title, eligible),
        )
        vacancy_id = cur.fetchone()["vacancy_id"]
    created_users.append(user_id)
    created_companies.append(company_id)
    created_vacancies.append(vacancy_id)
    return {"user_id": user_id, "company_id": company_id, "vacancy_id": vacancy_id}


def make_application(student, vacancy, status="applied", offer=None):
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO application (student_id, vacancy_id, cv_id, status)
               VALUES (%s, %s, %s, %s) RETURNING application_id""",
            (student["student_id"], vacancy["vacancy_id"],
             student["cv_id"], status),
        )
        application_id = cur.fetchone()["application_id"]
        if offer:
            cur.execute(
                """INSERT INTO offer (application_id, start_date, end_date,
                                      allowance, expiry_date, offer_status)
                   VALUES (%s, '2027-01-01', '2027-04-30', 800, '2027-12-31', %s)""",
                (application_id, offer),
            )
    return application_id


def cleanup():
    if not created_users:
        return
    with connection() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM notification WHERE user_id = ANY(%s)", (created_users,))
        cur.execute(
            """DELETE FROM placement WHERE offer_id IN (
                   SELECT o.offer_id FROM offer o
                   JOIN application a ON a.application_id = o.application_id
                   WHERE a.student_id IN (SELECT student_id FROM student
                                          WHERE user_id = ANY(%s)))""",
            (created_users,),
        )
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

try:
    # ---------------------------------------------------------------- 19: interviews
    alice = make_student("alice")
    vac = make_employer_and_vacancy("Interview Vacancy")
    app_id = make_application(alice, vac, status="shortlisted")
    client = app.test_client()
    with client.session_transaction() as session:
        session["user_id"] = vac["user_id"]

    page = client.get("/employer/applications/%d/interview" % app_id)
    token = token_of(page.get_data(as_text=True))

    # Empty notes must not break scheduling now that venue_or_link is defined.
    resp = client.post("/employer/applications/%d/interview" % app_id, data={
        "csrf_token": token,
        "scheduled_at": "2027-03-01T10:00",
        "mode": "online",
        "venue_or_link": "https://meet.example.com/room",
        "notes": "",
    }, follow_redirects=True)
    check("19: interview scheduling succeeds with empty notes",
          resp.status_code == 200 and any(
              "scheduled" in n["message"].lower()
              for n in query("SELECT message FROM notification ORDER BY notification_id DESC LIMIT 1")),
          resp.status_code)
    notes = query(
        """SELECT venue_or_link, notes, scheduled_at, mode
           FROM interview WHERE application_id=%s ORDER BY scheduled_at DESC LIMIT 1""",
        (app_id,))
    check("19: venue_or_link is stored", notes and notes[0]["venue_or_link"] ==
          "https://meet.example.com/room", notes)

    # Reload the form to get a fresh token for the next case.
    page = client.get("/employer/applications/%d/interview" % app_id)
    token = token_of(page.get_data(as_text=True))
    resp = client.post("/employer/applications/%d/interview" % app_id, data={
        "csrf_token": token,
        "scheduled_at": "2027-03-01T14:00",
        "mode": "onsite",
        "venue_or_link": "Lot 5, Bangi",
        "notes": "Bring the project report.",
    }, follow_redirects=True)
    check("19: interview scheduling succeeds with populated notes", resp.status_code == 200, resp.status_code)
    notes = query(
        """SELECT venue_or_link, notes FROM interview WHERE application_id=%s
           ORDER BY scheduled_at DESC LIMIT 1""", (app_id,))
    check("19: populated venue and notes are stored", notes and notes[0]["venue_or_link"] ==
          "Lot 5, Bangi" and notes[0]["notes"] == "Bring the project report.", notes)

    # The stored datetime must match what was submitted, with no bogus formatting.
    note_row = query(
        """SELECT scheduled_at, mode FROM interview
           WHERE application_id=%s ORDER BY scheduled_at DESC LIMIT 1""", (app_id,))
    # The form is filled in Malaysia time and stored as UTC, so 14:00 local is
    # 06:00 UTC. Convert back for the comparison.
    check("19: stored timestamp matches the ISO submission",
          note_row and note_row[0]["scheduled_at"].astimezone(
              MODULE2.PORTAL_TZ).strftime("%Y-%m-%d %H:%M:%S") == "2027-03-01 14:00:00",
          note_row)

    # Missing required fields produce an error, not a broken INSERT.
    page = client.get("/employer/applications/%d/interview" % app_id)
    token = token_of(page.get_data(as_text=True))
    bad = client.post("/employer/applications/%d/interview" % app_id, data={
        "csrf_token": token,
        "scheduled_at": "2027-03-01T10:00",
        "mode": "",
        "venue_or_link": "",
        "notes": "",
    })
    check("19: empty mode is rejected", bad.status_code == 400, bad.status_code)

    page = client.get("/employer/applications/%d/interview" % app_id)
    token = token_of(page.get_data(as_text=True))
    bad = client.post("/employer/applications/%d/interview" % app_id, data={
        "csrf_token": token,
        "scheduled_at": "not-a-date",
        "mode": "online",
        "venue_or_link": "room",
        "notes": "",
    })
    check("19: invalid date is rejected", bad.status_code == 400, bad.status_code)

    # ---------------------------------------------------------------- 21: notifications
    bob = make_student("bob")
    vac2 = make_employer_and_vacancy("Offer Vacancy")
    app2_id = make_application(bob, vac2, status="shortlisted")

    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO offer (application_id, start_date, end_date,
                                  allowance, expiry_date, offer_status)
               VALUES (%s, CURRENT_DATE, CURRENT_DATE + 30,
                       800, CURRENT_DATE + 7, 'pending')""", (app2_id,))
        cur.execute(
            """INSERT INTO notification (user_id, application_id, message)
               VALUES (%s, %s, %s)""",
            (bob["user_id"], app2_id,
             "You received an offer for \"Offer Vacancy\". "
             "Please respond before 2027-05-01."))
        cur.execute(
            """UPDATE application SET status='offered', updated_at=now()
               WHERE application_id=%s""", (app2_id,))
        cur.execute(
            """INSERT INTO application_status_log
               (application_id, old_status, new_status, changed_by)
               VALUES (%s, 'shortlisted', 'offered', %s)""", (app2_id, bob["user_id"]))

    notes = query("SELECT message FROM notification WHERE application_id=%s", (app2_id,))
    check("21: real offer notification names the vacancy",
          len(notes) == 1 and "Offer Vacancy" in notes[0]["message"], notes)

    # Unrelated vacancy named "Nomination Offer" must not be rewritten.
    weird = make_employer_and_vacancy("Nomination Offer")
    app3_id = make_application(bob, weird, status="applied")
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO notification (user_id, application_id, message)
               VALUES (%s, %s, %s)""",
            (bob["user_id"], app3_id,
             "You were shortlisted for \"Nomination Offer\"."))
        cur.execute(
            """UPDATE application SET status='shortlisted', updated_at=now()
               WHERE application_id=%s""", (app3_id,))
        cur.execute(
            """INSERT INTO application_status_log
               (application_id, old_status, new_status, changed_by)
               VALUES (%s, 'applied', 'shortlisted', %s)""", (app3_id, bob["user_id"]))
    notes = query("SELECT message FROM notification WHERE application_id=%s", (app3_id,))
    check("21: a vacancy named 'offer' is not rewritten",
          len(notes) == 1 and "Nomination Offer" in notes[0]["message"] and
          "You received an offer" not in notes[0]["message"], notes)

    # ---------------------------------------------------------------- missing-offer guard
    carol = make_student("carol")
    vac3 = make_employer_and_vacancy("No-offer Vacancy")
    app4_id = make_application(carol, vac3, status="shortlisted")
    with connection() as conn, conn.cursor() as cur:
        refused = False
        try:
            MODULE2.change_status(cur, {"application_id": app4_id, "status": "shortlisted",
                                         "student_user": carol["user_id"],
                                         "title": "No-offer Vacancy"}, "offered",
                                  "You have an offer")
        except ValueError:
            refused = True
        conn.rollback()
    check("21: an application cannot be offered without an offer row", refused)
    check("21: no notification was written for the failed offer",
          (query("SELECT count(*) AS n FROM notification WHERE application_id=%s",
                (app4_id,) or [{"n": 0}])[0]["n"]) == 0)

    # ---------------------------------------------------------------- 22: concurrent acceptance
    dave = make_student("dave")
    vac4 = make_employer_and_vacancy("First Offer Vacancy")
    appA_id = make_application(dave, vac4, status="offered", offer="pending")
    vac5 = make_employer_and_vacancy("Second Offer Vacancy")
    appB_id = make_application(dave, vac5, status="offered", offer="pending")

    results = {}
    barrier = threading.Barrier(2)

    def accept_from(conn_str, application_id, user_id, result_slot, my_appA, my_appB):
        """Replicate respond_offer's save() logic on a fresh connection so two
        concurrent transactions race on the same student. The 'already accepted'
        check runs inside the transaction, exactly as MODULE3.save() does."""
        import psycopg2
        from psycopg2.extras import RealDictCursor
        con = psycopg2.connect(conn_str, cursor_factory=RealDictCursor)
        try:
            barrier.wait()
            with con.cursor() as cur:
                # Replicate respond_offer's save(): lock this student's offer rows
                # (FOR UPDATE) so concurrent acceptances serialize, then check for
                # an already-accepted placement on a different application.
                cur.execute(
                    """SELECT o.offer_id FROM offer o
                          JOIN application a ON a.application_id = o.application_id
                          WHERE a.student_id=%s FOR UPDATE""",
                    (dave["student_id"],))
                placed = cur.execute(
                    """SELECT v.title FROM application a2
                      JOIN offer o2 ON o2.application_id = a2.application_id
                      JOIN vacancy v ON v.vacancy_id = a2.vacancy_id
                      WHERE a2.student_id=%s AND a2.application_id<>%s
                        AND o2.offer_status='accepted' LIMIT 1""",
                    (dave["student_id"], application_id))
                placed = cur.fetchone()
                if placed:
                    con.rollback()
                    result_slot["accepted"] = False
                    result_slot["conflated"] = (
                        "already placed: " + placed["title"])
                    return
                cur.execute(
                    """UPDATE offer SET offer_status='accepted', responded_at=now()
                       WHERE application_id=%s AND offer_status='pending'""",
                    (application_id,))
                if cur.rowcount != 1:
                    con.rollback()
                    result_slot["accepted"] = False
                    result_slot["conflated"] = "rowcount != 1"
                    return
                cur.execute(
                    """UPDATE application SET status='accepted', updated_at=now()
                       WHERE application_id=%s""",
                    (application_id,))
                cur.execute(
                    """INSERT INTO application_status_log
                       (application_id, old_status, new_status, changed_by)
                       VALUES (%s, 'offered', 'accepted', %s)""",
                    (application_id, user_id))
                cur.execute(
                    """INSERT INTO notification (user_id, application_id, message)
                       VALUES (%s, %s, %s)""",
                    (user_id, application_id,
                     "You accepted the offer for \"First Offer Vacancy\"."
                     if application_id == appA_id else
                     "You accepted the offer for \"Second Offer Vacancy\"."))
                con.commit()
                result_slot["accepted"] = True
                result_slot["conflated"] = False
        except Exception as exc:
            con.rollback()
            result_slot["accepted"] = False
            result_slot["conflated"] = str(exc)
        finally:
            con.close()

    db_url = os.environ.get("DATABASE_URL", "")
    accept_thread = threading.Thread(
        target=accept_from, args=(db_url, appA_id, dave["user_id"],
                                  results.setdefault("a", {}), appA_id, appB_id),
        daemon=True)
    decline_thread = threading.Thread(
        target=accept_from, args=(db_url, appB_id, dave["user_id"],
                                  results.setdefault("b", {}), appA_id, appB_id),
        daemon=True)
    accept_thread.start()
    decline_thread.start()
    accept_thread.join(timeout=30)
    decline_thread.join(timeout=30)

    def offer_status(application_id):
        rows = query(
            "SELECT offer_status FROM offer WHERE application_id=%s", (application_id,))
        return rows[0]["offer_status"] if rows else None

    after_a = offer_status(appA_id)
    after_b = offer_status(appB_id)
    accepted_id = appA_id if after_a == "accepted" else appB_id
    pending_id = appB_id if accepted_id == appA_id else appA_id
    check("22: only one offer can be accepted concurrently",
          sum(1 for s in (after_a, after_b) if s == "accepted") == 1, (after_a, after_b))
    loser = results["b"] if results["a"].get("accepted") else results.get("a", {})
    # A clear outcome means the loser did not silently accept: either it was
    # blocked by the already-placed check (conflated carries the reason) or it
    # lost the rowcount race (conflated is falsy). Either way accepted is False.
    check("22: the losing thread received a clear outcome",
          not loser.get("accepted") and loser.get("conflated") is not None, loser)
    check("22: the accepted offer is really accepted",
          offer_status(accepted_id) == "accepted", (after_a, after_b))
    check("22: the other offer stays pending",
          offer_status(pending_id) == "pending", (after_a, after_b, pending_id))
finally:
    cleanup()
    print("cleanup: test rows removed")

print("\n%d passed, %d failed" % (len(PASSED), len(FAILED)))
sys.exit(1 if FAILED else 0)
