"""Diploma registration, education levels and the qualification helpers.

Creates its own student accounts and admin-registered account, and removes them
again at the end (verified).
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from dotenv import load_dotenv

load_dotenv()

from werkzeug.security import generate_password_hash

import app as application
import qualification
from db import connection, query

app = application.app
app.config["TESTING"] = True

TOKEN_RE = re.compile(r'name="csrf_token" value="([^"]+)"')
PASSED, FAILED = [], []


def check(name, condition, detail=""):
    (PASSED if condition else FAILED).append(name)
    print(("  ok   " if condition else "  FAIL ") + name + (("  <- " + str(detail)) if detail and not condition else ""))


def token_of(html):
    found = TOKEN_RE.findall(html)
    return found[0] if found else ""


def client_for(user_id):
    client = app.test_client()
    with client.session_transaction() as session:
        session["user_id"] = user_id
    return client


def make_student(email, name, matric, programme, cgpa):
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO users (email, password_hash, role, account_status, must_change_password)
               VALUES (%s, %s, 'student', 'active', FALSE) RETURNING user_id""",
            (email, generate_password_hash("Test@12345")),
        )
        user_id = cur.fetchone()["user_id"]
        cur.execute(
            """INSERT INTO student (user_id, full_name, matric_no, programme, cgpa, profile_status)
               VALUES (%s, %s, %s, %s, %s, 'incomplete') RETURNING student_id""",
            (user_id, name, matric, programme, cgpa),
        )
        student_id = cur.fetchone()["student_id"]
    return user_id, student_id


ADMIN_USER = 22
NEW_EMAIL = "audit.newdiploma@li-match.test"
NEW_MATRIC = "AU-DIP-777"

DIPLOMA_USER, DIPLOMA_STUDENT = make_student(
    "audit.diploma2@li-match.test", "Audit Diploma Two", "AU-DIP-002",
    "Diploma in Information Technology", 3.3)

print("\n=== qualification helpers ===")

check("'Diploma in IT' reads as Diploma",
      qualification.from_text("Diploma in Information Technology") == "diploma")
check("'Bachelor of Computer Science' reads as Degree",
      qualification.from_text("Bachelor of Computer Science") == "degree")
check("'Degree in Software Engineering' reads as Degree",
      qualification.from_text("Degree in Software Engineering") == "degree")
check("an unstated qualification stays None",
      qualification.from_text("SPM") is None)
check("a degree outranks a diploma in one profile",
      qualification.from_education([
          {"qualification": "Diploma in IT", "qualification_level": "diploma"},
          {"qualification": "Bachelor of IT", "qualification_level": "degree"},
      ]) == "degree")

table = {
    ("degree", "degree"): True, ("degree", "diploma"): False,
    ("diploma", "degree"): False, ("diploma", "diploma"): True,
    ("both", "degree"): True, ("both", "diploma"): True,
}
wrong = [pair for pair, expected in table.items()
         if qualification.eligible(pair[0], pair[1]) != expected]
check("eligibility matches the Degree/Diploma/Both table", not wrong, wrong)

print("\n=== qualification from the profile ===")

before = qualification.of_student(DIPLOMA_STUDENT, "Diploma in Information Technology")
check("a Diploma programme with no education record is read as Diploma",
      before["level"] == "diploma" and before["source"] == "programme", before)

degree_user, degree_student = make_student(
    "audit.degree2@li-match.test", "Audit Degree Two", "AU-DEG-002",
    "Software Engineering", 3.5)
degree_before = qualification.of_student(degree_student, "Software Engineering")
check("a Degree programme with no education record falls back to Degree",
      degree_before["level"] == "degree" and degree_before["source"] == "default", degree_before)

diploma_client = client_for(DIPLOMA_USER)
page = diploma_client.get("/student/profile").get_data(as_text=True)
posted = diploma_client.post(
    "/student/profile/education/add",
    data={
        "csrf_token": token_of(page),
        "institution": "Politeknik Melaka",
        "qualification": "Diploma in Information Technology",
        "qualification_level": "diploma",
        "field_of_study": "Information Technology",
        "start_date": "2023-07-01",
        "end_date": "2026-06-30",
        "description": "audit fixture",
    },
    follow_redirects=False,
)

education = query(
    "SELECT education_id, qualification_level::text AS level FROM student_education"
    " WHERE student_id=%s AND institution='Politeknik Melaka'",
    (DIPLOMA_STUDENT,), one=True,
)
check("education form saves the level", education is not None and education["level"] == "diploma",
      (posted.status_code, dict(education) if education else None))

after = qualification.of_student(DIPLOMA_STUDENT, "Diploma in Information Technology")
check("the level now comes from the education record",
      after["level"] == "diploma" and after["source"] == "education", after)

dashboard = diploma_client.get("/module3/").get_data(as_text=True)
check("dashboard shows the qualification from that record",
      "Qualification: <b>Diploma</b>" in dashboard and "Politeknik Melaka" in dashboard)

if education:
    page = diploma_client.get("/student/profile").get_data(as_text=True)
    diploma_client.post(
        "/student/profile/education/%d/level" % education["education_id"],
        data={"csrf_token": token_of(page), "qualification_level": "degree"},
        follow_redirects=False,
    )
    changed = query(
        "SELECT qualification_level::text AS level FROM student_education WHERE education_id=%s",
        (education["education_id"],), one=True,
    )
    check("the level can be changed on its own", changed["level"] == "degree", dict(changed))
    check("the dashboard follows the change",
          "Qualification: <b>Degree</b>" in
          diploma_client.get("/module3/").get_data(as_text=True))

print("\n=== an admin registers a Diploma student ===")

admin = client_for(ADMIN_USER)
form = admin.get("/admin/accounts/new?role=student").get_data(as_text=True)
check("the account form lists diploma programmes",
      "Diploma in Information Technology" in form)

created = admin.post(
    "/admin/accounts/new?role=student",
    data={
        "csrf_token": token_of(form),
        "email": NEW_EMAIL,
        "full_name": "Audit New Diploma",
        "phone": "0123456789",
        "password": "Test@12345",
        "matric_no": NEW_MATRIC,
        "programme": "Diploma in Information Technology",
        "cgpa": "3.10",
        "committee_id": "",
    },
    follow_redirects=False,
)

row = query(
    """SELECT u.user_id, s.student_id, s.programme FROM users u
       JOIN student s ON s.user_id=u.user_id WHERE u.email=%s""",
    (NEW_EMAIL,), one=True,
)
check("the Diploma student account is created",
      row is not None and row["programme"] == "Diploma in Information Technology",
      (created.status_code, dict(row) if row else None))

if row:
    level = qualification.of_student(row["student_id"], row["programme"])
    check("the new account is recognised as a Diploma student", level["level"] == "diploma", level)

print("\n=== cleanup ===")

with connection() as conn, conn.cursor() as cur:
    student_ids = [DIPLOMA_STUDENT, degree_student] + ([row["student_id"]] if row else [])
    user_ids = [DIPLOMA_USER, degree_user] + ([row["user_id"]] if row else [])

    for table in ("student_education", "student_experience", "student_project",
                  "student_certification", "student_skill", "student_cv",
                  "li_preference"):
        cur.execute("DELETE FROM %s WHERE student_id = ANY(%%s)" % table, (student_ids,))

    cur.execute("DELETE FROM student WHERE student_id = ANY(%s)", (student_ids,))
    cur.execute("DELETE FROM notification WHERE user_id = ANY(%s)", (user_ids,))
    cur.execute("DELETE FROM user_profile WHERE user_id = ANY(%s)", (user_ids,))
    cur.execute("DELETE FROM users WHERE user_id = ANY(%s)", (user_ids,))

left_users = query("SELECT count(*) AS n FROM users WHERE email LIKE %s",
                   ("audit.%@li-match.test",), one=True)["n"]
left_education = query(
    "SELECT count(*) AS n FROM student_education WHERE institution='Politeknik Melaka'",
    one=True,
)["n"]

check("the temporary accounts are removed", left_users == 0, left_users)
check("the temporary education row is removed", left_education == 0, left_education)

print("\n=== result ===")
print("PASSED", len(PASSED), "FAILED", len(FAILED))
for name in FAILED:
    print("  failed:", name)
sys.exit(1 if FAILED else 0)
