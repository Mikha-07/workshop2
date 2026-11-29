"""Render every GET page as each role, to catch template errors.

A 500 means a template failed to render (usually after markup was repaired).
Redirects and 403/404 are normal: they are the access rules doing their job.
"""
import os
import sys
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from flask import url_for

import app as application
from db import query

application.app.config["TESTING"] = True
application.app.config["PROPAGATE_EXCEPTIONS"] = False


def sample_ids():
    def first(sql):
        row = query(sql, one=True)
        return list(row.values())[0] if row else 1

    return {
        "student_id": first("SELECT student_id FROM student ORDER BY student_id LIMIT 1"),
        "cv_id": first("SELECT cv_id FROM student_cv ORDER BY cv_id LIMIT 1"),
        "company_id": first("SELECT company_id FROM company ORDER BY company_id LIMIT 1"),
        "committee_id": first("SELECT committee_id FROM committee ORDER BY committee_id LIMIT 1"),
        "vacancy_id": first("SELECT vacancy_id FROM vacancy ORDER BY vacancy_id LIMIT 1"),
        "application_id": first("SELECT application_id FROM application ORDER BY application_id LIMIT 1"),
        "offer_id": first("SELECT offer_id FROM offer ORDER BY offer_id LIMIT 1"),
        "user_id": first("SELECT user_id FROM users ORDER BY user_id LIMIT 1"),
        "section": "appearance",
        "role": "student",
        "kind": "overview",
    }


IDS = sample_ids()

ROLES = {
    "student": query("SELECT user_id FROM users WHERE email=%s",
                     ("mikhailjohan22@gmail.com",), one=True)["user_id"],
    "committee": query("SELECT user_id FROM users WHERE email=%s",
                       ("johan@test.com",), one=True)["user_id"],
    "employer": query("SELECT user_id FROM users WHERE email=%s",
                      ("mikhail@test.com",), one=True)["user_id"],
    "admin": query("SELECT user_id FROM users WHERE email=%s",
                   ("admin@li-match.ai",), one=True)["user_id"],
}

IGNORE_ENDPOINTS = {"static", "login.logout"}

errors = []
checked = 0

for rule in sorted(application.app.url_map.iter_rules(), key=lambda r: str(r)):
    if "GET" not in rule.methods or rule.endpoint in IGNORE_ENDPOINTS:
        continue

    args = {}
    usable = True
    for arg in rule.arguments:
        if arg in IDS:
            args[arg] = IDS[arg]
        else:
            usable = False
            break
    if not usable:
        continue

    for role, user_id in ROLES.items():
        client = application.app.test_client()
        with client.session_transaction() as sess:
            sess["user_id"] = user_id
            sess["csrf_token"] = "audit-token-" + "x" * 20
        try:
            with application.app.test_request_context():
                url = url_for(rule.endpoint, **args)
            resp = client.get(url)
        except Exception as exc:
            errors.append((role, rule.endpoint, "%s: %s" % (type(exc).__name__, exc)))
            continue
        checked += 1
        if resp.status_code >= 500:
            errors.append((role, rule.endpoint, "HTTP %s" % resp.status_code))

print("Rendered %d page(s)." % checked)
if errors:
    print("\nFAILURES:")
    for role, endpoint, why in errors:
        print("  %-10s %-45s %s" % (role, endpoint, why))
    sys.exit(1)
print("No page returned a server error.")
