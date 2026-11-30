"""Checks for the logout fix, the student dashboard and Diploma/Degree gating.

Everything it creates (three vacancies, two CV pointers, the applications it
submits) is removed again at the end, and the cleanup is verified.
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from dotenv import load_dotenv

load_dotenv()

import app as application
import qualification
import skillmatch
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


EMPLOYER_USER = 1
ADMIN_USER = 22

created = {"vacancies": [], "applications": [], "cvs": [], "students": [], "users": []}


def make_student(email, name, matric, programme, cgpa):
    """A throw-away student account, removed again in cleanup()."""
    from werkzeug.security import generate_password_hash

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

    created["users"].append(user_id)
    created["students"].append(student_id)
    return user_id, student_id


DEGREE_USER, DEGREE_STUDENT = make_student(
    "audit.degree@li-match.test", "Audit Degree Student", "AU-DEG-001", "Software Engineering", 3.5)
DIPLOMA_USER, DIPLOMA_STUDENT = make_student(
    "audit.diploma@li-match.test", "Audit Diploma Student", "AU-DIP-001",
    "Diploma in Information Technology", 3.3)


def make_vacancy(title, level):
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO vacancy (company_id, title, description, programme, min_cgpa,
                                    location, duration_months, start_date, end_date,
                                    allowance, quota, eligible_qualification, status, published_at)
               VALUES (1, %s, 'audit fixture', NULL, NULL, 'Melaka', 3,
                       current_date, current_date + 90, 500, 1,
                       %s::vacancy_qualification_t, 'published', now())
               RETURNING vacancy_id""",
            (title, level),
        )
        vid = cur.fetchone()["vacancy_id"]
    created["vacancies"].append(vid)
    return vid


def make_cv(student_id):
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO student_cv (student_id, file_path, file_type, parse_status,
                                       is_active, uploaded_at)
               VALUES (%s, 'cvs/audit-fixture.pdf', 'PDF', 'parsed', TRUE, now())
               RETURNING cv_id""",
            (student_id,),
        )
        cv_id = cur.fetchone()["cv_id"]
    created["cvs"].append(cv_id)
    return cv_id


def applications_for(student_id, vacancy_id):
    row = query(
        "SELECT count(*) AS n FROM application WHERE student_id=%s AND vacancy_id=%s",
        (student_id, vacancy_id), one=True,
    )
    return row["n"]


def cleanup():
    with connection() as conn, conn.cursor() as cur:
        if created["vacancies"]:
            cur.execute(
                "SELECT application_id FROM application WHERE vacancy_id = ANY(%s)",
                (created["vacancies"],),
            )
            application_ids = [r["application_id"] for r in cur.fetchall()]
        else:
            application_ids = []

        if application_ids:
            # placement hangs off offer_id, not application_id.
            cur.execute(
                "DELETE FROM placement WHERE offer_id IN"
                " (SELECT offer_id FROM offer WHERE application_id = ANY(%s))",
                (application_ids,),
            )
            for table in ("interview", "offer", "notification",
                          "match_result", "application_status_log"):
                cur.execute("DELETE FROM %s WHERE application_id = ANY(%%s)" % table,
                            (application_ids,))
            cur.execute("DELETE FROM application WHERE application_id = ANY(%s)",
                        (application_ids,))

        if created["vacancies"]:
            cur.execute("DELETE FROM match_config WHERE vacancy_id = ANY(%s)",
                        (created["vacancies"],))
            cur.execute("DELETE FROM vacancy_skill WHERE vacancy_id = ANY(%s)",
                        (created["vacancies"],))
            cur.execute("DELETE FROM vacancy WHERE vacancy_id = ANY(%s)",
                        (created["vacancies"],))

        if created["cvs"]:
            cur.execute("DELETE FROM cv_extraction WHERE cv_id = ANY(%s)", (created["cvs"],))
            cur.execute("DELETE FROM student_cv WHERE cv_id = ANY(%s)", (created["cvs"],))

        if created["students"]:
            for table in ("notification", "student_skill", "student_education",
                          "student_experience", "student_project",
                          "student_certification", "li_preference"):
                if table == "notification":
                    continue
                cur.execute("DELETE FROM %s WHERE student_id = ANY(%%s)" % table,
                            (created["students"],))
            cur.execute("DELETE FROM student WHERE student_id = ANY(%s)",
                        (created["students"],))

        if created["users"]:
            cur.execute("DELETE FROM notification WHERE user_id = ANY(%s)",
                        (created["users"],))
            cur.execute("DELETE FROM user_profile WHERE user_id = ANY(%s)",
                        (created["users"],))
            cur.execute("DELETE FROM users WHERE user_id = ANY(%s)", (created["users"],))


# =====================================================================
print("\n=== logout, all four roles ===")

committee_user = query(
    "SELECT user_id FROM committee WHERE committee_id=11", one=True
)["user_id"]

for role, user_id, home in (
    ("student", DEGREE_USER, "/module3/"),
    ("employer", EMPLOYER_USER, "/employer/"),
    ("admin", ADMIN_USER, "/admin/"),
    ("committee", committee_user, "/committee/"),
):
    client = client_for(user_id)
    page = client.get(home)
    token = token_of(page.get_data(as_text=True)) or token_of(client.get("/login").get_data(as_text=True))

    if not token:
        with client.session_transaction() as session:
            token = session.get("csrf_token") or ""

    response = client.post("/logout", data={"csrf_token": token})
    with client.session_transaction() as session:
        still_in = session.get("user_id")

    check("%s logout with a current token redirects to /login" % role,
          response.status_code == 302 and response.headers.get("Location", "").endswith("/login"),
          (response.status_code, response.headers.get("Location")))
    check("%s session is cleared" % role, not still_in, still_in)

print("\n=== logout from a page left open across a re-login ===")

client = client_for(DEGREE_USER)
html = client.get("/module3/").get_data(as_text=True)
old_token = token_of(html)
response = client.post("/module3/cvs", data={"csrf_token": old_token})  # touches the session
response = client.post("/logout", data={"csrf_token": "a-token-from-an-older-session"})
check("a stale token still signs the student out", response.status_code == 302,
      response.status_code)

print("\n=== logout is still not cross-site ===")

client = client_for(DEGREE_USER)
response = client.post("/logout", data={"csrf_token": "wrong"},
                       headers={"Origin": "https://evil.example"})
check("a cross-site logout POST is refused", response.status_code == 400, response.status_code)

print("\n=== CSRF is still required everywhere else ===")

client = client_for(DEGREE_USER)
response = client.post("/module3/notifications/read")
check("form POST without a token is refused", response.status_code == 400, response.status_code)
response = client.post("/module3/notifications/read", json={"x": 1},
                       headers={"Origin": "https://evil.example"})
check("JSON POST without a token is refused", response.status_code == 400, response.status_code)
page = client.get("/module3/notifications")
response = client.post("/module3/notifications/read",
                       data={"csrf_token": token_of(page.get_data(as_text=True))})
check("form POST with the page token is accepted", response.status_code == 302, response.status_code)

# =====================================================================
print("\n=== matching backend ===")

backend = skillmatch.backend()
print("  backend:", backend, "| sentence-transformers available:", skillmatch.model() is not None)
check("BGE embedding engine is active", backend == "embedding", backend)

# =====================================================================
print("\n=== database defaults ===")

row = query(
    """SELECT count(*) AS total,
              count(*) FILTER (WHERE eligible_qualification='degree') AS degree
       FROM vacancy WHERE deleted_at IS NULL""",
    one=True,
)
check("existing vacancies keep Degree-only eligibility",
      row["degree"] == row["total"], dict(row))

# =====================================================================
print("\n=== vacancy eligibility, created through the employer form ===")

temp_degree = make_vacancy("AUDIT Degree Only Intern", "degree")
temp_diploma = make_vacancy("AUDIT Diploma Only Intern", "diploma")
temp_both = make_vacancy("AUDIT Both Levels Intern", "both")

employer = client_for(EMPLOYER_USER)
form = employer.get("/employer/vacancies/new").get_data(as_text=True)
check("vacancy form offers Eligible qualification level",
      "Eligible qualification level" in form and "Diploma only" in form
      and "Both Degree and Diploma" in form)

edit = employer.get("/employer/vacancies/%d/edit" % temp_diploma).get_data(as_text=True)
check("edit form shows the stored level as selected",
      re.search(r'value="diploma"\s+selected', edit) is not None,
      edit[:0])

posted = employer.post(
    "/employer/vacancies/new",
    data={
        "csrf_token": token_of(form),
        "title": "AUDIT Form Diploma Intern",
        "description": "created by the audit, deleted afterwards",
        "programme": "",
        "location": "Melaka",
        "duration_months": "3",
        "start_date": "2027-01-04",
        "end_date": "2027-04-04",
        "allowance": "500",
        "quota": "1",
        "eligible_qualification": "diploma",
        "ranking": "skills|cgpa,experience|programme",
        "ranking_changed": "0",
        "action": "publish",
    },
    follow_redirects=False,
)
saved = query(
    "SELECT vacancy_id, eligible_qualification::text AS level FROM vacancy"
    " WHERE title='AUDIT Form Diploma Intern'", one=True,
)
if saved:
    created["vacancies"].append(saved["vacancy_id"])
check("employer can create a Diploma-only vacancy",
      saved is not None and saved["level"] == "diploma",
      (posted.status_code, dict(saved) if saved else None))

if saved:
    changed = employer.post(
        "/employer/vacancies/%d/edit" % saved["vacancy_id"],
        data={
            "csrf_token": token_of(employer.get("/employer/vacancies/%d/edit" % saved["vacancy_id"]).get_data(as_text=True)),
            "title": "AUDIT Form Diploma Intern",
            "description": "created by the audit, deleted afterwards",
            "programme": "",
            "location": "Melaka",
            "duration_months": "3",
            "start_date": "2027-01-04",
            "end_date": "2027-04-04",
            "allowance": "500",
            "quota": "1",
            "eligible_qualification": "both",
            "ranking": "skills|cgpa,experience|programme",
            "ranking_changed": "0",
            "action": "save",
        },
        follow_redirects=False,
    )
    after = query("SELECT eligible_qualification::text AS level FROM vacancy WHERE vacancy_id=%s",
                  (saved["vacancy_id"],), one=True)
    check("employer can change a vacancy's eligibility",
          after["level"] == "both", (changed.status_code, dict(after)))

# =====================================================================
print("\n=== student browsing is filtered in the query ===")

degree_client = client_for(DEGREE_USER)
diploma_client = client_for(DIPLOMA_USER)

degree_list = degree_client.get("/module3/vacancies").get_data(as_text=True)
diploma_list = diploma_client.get("/module3/vacancies").get_data(as_text=True)

check("Degree student sees Degree-only vacancies", "AUDIT Degree Only Intern" in degree_list)
check("Degree student sees Both vacancies", "AUDIT Both Levels Intern" in degree_list)
check("Degree student does not see Diploma-only vacancies",
      "AUDIT Diploma Only Intern" not in degree_list)
check("Diploma student sees Diploma-only vacancies", "AUDIT Diploma Only Intern" in diploma_list)
check("Diploma student sees Both vacancies", "AUDIT Both Levels Intern" in diploma_list)
check("Diploma student does not see Degree-only vacancies",
      "AUDIT Degree Only Intern" not in diploma_list)

degree_dash = degree_client.get("/module3/").get_data(as_text=True)
check("Degree dashboard labels the qualification",
      "Qualification: <b>Degree</b>" in degree_dash)
check("Diploma dashboard labels the qualification",
      "Qualification: <b>Diploma</b>" in diploma_client.get("/module3/").get_data(as_text=True))

# =====================================================================
print("\n=== the apply route checks qualification itself ===")

degree_cv = make_cv(DEGREE_STUDENT)
diploma_cv = make_cv(DIPLOMA_STUDENT)

page = degree_client.get("/module3/vacancies/%d" % temp_diploma).get_data(as_text=True)
check("direct URL to an ineligible vacancy explains why",
      "Diploma students only" in page and "Apply with this CV" not in page)

response = degree_client.post(
    "/module3/vacancies/%d/apply" % temp_diploma,
    data={"csrf_token": token_of(page), "cv_id": str(degree_cv)},
    follow_redirects=True,
)
check("Degree student cannot apply to a Diploma-only vacancy",
      applications_for(DEGREE_STUDENT, temp_diploma) == 0,
      applications_for(DEGREE_STUDENT, temp_diploma))
check("the refusal is a clear message",
      "Diploma students only" in response.get_data(as_text=True))

page = diploma_client.get("/module3/vacancies/%d" % temp_degree).get_data(as_text=True)
diploma_client.post(
    "/module3/vacancies/%d/apply" % temp_degree,
    data={"csrf_token": token_of(page), "cv_id": str(diploma_cv)},
    follow_redirects=True,
)
check("Diploma student cannot apply to a Degree-only vacancy",
      applications_for(DIPLOMA_STUDENT, temp_degree) == 0)

page = diploma_client.get("/module3/vacancies/%d" % temp_diploma).get_data(as_text=True)
diploma_client.post(
    "/module3/vacancies/%d/apply" % temp_diploma,
    data={"csrf_token": token_of(page), "cv_id": str(diploma_cv)},
    follow_redirects=True,
)
check("Diploma student can apply to a Diploma-only vacancy",
      applications_for(DIPLOMA_STUDENT, temp_diploma) == 1)

page = degree_client.get("/module3/vacancies/%d" % temp_both).get_data(as_text=True)
degree_client.post(
    "/module3/vacancies/%d/apply" % temp_both,
    data={"csrf_token": token_of(page), "cv_id": str(degree_cv)},
    follow_redirects=True,
)
check("Degree student can apply to a Both vacancy",
      applications_for(DEGREE_STUDENT, temp_both) == 1)

# =====================================================================
print("\n=== employer sees the applicant's level ===")

applicants = employer.get("/employer/vacancies/%d/applicants" % temp_both).get_data(as_text=True)
check("applicant list shows a Level column", "<th>Level</th>" in applicants)
check("applicant list labels the Degree applicant", ">Degree<" in applicants,
      applicants[applicants.find("<th>Level</th>"):][:400])

diploma_applicants = employer.get("/employer/vacancies/%d/applicants" % temp_diploma).get_data(as_text=True)
check("applicant list labels the Diploma applicant", ">Diploma<" in diploma_applicants)

application_id = query(
    "SELECT application_id FROM application WHERE vacancy_id=%s AND student_id=%s",
    (temp_diploma, DIPLOMA_STUDENT), one=True,
)["application_id"]
detail = employer.get("/employer/applications/%d" % application_id).get_data(as_text=True)
check("applicant detail shows the qualification", ">Diploma<" in detail)

# =====================================================================
print("\n=== the student dashboard ===")

dash = diploma_client.get("/module3/").get_data(as_text=True)

for label, needle in (
    ("profile completion", "Profile completion"),
    ("CV status", "CV status"),
    ("skills overview", "Skills identified"),
    ("education", "Qualification and education"),
    ("work experience", "Work experience"),
    ("recent applications", "Recent application activity"),
    ("recommendations", "Recommended for you"),
    ("quick actions", "Quick actions"),
):
    check("dashboard shows " + label, needle in dash)

check("dashboard uses the shared sidebar shell",
      'class="employer-shell"' in dash and "studentSidebar" in dash)
check("dashboard keeps a CSRF-protected sign out",
      'name="csrf_token"' in dash and "Sign out" in dash)

# =====================================================================
print("\n=== cleanup ===")

cleanup()

left_vacancies = query("SELECT count(*) AS n FROM vacancy WHERE title LIKE %s",
                       ("AUDIT %",), one=True)["n"]
left_cvs = query("SELECT count(*) AS n FROM student_cv WHERE file_path='cvs/audit-fixture.pdf'", one=True)["n"]
left_apps = query(
    "SELECT count(*) AS n FROM application WHERE student_id IN (%s, %s) AND vacancy_id IS NOT NULL",
    (DEGREE_STUDENT, DIPLOMA_STUDENT), one=True,
)["n"]

left_users = query("SELECT count(*) AS n FROM users WHERE email LIKE %s",
                   ("audit.%@li-match.test",), one=True)["n"]

check("temporary vacancies removed", left_vacancies == 0, left_vacancies)
check("temporary CV rows removed", left_cvs == 0, left_cvs)
check("no applications left behind by the audit", left_apps == 0, left_apps)
check("temporary student accounts removed", left_users == 0, left_users)

print("\n=== result ===")
print("PASSED", len(PASSED), "FAILED", len(FAILED))
for name in FAILED:
    print("  failed:", name)
sys.exit(1 if FAILED else 0)
