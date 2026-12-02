"""Student journey tests: profile confirmation, application closing, CV parsing.

Covers the rules added in this round:
  * a confirmed profile is invalidated by any later edit;
  * confirmation is refused while required details are missing;
  * an accepted offer closes new applications, a pending one does not;
  * a second accepted offer is still refused;
  * education/experience/project lines that hold a whole record are split;
  * the programme shown on the profile is the stored one;
  * the employer registration form is in Account / Security / Company order.

Run from Code/:  python _student_flow_test.py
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
import MODULE1
import MODULE3
from db import connection, query

app = application.app
app.config["TESTING"] = True

TOKEN_RE = re.compile(r'name="csrf_token" value="([^"]+)"')
PASSED, FAILED = [], []
stamp = str(int(time.time()))
created_users, created_vacancies, created_companies = [], [], []
employer_count = 0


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
            ("flow.%s.%s@li-match.test" % (label, stamp), generate_password_hash("Test@12345")),
        )
        user_id = cur.fetchone()["user_id"]
        cur.execute(
            """INSERT INTO student (user_id, full_name, matric_no, programme, cgpa,
                                    phone, profile_status)
               VALUES (%s, %s, %s, %s, 3.20, '012-3456789', 'incomplete')
               RETURNING student_id""",
            (user_id, "Flow %s Student" % label, "FL-%s-%s" % (label.upper(), stamp[-5:]),
             programme),
        )
        student_id = cur.fetchone()["student_id"]
        cur.execute(
            """INSERT INTO student_cv (student_id, file_path, file_type, parsed_text,
                                       parse_status, is_active, uploaded_at)
               VALUES (%s, '/tmp/flow.pdf', 'PDF', %s, 'parsed', TRUE, now())
               RETURNING cv_id""",
            (student_id, "Flow Student\nCGPA 3.20\nSkills: Python, SQL\n"
                         "Education\nDiploma in Information Technology, Manual College, 2021 - 2024\n"),
        )
        cv_id = cur.fetchone()["cv_id"]
        cur.execute(
            """INSERT INTO student_education
                   (student_id, institution, qualification, qualification_level,
                    field_of_study, start_date, end_date, description, source, is_confirmed)
               VALUES (%s, 'Manual College', 'Diploma in Information Technology',
                       'diploma', 'Information Technology', '2021-01-01',
                       '2024-01-01', 'Entered by hand', 'manual', TRUE)
               RETURNING education_id""",
            (student_id,),
        )
        education_id = cur.fetchone()["education_id"]
        skill_ids = [r["skill_id"] for r in
                     query("SELECT skill_id FROM skill ORDER BY skill_id LIMIT %s" % int(skills))]
        for skill_id in skill_ids:
            cur.execute(
                """INSERT INTO student_skill (student_id, skill_id, proficiency,
                                              source, is_confirmed)
                   VALUES (%s, %s, 'inter', 'manual', TRUE)""",
                (student_id, skill_id),
            )
    created_users.append(user_id)
    return {"user_id": user_id, "student_id": student_id, "cv_id": cv_id,
            "education_id": education_id, "skills": skill_ids}


def make_employer_and_vacancy(title):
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
                       4, 800, 3, 'published', now(), 'diploma')
               RETURNING vacancy_id""",
            (company_id, title),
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
            (student["student_id"], vacancy["vacancy_id"], student["cv_id"], status),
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
    # ---------------------------------------------------------------- parsing
    parsed = MODULE1.extract_cv(
        "Ali bin Ahmad\nCGPA 3.40\nSkills: Python, SQL\n"
        "Education\nDiploma in Information Technology, Manual College, 2021 - 2024\n"
        "Experience\nIntern, Example Sdn Bhd, 2023 - 2024\n"
        "Projects\nFinal Year Project, Flask and PostgreSQL, 2024\n"
    )
    edu = parsed["education"][0]
    check("a one-line education record keeps its institution",
          edu["institution"] == "Manual College", edu)
    check("a one-line education record keeps its qualification",
          edu["qualification"] == "Diploma in Information Technology", edu)
    exp = parsed["experience"][0]
    check("a dated experience line splits title and employer",
          (exp["title"], exp["organisation"]) == ("Intern", "Example Sdn Bhd"), exp)
    check("a project name stops before its stack",
          parsed["projects"][0]["project_name"] == "Final Year Project",
          parsed["projects"][0])

    # ------------------------------------------------------- profile + confirm
    alice = make_student("alice")
    client = app.test_client()
    with client.session_transaction() as session:
        session["user_id"] = alice["user_id"]

    page = client.get("/student/profile").get_data(as_text=True)
    check("the stored programme is the selected option",
          'value="Software Engineering" selected' in page,
          [line for line in page.splitlines() if "Software Engineering" in line][:3])

    review = client.get("/student/profile/review")
    review_html = review.get_data(as_text=True)
    check("the review page opens", review.status_code == 200, review.status_code)
    check("it offers the confirmation action",
          "Confirm my profile is accurate" in review_html)
    if MODULE1.spacy_nlp() is not None:
        check("the spaCy warning is gone when the model is installed",
              "spaCy model is not installed" not in review_html)
    check("it labels data that was entered by hand",
          "entered by hand" in review_html)
    check("it lists the education record",
          "Manual College" in review_html)

    # Saving the CV's education section must not duplicate the record the
    # student already typed by hand.
    cv_page = client.get("/student/cv/%d/review" % alice["cv_id"])
    cv_token = token_of(cv_page.get_data(as_text=True))
    client.post("/student/cv/%d/review" % alice["cv_id"], data={
        "csrf_token": cv_token, "section": "education",
        "edu_institution": "Manual College",
        "edu_qualification": "Diploma in Information Technology",
        "edu_field_of_study": "Information Technology",
        "edu_start_date": "2021", "edu_end_date": "2024",
        "edu_description": "Entered by hand",
    })
    same = query("SELECT count(*) AS n FROM student_education WHERE student_id=%s "
                 "AND institution='Manual College'", (alice["student_id"],), one=True)["n"]
    check("a CV record identical to a manual one is not added twice", same == 1, same)

    token = token_of(review_html)
    resp = client.post("/student/profile/confirm", data={"csrf_token": token})
    row = query("SELECT profile_status, profile_confirmed_at FROM student "
                "WHERE student_id=%s", (alice["student_id"],), one=True)
    check("confirming sets the confirmed status", row["profile_status"] == "confirmed", row)
    check("confirming records the time", row["profile_confirmed_at"] is not None, row)

    # Editing afterwards must put the profile back for review.
    profile_html = client.get("/student/profile").get_data(as_text=True)
    token = token_of(profile_html)
    resp = client.post(
        "/student/profile/education/%d/edit" % alice["education_id"],
        data={"csrf_token": token, "institution": "Manual College (corrected)",
              "qualification": "Diploma in Information Technology",
              "qualification_level": "diploma", "field_of_study": "Information Technology",
              "start_date": "2021", "end_date": "2024", "description": "Entered by hand"},
        follow_redirects=False,
    )
    edited = query("SELECT institution, source FROM student_education "
                   "WHERE education_id=%s", (alice["education_id"],), one=True)
    after = query("SELECT profile_status, profile_confirmed_at FROM student "
                  "WHERE student_id=%s", (alice["student_id"],), one=True)
    check("the edit redirects back to the profile", resp.status_code == 302, resp.status_code)
    check("the correction is stored", edited["institution"] == "Manual College (corrected)", edited)
    check("editing in place keeps the row's source", edited["source"] == "manual", edited)
    check("editing a confirmed profile sends it back for review",
          after["profile_status"] == "pending_confirmation", after)
    check("the old confirmation time is cleared", after["profile_confirmed_at"] is None, after)

    # ------------------------------------------------------------ missing data
    bob = make_student("bob", skills=0)
    bob_client = app.test_client()
    with bob_client.session_transaction() as session:
        session["user_id"] = bob["user_id"]
    bob_review = bob_client.get("/student/profile/review")
    bob_html = bob_review.get_data(as_text=True)
    check("a profile without skills says what is missing",
          "at least one skill" in bob_html)
    bob_client.post("/student/profile/confirm", data={"csrf_token": token_of(bob_html)})
    bob_row = query("SELECT profile_status FROM student WHERE student_id=%s",
                    (bob["student_id"],), one=True)
    check("an incomplete profile cannot be confirmed",
          bob_row["profile_status"] == "incomplete", bob_row)

    # ------------------------------------------------- applications and offers
    carol = make_student("carol")
    first = make_employer_and_vacancy("Flow Vacancy One")
    second = make_employer_and_vacancy("Flow Vacancy Two")
    third = make_employer_and_vacancy("Flow Vacancy Three")

    carol_client = app.test_client()
    with carol_client.session_transaction() as session:
        session["user_id"] = carol["user_id"]

    page = carol_client.get("/module3/vacancies/%d" % first["vacancy_id"])
    token = token_of(page.get_data(as_text=True))

    # A pending offer must not stop a new application.
    pending_app = make_application(carol, first, status="offered", offer="pending")
    resp = carol_client.post("/module3/vacancies/%d/apply" % second["vacancy_id"],
                             data={"csrf_token": token, "cv_id": carol["cv_id"]})
    applied = query("SELECT application_id FROM application WHERE student_id=%s "
                    "AND vacancy_id=%s", (carol["student_id"], second["vacancy_id"]),
                    one=True)
    check("a pending offer does not block a new application",
          resp.status_code == 302 and applied, (resp.status_code, applied))

    # Accepting it is a confirmed placement and closes new applications.
    app_page = carol_client.get("/module3/applications/%d" % pending_app)
    token = token_of(app_page.get_data(as_text=True))
    carol_client.post("/module3/applications/%d/offer" % pending_app,
                      data={"csrf_token": token, "response": "accept"})
    accepted = query("SELECT offer_status FROM offer WHERE application_id=%s",
                     (pending_app,), one=True)
    check("the offer is accepted", accepted["offer_status"] == "accepted", accepted)

    token = token_of(carol_client.get("/module3/vacancies/%d" % third["vacancy_id"]).get_data(as_text=True))
    resp = carol_client.post("/module3/vacancies/%d/apply" % third["vacancy_id"],
                             data={"csrf_token": token, "cv_id": carol["cv_id"]},
                             follow_redirects=True)
    blocked = query("SELECT application_id FROM application WHERE student_id=%s "
                    "AND vacancy_id=%s", (carol["student_id"], third["vacancy_id"]),
                    one=True)
    check("an accepted offer blocks a new application", blocked is None, blocked)
    check("the student is told why", "new applications are closed" in
          resp.get_data(as_text=True))

    vacancy_html = carol_client.get("/module3/vacancies/%d" % third["vacancy_id"]).get_data(as_text=True)
    check("the vacancy page explains the closure",
          "new applications are closed" in vacancy_html)
    list_html = carol_client.get("/module3/vacancies").get_data(as_text=True)
    check("the vacancy list says the student is placed",
          "already accepted the offer" in list_html)

    # A second acceptance is refused, even with a second pending offer.
    second_app = applied["application_id"]
    with connection() as conn, conn.cursor() as cur:
        cur.execute("UPDATE application SET status='offered' WHERE application_id=%s",
                    (second_app,))
        cur.execute("""INSERT INTO offer (application_id, start_date, end_date,
                                          allowance, expiry_date, offer_status)
                       VALUES (%s, '2027-02-01', '2027-05-31', 900, '2027-12-31', 'pending')""",
                    (second_app,))
    token = token_of(carol_client.get("/module3/applications/%d" % second_app).get_data(as_text=True))
    carol_client.post("/module3/applications/%d/offer" % second_app,
                      data={"csrf_token": token, "response": "accept"})
    accepted_count = query(
        """SELECT count(*) AS n FROM offer o JOIN application a USING (application_id)
           WHERE a.student_id=%s AND o.offer_status='accepted'""",
        (carol["student_id"],), one=True)["n"]
    second_state = query("SELECT offer_status FROM offer WHERE application_id=%s",
                         (second_app,), one=True)
    check("only one offer can be accepted", accepted_count == 1, accepted_count)
    check("the second offer stays pending", second_state["offer_status"] == "pending",
          second_state)

    # ----------------------------------------------------- registration layout
    guest = app.test_client()
    reg = guest.get("/register/employer")
    reg_html = reg.get_data(as_text=True)
    check("the employer registration page opens", reg.status_code == 200, reg.status_code)
    positions = [reg_html.find(text) for text in
                 ("1. Your account", "2. Security", "3. Your company")]
    check("account, security and company come in that order",
          all(pos > 0 for pos in positions) and positions == sorted(positions), positions)
    check("the password rules are below the two password fields",
          reg_html.find('id="password"') < reg_html.find("Your password must:"),
          (reg_html.find('id="password"'), reg_html.find("Your password must:")))
    check("each password field has a show control",
          reg_html.count("pw-toggle") >= 2, reg_html.count("pw-toggle"))
    check("a clean registration page shows no error",
          reg_html.count('role="alert"') == 0, reg_html.count('role="alert"'))
    rejected = guest.post("/register/employer",
                          data={"csrf_token": token_of(reg_html)})
    rejected_html = rejected.get_data(as_text=True)
    check("a rejected registration shows the message exactly once",
          rejected_html.count('role="alert"') == 1,
          rejected_html.count('role="alert"'))
finally:
    cleanup()
    print("cleanup: test rows removed")

print("\n%d passed, %d failed" % (len(PASSED), len(FAILED)))
sys.exit(1 if FAILED else 0)
