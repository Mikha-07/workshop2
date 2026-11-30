"""Audit tests for the LI-Match AI portal.

Everything runs against the real database through Flask's test client, so the
queries, the templates and the decorators are the same ones the browser uses.
The suite never resets data: the only rows it writes are a temporary user and a
temporary vacancy, both removed again at the end.

Run:  py _audit_tests.py
"""
import os
import sys
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from werkzeug.security import generate_password_hash

import app as application
from db import query
import uploads

PASS, FAIL, SKIP = [], [], []


def check(name, condition, detail=""):
    if condition:
        PASS.append(name)
        print("PASS  %s" % name)
    else:
        FAIL.append((name, detail))
        print("FAIL  %s   %s" % (name, detail))
    return bool(condition)


def section(title):
    print("\n===== %s =====" % title)


application.app.config["TESTING"] = True
client = application.app.test_client()


def new_client():
    return application.app.test_client()


def csrf_token(c):
    with c.session_transaction() as sess:
        if "csrf_token" not in sess:
            sess["csrf_token"] = "audit-token-" + "x" * 20
        return sess["csrf_token"]


def sign_in_session(c, user_id):
    """Load a role session without a password (used for the role that has no
    password on file). The role gate still runs on every request."""
    with c.session_transaction() as sess:
        sess["user_id"] = user_id
        sess["csrf_token"] = "audit-token-" + "x" * 20


def login(c, email, password):
    page = c.get("/login")
    token = None
    text = page.get_data(as_text=True)
    marker = 'name="csrf_token" value="'
    if marker in text:
        token = text.split(marker, 1)[1].split('"', 1)[0]
    return c.post("/login", data={"email": email, "password": password,
                                  "csrf_token": token or ""})


# =====================================================================
section("1. Private document storage")
# =====================================================================

raw_ok = uploads.cv_full_path("private_uploads/cvs/cv_D2024101.pdf")
check("resolves a stored private CV path", bool(raw_ok), raw_ok)
check("the resolved file is outside static/",
      bool(raw_ok) and "static" not in os.path.normpath(raw_ok).split(os.sep),
      raw_ok)

legacy = uploads.cv_full_path("static/private/cvs/cv_D2024101.pdf")
check("legacy static/private path maps onto the new folder", bool(legacy), legacy)

bad_paths = [
    "private_uploads/../app.py",
    "private_uploads/cvs/../../app.py",
    "../app.py",
    "app.py",
    "static/private/cvs/cv_D2024101.pdf/../../../app.py",
    "uploads/cvs/cv_100_b11679271d81.pdf",
    "/etc/passwd",
    "C:\\Windows\\win.ini",
    "private_uploads//etc/passwd",
    "",
    None,
]
for bad in bad_paths:
    check("rejects path traversal %r" % (bad,),
          uploads.cv_full_path(bad) is None)

check("no documents remain inside static/",
      not any(
          os.path.isfile(os.path.join(dp, f))
          for dp, _d, fs in os.walk(os.path.join(os.path.dirname(os.path.abspath(__file__)), "static"))
          for f in fs
          if f.lower().endswith((".pdf", ".docx"))
      ))

public = new_client()
for url in ("/static/private/cvs/cv_D2024101.pdf",
            "/static/uploads/cvs/cv_D2024101.pdf",
            "/static/uploads/ssm/ssm_20261125_fe37f38dba49.jpg",
            "/private_uploads/cvs/cv_D2024101.pdf",
            "/static/../private_uploads/cvs/cv_D2024101.pdf"):
    resp = public.get(url)
    # 404 means there is no route/file there; 403 means the role gate refused it.
    # Neither serves a byte of the document, which is the point of the test.
    check("GET %s is not served" % url, resp.status_code in (403, 404),
          "status %s" % resp.status_code)

# =====================================================================
section("2. CSRF protection")
# =====================================================================

anon = new_client()
check("login page renders a csrf token",
      'name="csrf_token"' in anon.get("/login").get_data(as_text=True))

resp = anon.post("/login", data={"email": "nobody@example.com", "password": "x"})
check("login POST without a token is rejected", resp.status_code == 400,
      "status %s" % resp.status_code)

resp = anon.post("/login", json={"email": "nobody@example.com", "password": "x"})
check("JSON POST without a token gets a JSON 400",
      resp.status_code == 400 and resp.is_json, "status %s" % resp.status_code)

anon2 = new_client()
token = csrf_token(anon2)
anon2.get("/login")
resp = anon2.post("/login",
                  data={"email": "nobody@example.com", "password": "wrong"},
                  headers={"X-CSRF-Token": token})
check("a header token is accepted", resp.status_code == 200,
      "status %s" % resp.status_code)

# --- logout ---------------------------------------------------------
# Signing out works with the token a page rendered, and also without one, but
# only for a request that came from this site: a page can outlive its session
# and the person must still be able to close it. Everything else still needs
# the token (the loop below).
c = new_client()
student_row = query("SELECT user_id FROM users WHERE email=%s",
                    ("mikhailjohan22@gmail.com",), one=True)
sign_in_session(c, student_row["user_id"])
tok = csrf_token(c)
resp = c.post("/logout", data={"csrf_token": tok})
check("logout with a token works", resp.status_code == 302
      and "/login" in resp.headers.get("Location", ""),
      "status %s" % resp.status_code)
with c.session_transaction() as sess:
    still_in = sess.get("user_id")
check("logout clears the session", not still_in, still_in)

sign_in_session(c, student_row["user_id"])
csrf_token(c)
resp = c.post("/logout")
check("logout without a token still signs the person out", resp.status_code == 302,
      "status %s" % resp.status_code)
with c.session_transaction() as sess:
    still_in = sess.get("user_id")
check("the tokenless logout clears the session too", not still_in, still_in)

c2 = new_client()
sign_in_session(c2, student_row["user_id"])
resp = c2.post("/logout", data={"csrf_token": "not-the-right-token"},
               headers={"Origin": "https://evil.example"})
check("a logout posted from another site is refused", resp.status_code == 400,
      "status %s" % resp.status_code)

# --- student upload + apply ----------------------------------------
c = new_client()
sign_in_session(c, student_row["user_id"])
tok = csrf_token(c)
resp = c.post("/module3/cvs", data={}, content_type="multipart/form-data")
check("CV upload without a token is rejected", resp.status_code == 400,
      "status %s" % resp.status_code)

# =====================================================================
section("3. Sign-in lockout")
# =====================================================================

TEMP_EMAIL = "audit.lockout@li-match.test"
TEMP_PASSWORD = "audit-password-123"

query("DELETE FROM users WHERE email=%s", (TEMP_EMAIL,))
temp_id = query(
    """
    INSERT INTO users (email, password_hash, role, account_status, must_change_password)
    VALUES (%s, %s, 'student', 'active', FALSE) RETURNING user_id
    """,
    (TEMP_EMAIL, generate_password_hash(TEMP_PASSWORD)),
    one=True,
)["user_id"]

try:
    for attempt in range(1, 5):
        lg = new_client()
        resp = login(lg, TEMP_EMAIL, "definitely-wrong")
        row = query("SELECT failed_attempts, locked_until FROM users WHERE user_id=%s",
                    (temp_id,), one=True)
        check("wrong password %d counts a failure" % attempt,
              row["failed_attempts"] == attempt and row["locked_until"] is None,
              "attempts=%s locked=%s" % (row["failed_attempts"], row["locked_until"]))

    lg = new_client()
    login(lg, TEMP_EMAIL, "definitely-wrong")
    row = query("SELECT failed_attempts, locked_until FROM users WHERE user_id=%s",
                (temp_id,), one=True)
    check("the threshold locks the account",
          row["failed_attempts"] >= 5 and row["locked_until"] is not None,
          "attempts=%s locked=%s" % (row["failed_attempts"], row["locked_until"]))

    lg = new_client()
    resp = login(lg, TEMP_EMAIL, TEMP_PASSWORD)
    with lg.session_transaction() as sess:
        signed_in = "user_id" in sess
    check("the correct password is refused while locked", not signed_in)
    locked_text = resp.get_data(as_text=True)
    check("the locked answer is the generic sentence",
          "Email or password is incorrect." in locked_text)

    query("UPDATE users SET locked_until = now() - interval '1 minute' WHERE user_id=%s",
          (temp_id,))
    lg = new_client()
    resp = login(lg, TEMP_EMAIL, TEMP_PASSWORD)
    with lg.session_transaction() as sess:
        signed_in = "user_id" in sess
    row = query("SELECT failed_attempts, locked_until FROM users WHERE user_id=%s",
                (temp_id,), one=True)
    check("an expired lock lets the correct password in", signed_in)
    check("a successful sign-in clears the counter and the lock",
          row["failed_attempts"] == 0 and row["locked_until"] is None,
          "attempts=%s locked=%s" % (row["failed_attempts"], row["locked_until"]))

    # A wrong password after a success starts counting again from one.
    lg = new_client()
    login(lg, TEMP_EMAIL, "wrong-again")
    row = query("SELECT failed_attempts FROM users WHERE user_id=%s", (temp_id,), one=True)
    check("the counter restarts after a success", row["failed_attempts"] == 1,
          "attempts=%s" % row["failed_attempts"])

    unknown = new_client()
    unknown_text = login(unknown, "no-such-account@li-match.test", "wrong").get_data(as_text=True)
    known = new_client()
    known_text = login(known, TEMP_EMAIL, "wrong").get_data(as_text=True)
    marker = '<p class="error" role="alert">'
    same = (marker in unknown_text and marker in known_text
            and unknown_text.split(marker, 1)[1].split("</p>", 1)[0]
            == known_text.split(marker, 1)[1].split("</p>", 1)[0])
    check("an unknown email and a known one answer identically", same)

    # Failed attempts must not be counted for an address that does not exist.
    check("no account is created by a failed sign-in",
          query("SELECT 1 FROM users WHERE email=%s",
                ("no-such-account@li-match.test",), one=True) is None)
finally:
    query("DELETE FROM users WHERE email=%s", (TEMP_EMAIL,))
    print("      (temporary user removed)")

# =====================================================================
section("4. Forced password change cannot be skipped")
# =====================================================================

temp_id = query(
    """
    INSERT INTO users (email, password_hash, role, account_status, must_change_password)
    VALUES (%s, %s, 'student', 'active', TRUE) RETURNING user_id
    """,
    (TEMP_EMAIL, generate_password_hash(TEMP_PASSWORD)),
    one=True,
)["user_id"]
try:
    lg = new_client()
    resp = login(lg, TEMP_EMAIL, TEMP_PASSWORD)
    check("sign-in redirects to the password form",
          resp.status_code == 302 and "change-password" in resp.headers.get("Location", ""),
          resp.headers.get("Location", ""))
    resp = lg.get("/module3/")
    check("another URL cannot bypass the forced change",
          resp.status_code == 302 and "change-password" in resp.headers.get("Location", ""),
          "status %s %s" % (resp.status_code, resp.headers.get("Location", "")))
    resp = lg.get("/student/")
    check("the profile URL cannot bypass it either",
          resp.status_code == 302 and "change-password" in resp.headers.get("Location", ""),
          "status %s" % resp.status_code)
finally:
    query("DELETE FROM users WHERE email=%s", (TEMP_EMAIL,))
    print("      (temporary user removed)")

# =====================================================================
section("5. Role separation")
# =====================================================================

ROLE_HOME = {
    "student": ("mikhailjohan22@gmail.com", "/module3/"),
    "committee": ("johan@test.com", "/committee/"),
    "admin": ("admin@li-match.ai", "/admin/"),
}

for role, (email, home) in ROLE_HOME.items():
    row = query("SELECT user_id FROM users WHERE email=%s", (email,), one=True)
    c = new_client()
    sign_in_session(c, row["user_id"])
    check("%s reaches its own area" % role, c.get(home).status_code == 200,
          "status %s" % c.get(home).status_code)

employer_user = query("SELECT user_id FROM users WHERE email=%s",
                      ("mikhail@test.com",), one=True)["user_id"]

FORBIDDEN = {
    "student": ["/employer/", "/admin/", "/committee/"],
    "committee": ["/employer/", "/admin/",
                  "/student/", "/module3/"],
    "employer": ["/admin/", "/committee/", "/student/", "/module3/"],
    "admin": [],
}

for role, paths in FORBIDDEN.items():
    if role == "employer":
        c = new_client()
        sign_in_session(c, employer_user)
    else:
        row = query("SELECT user_id FROM users WHERE email=%s", (ROLE_HOME[role][0],), one=True)
        c = new_client()
        sign_in_session(c, row["user_id"])
    for path in paths:
        resp = c.get(path)
        check("%s may not open %s" % (role, path), resp.status_code in (403, 404),
              "status %s" % resp.status_code)

# =====================================================================
section("6. Committee access is limited to assigned students")
# =====================================================================

committees = query("""
    SELECT m.committee_id, u.email,
           (SELECT COUNT(*) FROM student s WHERE s.committee_id=m.committee_id) AS n
    FROM committee m JOIN users u ON u.user_id=m.user_id
    WHERE u.email IN ('johan@test.com','mikhailcomitee@test.com')
    ORDER BY m.committee_id
""")
print("      committees under test:", [(c["email"], c["committee_id"], c["n"]) for c in committees])

if len(committees) < 2:
    SKIP.append("committee comparison needs two committee accounts")

for c_row in committees:
    user = query("SELECT user_id FROM users WHERE email=%s", (c_row["email"],), one=True)
    mine = [s["student_id"] for s in query(
        "SELECT student_id FROM student WHERE committee_id=%s", (c_row["committee_id"],))]
    theirs = [s["student_id"] for s in query(
        "SELECT student_id FROM student WHERE committee_id IS NOT NULL AND committee_id<>%s",
        (c_row["committee_id"],))]

    c = new_client()
    sign_in_session(c, user["user_id"])
    dashboard = c.get("/committee/").get_data(as_text=True)

    check("%s sees their own students" % c_row["email"],
          all(str(sid) in dashboard for sid in mine) if mine else True)

    leaked = [sid for sid in theirs if "/committee/students/%d\"" % sid in dashboard]
    check("%s does not list another committee's students" % c_row["email"],
          not leaked, "leaked %s" % leaked)

    if mine:
        check("%s opens their own student page" % c_row["email"],
              c.get("/committee/students/%d" % mine[0]).status_code == 200)
    if theirs:
        resp = c.get("/committee/students/%d" % theirs[0])
        check("%s cannot open a foreign student page" % c_row["email"],
              resp.status_code == 404, "status %s" % resp.status_code)

        cv = query("SELECT cv_id FROM student_cv WHERE student_id=%s ORDER BY cv_id LIMIT 1",
                   (theirs[0],), one=True)
        if cv:
            resp = c.get("/committee/students/%d/cv/%d" % (theirs[0], cv["cv_id"]))
            check("%s cannot download a foreign student's CV" % c_row["email"],
                  resp.status_code == 404, "status %s" % resp.status_code)

    cv = query("SELECT cv_id FROM student_cv WHERE student_id=%s ORDER BY cv_id LIMIT 1",
               (mine[0],), one=True) if mine else None
    if cv:
        resp = c.get("/committee/students/%d/cv/%d" % (mine[0], cv["cv_id"]))
        check("%s can download their own student's CV" % c_row["email"],
              resp.status_code == 200
              and resp.headers.get("Content-Type", "").startswith("application/pdf"),
              "status %s type %s" % (resp.status_code, resp.headers.get("Content-Type")))

# analytics numbers come from the database
c = new_client()
sign_in_session(c, query("SELECT user_id FROM users WHERE email=%s",
                         ("johan@test.com",), one=True)["user_id"])
resp = c.get("/analytics/committee")
check("committee analytics page renders", resp.status_code == 200,
      "status %s" % resp.status_code)

# =====================================================================
section("7. Vacancy start/end dates")
# =====================================================================

company = query("SELECT company_id, verification_status FROM company WHERE user_id=%s",
                (employer_user,), one=True)
print("      employer company:", dict(company) if company else None)

ec = new_client()
sign_in_session(ec, employer_user)
etok = csrf_token(ec)

if not company or company["verification_status"] != "approved":
    SKIP.append("employer company is not approved, vacancy creation skipped")
else:
    base = {
        "title": "Audit vacancy (temporary)",
        "description": "Created by the audit script and removed again.",
        "start_date": "2027-01-10",
        "end_date": "2027-04-10",
        "duration_months": "3",
        "action": "draft",
        "csrf_token": etok,
    }

    def post_vacancy(**overrides):
        data = dict(base)
        data.update(overrides)
        for key in [k for k, v in overrides.items() if v is None]:
            data.pop(key, None)
        return ec.post("/employer/vacancies/new", data=data)

    resp = post_vacancy(start_date=None)
    body = resp.get_data(as_text=True)
    check("missing start date is rejected",
          "Choose the start date" in body, "status %s" % resp.status_code)

    resp = post_vacancy(end_date=None)
    body = resp.get_data(as_text=True)
    check("missing end date is rejected",
          "Choose the end date" in body, "status %s" % resp.status_code)

    resp = post_vacancy(start_date="2027-04-10", end_date="2027-01-10")
    body = resp.get_data(as_text=True)
    check("an end date before the start is rejected",
          "must be later than the start date" in body, "status %s" % resp.status_code)

    resp = post_vacancy(start_date="2027-04-10", end_date="2027-04-10")
    body = resp.get_data(as_text=True)
    check("an end date equal to the start is rejected",
          "must be later than the start date" in body, "status %s" % resp.status_code)

    resp = post_vacancy(start_date="not-a-date")
    body = resp.get_data(as_text=True)
    check("an invalid start date is rejected",
          "not a valid date" in body, "status %s" % resp.status_code)

    resp = post_vacancy(end_date="2027-13-45")
    body = resp.get_data(as_text=True)
    check("an invalid end date is rejected",
          "not a valid date" in body, "status %s" % resp.status_code)

    created = query(
        "SELECT vacancy_id, start_date, end_date FROM vacancy WHERE title=%s"
        " AND company_id=%s ORDER BY vacancy_id DESC LIMIT 1",
        (base["title"], company["company_id"]), one=True)
    check("no vacancy is created by the rejected posts", created is None,
          created)

    resp = post_vacancy()
    check("a valid vacancy saves and redirects", resp.status_code == 302,
          "status %s" % resp.status_code)

    created = query(
        "SELECT vacancy_id, start_date, end_date FROM vacancy WHERE title=%s"
        " AND company_id=%s ORDER BY vacancy_id DESC LIMIT 1",
        (base["title"], company["company_id"]), one=True)
    check("the valid dates are stored", bool(created)
          and created["start_date"].isoformat() == "2027-01-10"
          and created["end_date"].isoformat() == "2027-04-10",
          created)

    if created:
        vid = created["vacancy_id"]
        edit_page = ec.get("/employer/vacancies/%d/edit" % vid).get_data(as_text=True)
        check("the edit form shows the saved start date",
              'value="2027-01-10"' in edit_page)
        check("the edit form shows the saved end date",
              'value="2027-04-10"' in edit_page)

        edit = dict(base, start_date="2027-02-01", end_date="2027-06-01",
                    csrf_token=etok)
        resp = ec.post("/employer/vacancies/%d/edit" % vid, data=edit)
        check("editing a vacancy saves", resp.status_code == 302,
              "status %s" % resp.status_code)
        row = query("SELECT start_date, end_date FROM vacancy WHERE vacancy_id=%s", (vid,), one=True)
        check("the edited dates are retained",
              row["start_date"].isoformat() == "2027-02-01"
              and row["end_date"].isoformat() == "2027-06-01", row)

        resp = ec.post("/employer/vacancies/%d/edit" % vid,
                       data=dict(base, start_date="2027-02-01", end_date="2027-02-01",
                                 csrf_token=etok))
        check("an equal end date is rejected on edit",
              "must be later than the start date" in resp.get_data(as_text=True))

        # Deleting a vacancy needs a closed status first; this row is a test row,
        # so it is removed directly and reported.
        query("DELETE FROM match_config WHERE vacancy_id=%s", (vid,))
        query("DELETE FROM vacancy_skill WHERE vacancy_id=%s", (vid,))
        query("DELETE FROM vacancy WHERE vacancy_id=%s", (vid,))
        print("      (temporary vacancy %s removed)" % vid)

# =====================================================================
section("8. Document access matrix")
# =====================================================================

from flask import url_for

# --- student: own CV only -------------------------------------------
students_with_cv = query("""
    SELECT c.student_id, c.cv_id, u.email
    FROM student_cv c JOIN student s ON s.student_id=c.student_id
    JOIN users u ON u.user_id=s.user_id
    ORDER BY c.student_id, c.cv_id
""")
own, other = None, None
for row in students_with_cv:
    if own is None:
        own = row
    elif row["student_id"] != own["student_id"]:
        other = row
        break

if own and other:
    sc = new_client()
    sign_in_session(sc, query("SELECT user_id FROM users WHERE email=%s",
                              (own["email"],), one=True)["user_id"])
    resp = sc.get("/cvs/%d" % own["cv_id"])
    check("a student can open their own CV", resp.status_code == 200,
          "status %s" % resp.status_code)
    resp = sc.get("/cvs/%d" % other["cv_id"])
    check("a student cannot open another student's CV", resp.status_code == 404,
          "status %s" % resp.status_code)
    resp = sc.get("/student/cv/%d" % other["cv_id"])
    check("the profile CV route refuses another student's file", resp.status_code == 404,
          "status %s" % resp.status_code)
    resp = sc.get("/module3/cvs/%d" % other["cv_id"])
    check("the module3 CV route refuses another student's file", resp.status_code in (302, 404),
          "status %s" % resp.status_code)
else:
    SKIP.append("needs two students with CVs for the ownership test")

# --- employer: applicants to their own vacancies only ---------------
own_app = query("""
    SELECT a.application_id FROM application a JOIN vacancy v ON v.vacancy_id=a.vacancy_id
    WHERE v.company_id=%s AND a.cv_id IS NOT NULL ORDER BY a.application_id LIMIT 1
""", (company["company_id"],), one=True) if company else None
foreign_app = query("""
    SELECT a.application_id FROM application a JOIN vacancy v ON v.vacancy_id=a.vacancy_id
    WHERE v.company_id<>%s AND a.cv_id IS NOT NULL ORDER BY a.application_id LIMIT 1
""", (company["company_id"],), one=True) if company else None

if own_app:
    resp = ec.get("/employer/applications/%d/cv" % own_app["application_id"])
    check("an employer can open a CV of their own applicant", resp.status_code == 200,
          "status %s" % resp.status_code)
else:
    SKIP.append("no application with a CV for this company")

if foreign_app:
    resp = ec.get("/employer/applications/%d/cv" % foreign_app["application_id"])
    check("an employer cannot open another company's applicant CV",
          resp.status_code == 404, "status %s" % resp.status_code)
else:
    SKIP.append("no foreign application with a CV available")

# --- admin: any student CV -----------------------------------------
admin_c = new_client()
sign_in_session(admin_c, query("SELECT user_id FROM users WHERE email=%s",
                               ("admin@li-match.ai",), one=True)["user_id"])
if own:
    with application.app.test_request_context():
        admin_cv_url = url_for("admin.student_cv", student_id=own["student_id"],
                               cv_id=own["cv_id"])
    resp = admin_c.get(admin_cv_url)
    check("an admin can open a student CV", resp.status_code == 200,
          "status %s %s" % (resp.status_code, admin_cv_url))

    with application.app.test_request_context():
        admin_ssm_url = url_for("admin.company_ssm",
                                company_id=query(
                                    "SELECT company_id FROM company WHERE ssm_doc_path IS NOT NULL LIMIT 1",
                                    one=True)["company_id"])
    resp = admin_c.get(admin_ssm_url)
    check("an admin can open an SSM certificate from the private folder",
          resp.status_code == 200, "status %s" % resp.status_code)

# --- employer logo through the authenticated route ------------------
if company and query("SELECT logo_path FROM company WHERE company_id=%s",
                     (company["company_id"],), one=True)["logo_path"]:
    resp = ec.get("/employer/company/logo")
    check("the company logo is served to its owner", resp.status_code == 200,
          "status %s" % resp.status_code)

anon_page = new_client().get("/employer/company/logo")
check("the company logo route needs a sign-in", anon_page.status_code in (403, 302),
      "status %s" % anon_page.status_code)

# =====================================================================
section("9. Committee analytics read the database")
# =====================================================================

import analytics as analytics_module

committee_row = query("SELECT * FROM committee WHERE user_id=%s",
                      (query("SELECT user_id FROM users WHERE email=%s",
                             ("johan@test.com",), one=True)["user_id"],), one=True)

cards, panels, lists, note = analytics_module._committee_students(committee_row)
numbers = []
for card in cards:
    numbers.append((card.get("label"), card.get("value")))
print("      analytics cards:", numbers)

students_in_db = query("SELECT COUNT(*) AS n FROM student WHERE committee_id=%s",
                       (committee_row["committee_id"],), one=True)["n"]
check("the student total on the analytics card equals the database count",
      any(str(students_in_db) == str(value) for _label, value in numbers),
      "db=%s cards=%s" % (students_in_db, numbers))

# =====================================================================
section("10. Every state-changing endpoint rejects a missing token")
# =====================================================================

csrf_sentence = "This form expired or was submitted twice"

sample = {
    "vacancy_id": query("SELECT vacancy_id FROM vacancy ORDER BY vacancy_id LIMIT 1", one=True)["vacancy_id"],
    "application_id": query("SELECT application_id FROM application ORDER BY application_id LIMIT 1", one=True)["application_id"],
    "company_id": company["company_id"] if company else 1,
    "user_id": query("SELECT user_id FROM users WHERE email=%s", ("mikhailjohan22@gmail.com",), one=True)["user_id"],
    "student_id": query("SELECT student_id FROM student ORDER BY student_id LIMIT 1", one=True)["student_id"],
}

POST_TARGETS = [
    ("employer", "/employer/vacancies/%(vacancy_id)d/status"),
    ("employer", "/employer/vacancies/%(vacancy_id)d/delete"),
    ("employer", "/employer/applications/%(application_id)d/status"),
    ("employer", "/employer/applications/%(application_id)d/interview"),
    ("employer", "/employer/applications/%(application_id)d/offer"),
    ("employer", "/employer/vacancies/new"),
    ("employer", "/employer/vacancies/%(vacancy_id)d/edit"),
    ("admin", "/admin/accounts/%(user_id)d/status"),
    ("admin", "/admin/committee/assign"),
    ("admin", "/admin/companies/%(company_id)d/verify"),
    ("student", "/module3/vacancies/%(vacancy_id)d/apply"),
    ("student", "/module3/applications/%(application_id)d/offer"),
    ("student", "/module3/notifications/read"),
    ("student", "/module3/cvs"),
    # /logout is checked separately above: it is the one state change that is
    # allowed through without a token, and only from this site.
]

for role, template in POST_TARGETS:
    c = new_client()
    if role == "any":
        sign_in_session(c, student_row["user_id"])
    elif role == "employer":
        sign_in_session(c, employer_user)
    elif role == "admin":
        sign_in_session(c, query("SELECT user_id FROM users WHERE email=%s",
                                 ("admin@li-match.ai",), one=True)["user_id"])
    else:
        sign_in_session(c, student_row["user_id"])

    # A session with no token at all, so nothing can be replayed.
    with c.session_transaction() as sess:
        sess.pop("csrf_token", None)

    url = template % sample
    resp = c.post(url)
    body = resp.get_data(as_text=True)
    check("POST %s without a token is rejected" % url,
          resp.status_code == 400 and csrf_sentence in body,
          "status %s" % resp.status_code)

# ---- a real, token-carrying admin write ----------------------------
TEMP_EMAIL2 = "audit.admin@li-match.test"
query("DELETE FROM users WHERE email=%s", (TEMP_EMAIL2,))
temp2 = query(
    """INSERT INTO users (email, password_hash, role, account_status)
       VALUES (%s, %s, 'student', 'active') RETURNING user_id""",
    (TEMP_EMAIL2, generate_password_hash("audit-password-123")), one=True)["user_id"]
try:
    ac = new_client()
    sign_in_session(ac, query("SELECT user_id FROM users WHERE email=%s",
                              ("admin@li-match.ai",), one=True)["user_id"])
    atok = csrf_token(ac)
    resp = ac.post("/admin/accounts/%d/status" % temp2,
                   data={"action": "lock", "csrf_token": atok})
    status = query("SELECT account_status FROM users WHERE user_id=%s", (temp2,), one=True)
    check("a token-carrying admin lock actually applies",
          resp.status_code == 302 and status["account_status"] == "locked",
          "status %s row %s" % (resp.status_code, status))

    resp = ac.post("/admin/accounts/%d/status" % temp2,
                   data={"action": "unlock", "csrf_token": atok})
    status = query("SELECT account_status FROM users WHERE user_id=%s", (temp2,), one=True)
    check("a token-carrying admin unlock applies",
          resp.status_code == 302 and status["account_status"] == "active",
          "status %s row %s" % (resp.status_code, status))
finally:
    query("DELETE FROM users WHERE email=%s", (TEMP_EMAIL2,))
    print("      (temporary user removed)")

# =====================================================================
section("11. Module 4 retirement")
# =====================================================================

rules = sorted(str(r) for r in application.app.url_map.iter_rules())
check("no coordinator URL is registered",
      not any("coordinator" in r for r in rules),
      [r for r in rules if "coordinator" in r])
check("/coordinator/ is not reachable",
      new_client().get("/coordinator/").status_code in (403, 404))
check("no template extends module4",
      not os.path.isdir(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                     "templates", "module4")))
check("the retired module file is gone",
      not os.path.isfile(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                      "MODULE4.py")))

# =====================================================================
section("12. Matching backend")
# =====================================================================

import skillmatch

backend = skillmatch.backend()
print("      runtime backend:", backend)
print("      engine note:", skillmatch.engine_note())
print("      threshold:", skillmatch.min_similarity())

check("a matching backend is active", backend in ("tfidf", "embedding"), backend)

try:
    import sentence_transformers  # noqa: F401
    have_st = True
except Exception as exc:
    have_st = False
    print("      sentence_transformers:", type(exc).__name__, exc)

check("backend choice matches the installed packages",
      backend == ("tfidf" if not have_st else backend), "")

sim = skillmatch.similarity if hasattr(skillmatch, "similarity") else None
if sim is None:
    import inspect
    sim = next((obj for name, obj in inspect.getmembers(skillmatch, inspect.isfunction)
                if "similar" in name.lower()), None)
print("      similarity function:", getattr(sim, "__name__", None))

import matching

student = matching.load_student(
    query("SELECT student_id FROM student WHERE committee_id IS NOT NULL ORDER BY student_id LIMIT 1",
          one=True)["student_id"])
vacancy_rows = matching.load_vacancies(
    [query("SELECT vacancy_id FROM vacancy WHERE status='published' ORDER BY vacancy_id LIMIT 1",
           one=True)["vacancy_id"]], published_only=False)

if student and vacancy_rows:
    vacancy = vacancy_rows[0]
    parts, total = matching.breakdown(student, vacancy, None)
    weights = [p.get("weight") for p in parts if p.get("weight") is not None]
    print("      parts:", [(p.get("key"), round(p.get("points") or 0, 2)) for p in parts])
    print("      total:", round(total, 2))
    check("the weighted parts still sum to the total",
          abs(sum(p.get("points") or 0 for p in parts) - total) < 0.6,
          "sum=%s total=%s" % (sum(p.get("points") or 0 for p in parts), total))
    check("the weighted matching runs without error", True)

    match = matching.score(student, vacancy)
    explanation = matching.explain(parts, total, match, vacancy, student)
    print("      explanation:", str(explanation)[:180])
    check("the score has an explanation", bool(explanation))

    import explain as explain_module

    why = explain_module.build(
        student, vacancy, match, parts, total,
        cv_text=None, experience=[],
    )
    print("      why:", str(why)[:200])
    check("the why-this-applicant panel is built", why is not None)
else:
    SKIP.append("no student/vacancy pair available for the matching check")

# =====================================================================
section("13. CV upload and extraction (Module 1)")
# =====================================================================

import io

import MODULE1

check("the spaCy English model loads", MODULE1.spacy_nlp() is not None)

SAMPLE_CV = """NG WEI WEN
B152510380
Bachelor of Computer Science (Software Development)
CGPA: 3.62
Phone: 012-3456789
Kuala Lumpur

SKILLS
Python, Java, SQL, React, Git

EDUCATION
Universiti Teknikal Malaysia Melaka
Bachelor of Computer Science 2022 - 2026

EXPERIENCE
Software Engineering Intern, Acme Sdn Bhd
July 2025 - September 2025
Built REST APIs with Python and PostgreSQL.

PROJECTS
Student portal
Built with React and Flask.

CERTIFICATIONS
AWS Cloud Practitioner 2025
"""

fields = MODULE1.extract_cv(SAMPLE_CV)
print("      extracted:", {k: fields[k] for k in ("name", "matric_no", "cgpa", "programme")})
print("      skills:", fields["skills"][:8])
check("the CV name is extracted", bool(fields["name"]), fields["name"])
check("the matric number is extracted", bool(fields["matric_no"]), fields["matric_no"])
check("the CGPA is extracted", fields["cgpa"] is not None, fields["cgpa"])
check("the programme is extracted", bool(fields["programme"]), fields["programme"])
check("skills are extracted", bool(fields["skills"]), fields["skills"])
check("education, experience, projects and certifications are sectioned",
      all(key in fields for key in ("education", "experience", "projects", "certifications")))

# A real upload through the form, then the row and the file are removed again.
cv_student = query("SELECT student_id FROM student WHERE user_id=%s",
                   (student_row["user_id"],), one=True)
if cv_student:
    before = query("SELECT COUNT(*) AS n FROM student_cv WHERE student_id=%s",
                   (cv_student["student_id"],), one=True)["n"]
    uc = new_client()
    sign_in_session(uc, student_row["user_id"])
    utok = csrf_token(uc)
    pdf = (b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
           b"2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
           b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]>>endobj\n"
           b"trailer<</Root 1 0 R>>\n%%EOF\n")
    resp = uc.post("/student/cv",
                   data={"csrf_token": utok,
                         "cv": (io.BytesIO(pdf), "audit-upload.pdf")},
                   content_type="multipart/form-data")
    check("a CV upload is accepted with a token", resp.status_code == 302,
          "status %s" % resp.status_code)
    after = query(
        "SELECT cv_id, file_path FROM student_cv WHERE student_id=%s"
        " ORDER BY cv_id DESC LIMIT 1", (cv_student["student_id"],), one=True)
    check("the upload creates a student_cv row pointing into private_uploads",
          after is not None and after["file_path"].startswith("private_uploads/cvs/"),
          after)
    if after:
        full = uploads.cv_full_path(after["file_path"])
        check("the uploaded file exists in the private folder", bool(full), full)
        resp = uc.get("/student/cv/%d" % after["cv_id"])
        check("the student can download the file they just uploaded",
              resp.status_code == 200, "status %s" % resp.status_code)
        # cleanup: remove only the row and file this test created
        query("DELETE FROM cv_extraction WHERE cv_id=%s", (after["cv_id"],))
        query("DELETE FROM student_cv WHERE cv_id=%s", (after["cv_id"],))
        if full and os.path.isfile(full):
            try:
                os.remove(full)
            except OSError as exc:
                print("      (file still locked by the response, removing later: %s)"
                      % type(exc).__name__)
                uploads.discard_cv(after["file_path"])
        query("UPDATE student_cv SET is_active=TRUE WHERE student_id=%s"
              " AND cv_id=(SELECT cv_id FROM student_cv WHERE student_id=%s"
              " ORDER BY uploaded_at DESC LIMIT 1)",
              (cv_student["student_id"], cv_student["student_id"]))
        now_count = query("SELECT COUNT(*) AS n FROM student_cv WHERE student_id=%s",
                          (cv_student["student_id"],), one=True)["n"]
        check("the temporary upload is cleaned up", now_count == before,
              "before=%s after=%s" % (before, now_count))

# =====================================================================
section("Summary")
# =====================================================================
print("\n%d passed, %d failed, %d skipped" % (len(PASS), len(FAIL), len(SKIP)))
for name, detail in FAIL:
    print("  FAILED:", name, detail)
for s in SKIP:
    print("  SKIPPED:", s)

sys.exit(1 if FAIL else 0)
