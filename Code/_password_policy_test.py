"""The five password rules are enforced on the server, not only in the browser.

Creates its own accounts and removes them again.
"""
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from dotenv import load_dotenv

load_dotenv()

from werkzeug.security import check_password_hash, generate_password_hash

import app as application
import login as login_module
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
email = "pwpolicy.%s@li-match.test" % stamp
employer_email = "pwpolicy.emp.%s@li-match.test" % stamp
OLD = "OldPass1!"

with connection() as conn, conn.cursor() as cur:
    cur.execute(
        """INSERT INTO users (email, password_hash, role, account_status, must_change_password)
           VALUES (%s, %s, 'student', 'active', FALSE) RETURNING user_id""",
        (email, generate_password_hash(OLD)),
    )
    user_id = cur.fetchone()["user_id"]

print("\n=== the helper itself ===")
check("too short is refused", login_module.password_problem("Ab1!") == "Use at least 8 characters.")
check("no uppercase is refused", "uppercase" in login_module.password_problem("abcdefg1!"))
check("no lowercase is refused", "lowercase" in login_module.password_problem("ABCDEFG1!"))
check("no number is refused", "number" in login_module.password_problem("Abcdefgh!"))
check("no special character is refused", "special" in login_module.password_problem("Abcdefg1"))
check("a compliant password passes", login_module.password_problem("Abcdefg1!") is None)

client = app.test_client()
with client.session_transaction() as session:
    session["user_id"] = user_id

try:
    print("\n=== changing a password ===")
    page = client.get("/change-password")
    check("the change password page opens", page.status_code == 200, page.status_code)
    html = page.get_data(as_text=True)
    token = token_of(html)

    def attempt(new, confirm=None, current=OLD):
        return client.post(
            "/change-password",
            data={
                "csrf_token": token,
                "current_password": current,
                "new_password": new,
                "confirm_password": new if confirm is None else confirm,
            },
            follow_redirects=False,
        )

    weak = attempt("abcdefgh")
    check("a weak password is refused by the server",
          weak.status_code == 200 and "Add an uppercase letter." in weak.get_data(as_text=True),
          weak.status_code)

    no_special = attempt("Abcdefg1")
    check("a password with no special character is refused",
          "Add a special character" in no_special.get_data(as_text=True))

    wrong_current = attempt("Abcdefg1!", current="notmypassword")
    check("the current password is still checked",
          "current password is incorrect" in wrong_current.get_data(as_text=True))

    good = attempt("NewPass1!")
    stored = query("SELECT password_hash FROM users WHERE user_id=%s", (user_id,), one=True)
    check("a compliant password is accepted", good.status_code == 302, good.status_code)
    check("the stored hash is the new password",
          check_password_hash(stored["password_hash"], "NewPass1!"))
    check("the old password no longer works",
          not check_password_hash(stored["password_hash"], OLD))

    print("\n=== employer registration ===")
    anon = app.test_client()
    form = anon.get("/register/employer")
    token = token_of(form.get_data(as_text=True))
    weak_registration = anon.post(
        "/register/employer",
        data={
            "csrf_token": token,
            "full_name": "Policy Test",
            "email": employer_email,
            "password": "abcdefgh",
            "confirm_password": "abcdefgh",
            "company_name": "Policy Test Sdn Bhd",
            "ssm_no": "POLICY" + stamp[-6:],
            "industry": "Information Technology",
        },
        follow_redirects=False,
    )
    text = weak_registration.get_data(as_text=True)
    check("registration refuses a weak password",
          weak_registration.status_code == 200 and "uppercase" in text,
          weak_registration.status_code)
    check("no account was created for the weak password",
          query("SELECT 1 FROM users WHERE email=%s", (employer_email,), one=True) is None)

finally:
    with connection() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM users WHERE email=%s", (employer_email,))
        cur.execute("DELETE FROM users WHERE user_id=%s", (user_id,))
    print("\ncleanup: test rows removed")

print("\n%d passed, %d failed" % (len(PASSED), len(FAILED)))
if FAILED:
    print("failed:", FAILED)
sys.exit(1 if FAILED else 0)
