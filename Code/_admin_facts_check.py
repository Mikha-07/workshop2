"""Check the admin "Academic facts" save path, including a TUAH score.

Creates throwaway students with their own accounts (one with an application,
one without), posts the facts form, reads the page back and deletes every row
it created. Nothing else in the database is touched.

Run from Code/: python _admin_facts_check.py
"""
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))

from werkzeug.security import generate_password_hash

import app as application
from db import connection, query

app = application.app
app.config["TESTING"] = True

TOKEN_RE = re.compile(r'name="csrf_token" value="([^"]+)"')
PASSED, FAILED = [], []
stamp = str(int(time.time()))
cleanup = []  # (delete_sql, params)


def check(name, ok, detail=""):
    (PASSED if ok else FAILED).append(name)
    print(("  ok   " if ok else "  FAIL ") + name +
          (("  <- " + str(detail)) if detail and not ok else ""))


def make_student(full_name, tuah, tag):
    """Create a throwaway student and return its id, user id and page token."""
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO users (email, password_hash, role, account_status,
                                  must_change_password)
               VALUES (%s, %s, 'student', 'active', FALSE) RETURNING user_id""",
            ("check.%s.%s@li-match.test" % (tag, stamp),
             generate_password_hash("Test@12345")),
        )
        user_id = cur.fetchone()["user_id"]
        matric = ("ADMFACT" + stamp[-6:] + tag.upper())[-20:]
        cur.execute(
            """INSERT INTO student (user_id, full_name, matric_no, programme, cgpa,
                                    phone, profile_status, tuah_score)
               VALUES (%s, %s, %s, 'Software Engineering', 3.40,
                       '012-3456789', 'confirmed', %s) RETURNING student_id""",
            (user_id, full_name, matric, tuah),
        )
        student_id = cur.fetchone()["student_id"]
    cleanup.append(("DELETE FROM student WHERE student_id=%s", (student_id,)))
    cleanup.append(("DELETE FROM users WHERE user_id=%s", (user_id,)))
    return student_id, user_id, matric


def admin_client():
    client = app.test_client()
    admin_user = query("SELECT user_id FROM admin LIMIT 1", one=True)
    with client.session_transaction() as s:
        s["user_id"] = admin_user["user_id"]
    return client


def post_facts(client, student_id, token, tuah, name, matric):
    """Post the academic facts form and return the followed response."""
    return client.post("/admin/students/%d/facts" % student_id, data={
        "csrf_token": token,
        "full_name": name,
        "matric_no": matric,
        "programme": "Software Engineering",
        "profile_status": "confirmed",
        "cgpa": "3.40",
        "tuah_score": tuah,
    }, follow_redirects=True)


def stored_tuah(student_id):
    return query("SELECT tuah_score FROM student WHERE student_id=%s",
                 (student_id,), one=True)["tuah_score"]


def page_token(client, student_id):
    """The CSRF token on that student's facts form."""
    html = client.get("/admin/students/%d" % student_id).get_data(as_text=True)
    return (TOKEN_RE.findall(html) or [""])[0]


def add_application(student_id, vacancy_id):
    """Insert one application and its score row, so a save has something to write."""
    with connection() as conn, conn.cursor() as cur:
        # The student profile is created with no CV, so a CV row is added here
        # (it is test data, removed with the rest) and used as the application's CV.
        cur.execute(
            """INSERT INTO student_cv (student_id, file_path, file_type, is_active, uploaded_at)
               VALUES (%s, %s, 'PDF', TRUE, now()) RETURNING cv_id""",
            (student_id, 'check-%s.pdf' % stamp),
        )
        cv_id = cur.fetchone()["cv_id"]
        cur.execute(
            """INSERT INTO application (student_id, vacancy_id, cv_id, status, applied_at, updated_at)
               VALUES (%s, %s, %s, 'applied', now(), now()) RETURNING application_id""",
            (student_id, vacancy_id, cv_id),
        )
        application_id = cur.fetchone()["application_id"]
        cleanup.append(("DELETE FROM student_cv WHERE student_id=%s", (student_id,)))
        cleanup.append(("DELETE FROM application WHERE application_id=%s",
                        (application_id,)))
        cur.execute(
            """INSERT INTO match_result (application_id, total_score, skill_score, cgpa_score,
                                        programme_score, experience_score, matched_skills,
                                        missing_skills, computed_at)
               VALUES (%s, 0, 0, 0, 0, 0, '[]'::jsonb, '[]'::jsonb, now())""",
            (application_id,),
        )
    return application_id


def main():
    client = admin_client()

    # --- a student with applications: a save should recalculate and confirm
    student_id, user_id, matric = make_student("Admin facts check", 185, "a")
    html = client.get("/admin/students/%d" % student_id).get_data(as_text=True)
    check("admin student page renders", 'value="185.00"' in html, "missing 185.00")
    check("TUAH panel is on the page", "Indeks TUAH" in html)
    check("stars shown from the stored value", "2 of 5 stars" in html)

    token = page_token(client, student_id)
    check("CSRF token found", bool(token))

    r = post_facts(client, student_id, token, "350",
                   "Admin facts check", matric)
    check("facts save redirects back", r.status_code == 200, r.status_code)
    check("stored TUAH 350", stored_tuah(student_id) is not None
          and float(stored_tuah(student_id)) == 350, stored_tuah(student_id))
    text = r.get_data(as_text=True)
    check("page shows 350 after save", 'value="350.00"' in text)
    check("4 stars shown for 350", "4 of 5 stars" in text)
    check("explanation still on page", "Indeks TUAH" in text)

    # An empty field clears the score (self-reported) and still saves.
    r = post_facts(client, student_id, token, "", "Admin facts check", matric)
    check("empty TUAH clears the score", stored_tuah(student_id) is None,
          stored_tuah(student_id))
    check("save after clearing still redirects", r.status_code == 200, r.status_code)

    # Invalid values are refused and the stored value stays empty.
    for bad in ("abc", "-5", "nan", "inf", "-0.01", "100001"):
        r = post_facts(client, student_id, token, bad, "Admin facts check", matric)
        check("refuses %r" % bad,
              "must be a non-negative number" in r.get_data(as_text=True)
              or "number from 0 to 100000" in r.get_data(as_text=True))
        check("  stored value still empty", stored_tuah(student_id) is None,
              stored_tuah(student_id))

    # --- a student with an application: a save must recalculate it
    app_student, app_user, app_matric = make_student("Admin facts application", 185, "b")
    vacancy = query("SELECT vacancy_id FROM vacancy WHERE status='published' LIMIT 1",
                   one=True)
    if vacancy:
        add_application(app_student, vacancy["vacancy_id"])
    else:
        check("a student with an application could be prepared", False,
              "no published vacancy")
    token3 = page_token(client, app_student)
    r = post_facts(client, app_student, token3, "350",
                   "Admin facts application", app_matric)
    check("save for a student with an application redirects", r.status_code == 200,
          r.status_code)
    check("stored TUAH 350 after recalculation",
          stored_tuah(app_student) is not None
          and float(stored_tuah(app_student)) == 350, stored_tuah(app_student))
    check("page shows 4 stars", "4 of 5 stars" in r.get_data(as_text=True))
    check("explanation still on page", "Indeks TUAH" in r.get_data(as_text=True))

    # --- a student with no applications: the save must not error
    no_apps_id, no_apps_user, no_apps_matric = make_student("No application check", 185, "n")
    token2 = page_token(client, no_apps_id)
    r = post_facts(client, no_apps_id, token2, "220",
                   "No application check", no_apps_matric)
    check("save for a student without applications redirects", r.status_code == 200,
          r.status_code)
    check("TUAH saved as 220", stored_tuah(no_apps_id) is not None
          and float(stored_tuah(no_apps_id)) == 220, stored_tuah(no_apps_id))
    check("3 stars shown for 220", "3 of 5 stars" in r.get_data(as_text=True))
    check("explanation still on page", "Indeks TUAH" in r.get_data(as_text=True))

    r = post_facts(client, no_apps_id, token2, "nan",
                   "No application check", no_apps_matric)
    check("refuses 'nan' with no applications",
          "must be a non-negative number" in r.get_data(as_text=True)
          or "number from 0 to 100000" in r.get_data(as_text=True))
    check("stored value still 220", stored_tuah(no_apps_id) is not None
          and float(stored_tuah(no_apps_id)) == 220, stored_tuah(no_apps_id))
    # --- a case-only matric of another student must be refused
    # The column is unique but compares case-sensitively, so the form has to
    # compare case-insensitively or "AB12" and "ab12" could both be saved.
    other_id, other_user, other_matric = make_student("Matric Taken", 185, "m")
    before = query("SELECT matric_no FROM student WHERE student_id=%s", (student_id,), one=True)["matric_no"]
    token_m = page_token(client, student_id)
    r = client.post("/admin/students/%d/facts" % student_id, data={
        "csrf_token": token_m,
        "full_name": "Admin facts check", "matric_no": other_matric.lower(),
        "programme": "Software Engineering", "profile_status": "confirmed",
        "cgpa": "3.40", "tuah_score": "220",
    }, follow_redirects=True)
    check("refuses a case-only matric of another student",
          "Another student already has that matric number" in r.get_data(as_text=True))
    check("  the student kept their own matric",
          query("SELECT matric_no FROM student WHERE student_id=%s", (student_id,), one=True)["matric_no"] == before)
    check("  the other student kept theirs",
          query("SELECT matric_no FROM student WHERE student_id=%s", (other_id,), one=True)["matric_no"] == other_matric)
    cleanup.append(("DELETE FROM student WHERE student_id=%s", (other_id,)))
    cleanup.append(("DELETE FROM users WHERE user_id=%s", (other_user,)))


    print("\n%d passed, %d failed" % (len(PASSED), len(FAILED)))
    return 1 if FAILED else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    finally:
        with connection() as conn, conn.cursor() as cur:
            for stmt, params in cleanup:
                cur.execute(stmt, params)
        print("cleaned up %d rows" % len(cleanup))