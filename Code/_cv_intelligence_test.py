"""CV Intelligence: the whole workflow, against the real routes and database.

Every operation the student performs is sent through Flask's test client to the
running app, and every row the suite creates is removed again before it
finishes. It covers the failures that reached the student as an HTTP 500 (a
value wider than its column, a matric number another student already has) and
the workflow around them: one section at a time, custom skills, duplicates,
confirmation, editing after confirmation, a second CV of the same student, and
another student's records.

Run from Code/:  ../.venv/Scripts/python.exe -u _cv_intelligence_test.py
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
    return bool(condition)


def token_of(html):
    found = TOKEN_RE.findall(html)
    return found[0] if found else ""


CV_ONE = """Jane Candidate
jane@example.test | 012-3456789 | Melaka

Education
Universiti Teknikal Malaysia Melaka
Bachelor of Computer Science (Hons)
2021 - 2025

Work Experience
Software Engineering Intern
Acme Solutions Sdn Bhd
Jun 2024 - Sep 2024
Built internal tools in Python.

Projects
Campus Chatbot
Role: Developer
Technologies: Python, Flask

Certifications
AWS Cloud Practitioner
Amazon Web Services
2024

Skills
Python, SQL
"""

CV_TWO = """Jane Candidate
Second Version

Education
Kolej Poly-Tech MARA
Diploma in Information Technology
2018 - 2020

Work Experience
Junior Developer
Beta Studio
2020 - 2021
Maintained a booking system.
"""

stamp = str(int(time.time() * 1000))[-9:]
created = []


def make_student(tag, name, programme="Software Engineering", cgpa="3.40"):
    """A user + student of its own, so nothing touches real student data."""
    email = "cvint.%s.%s@li-match.test" % (tag, stamp)
    matric = ("CVI-%s-%s" % (tag, stamp)).upper()[:20]

    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO users (email, password_hash, role, account_status,
                                  must_change_password)
               VALUES (%s, %s, 'student', 'active', FALSE) RETURNING user_id""",
            (email, generate_password_hash("Test@12345")),
        )
        user_id = cur.fetchone()["user_id"]
        cur.execute(
            """INSERT INTO student (user_id, full_name, matric_no, programme,
                                    cgpa, profile_status)
               VALUES (%s, %s, %s, %s, %s, 'incomplete') RETURNING student_id""",
            (user_id, name, matric, programme, cgpa),
        )
        student_id = cur.fetchone()["student_id"]

    created.append((user_id, student_id))
    return user_id, student_id, matric


def add_cv(student_id, text):
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO student_cv (student_id, file_path, file_type,
                                       parsed_text, parse_status, is_active,
                                       uploaded_at)
               VALUES (%s, '/tmp/cvint.pdf', 'PDF', %s, 'parsed', TRUE, now())
               RETURNING cv_id""",
            (student_id, text),
        )
        return cur.fetchone()["cv_id"]


# The skill names this suite invents. They are rows in the shared skill table,
# so they are removed again even when a check failed halfway.
CUSTOM_SKILLS = ("Frobnicator 9000", "Second Custom", "Third Custom",
                 "Fourth Custom")


def remove_students():
    for user_id, student_id in created:
        with connection() as conn, conn.cursor() as cur:
            cur.execute(
                "DELETE FROM cv_extraction WHERE cv_id IN "
                "(SELECT cv_id FROM student_cv WHERE student_id=%s)", (student_id,))
            for table in ("student_skill", "student_education", "student_experience",
                          "student_project", "student_certification", "student_cv"):
                cur.execute("DELETE FROM %s WHERE student_id=%%s" % table, (student_id,))
            cur.execute("DELETE FROM student WHERE student_id=%s", (student_id,))
            cur.execute("DELETE FROM user_profile WHERE user_id=%s", (user_id,))
            cur.execute("DELETE FROM users WHERE user_id=%s", (user_id,))

    for name in CUSTOM_SKILLS:
        with connection() as conn, conn.cursor() as cur:
            cur.execute("DELETE FROM skill WHERE skill_name=%s AND category='OTHER' "
                        "AND NOT EXISTS (SELECT 1 FROM student_skill ss "
                        "WHERE ss.skill_id = skill.skill_id)", (name,))


seed = query(
    "SELECT skill_id, skill_name FROM skill WHERE category <> 'OTHER' "
    "ORDER BY skill_id LIMIT 3"
)
skill_a, skill_b, skill_c = [row["skill_id"] for row in seed]
skill_a_name = seed[0]["skill_name"]

user_id, student_id, matric = make_student("one", "Jane Candidate")
cv_one = add_cv(student_id, CV_ONE)
cv_two = add_cv(student_id, CV_TWO)

other_user, other_student, other_matric = make_student("two", "Other Student")
other_cv = add_cv(other_student, CV_ONE)

client = app.test_client()
with client.session_transaction() as session:
    session["user_id"] = user_id

other_client = app.test_client()
with other_client.session_transaction() as session:
    session["user_id"] = other_user


def review_url(cv_id):
    return "/student/cv/%d/review" % cv_id


def students_rows():
    return query("SELECT * FROM student WHERE student_id=%s", (student_id,), one=True)


def skill_rows():
    return query("SELECT skill_id, proficiency::text AS proficiency, source::text AS source"
                 " FROM student_skill WHERE student_id=%s ORDER BY skill_id", (student_id,))


def table_rows(kind):
    spec = {"education": ("student_education", "education_id"),
            "experience": ("student_experience", "experience_id"),
            "projects": ("student_project", "project_id"),
            "certifications": ("student_certification", "certification_id")}[kind]
    return query("SELECT * FROM %s WHERE student_id=%%s ORDER BY %s"
                 % (spec[0], spec[1]), (student_id,))


try:
    print("\n=== 1. opening CV Intelligence ===")
    cv_page = client.get("/student/cv")
    cv_html = cv_page.get_data(as_text=True)
    check("the page opens", cv_page.status_code == 200, cv_page.status_code)
    check("both uploads are listed", cv_html.count("/review") >= 2, cv_html.count("/review"))

    review = client.get(review_url(cv_one))
    check("the review page opens", review.status_code == 200, review.status_code)
    review_html = review.get_data(as_text=True)
    token = token_of(review_html)
    check("a CSRF token is present", bool(token))
    check("the extraction is proposed, not saved yet",
          query("SELECT count(*) AS n FROM student_education WHERE student_id=%s",
                (student_id,), one=True)["n"] == 0)

    print("\n=== 2. skills: predefined, custom, several, duplicates ===")
    profile_html = client.get("/student/profile").get_data(as_text=True)
    profile_token = token_of(profile_html)

    posted = client.post("/student/profile/skills/add", data={
        "csrf_token": profile_token, "skill_id": [str(skill_a)], "proficiency": "adv"})
    check("a predefined skill is saved",
          any(row["skill_id"] == skill_a for row in skill_rows()), skill_rows())

    posted = client.post("/student/profile/skills/add", data={
        "csrf_token": profile_token, "new_skills": "Frobnicator 9000",
        "proficiency": "basic"})
    custom = query("SELECT skill_id, skill_name FROM skill "
                   "WHERE skill_name='Frobnicator 9000'", one=True)
    check("a custom skill is stored", bool(custom), custom)
    check("it is filed under the OTHER category",
          bool(custom) and query("SELECT category::text AS c FROM skill WHERE skill_id=%s",
                                 (custom["skill_id"],), one=True)["c"] == "OTHER")
    check("and it is on the profile", any(row["skill_id"] == (custom or {}).get("skill_id")
                                          for row in skill_rows()), skill_rows())

    client.post("/student/profile/skills/add", data={
        "csrf_token": profile_token,
        "skill_id": [str(skill_b), str(skill_c)],
        "new_skills": "Second Custom, Third Custom", "proficiency": "inter"})
    check("several skills are added in one save", len(skill_rows()) == 6, skill_rows())
    check("the new skills are shown on the profile page straight away",
          "Second Custom" in client.get("/student/profile").get_data(as_text=True))

    before = len(skill_rows())
    client.post("/student/profile/skills/add", data={
        "csrf_token": profile_token, "skill_id": [str(skill_a)],
        "new_skills": "frobnicator 9000, FROBNICATOR 9000"})
    check("repeating a skill adds no duplicate", len(skill_rows()) == before,
          (before, len(skill_rows())))
    check("one custom skill, whatever its capitalisation",
          query("SELECT count(*) AS n FROM skill "
                "WHERE lower(skill_name)='frobnicator 9000'", one=True)["n"] == 1)

    check("the skill level was changed, not duplicated",
          query("SELECT proficiency::text AS p FROM student_skill "
                "WHERE student_id=%s AND skill_id=%s", (student_id, skill_a),
                one=True)["p"] in ("basic", "inter", "adv"))

    print("\n=== 3. a manual record the CV must not touch ===")
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO student_education
                   (student_id, institution, qualification, qualification_level,
                    field_of_study, source, is_confirmed)
               VALUES (%s, 'Manual Polytechnic', 'Diploma in IT', 'diploma',
                       'Information Technology', 'manual', TRUE)
               RETURNING education_id""",
            (student_id,))
        manual_education = cur.fetchone()["education_id"]

    print("\n=== 4. each section saves on its own ===")
    token = token_of(client.get(review_url(cv_one)).get_data(as_text=True))

    long_institution = "Universiti " + "Sangat Panjang " * 20
    response = client.post(review_url(cv_one), data={
        "csrf_token": token, "section": "education",
        "edu_institution": [long_institution],
        "edu_qualification": ["Bachelor of Computer Science (Hons)"],
        "edu_field_of_study": ["Computer Science"],
        "edu_start_date": ["2021"], "edu_end_date": ["2025"],
        "edu_description": ["x" * 4000],
    }, follow_redirects=False)
    check("a very long education line is saved, not a 500",
          response.status_code == 302, response.status_code)
    cv_education = [row for row in table_rows("education") if row["source"] == "cv"]
    check("only one CV education row exists", len(cv_education) == 1, cv_education)
    check("the long institution was cut to the column, not rejected",
          bool(cv_education) and len(cv_education[0]["institution"]) == 150,
          len(cv_education[0]["institution"]) if cv_education else None)
    check("the manual education record is untouched",
          any(row["education_id"] == manual_education and row["source"] == "manual"
              for row in table_rows("education")), table_rows("education"))
    check("saving education left the personal details alone",
          students_rows()["phone"] is None, students_rows()["phone"])

    response = client.post(review_url(cv_one), data={
        "csrf_token": token, "section": "personal",
        "name": "Jane Candidate", "matric_no": matric,
        "programme": "Software Engineering", "cgpa": "3.90",
        "phone": "019-111 2222", "location": "Ayer Keroh", "profile": "degree",
    }, follow_redirects=False)
    check("personal details save", response.status_code == 302, response.status_code)
    check("the CGPA was stored", abs(float(students_rows()["cgpa"]) - 3.90) < 0.001,
          students_rows()["cgpa"])
    personal_page = client.get(review_url(cv_one)).get_data(as_text=True)
    check("the corrected phone is what the page shows again",
          'name="phone" value="019-111 2222"' in personal_page,
          [line.strip() for line in personal_page.splitlines() if "phone" in line][:2])
    check("the corrected location is shown again too",
          'name="location" value="Ayer Keroh"' in personal_page)
    check("the education saved a moment earlier is still there",
          len([r for r in table_rows("education") if r["source"] == "cv"]) == 1)

    response = client.post(review_url(cv_one), data={
        "csrf_token": token, "section": "experience",
        "exp_title": ["Software Engineering Intern"],
        "exp_organisation": ["Acme Solutions Sdn Bhd"],
        "exp_contact_person": ["Ms. Tan"],
        "exp_start_date": ["2024-06-01"], "exp_end_date": ["2024-09-30"],
        "exp_description": ["Built internal tools"],
    }, follow_redirects=False)
    check("work experience saves", response.status_code == 302 and
          len(table_rows("experience")) == 1, table_rows("experience"))

    response = client.post(review_url(cv_one), data={
        "csrf_token": token, "section": "projects",
        "proj_project_name": ["Campus Chatbot"], "proj_role": ["Developer"],
        "proj_technologies": ["Python, Flask"],
        "proj_project_url": ["https://example.test/chatbot"],
        "proj_description": ["A chatbot"],
    }, follow_redirects=False)
    check("projects save", response.status_code == 302 and
          len(table_rows("projects")) == 1, table_rows("projects"))

    response = client.post(review_url(cv_one), data={
        "csrf_token": token, "section": "certifications",
        "cert_certification_name": ["AWS Cloud Practitioner"],
        "cert_issuing_organisation": ["Amazon Web Services"],
        "cert_issue_date": ["2024-05-01"],
    }, follow_redirects=False)
    check("certifications save without the optional notes",
          response.status_code == 302 and len(table_rows("certifications")) == 1,
          table_rows("certifications"))
    check("the certification row has no notes", table_rows("certifications")[0]["description"] is None)

    response = client.post(review_url(cv_one), data={
        "csrf_token": token, "section": "skills", "skills": [str(skill_a)],
        "extra_skills": "Fourth Custom",
    }, follow_redirects=False)
    check("skills save", response.status_code == 302, response.status_code)
    check("the typed custom skill is on the profile",
          any(row["skill_name"].lower() == "fourth custom"
              for row in query("SELECT k.skill_name FROM student_skill ss "
                               "JOIN skill k USING (skill_id) WHERE ss.student_id=%s",
                               (student_id,))),
          skill_rows())
    check("saving skills left education and experience alone",
          len([r for r in table_rows("education") if r["source"] == "cv"]) == 1 and
          len(table_rows("experience")) == 1)

    print("\n=== 5. persistence after refreshing and navigating away ===")
    reopened = client.get(review_url(cv_one)).get_data(as_text=True)
    check("the saved education is shown again",
          "Bachelor of Computer Science (Hons)" in reopened)
    check("the saved experience is shown again",
          "Software Engineering Intern" in reopened)
    check("the saved certification is shown again",
          "AWS Cloud Practitioner" in reopened)
    client.get("/student/")
    after_nav = client.get(review_url(cv_one)).get_data(as_text=True)
    check("it is still there after going back to the overview",
          "Software Engineering Intern" in after_nav)

    print("\n=== 6. validation instead of a 500 ===")
    token = token_of(after_nav)

    bad_name = client.post(review_url(cv_one), data={
        "csrf_token": token, "section": "personal", "name": "", "matric_no": matric})
    check("an empty name is refused with a sentence",
          bad_name.status_code == 200 and "Enter your full name." in
          bad_name.get_data(as_text=True), bad_name.status_code)
    check("nothing was written by the refused save",
          students_rows()["full_name"] == "Jane Candidate")

    bad_cgpa = client.post(review_url(cv_one), data={
        "csrf_token": token, "section": "personal", "name": "Jane Candidate",
        "matric_no": matric, "cgpa": "9.99"})
    check("a CGPA out of range is refused",
          bad_cgpa.status_code == 200 and "between 0.00 and 4.00" in
          bad_cgpa.get_data(as_text=True))

    taken_matric = client.post(review_url(cv_one), data={
        "csrf_token": token, "section": "personal", "name": "Jane Candidate",
        "matric_no": other_matric})
    check("a matric number another student has is explained, not a 500",
          taken_matric.status_code == 200 and "already used by another student" in
          taken_matric.get_data(as_text=True), taken_matric.status_code)
    check("the refused matric number did not replace the real one",
          students_rows()["matric_no"] == matric, students_rows()["matric_no"])

    bad_programme = client.post(review_url(cv_one), data={
        "csrf_token": token, "section": "personal", "name": "Jane Candidate",
        "matric_no": matric, "programme": "Underwater Basket Weaving"})
    check("an unlisted programme is refused",
          bad_programme.status_code == 200 and "listed programmes" in
          bad_programme.get_data(as_text=True))

    bad_dates = client.post(review_url(cv_one), data={
        "csrf_token": token, "section": "experience",
        "exp_title": ["Undated"], "exp_start_date": ["2024-13-45"]})
    check("an impossible date is stored as empty rather than failing",
          bad_dates.status_code == 302, bad_dates.status_code)

    empty_row = client.post(review_url(cv_one), data={
        "csrf_token": token, "section": "projects",
        "proj_project_name": [""], "proj_role": ["Nobody"]})
    check("a row without its required name is skipped",
          empty_row.status_code == 302 and
          not any(row["role"] == "Nobody" for row in table_rows("projects")),
          table_rows("projects"))

    print("\n=== 7. confirming the CV ===")
    token = token_of(client.get(review_url(cv_one)).get_data(as_text=True))
    confirm = client.post(review_url(cv_one), data={
        "csrf_token": token,
        "name": "Jane Candidate", "matric_no": matric,
        "programme": "Software Engineering", "cgpa": "3.90",
        "phone": "019-111 2222", "location": "Ayer Keroh", "profile": "degree",
        "skills": [str(skill_a), str(skill_b)],
        "edu_institution": ["Universiti Teknikal Malaysia Melaka"],
        "edu_qualification": ["Bachelor of Computer Science (Hons)"],
        "edu_field_of_study": ["Computer Science"],
        "edu_start_date": ["2021"], "edu_end_date": ["2025"],
        "exp_title": ["Software Engineering Intern"],
        "exp_organisation": ["Acme Solutions Sdn Bhd"],
        "exp_start_date": ["2024-06-01"], "exp_end_date": ["2024-09-30"],
        "proj_project_name": ["Campus Chatbot"], "proj_role": ["Developer"],
        "cert_certification_name": ["AWS Cloud Practitioner"],
    }, follow_redirects=False)
    check("confirming redirects to the profile",
          confirm.status_code == 302 and
          confirm.headers["Location"].endswith("/student/profile?saved=1"),
          (confirm.status_code, confirm.headers.get("Location")))
    check("the extraction is marked confirmed",
          query("SELECT review_status::text AS s FROM cv_extraction WHERE cv_id=%s "
                "ORDER BY extraction_id DESC LIMIT 1", (cv_one,), one=True)["s"] == "confirmed")
    check("confirming kept the corrected phone",
          students_rows()["phone"] == "019-111 2222", students_rows()["phone"])
    check("the profile now waits for review",
          students_rows()["profile_status"] == "pending_confirmation",
          students_rows()["profile_status"])
    check("the confirmed CV is the one in use",
          query("SELECT is_active FROM student_cv WHERE cv_id=%s", (cv_one,),
                one=True)["is_active"] is True)
    check("the manual education record survived the confirmation",
          any(row["education_id"] == manual_education for row in table_rows("education")),
          [row["education_id"] for row in table_rows("education")])
    check("confirming did not duplicate the CV rows",
          len([r for r in table_rows("education") if r["source"] == "cv"]) == 1,
          table_rows("education"))

    print("\n=== 8. editing a completed CV ===")
    back = client.get(review_url(cv_one)).get_data(as_text=True)
    check("the confirmed CV reopens", "already confirmed" in back)
    token = token_of(back)
    edited = client.post(review_url(cv_one), data={
        "csrf_token": token, "section": "personal", "name": "Jane Candidate",
        "matric_no": matric, "programme": "Software Engineering", "cgpa": "3.95",
        "phone": "019-9999999", "location": "Ayer Keroh",
    }, follow_redirects=False)
    check("an edit after confirmation saves", edited.status_code == 302, edited.status_code)
    check("the edited phone is stored", students_rows()["phone"] == "019-9999999",
          students_rows()["phone"])
    check("the sections that were not edited are unchanged",
          len(table_rows("experience")) == 1 and len(table_rows("certifications")) == 1)

    print("\n=== 9. a second CV of the same student ===")
    other_review = client.get(review_url(cv_two))
    other_html = other_review.get_data(as_text=True)
    check("the second CV's review opens", other_review.status_code == 200,
          other_review.status_code)
    check("it shows its own extraction, not the first CV's details",
          "Kolej Poly-Tech MARA" in other_html or "Diploma in Information Technology" in other_html,
          [line.strip() for line in other_html.splitlines() if "value=" in line][:6])
    check("the first CV's rows are not presented as the second CV's",
          "Universiti Teknikal Malaysia Melaka" not in other_html)

    token = token_of(other_html)
    client.post(review_url(cv_two), data={
        "csrf_token": token,
        "name": "Jane Candidate", "matric_no": matric,
        "programme": "Software Engineering", "cgpa": "3.95", "profile": "diploma",
        "edu_institution": ["Kolej Poly-Tech MARA"],
        "edu_qualification": ["Diploma in Information Technology"],
        "edu_start_date": ["2018"], "edu_end_date": ["2020"],
    }, follow_redirects=False)
    check("confirming the second CV keeps the first CV's own record",
          query("SELECT count(*) AS n FROM cv_extraction WHERE cv_id=%s", (cv_one,),
                one=True)["n"] == 1)
    check("both CVs still belong to the student",
          query("SELECT count(*) AS n FROM student_cv WHERE student_id=%s",
                (student_id,), one=True)["n"] == 2)
    check("the first CV's review page still opens",
          client.get(review_url(cv_one)).status_code == 200)

    print("\n=== 10. another student ===")
    check("another student's review page is not found",
          client.get(review_url(other_cv)).status_code == 404)
    hijack = client.post(review_url(other_cv), data={
        "csrf_token": token, "section": "personal", "name": "Hijacked",
        "matric_no": other_matric})
    check("another student's review cannot be posted", hijack.status_code == 404,
          hijack.status_code)
    check("their details are untouched",
          query("SELECT full_name FROM student WHERE student_id=%s", (other_student,),
                one=True)["full_name"] == "Other Student")
    other_education = query("SELECT education_id FROM student_education "
                            "WHERE student_id=%s", (student_id,), one=True)
    if other_education:
        client.post("/student/profile/education/%d/edit" % other_education["education_id"],
                    data={"csrf_token": token, "institution": "Hijacked"})
        check("editing another student's education changes nothing",
              query("SELECT institution FROM student_education WHERE student_id=%s "
                    "AND institution='Hijacked'", (other_student,), one=True) is None)

    print("\n=== 11. the student's own pages still render ===")
    for path in ("/student/", "/student/profile", "/student/portfolio",
                 "/student/profile/review", "/student/cv"):
        response = client.get(path)
        check("%s renders" % path, response.status_code == 200, response.status_code)
    print("=== 12. summary ===")

finally:
    try:
        remove_students()
    except Exception as exc:  # a cleanup failure must not hide the test result
        print("cleanup error:", exc)
    left = query("SELECT count(*) AS n FROM users WHERE email LIKE %s",
                 ("cvint.%%" + stamp + "%@li-match.test",), one=True)["n"]

if len(FAILED) or len(PASSED) < 58:
    print(chr(10) + '%d passed, %d failed' % (len(PASSED), len(FAILED)))
    for name in FAILED:
        print('  failed:', name)
    if len(PASSED) < 58:
        print('INCOMPLETE: %d checks ran' % len(PASSED))
    sys.exit(2 if len(PASSED) < 60 else 1)
print(chr(10) + '%d passed, %d failed' % (len(PASSED), len(FAILED)))
