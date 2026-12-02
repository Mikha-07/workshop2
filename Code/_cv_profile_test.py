"""CV review: the Profile dropdown, education levels and section independence.

Creates its own student, CV and education rows, and removes them again.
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


def check(name, condition, detail=""):
    (PASSED if condition else FAILED).append(name)
    print(("  ok   " if condition else "  FAIL ") + name +
          (("  <- " + str(detail)) if detail and not condition else ""))


def token_of(html):
    found = TOKEN_RE.findall(html)
    return found[0] if found else ""


stamp = str(int(time.time()))
email = "cvprofile.%s@li-match.test" % stamp
matric = "CV-PROF-" + stamp[-6:]

with connection() as conn, conn.cursor() as cur:
    cur.execute(
        """INSERT INTO users (email, password_hash, role, account_status, must_change_password)
           VALUES (%s, %s, 'student', 'active', FALSE) RETURNING user_id""",
        (email, generate_password_hash("Test@12345")),
    )
    user_id = cur.fetchone()["user_id"]
    cur.execute(
        """INSERT INTO student (user_id, full_name, matric_no, programme, cgpa, profile_status)
           VALUES (%s, 'CV Profile Test', %s, 'Software Engineering', 3.4, 'incomplete')
           RETURNING student_id""",
        (user_id, matric),
    )
    student_id = cur.fetchone()["student_id"]
    cur.execute(
        """INSERT INTO student_cv (student_id, file_path, file_type, parsed_text,
                                   parse_status, is_active, uploaded_at)
           VALUES (%s, '/tmp/cvprofile.pdf', 'PDF', NULL, 'failed', TRUE, now())
           RETURNING cv_id""",
        (student_id,),
    )
    cv_id = cur.fetchone()["cv_id"]
    # A record the student entered by hand: the review must leave it alone.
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
    manual_id = cur.fetchone()["education_id"]

client = app.test_client()
with client.session_transaction() as session:
    session["user_id"] = user_id

review_url = "/student/cv/%d/review" % cv_id

try:
    def education_rows():
        return query(
            "SELECT education_id, institution, qualification_level::text AS level, source"
            " FROM student_education WHERE student_id=%s ORDER BY education_id",
            (student_id,),
        )

    def student_row():
        return query("SELECT * FROM student WHERE student_id=%s", (student_id,), one=True)

    print("\n=== opening the review page ===")
    page = client.get(review_url)
    html = page.get_data(as_text=True)
    check("review page opens", page.status_code == 200, page.status_code)
    # The fixture's hand-entered record is a Diploma, so that is the level the
    # profile page and this review page both read back.
    check("profile dropdown shows the level read from the education records",
          'value="diploma" selected' in html and 'value="degree" selected' not in html,
          [line.strip() for line in html.splitlines() if "selected" in line][:3])
    check("the CGPA field is still on the page", 'name="cgpa"' in html)
    check("the phone field is still on the page", 'name="phone"' in html)
    check("opening the page saves no education rows",
          len(education_rows()) == 1, education_rows())
    check("opening the page leaves the programme alone",
          student_row()["programme"] == "Software Engineering")

    print("\n=== saving a review with a chosen profile ===")
    token = token_of(html)
    posted = client.post(
        review_url,
        data={
            "csrf_token": token,
            "name": "CV Profile Test",
            "matric_no": matric,
            "programme": "Data Science",
            "profile": "diploma",
            "cgpa": "3.40",
            "phone": "0123456789",
            "location": "Melaka",
            "edu_institution": "CV College",
            "edu_qualification": "Diploma in Computer Science",
            "edu_field_of_study": "Computer Science",
            "edu_start_date": "2023-01-01",
            "edu_end_date": "2026-01-01",
            "edu_description": "from the cv",
        },
        follow_redirects=False,
    )
    check("saving redirects to the profile", posted.status_code == 302, posted.status_code)

    rows = education_rows()
    cv_rows = [r for r in rows if r["source"] == "cv"]
    check("the CV education row is stored", len(cv_rows) == 1, rows)
    check("the chosen profile is stored on that row",
          bool(cv_rows) and cv_rows[0]["level"] == "diploma",
          cv_rows)
    check("the programme is saved independently",
          student_row()["programme"] == "Data Science", student_row()["programme"])
    manual = [r for r in rows if r["education_id"] == manual_id]
    check("the hand-entered education record survives",
          len(manual) == 1 and manual[0]["level"] == "diploma", manual)

    print("\n=== reopening the review page ===")
    again = client.get(review_url).get_data(as_text=True)
    check("the saved profile is shown again", 'value="diploma" selected' in again,
          [line.strip() for line in again.splitlines() if "selected" in line][:3])
    check("the CGPA typed on the review page is saved",
          student_row()["cgpa"] is not None and abs(float(student_row()["cgpa"]) - 3.40) < 0.001,
          student_row()["cgpa"])
    check("the CGPA is shown again on the review page", 'name="cgpa" value="3.40"' in again)

    print("\n=== switching the profile and keeping the programme ===")
    token = token_of(again)
    posted = client.post(
        review_url,
        data={
            "csrf_token": token,
            "name": "CV Profile Test",
            "matric_no": matric,
            "programme": "Data Science",
            "profile": "degree",
            "cgpa": "3.40",
            "phone": "0123456789",
            "location": "Melaka",
            "edu_institution": "CV College",
            "edu_qualification": "Bachelor of Computer Science",
            "edu_field_of_study": "Computer Science",
            "edu_start_date": "2023-01-01",
            "edu_end_date": "2026-01-01",
            "edu_description": "from the cv",
        },
        follow_redirects=False,
    )
    cv_rows = [r for r in education_rows() if r["source"] == "cv"]
    check("the CV row now reads as Degree",
          len(cv_rows) == 1 and cv_rows[0]["level"] == "degree", cv_rows)
    check("the hand-entered record still has its own level",
          query("SELECT qualification_level::text AS level FROM student_education"
                " WHERE education_id=%s", (manual_id,), one=True)["level"] == "diploma")

    print("\n=== validation ===")
    token = token_of(client.get(review_url).get_data(as_text=True))
    before = len(education_rows())
    rejected = client.post(
        review_url,
        data={
            "csrf_token": token,
            "name": "CV Profile Test",
            "matric_no": matric,
            "programme": "Data Science",
            "profile": "banana",
            "cgpa": "3.40",
            "phone": "0123456789",
            "location": "Melaka",
            "edu_institution": "CV College",
            "edu_qualification": "Bachelor of Computer Science",
            "edu_start_date": "2023-01-01",
            "edu_end_date": "2026-01-01",
        },
        follow_redirects=False,
    )
    rejected_html = rejected.get_data(as_text=True)
    check("an unknown profile is rejected",
          rejected.status_code == 200 and "Choose Secondary School, Diploma or Degree" in rejected_html,
          rejected.status_code)
    check("a rejected review writes nothing", len(education_rows()) == before)

    token = token_of(rejected_html)
    bad_programme = client.post(
        review_url,
        data={
            "csrf_token": token,
            "name": "CV Profile Test",
            "matric_no": matric,
            "programme": "Underwater Basket Weaving",
            "profile": "degree",
            "cgpa": "3.40",
        },
        follow_redirects=False,
    )
    check("an unknown programme is still rejected",
          bad_programme.status_code == 200 and "listed programmes" in
          bad_programme.get_data(as_text=True), bad_programme.status_code)

    print("\n=== the profile page agrees ===")
    profile_page = client.get("/student/profile")
    check("the profile page opens", profile_page.status_code == 200, profile_page.status_code)

finally:
    with connection() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM student_education WHERE student_id=%s", (student_id,))
        cur.execute("DELETE FROM student_cv WHERE student_id=%s", (student_id,))
        cur.execute("DELETE FROM cv_extraction WHERE cv_id=%s", (cv_id,))
        cur.execute("DELETE FROM student WHERE student_id=%s", (student_id,))
        cur.execute("DELETE FROM user_profile WHERE user_id=%s", (user_id,))
        cur.execute("DELETE FROM users WHERE user_id=%s", (user_id,))
    print("\ncleanup: test rows removed")

print("\n%d passed, %d failed" % (len(PASSED), len(FAILED)))
if FAILED:
    print("failed:", FAILED)
sys.exit(1 if FAILED else 0)
