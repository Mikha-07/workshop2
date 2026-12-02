"""Create (or remove) a throwaway student for browser checks.

    python _ui_fixture.py create
    python _ui_fixture.py drop

Writes the sign-in details and the ids it created to /tmp/li_ui_fixture.json
so a later run can remove exactly the same rows.
"""
import json
import os
import sys
import time

from dotenv import load_dotenv

load_dotenv()

from werkzeug.security import generate_password_hash

from db import connection, query

STATE = os.path.join(os.environ.get("TEMP", "/tmp"), "li_ui_fixture.json")
PASSWORD = "Test@12345"


def create():
    stamp = str(int(time.time()))
    email = "ui.%s@li-match.test" % stamp
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO users (email, password_hash, role, account_status,
                                  must_change_password)
               VALUES (%s, %s, 'student', 'active', FALSE) RETURNING user_id""",
            (email, generate_password_hash(PASSWORD)),
        )
        user_id = cur.fetchone()["user_id"]
        cur.execute(
            """INSERT INTO student (user_id, full_name, matric_no, programme,
                                    cgpa, phone, profile_status)
               VALUES (%s, 'UI Test Student', %s, 'Software Engineering',
                       3.20, '012-3456789', 'incomplete') RETURNING student_id""",
            (user_id, "UI-" + stamp[-6:]),
        )
        student_id = cur.fetchone()["student_id"]
        cur.execute(
            """INSERT INTO student_cv (student_id, file_path, file_type, parsed_text,
                                       parse_status, is_active, uploaded_at)
               VALUES (%s, '/tmp/ui.pdf', 'PDF', %s, 'parsed', TRUE, now())
               RETURNING cv_id""",
            (
                student_id,
                "UI Test Student\nSoftware Engineering\nCGPA 3.20\n"
                "Email ui@li-match.test\nPhone 012-3456789\n"
                "Skills: Python, SQL, Figma\n"
                "Education\nDiploma in Information Technology, Manual College, 2021 - 2024\n"
                "Experience\nIntern, Example Sdn Bhd, 2024 - 2024\n"
                "Projects\nFinal Year Project, Flask and PostgreSQL, 2024\n",
            ),
        )
        cv_id = cur.fetchone()["cv_id"]
        cur.execute(
            """INSERT INTO student_education
                   (student_id, institution, qualification, qualification_level,
                    field_of_study, start_date, end_date, description, source,
                    is_confirmed)
               VALUES (%s, 'Manual College', 'Diploma in Information Technology',
                       'diploma', 'Information Technology', '2021-01-01',
                       '2024-01-01', 'Entered by hand', 'manual', TRUE)""",
            (student_id,),
        )
        skill_ids = [r["skill_id"] for r in
                     query("SELECT skill_id FROM skill ORDER BY skill_id LIMIT 2")]
        for skill_id in skill_ids:
            cur.execute(
                """INSERT INTO student_skill
                       (student_id, skill_id, proficiency, source, is_confirmed)
                   VALUES (%s, %s, 'inter', 'manual', TRUE)""",
                (student_id, skill_id),
            )

    state = {"email": email, "password": PASSWORD, "user_id": user_id,
             "student_id": student_id, "cv_id": cv_id}
    with open(STATE, "w", encoding="utf-8") as handle:
        json.dump(state, handle)
    print(json.dumps(state, indent=2))


def drop():
    with open(STATE, encoding="utf-8") as handle:
        state = json.load(handle)
    with connection() as conn, conn.cursor() as cur:
        for table, column in (
            ("student_skill", "student_id"),
            ("student_education", "student_id"),
            ("student_experience", "student_id"),
            ("student_project", "student_id"),
            ("student_certification", "student_id"),
            ("cv_extraction", None),
            ("student_cv", "student_id"),
            ("li_preference", "student_id"),
        ):
            if table == "cv_extraction":
                cur.execute(
                    "DELETE FROM cv_extraction WHERE cv_id IN "
                    "(SELECT cv_id FROM student_cv WHERE student_id=%s)",
                    (state["student_id"],),
                )
            else:
                cur.execute("DELETE FROM %s WHERE %s=%%s" % (table, column),
                            (state["student_id"],))
        cur.execute("DELETE FROM student WHERE student_id=%s", (state["student_id"],))
        cur.execute("DELETE FROM user_profile WHERE user_id=%s", (state["user_id"],))
        cur.execute("DELETE FROM users WHERE user_id=%s", (state["user_id"],))
    os.remove(STATE)
    print("removed", state["email"])


if __name__ == "__main__":
    {"create": create, "drop": drop}[sys.argv[1] if len(sys.argv) > 1 else "create"]()
