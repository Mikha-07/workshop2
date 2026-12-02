"""Phase 3 workflow tests: skills, CV sections, offers, photo save.

Creates its own student, CV and application rows and removes them again.
Run from Code/:  python _phase3_test.py
"""
import io
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from dotenv import load_dotenv

load_dotenv()

from werkzeug.security import generate_password_hash

import app as application
import MODULE2
from db import connection, query

app = application.app
app.config["TESTING"] = True

TOKEN_RE = re.compile(r'name="csrf_token" value="([^"]+)"')
PASSED, FAILED = [], []
stamp = str(int(time.time()))


def check(name, ok, detail=""):
    (PASSED if ok else FAILED).append(name)
    print(("  ok   " if ok else "  FAIL ") + name +
          (("  <- " + str(detail)) if detail and not ok else ""))


def token_of(html):
    found = TOKEN_RE.findall(html)
    return found[0] if found else ""


# ------------------------------------------------------------------ fixtures
with connection() as conn, conn.cursor() as cur:
    cur.execute(
        """INSERT INTO users (email, password_hash, role, account_status, must_change_password)
           VALUES (%s, %s, 'student', 'active', FALSE) RETURNING user_id""",
        ("phase3.%s@li-match.test" % stamp, generate_password_hash("Test@12345")),
    )
    user_id = cur.fetchone()["user_id"]
    cur.execute(
        """INSERT INTO student (user_id, full_name, matric_no, programme, cgpa, profile_status)
           VALUES (%s, 'Phase Three Test', %s, 'Software Engineering', 3.2, 'incomplete')
           RETURNING student_id""",
        (user_id, "P3-" + stamp[-6:]),
    )
    student_id = cur.fetchone()["student_id"]
    cur.execute(
        """INSERT INTO student_cv (student_id, file_path, file_type, parsed_text,
                                   parse_status, is_active, uploaded_at)
           VALUES (%s, '/tmp/phase3.pdf', 'PDF', %s, 'parsed', TRUE, now())
           RETURNING cv_id""",
        (student_id, "Phase Three Test\nSoftware Engineering\nCGPA 3.50\n"
                      "Skills: Python, SQL\nEducation: Diploma in IT, Manual College"),
    )
    cv_id = cur.fetchone()["cv_id"]
    cur.execute(
        """INSERT INTO student_education
               (student_id, institution, qualification, qualification_level,
                field_of_study, start_date, end_date, description, source, is_confirmed)
           VALUES (%s, 'Manual College', 'Diploma in IT', 'diploma',
                   'Information Technology', '2022-01-01', '2024-12-31',
                   'manual fixture', 'manual', TRUE)
           RETURNING education_id""",
        (student_id,),
    )
    manual_edu = cur.fetchone()["education_id"]

skill_ids = [r["skill_id"] for r in query(
    "SELECT skill_id FROM skill ORDER BY skill_id LIMIT 2")]
skill_a, skill_b = skill_ids

client = app.test_client()
with client.session_transaction() as session:
    session["user_id"] = user_id

try:
    # ---------------------------------------------------------------- 5, 6, 7
    page = client.get("/student/profile")
    token = token_of(page.get_data(as_text=True))
    check("5: the profile page opens", page.status_code == 200, page.status_code)

    resp = client.post("/student/profile/skills/add",
                       data={"csrf_token": token, "proficiency": "adv",
                             "skill_id": [str(skill_a), str(skill_b)]},
                       follow_redirects=True)
    html = resp.get_data(as_text=True)
    check("6: adding two skills at once succeeds", resp.status_code == 200, resp.status_code)
    rows = query("""SELECT skill_id, proficiency, source FROM student_skill
                    WHERE student_id=%s ORDER BY skill_id""", (student_id,))
    check("6: both skills are stored", {r["skill_id"] for r in rows} == {skill_a, skill_b}, rows)
    check("6: they take the chosen level",
          all(r["proficiency"] == "adv" for r in rows), rows)
    names = {r["skill_id"]: r["skill_name"] for r in
             query("SELECT skill_id, skill_name FROM skill WHERE skill_id = ANY(%s)",
                   ([skill_a, skill_b],))}
    check("5: a newly added skill appears on the saved list",
          names[skill_a] in html and names[skill_b] in html, names)
    check("7: only the saved skills get a level control on the page",
          html.count('name="skill_%d"' % skill_a) == 1 and
          html.count('name="skill_%d"' % skill_b) == 1,
          html.count('name="skill_%d"' % skill_a))
    check("7: the full catalogue is still offered by Add skills",
          html.count('name="skill_id"') == 1 and 'multiple' in html)

    # saving levels must not delete skills it did not list
    token = token_of(html)
    resp = client.post("/student/profile/skills",
                       data={"csrf_token": token,
                             "skill_%d" % skill_a: "basic",
                             "remove_%d" % skill_b: "1"},
                       follow_redirects=True)
    rows = query("SELECT skill_id, proficiency FROM student_skill WHERE student_id=%s",
                 (student_id,))
    check("7: a removed skill is gone", [r["skill_id"] for r in rows] == [skill_a], rows)
    check("7: the kept skill keeps its new level",
          rows and rows[0]["proficiency"] == "basic", rows)

    # a skill added by someone else must survive a level save
    query("""INSERT INTO student_skill (student_id, skill_id, proficiency, source, is_confirmed)
             VALUES (%s, %s, 'basic', 'manual', TRUE)
             ON CONFLICT (student_id, skill_id) DO NOTHING""", (student_id, skill_b))
    token = token_of(client.get("/student/profile").get_data(as_text=True))
    client.post("/student/profile/skills", data={"csrf_token": token,
                                                "skill_%d" % skill_a: "inter"})
    still = {r["skill_id"] for r in query(
        "SELECT skill_id FROM student_skill WHERE student_id=%s", (student_id,))}
    check("7: saving levels does not delete a skill added elsewhere",
          still == {skill_a, skill_b}, still)

    # ------------------------------------------------------------------- 15
    before = query("SELECT count(*) AS n FROM student_education WHERE student_id=%s",
                   (student_id,), one=True)["n"]
    resp = client.post("/student/cv/%d/review" % cv_id, data={
        "csrf_token": token_of(client.get("/student/cv/%d/review" % cv_id).get_data(as_text=True)),
        "section": "personal",
        "name": "Phase Three Renamed", "matric_no": "P3-" + stamp[-6:],
        "programme": "Software Engineering", "cgpa": "3.50",
        "phone": "0123456789", "location": "Melaka", "profile": "",
    }, follow_redirects=True)
    check("15: saving Personal succeeds", resp.status_code == 200, resp.status_code)
    after = query("SELECT count(*) AS n FROM student_education WHERE student_id=%s",
                  (student_id,), one=True)["n"]
    check("15: saving Personal leaves Education untouched", before == after, (before, after))
    name_now = query("SELECT full_name, cgpa FROM student WHERE student_id=%s",
                     (student_id,), one=True)
    check("15: Personal actually saved", name_now["full_name"] == "Phase Three Renamed", name_now)
    confirmed = query("SELECT review_status FROM cv_extraction WHERE cv_id=%s",
                      (cv_id,), one=True)
    check("15: one section does not mark the whole CV confirmed",
          not confirmed or confirmed["review_status"] != "confirmed", confirmed)

    token = token_of(client.get("/student/cv/%d/review" % cv_id).get_data(as_text=True))
    resp = client.post("/student/cv/%d/review" % cv_id, data={
        "csrf_token": token, "section": "education",
        "edu_institution": "CV University", "edu_qualification": "Degree in CS",
        "edu_field_of_study": "Computer Science",
        "edu_start_date": "2021", "edu_end_date": "2024",
        "edu_description": "", "profile": "degree",
    }, follow_redirects=True)
    edu = query("""SELECT institution, qualification_level::text AS level, source
                   FROM student_education WHERE student_id=%s ORDER BY education_id""",
                (student_id,))
    check("15: saving Education adds the reviewed record",
          any(r["institution"] == "CV University" for r in edu), edu)
    check("15: the manual education record survived", len(edu) == before + 1, edu)
    name_now = query("SELECT full_name FROM student WHERE student_id=%s",
                     (student_id,), one=True)
    check("15: saving Education did not rewrite Personal",
          name_now["full_name"] == "Phase Three Renamed", name_now)
    check("8: a year-only education date was accepted",
          query("SELECT start_date FROM student_education WHERE student_id=%s "
                "AND institution='CV University'", (student_id,), one=True)["start_date"].year == 2021)

    # ------------------------------------------------------------------- 16
    token = token_of(client.get("/profile").get_data(as_text=True))
    png = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
           b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00"
           b"\x01\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82")
    resp = client.post("/profile", data={
        "csrf_token": token, "headline": "", "location": "", "phone": "",
        "bio": "", "photo": (io.BytesIO(png), "tiny.png"),
    }, content_type="multipart/form-data", follow_redirects=True)
    check("16: uploading a photo returns the page, not an error",
          resp.status_code == 200, resp.status_code)
    check("16: the photo was stored",
          query("SELECT (avatar_data IS NOT NULL) AS has FROM user_profile WHERE user_id=%s",
                (user_id,), one=True)["has"] is True)
    check("16: the student can still reach another page afterwards",
          client.get("/student/profile").status_code == 200)

    # -------------------------------------------------------------------- 9
    count_before = query("SELECT count(*) AS n FROM student_education WHERE student_id=%s",
                         (student_id,), one=True)["n"]
    token = token_of(client.get("/student/cv/%d/review" % cv_id).get_data(as_text=True))
    client.post("/student/cv/%d/review" % cv_id, data={
        "csrf_token": token, "section": "education",
        "edu_institution": "CV University", "edu_qualification": "Degree in CS",
        "edu_field_of_study": "Computer Science",
        "edu_start_date": "2021", "edu_end_date": "2024",
        "edu_description": "", "profile": "degree",
    }, follow_redirects=True)
    count_after = query("SELECT count(*) AS n FROM student_education WHERE student_id=%s",
                        (student_id,), one=True)["n"]
    check("9: saving the same section twice does not duplicate records",
          count_after == count_before, (count_before, count_after))

    resp = client.get("/student/cv/%d/review" % cv_id)
    review_html = resp.get_data(as_text=True)
    check("9: the saved education record shows on the review page",
          "CV University" in review_html)
    check("9: the manual education record is not borrowed by the review",
          "Manual College" not in review_html)
    check("9: the per-section buttons are on the page",
          review_html.count('name="section"') == 6, review_html.count('name="section"'))

    # the whole-form confirm marks the CV as reviewed
    token = token_of(review_html)
    client.post("/student/cv/%d/review" % cv_id, data={
        "csrf_token": token,
        "name": "Phase Three Renamed", "matric_no": "P3-" + stamp[-6:],
        "programme": "Software Engineering", "cgpa": "3.50",
        "phone": "0123456789", "location": "Melaka", "profile": "degree",
        "edu_institution": "CV University", "edu_qualification": "Degree in CS",
        "edu_start_date": "2021", "edu_end_date": "2024",
    }, follow_redirects=True)
    confirmed = query("SELECT review_status FROM cv_extraction WHERE cv_id=%s",
                      (cv_id,), one=True)
    check("9: the full confirm marks the CV reviewed",
          confirmed and confirmed["review_status"] == "confirmed", confirmed)

    # ------------------------------------------------------------------- 21
    vac = query("""SELECT v.vacancy_id, c.user_id AS company_user
                   FROM vacancy v JOIN company c ON c.company_id = v.company_id
                   WHERE v.deleted_at IS NULL ORDER BY v.vacancy_id LIMIT 1""", one=True)
    if vac:
        with connection() as conn, conn.cursor() as cur:
            cur.execute("""INSERT INTO application (student_id, vacancy_id, cv_id, status,
                                                    applied_at, updated_at)
                           VALUES (%s, %s, %s, 'shortlisted', now(), now())
                           RETURNING application_id""",
                        (student_id, vac["vacancy_id"], cv_id))
            app_id = cur.fetchone()["application_id"]

        a = {"application_id": app_id, "status": "shortlisted",
             "student_user": user_id, "title": "Phase 3 vacancy",
             "vacancy_id": vac["vacancy_id"]}

        # No offer row: change_status must refuse and write nothing.
        with connection() as conn, conn.cursor() as cur:
            refused = False
            try:
                MODULE2.change_status(cur, a, "offered", "You have an offer")
            except ValueError:
                refused = True
            conn.rollback()
        check("21: an application cannot be marked offered without an offer", refused)
        notes = query("SELECT count(*) AS n FROM notification WHERE application_id=%s",
                      (app_id,), one=True)["n"]
        check("21: no offer notification was written", notes == 0, notes)

        # With the offer row present the same call is allowed.
        with connection() as conn, conn.cursor() as cur:
            cur.execute("""INSERT INTO offer (application_id, start_date, end_date,
                                              expiry_date, offer_status)
                           VALUES (%s, CURRENT_DATE, CURRENT_DATE + 30,
                                   CURRENT_DATE + 7, 'pending')""", (app_id,))
            with app.test_request_context("/"):
                from flask import session as flask_session
                flask_session["user_id"] = vac["company_user"]
                MODULE2.change_status(cur, a, "offered", "You received an offer")
        notes = query("SELECT message FROM notification WHERE application_id=%s",
                      (app_id,))
        check("21: a real offer produces exactly one offer notification",
              len(notes) == 1, notes)
        status = query("SELECT status FROM application WHERE application_id=%s",
                       (app_id,), one=True)["status"]
        check("21: the application moved to offered", status == "offered", status)

finally:
    with connection() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM notification WHERE user_id=%s", (user_id,))
        cur.execute("""DELETE FROM offer WHERE application_id IN
                       (SELECT application_id FROM application WHERE student_id=%s)""",
                    (student_id,))
        cur.execute("""DELETE FROM application_status_log WHERE application_id IN
                       (SELECT application_id FROM application WHERE student_id=%s)""",
                    (student_id,))
        cur.execute("DELETE FROM application WHERE student_id=%s", (student_id,))
        cur.execute("DELETE FROM student_skill WHERE student_id=%s", (student_id,))
        cur.execute("DELETE FROM student_experience WHERE student_id=%s", (student_id,))
        cur.execute("DELETE FROM student_project WHERE student_id=%s", (student_id,))
        cur.execute("DELETE FROM student_certification WHERE student_id=%s", (student_id,))
        cur.execute("DELETE FROM student_education WHERE student_id=%s", (student_id,))
        cur.execute("DELETE FROM student_cv WHERE student_id=%s", (student_id,))
        cur.execute("DELETE FROM li_preference WHERE student_id=%s", (student_id,))
        cur.execute("DELETE FROM notification WHERE application_id IN "
                    "(SELECT application_id FROM application WHERE student_id=%s)",
                    (student_id,))
        cur.execute("DELETE FROM cv_extraction WHERE cv_id=%s", (cv_id,))
        cur.execute("DELETE FROM user_profile WHERE user_id=%s", (user_id,))
        cur.execute("DELETE FROM student WHERE student_id=%s", (student_id,))
        cur.execute("DELETE FROM users WHERE user_id=%s", (user_id,))
    print("cleanup: test rows removed")

print("\n%d passed, %d failed" % (len(PASSED), len(FAILED)))
sys.exit(1 if FAILED else 0)
