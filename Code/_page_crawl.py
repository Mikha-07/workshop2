"""Open every GET page as every role and report a page that does not work.

A route can render a traceback only when a real record exists: an empty list
hides the loop, a missing optional column hides the template branch. This
script signs in as one existing account of each role (it only reads), builds
the URLs from the URL map with real record ids, and reports every answer that
is not 200, 302 or a deliberate 404.

It changes nothing: every request is a GET, and no row is written.

    python _page_crawl.py
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from dotenv import load_dotenv

load_dotenv()

import app as application
from db import query

app = application.app
app.config["TESTING"] = True

# A page that answers one of these is working. 404 is included because a
# signed-in caller may legitimately ask for a record it does not own (a
# committee member opening another group's student, for example).
OK = {200, 302, 303, 404}

# One real id per converter, read from the database (no row is changed).
SAMPLES = {
    "student_id": "SELECT student_id AS id FROM student ORDER BY student_id LIMIT 1",
    "vacancy_id": "SELECT vacancy_id AS id FROM vacancy ORDER BY vacancy_id LIMIT 1",
    "application_id": "SELECT application_id AS id FROM application WHERE status='shortlisted' ORDER BY application_id LIMIT 1",
    "company_id": "SELECT company_id AS id FROM company ORDER BY company_id LIMIT 1",
    "cv_id": "SELECT cv_id AS id FROM student_cv ORDER BY cv_id LIMIT 1",
    "education_id": "SELECT education_id AS id FROM student_education LIMIT 1",
    "offer_id": "SELECT offer_id AS id FROM offer LIMIT 1",
    "user_id": "SELECT user_id AS id FROM users ORDER BY user_id LIMIT 1",
    "committee_id": "SELECT committee_id AS id FROM committee LIMIT 1",
    "entry_id": "SELECT education_id AS id FROM student_education LIMIT 1",
    "interview_id": "SELECT interview_id AS id FROM interview LIMIT 1",
}

SKIP_ENDPOINTS = {"static", "module1.cv_file", "module3.cv_file", "admin.company_ssm",
                  "employer.company_logo", "module3.public_company_logo",
                  "profiles.avatar", "committee.student_cv", "admin.student_cv",
                  "employer.applicant_cv"}


def sample(kind):
    sql = SAMPLES.get(kind)
    if not sql:
        return None
    row = query(sql, one=True)
    return row["id"] if row else None


def urls():
    """Every GET rule, with its converters filled from real rows."""
    out = []
    for rule in app.url_map.iter_rules():
        if "GET" not in rule.methods or rule.endpoint in SKIP_ENDPOINTS:
            continue
        if rule.endpoint.startswith("static"):
            continue
        values = {}
        usable = True
        for kind in rule.arguments:
            value = sample(kind)
            if value is None:
                usable = False
                break
            values[kind] = value
        if not usable:
            continue
        try:
            out.append((rule.endpoint, rule.build(values)[1] if rule.build(values) else None))
        except Exception:
            out.append((rule.endpoint, None))
    return [(endpoint, path) for endpoint, path in out if path]


# Which role may open a page. A page owned by another role answering 403 is the
# role gate working, not a bug.
OWNER = {
    "module1": {"student"},
    "module3": {"student"},
    "employer": {"employer"},
    "committee": {"committee"},
    "admin": {"admin"},
    "analytics": {"student", "employer", "committee", "admin"},
    "profiles": {"student", "employer", "committee", "admin"},
}


def owned_by(endpoint, role):
    blueprint = endpoint.split(".")[0]
    allowed = OWNER.get(blueprint)
    return allowed is None or role in allowed


def role_users():
    roles = {}
    for role in ("student", "employer", "committee", "admin"):
        row = query(
            "SELECT user_id FROM users WHERE role=%s AND account_status='active'"
            " AND coalesce(must_change_password,false)=false ORDER BY user_id LIMIT 1",
            (role,), one=True,
        )
        if row:
            roles[role] = row["user_id"]
    return roles


def main():
    # A crawl only reads. Expiring overdue offers would write rows, so the
    # clock is pushed forward for this process.
    import MODULE3
    import time as _time

    MODULE3._OFFER_EXPIRY_AT["at"] = _time.time()
    application._housekeeping["at"] = _time.time()

    found = urls()
    users = role_users()
    print("%d GET pages, roles: %s" % (len(found), ", ".join(sorted(users))))

    problems = []
    for role, user_id in users.items():
        client = app.test_client()
        with client.session_transaction() as session:
            session["user_id"] = user_id
        for endpoint, path in found:
            if not owned_by(endpoint, role):
                continue
            try:
                response = client.get(path)
            except Exception as error:  # a view that raises is a real bug
                problems.append((role, endpoint, path, type(error).__name__, str(error)[:120]))
                continue
            if response.status_code not in OK:
                body = response.get_data(as_text=True)
                problems.append((role, endpoint, path, response.status_code,
                                 re.sub(r"\s+", " ", body)[:120]))


    if problems:
        print("\n%d problem(s):" % len(problems))
        for role, endpoint, path, code, detail in problems:
            print("  %-9s %-32s %-40s %s  %s" % (role, endpoint, path, code, detail))
        return 1
    print("Every page answered.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
