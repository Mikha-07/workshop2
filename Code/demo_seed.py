"""Demo data for the Module 4 analytics dashboards.

Everything this script writes is tagged, so it can be removed again without
touching real rows:

    python demo_seed.py --seed     add the demo rows
    python demo_seed.py --status   show how many demo rows exist
    python demo_seed.py --clear    remove every row this script created

Tags used:
  * demo student accounts live on the @li-match.demo email domain
  * demo vacancies carry "[demo-seed]" inside their description

Nothing outside those two tags is ever modified or deleted.
"""

import argparse
import os
import random
from datetime import date, datetime, timedelta, timezone

from psycopg2.extras import execute_values
from werkzeug.security import generate_password_hash

from db import connection, query

DOMAIN = "@li-match.demo"
VACANCY_TAG = "[demo-seed]"
RNG = random.Random(20261126)
DEMO_PASSWORD = "Demo@1234"

# Reported TUAH totals for the demo profiles, in the same order as STUDENTS.
# The Index is calculated by the university in real use; these are seed values
# spread across the published bands so the TUAH panel, the star band and the
# contribution have something real to show. LI-Match never derives them.
DEMO_TUAH_TOTALS = [185, 250, 120, 95, 340, 60, 275, 150,
                    310, 40, 365, 285, 210, 330]

# name, matric, programme, cgpa, committee_id, profile_status
STUDENTS = [
    ("Aisyah Rahman", "D2024101", "Software Engineering", 3.82, 11, "confirmed"),
    ("Muhammad Haziq", "D2024102", "Software Engineering", 3.41, 11, "confirmed"),
    ("Nur Farahin", "D2024103", "Data Science", 3.90, 11, "confirmed"),
    ("Tan Wei Ming", "D2024104", "Computer Science", 3.55, 11, "pending_confirmation"),
    ("Kavitha Raj", "D2024105", "Information Systems", 3.28, 11, "confirmed"),
    ("Arif Zulkarnain", "D2024106", "Software Engineering", 3.66, 11, "incomplete"),
    ("Chong Mei Ling", "D2024107", "Data Science", 3.74, 11, "pending_confirmation"),
    ("Syafiq Iskandar", "D2024108", "Cybersecurity", 3.12, 11, "confirmed"),
    ("Priya Nair", "D2024109", "Computer Science", 3.95, 12, "confirmed"),
    ("Amirul Hakim", "D2024110", "Data Science", 3.47, 12, "confirmed"),
    ("Goh Jia Hui", "D2024111", "Software Engineering", 3.33, 12, "incomplete"),
    ("Farah Aqilah", "D2024112", "Information Systems", 3.61, 12, "pending_confirmation"),
    ("Daniel Lim", "D2024113", "Cybersecurity", 3.20, None, "confirmed"),
    ("Nadia Salleh", "D2024114", "Computer Science", 3.69, None, "confirmed"),
]

# company_id, title, description, programme, min_cgpa, location, months,
# allowance, quota, status
NEW_VACANCIES = [
    (1, "Data Analyst Intern", "Python, SQL and dashboards.",
     "Data Science", 3.00, "Kuala Lumpur", 6, 900, 3, "published"),
    (1, "Frontend Developer Intern", "HTML, CSS and JavaScript.",
     "Software Engineering", 2.80, "Cyberjaya", 4, 800, 2, "published"),
    (1, "AI Research Intern", "Machine-learning experiments.",
     "Data Science", 3.40, "Remote", 6, 1100, 2, "published"),
    (13, "QA Automation Intern", "Test automation with Python.",
     "Software Engineering", 2.90, "Penang", 5, 750, 2, "published"),
    (13, "Cloud Support Intern", "Linux and networking basics.",
     "Computer Science", 2.70, "Petaling Jaya", 3, 700, 1, "draft"),
    (1, "Backend Developer Intern", "Python APIs and databases.",
     "Software Engineering", 3.10, "Kuala Lumpur", 6, 950, 3, "published"),
    (1, "UI/UX Design Intern", "Figma, research and prototyping.",
     "Information Systems", 2.75, "Remote", 4, 800, 2, "published"),
    (13, "Mobile App Intern", "Flutter for Android and iOS.",
     "Software Engineering", 3.00, "Cyberjaya", 5, 850, 2, "published"),
    (13, "Business Analyst Intern", "Requirements and reporting.",
     "Information Systems", 2.85, "Kuala Lumpur", 4, 780, 2, "published"),
]

STATUS_WEIGHTS = {
    "applied": 26,
    "rejected": 24,
    "shortlisted": 19,
    "interview": 14,
    "offered": 9,
    "accepted": 8,
}

EXPERIENCE_TITLES = [
    ("FYP Frontend Developer", "Universiti Teknologi Malaysia"),
    ("Part-time Junior Developer", "Digital Labs Sdn Bhd"),
    ("Data Collection Assistant", "Research Centre"),
    ("Teaching Assistant - Programming", "Faculty of Computing"),
]

# Hours an employer may take for each move, so the response-speed panels have
# a realistic spread instead of one flat number.
ACTIVITY_DELAYS = {
    "shortlisted": (4, 60),
    "interview": (18, 72),
    "offered": (24, 120),
    "accepted": (24, 144),
    "rejected": (10, 200),
}


def _demo_emails():
    return [f"demo.student{i:03d}{DOMAIN}" for i in range(1, len(STUDENTS) + 1)]


# ---------------------------------------------------------------- clearing
def clear():
    """Delete every row this script created, children first."""
    email_pattern = "demo.student%" + DOMAIN
    with connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT user_id FROM users WHERE email LIKE %s", (email_pattern,))
        user_ids = [r["user_id"] for r in cur.fetchall()]

        cur.execute("SELECT student_id FROM student WHERE user_id = ANY(%s)", (user_ids or [None],))
        student_ids = [r["student_id"] for r in cur.fetchall()]

        cur.execute(
            "SELECT vacancy_id FROM vacancy WHERE description LIKE %s", ("%" + VACANCY_TAG + "%",)
        )
        vacancy_ids = [r["vacancy_id"] for r in cur.fetchall()]

        cur.execute(
            """SELECT application_id FROM application
               WHERE student_id = ANY(%s) OR vacancy_id = ANY(%s)""",
            (student_ids or [None], vacancy_ids or [None]),
        )
        application_ids = [r["application_id"] for r in cur.fetchall()]

        cur.execute(
            """SELECT offer_id FROM offer WHERE application_id = ANY(%s)""",
            (application_ids or [None],),
        )
        offer_ids = [r["offer_id"] for r in cur.fetchall()]

        steps = [
            ("placement", "offer_id = ANY(%s)", (offer_ids or [None],)),
            ("notification", "application_id = ANY(%s)", (application_ids or [None],)),
            ("interview", "application_id = ANY(%s)", (application_ids or [None],)),
            ("match_result", "application_id = ANY(%s)", (application_ids or [None],)),
            ("application_status_log", "application_id = ANY(%s)", (application_ids or [None],)),
            ("offer", "offer_id = ANY(%s)", (offer_ids or [None],)),
            ("application", "application_id = ANY(%s)", (application_ids or [None],)),
            ("student_cv", "student_id = ANY(%s)", (student_ids or [None],)),
            ("student_skill", "student_id = ANY(%s)", (student_ids or [None],)),
            ("student_experience", "student_id = ANY(%s)", (student_ids or [None],)),
            ("li_preference", "student_id = ANY(%s)", (student_ids or [None],)),
            ("student", "student_id = ANY(%s)", (student_ids or [None],)),
            ("users", "user_id = ANY(%s)", (user_ids or [None],)),
            ("vacancy_skill", "vacancy_id = ANY(%s)", (vacancy_ids or [None],)),
            ("vacancy", "vacancy_id = ANY(%s)", (vacancy_ids or [None],)),
        ]
        removed = {}
        for table, where, params in steps:
            cur.execute(f"DELETE FROM {table} WHERE {where}", params)
            removed[table] = cur.rowcount

    for table, count in removed.items():
        if count:
            print(f"  removed {count:>3} from {table}")
    print("Demo data cleared.")
    return 0


def status():
    counts = {}
    counts["demo accounts"] = query(
        "SELECT COUNT(*) AS n FROM users WHERE email LIKE %s",
        ("demo.student%" + DOMAIN,), one=True)["n"]
    counts["demo vacancies"] = query(
        "SELECT COUNT(*) AS n FROM vacancy WHERE description LIKE %s",
        ("%" + VACANCY_TAG + "%",), one=True)["n"]
    counts["students"] = query("SELECT COUNT(*) AS n FROM student", one=True)["n"]
    counts["applications"] = query("SELECT COUNT(*) AS n FROM application", one=True)["n"]
    counts["offers"] = query("SELECT COUNT(*) AS n FROM offer", one=True)["n"]
    counts["placements"] = query("SELECT COUNT(*) AS n FROM placement", one=True)["n"]
    counts["match scores"] = query("SELECT COUNT(*) AS n FROM match_result", one=True)["n"]
    for label, value in counts.items():
        print(f"  {label:<18} {value}")
    return 0


def seed_activity():
    """Give the demo applications a status history and the offers an answer.

    The seed below only stores each application's final status, which leaves
    the response-speed, funnel and offer panels empty. This fills those tables
    in. It is safe to run again: applications that already have history and
    offers that already have an answer are skipped.
    """
    now = datetime.now(timezone.utc)
    apps = query(
        """
        SELECT a.application_id, a.status, a.applied_at, c.user_id AS employer_id
        FROM application a
        JOIN student s ON s.student_id = a.student_id
        JOIN users u ON u.user_id = s.user_id
        JOIN vacancy v ON v.vacancy_id = a.vacancy_id
        JOIN company c ON c.company_id = v.company_id
        WHERE u.email LIKE %s
        ORDER BY a.application_id
        """,
        ("demo.student%" + DOMAIN,),
    )
    logged = {
        row["application_id"]
        for row in query("SELECT DISTINCT application_id FROM application_status_log")
    }
    offers = query(
        """
        SELECT o.offer_id, o.issued_at, o.offer_status
        FROM offer o
        JOIN application a ON a.application_id = o.application_id
        JOIN student s ON s.student_id = a.student_id
        JOIN users u ON u.user_id = s.user_id
        WHERE u.email LIKE %s AND o.responded_at IS NULL
        ORDER BY o.offer_id
        """,
        ("demo.student%" + DOMAIN,),
    )

    chains = {
        "shortlisted": ["shortlisted"],
        "interview": ["shortlisted", "interview"],
        "offered": ["shortlisted", "interview", "offered"],
        "accepted": ["shortlisted", "interview", "offered", "accepted"],
        "rejected": ["rejected"],
    }

    logs = []
    for app in apps:
        if app["application_id"] in logged:
            continue
        old = "applied"
        when = app["applied_at"]
        for stage in chains.get(app["status"], []):
            low, high = ACTIVITY_DELAYS[stage]
            when = min(when + timedelta(hours=RNG.randint(low, high)),
                       now - timedelta(hours=1))
            logs.append((app["application_id"], old, stage,
                         app["employer_id"], when))
            old = stage

    answered = 0
    with connection() as conn, conn.cursor() as cur:
        if logs:
            execute_values(
                cur,
                """INSERT INTO application_status_log
                       (application_id, old_status, new_status, changed_by, changed_at)
                   VALUES %s""",
                logs,
            )

        for index, offer in enumerate(offers):
            issued = offer["issued_at"]
            if offer["offer_status"] == "accepted":
                when = min(issued + timedelta(days=RNG.randint(1, 5),
                                              hours=RNG.randint(0, 20)),
                           now - timedelta(hours=2))
                cur.execute(
                    "UPDATE offer SET responded_at=%s WHERE offer_id=%s",
                    (when, offer["offer_id"]),
                )
                answered += 1
            elif offer["offer_status"] == "pending" and index % 3 == 0:
                when = min(issued + timedelta(days=RNG.randint(1, 4)),
                           now - timedelta(hours=2))
                cur.execute(
                    """UPDATE offer SET offer_status='declined', responded_at=%s
                       WHERE offer_id=%s""",
                    (when, offer["offer_id"]),
                )
                answered += 1
            elif offer["offer_status"] == "pending":
                cur.execute(
                    "UPDATE offer SET expiry_date=%s WHERE offer_id=%s",
                    (now.date() + timedelta(days=21), offer["offer_id"]),
                )

    print("Demo activity added.")
    print(f"  status history {len(logs)}")
    print(f"  offer answers  {answered}")
    return 0



# ---------------------------------------------------------------- resumes
def _pdf_escape(text):
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def write_text_pdf(path, lines, leading=17):
    """Write a small, valid one-column PDF containing these lines.

    Used for the demo resumes only, so the evidence panel has real text to
    read without adding a PDF-writing dependency to the project.
    """
    per_page = 44
    pages = [lines[i:i + per_page] for i in range(0, len(lines), per_page)] or [[""]]
    objects = {
        1: "<< /Type /Catalog /Pages 2 0 R >>",
        2: None,   # filled after the page objects are known
        3: "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    }
    kids = []
    for index, page in enumerate(pages):
        page_id, content_id = 4 + index * 2, 5 + index * 2
        kids.append("%d 0 R" % page_id)
        body = "".join("(%s) Tj\n0 -%d Td\n" % (_pdf_escape(line), leading)
                       for line in page)
        stream = "BT\n/F1 10.5 Tf\n72 790 Td\n" + body + "ET"
        objects[page_id] = (
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
            "/Resources << /Font << /F1 3 0 R >> >> /Contents %d 0 R >>" % content_id
        )
        objects[content_id] = "<< /Length %d >>\nstream\n%s\nendstream" % (
            len(stream.encode("latin-1", "replace")), stream)
    objects[2] = "<< /Type /Pages /Kids [%s] /Count %d >>" % (" ".join(kids), len(kids))

    out = bytearray(b"%PDF-1.4\n")
    offsets = {}
    for object_id in sorted(objects):
        offsets[object_id] = len(out)
        out += ("%d 0 obj\n%s\nendobj\n" % (
            object_id, objects[object_id])).encode("latin-1", "replace")
    start = len(out)
    out += ("xref\n0 %d\n" % (len(objects) + 1)).encode("latin-1")
    out += b"0000000000 65535 f \n"
    for object_id in sorted(objects):
        out += ("%010d 00000 n \n" % offsets[object_id]).encode("latin-1")
    out += ("trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n"
            % (len(objects) + 1, start)).encode("latin-1")
    with open(path, "wb") as handle:
        handle.write(bytes(out))


CORE_SKILLS = {
    "Software Engineering": [
        ("Python", "adv"), ("Flask", "adv"), ("PostgreSQL", "inter"),
        ("HTML & CSS", "adv"), ("REST API Development", "inter"),
        ("Git & GitHub", "adv"),
    ],
    "Data Science": [
        ("Python", "adv"), ("Pandas & NumPy", "adv"), ("Machine Learning", "inter"),
        ("Data Visualization", "inter"), ("SQL", "adv"), ("Statistics", "inter"),
    ],
    "Computer Science": [
        ("Python", "adv"), ("Java", "inter"), ("SQL", "inter"),
        ("Git & GitHub", "adv"), ("Data Structures & Algorithms", "inter"),
        ("Operating Systems", "basic"),
    ],
    "Information Systems": [
        ("SQL", "adv"), ("Business Analysis", "inter"), ("Advanced Excel", "adv"),
        ("REST API Development", "basic"), ("Python", "inter"),
        ("Project Management", "inter"),
    ],
    "Cybersecurity": [
        ("Network Security", "adv"), ("Cybersecurity Fundamentals", "adv"),
        ("Linux & Command Line", "inter"), ("Python", "inter"),
        ("Computer Networking", "inter"), ("Penetration Testing", "basic"),
    ],
    "Multimedia / Interactive Media": [
        ("UI/UX Design", "adv"), ("Figma", "adv"), ("HTML & CSS", "inter"),
        ("Graphic Design", "inter"), ("Adobe Photoshop", "basic"),
    ],
}


def seed_skills():
    """Give each demo student a realistic core skill set for their programme.

    The original seed picked random skills, so almost every pair looked like a
    mismatch and the evidence panel had little to explain. Only missing skills
    are added; nothing already on a profile is changed.
    """
    catalogue = {row["skill_name"]: row["skill_id"] for row in query(
        "SELECT skill_id, skill_name FROM skill")}
    students = query(
        """
        SELECT s.student_id, s.programme
        FROM student s JOIN users u ON u.user_id = s.user_id
        WHERE u.email LIKE %s
        """,
        ("demo.student%" + DOMAIN,),
    )
    added = 0
    with connection() as conn, conn.cursor() as cur:
        for student in students:
            for name, level in CORE_SKILLS.get(student["programme"], []):
                skill_id = catalogue.get(name)
                if not skill_id:
                    continue
                cur.execute(
                    """
                    INSERT INTO student_skill
                        (student_id, skill_id, proficiency, source, is_confirmed)
                    SELECT %s, %s, %s, 'manual', TRUE
                    WHERE NOT EXISTS (
                        SELECT 1 FROM student_skill
                        WHERE student_id=%s AND skill_id=%s
                    )
                    """,
                    (student["student_id"], skill_id, level,
                     student["student_id"], skill_id),
                )
                added += cur.rowcount

    if added:
        import matching
        for student in students:
            matching.refresh_stored_matches(student_id=student["student_id"])
    print("Demo core skills added.")
    print(f"  new skills      {added}")
    return added


def seed_resumes():
    """Write a realistic text resume for every demo student and store its text.

    The profiles only had placeholder PDFs, so the explainability panels had no
    applicant words to quote. The content uses each student's own confirmed
    skills, experience and programme.
    """
    # CVs live outside static/, next to everything else the portal keeps private.
    folder = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          "private_uploads", "cvs")
    os.makedirs(folder, exist_ok=True)
    students = query(
        """
        SELECT s.student_id, s.matric_no, s.full_name, s.programme, s.cgpa, u.email
        FROM student s JOIN users u ON u.user_id = s.user_id
        WHERE u.email LIKE %s
        ORDER BY s.student_id
        """,
        ("demo.student%" + DOMAIN,),
    )
    seed_skills()
    written = 0
    for student in students:
        skills = query(
            """
            SELECT sk.skill_name, ss.proficiency
            FROM student_skill ss JOIN skill sk ON sk.skill_id = ss.skill_id
            WHERE ss.student_id=%s AND ss.is_confirmed
            ORDER BY sk.skill_name
            """,
            (student["student_id"],),
        )
        experience = query(
            """
            SELECT title, organisation, start_date, end_date, description
            FROM student_experience
            WHERE student_id=%s AND is_confirmed
            ORDER BY start_date DESC NULLS LAST
            """,
            (student["student_id"],),
        )
        names = [row["skill_name"] for row in skills]
        top = names[:3] or ["Python", "SQL"]
        programme = student["programme"] or "Computer Science"
        cgpa = float(student["cgpa"] or 0)

        lines = [
            student["full_name"].upper(),
            "%s | Matric no: %s" % (programme, student["matric_no"] or "-"),
            "Email: %s | CGPA: %.2f / 4.00" % (student["email"], cgpa),
            "",
            "PROFILE",
            "%s student seeking an industrial training placement. "
            "Interested in %s." % (programme, ", ".join(top)),
            "",
            "EDUCATION",
            "Universiti Teknikal Malaysia Melaka",
            "Bachelor of Computer Science (Hons) - %s" % programme,
            "CGPA %.2f / 4.00 | Expected graduation 2026" % cgpa,
            "",
            "TECHNICAL SKILLS",
        ]
        for level, label in (("adv", "Advanced"), ("inter", "Intermediate"),
                             ("basic", "Basic")):
            group = [row["skill_name"] for row in skills if row["proficiency"] == level]
            if group:
                lines.append("%s: %s" % (label, ", ".join(group)))

        lines += ["", "EXPERIENCE"]
        if experience:
            for entry in experience:
                period = entry["start_date"].strftime("%b %Y") if entry["start_date"] else "2025"
                end = entry["end_date"].strftime("%b %Y") if entry["end_date"] else "Present"
                lines.append("%s - %s (%s - %s)" % (
                    entry["title"], entry["organisation"] or "Project team", period, end))
                lines.append("  " + (entry["description"] or
                                     "Developed features using %s." % ", ".join(top[:2])))
        else:
            lines.append("Coursework and team assignments using %s." % ", ".join(top[:2]))

        lines += [
            "",
            "PROJECTS",
            "Final Year Project: %s prototype built with %s." % (
                top[0], ", ".join(top[1:3] or top[:1])),
            "Course project: web application using %s and %s." % (
                top[-1], names[1] if len(names) > 1 else "SQL"),
            "",
            "ACHIEVEMENTS",
            "Dean's List, Faculty of Computing (2025)",
            "Participated in a 36-hour hackathon and delivered a working prototype.",
        ]

        relative = "private_uploads/cvs/cv_%s.pdf" % (
            student["matric_no"] or student["student_id"])
        write_text_pdf(os.path.join(folder, os.path.basename(relative)),
                       [" ".join(line.split()) for line in lines])
        query(
            """
            UPDATE student_cv SET file_path=%s, parsed_text=%s, parse_status='parsed',
                                  uploaded_at=now()
            WHERE cv_id = (SELECT cv_id FROM student_cv WHERE student_id=%s
                           ORDER BY is_active DESC, uploaded_at DESC LIMIT 1)
            """,
            (relative, "\n".join(lines), student["student_id"]),
        )
        written += 1

    print("Demo resumes written.")
    print(f"  resumes         {written}")
    return 0


# ---------------------------------------------------------------- seeding
def seed():
    already = query(
        "SELECT COUNT(*) AS n FROM users WHERE email LIKE %s",
        ("demo.student%" + DOMAIN,), one=True)["n"]
    if already:
        print("Demo students already exist. Run `python demo_seed.py --clear` first.")
        return 1

    password = generate_password_hash(DEMO_PASSWORD)
    now = datetime.now(timezone.utc)

    with connection() as conn, conn.cursor() as cur:
        # ---- student accounts ----
        rows = [
            (email, password, "student", "active", False)
            for email in _demo_emails()
        ]
        users = execute_values(
            cur,
            """INSERT INTO users (email, password_hash, role, account_status,
                                  must_change_password)
               VALUES %s RETURNING user_id, email""",
            rows, fetch=True,
        )
        user_id = {r["email"]: r["user_id"] for r in users}

        # ---- student profiles ----
        rows = [
            (user_id[email], name, matric, programme, cgpa, committee_id, profile_status)
            for email, (name, matric, programme, cgpa, committee_id, profile_status)
            in zip(_demo_emails(), STUDENTS)
        ]
        students = execute_values(
            cur,
            """INSERT INTO student (user_id, full_name, matric_no, programme, cgpa,
                                    committee_id, profile_status)
               VALUES %s RETURNING student_id, matric_no""",
            rows, fetch=True,
        )
        student_id = {r["matric_no"]: r["student_id"] for r in students}
        committee_of = {m: c for (_, m, _, _, c, _) in STUDENTS}

        # ---- reported TUAH totals (self-reported, never calculated here) ----
        cur.executemany(
            "UPDATE student SET tuah_score=%s WHERE matric_no=%s",
            [(DEMO_TUAH_TOTALS[i % len(DEMO_TUAH_TOTALS)], student[1])
             for i, student in enumerate(STUDENTS)],
        )

        # ---- one CV per student ----
        rows = [
            (student_id[matric], f"/demo/{matric}.pdf", "PDF", "parsed", True,
             now - timedelta(days=RNG.randint(20, 170)))
            for (_, matric, _, _, _, _) in STUDENTS
        ]
        cvs = execute_values(
            cur,
            """INSERT INTO student_cv (student_id, file_path, file_type, parse_status,
                                       is_active, uploaded_at)
               VALUES %s RETURNING cv_id, student_id""",
            rows, fetch=True,
        )
        cv_of = {r["student_id"]: r["cv_id"] for r in cvs}

        # ---- skills ----
        pool = [r["skill_id"] for r in query(
            "SELECT skill_id FROM skill ORDER BY skill_id LIMIT 30")]
        rows = []
        for (_, matric, _, _, _, _) in STUDENTS:
            for skill_id in RNG.sample(pool, RNG.randint(3, 5)):
                rows.append((student_id[matric], skill_id,
                             RNG.choice(["basic", "inter", "adv"]), "manual", True))
        execute_values(
            cur,
            """INSERT INTO student_skill (student_id, skill_id, proficiency, source,
                                          is_confirmed) VALUES %s""",
            rows,
        )
        student_skills = len(rows)

        # ---- a little work experience ----
        rows = []
        for (_, matric, _, _, _, _) in STUDENTS:
            for title, org in RNG.sample(EXPERIENCE_TITLES, RNG.randint(0, 2)):
                start = date(2024, RNG.randint(1, 9), 1)
                rows.append((student_id[matric], title, org, start,
                             start + timedelta(days=90), None, "manual", True))
        if rows:
            execute_values(
                cur,
                """INSERT INTO student_experience (student_id, title, organisation,
                        start_date, end_date, description, source, is_confirmed)
                   VALUES %s""",
                rows,
            )

        # ---- vacancies (tagged so --clear can find them) ----
        rows = [
            (company_id, title, f"{text} {VACANCY_TAG}", programme, min_cgpa, location,
             months, date(2026, 1, 5), date(2026, 1, 5) + timedelta(days=30 * months),
             allowance, quota, vacancy_status,
             now - timedelta(days=RNG.randint(30, 150)) if vacancy_status == "published" else None)
            for (company_id, title, text, programme, min_cgpa, location, months,
                 allowance, quota, vacancy_status) in NEW_VACANCIES
        ]
        created = execute_values(
            cur,
            """INSERT INTO vacancy (company_id, title, description, programme, min_cgpa,
                    location, duration_months, start_date, end_date, allowance, quota,
                    status, published_at)
               VALUES %s RETURNING vacancy_id""",
            rows, fetch=True,
        )
        new_vacancy_ids = [r["vacancy_id"] for r in created]

        skill_rows = [
            (vacancy_id, skill_id, required)
            for vacancy_id in new_vacancy_ids
            for skill_id, required in zip(RNG.sample(pool, 4), [True, True, False, False])
        ]
        execute_values(
            cur,
            "INSERT INTO vacancy_skill (vacancy_id, skill_id, is_required) VALUES %s",
            skill_rows,
        )

        # ---- applications spread over the last six months ----
        # Read on this transaction's own cursor: the vacancies above are not
        # committed yet, so the autocommit pool in query() cannot see them.
        cur.execute("SELECT vacancy_id FROM vacancy WHERE status='published'")
        open_vacancies = [r["vacancy_id"] for r in cur.fetchall()]
        picks = []
        for (_, matric, _, _, _, _) in STUDENTS:
            for vacancy_id in RNG.sample(open_vacancies,
                                         min(RNG.randint(4, 7), len(open_vacancies))):
                month = RNG.choices([5, 4, 3, 2, 1, 0], weights=[5, 8, 11, 14, 15, 9])[0]
                if month == 0:
                    days_ago = RNG.randint(0, min(24, now.day - 1))
                else:
                    days_ago = month * 30 + RNG.randint(0, 27)
                picks.append((student_id[matric], vacancy_id, days_ago))

        rows = []
        for sid, vacancy_id, days_ago in picks:
            applied = now - timedelta(days=days_ago)
            rows.append((sid, vacancy_id, cv_of[sid],
                         RNG.choices(list(STATUS_WEIGHTS),
                                     weights=list(STATUS_WEIGHTS.values()))[0],
                         applied, applied))

        # make sure the demo has real offers and placements to show
        statuses = [r[3] for r in rows]
        for wanted, target, donors in (
            ("accepted", 7, ("applied", "shortlisted", "interview")),
            ("offered", 9, ("applied", "shortlisted")),
        ):
            while statuses.count(wanted) < target:
                for index, value in enumerate(statuses):
                    if value in donors:
                        statuses[index] = wanted
                        rows[index] = rows[index][:3] + (wanted,) + rows[index][4:]
                        break
                else:
                    break

        applications = execute_values(
            cur,
            """INSERT INTO application (student_id, vacancy_id, cv_id, status,
                                        applied_at, updated_at)
               VALUES %s
               RETURNING application_id, student_id, vacancy_id, status, applied_at""",
            rows, fetch=True,
        )

        # ---- match scores for every application ----
        rows = []
        for application in applications:
            total = round(RNG.uniform(48, 96), 1)
            rows.append((
                application["application_id"], total,
                round(min(100, total + RNG.uniform(-8, 8)), 1),
                round(min(100, total + RNG.uniform(-10, 10)), 1),
                round(min(100, total + RNG.uniform(-12, 12)), 1),
                round(min(100, total + RNG.uniform(-15, 15)), 1),
                application["applied_at"] + timedelta(hours=2),
            ))
        execute_values(
            cur,
            """INSERT INTO match_result (application_id, total_score, skill_score,
                    cgpa_score, programme_score, experience_score, computed_at)
               VALUES %s""",
            rows,
        )

        # ---- interviews ----
        rows = []
        for application in applications:
            if application["status"] != "interview":
                continue
            when = application["applied_at"] + timedelta(days=RNG.randint(3, 12))
            venue = "Google Meet" if RNG.random() < 0.5 else "Room BK-3"
            rows.append((
                application["application_id"], when,
                RNG.choice(["online", "onsite"]),
                venue,
                "completed" if when < now else "scheduled",
            ))
        if rows:
            execute_values(
                cur,
                """INSERT INTO interview (application_id, scheduled_at, mode,
                        venue_or_link, interview_status) VALUES %s""",
                rows,
            )

        # ---- offers and placements ----
        rows = []
        for application in applications:
            if application["status"] not in ("offered", "accepted"):
                continue
            rows.append((
                application["application_id"],
                date(2026, 2, 2), date(2026, 8, 2), RNG.choice([700, 800, 900, 1100]),
                application["applied_at"] + timedelta(days=RNG.randint(10, 25)),
                date(2026, 2, 15),
                "accepted" if application["status"] == "accepted" else "pending",
            ))
        offers = execute_values(
            cur,
            """INSERT INTO offer (application_id, start_date, end_date, allowance,
                    issued_at, expiry_date, offer_status)
               VALUES %s RETURNING offer_id, application_id, offer_status""",
            rows, fetch=True,
        ) if rows else []

        student_of_app = {a["application_id"]: a["student_id"] for a in applications}
        matric_of_student = {sid: matric for matric, sid in student_id.items()}
        placement_rows = []
        for offer in offers:
            if offer["offer_status"] != "accepted":
                continue
            sid = student_of_app[offer["application_id"]]
            placement_rows.append((
                offer["offer_id"], committee_of[matric_of_student[sid]],
                date(2026, 2, 2), date(2026, 8, 2),
                RNG.choice(["upcoming", "ongoing", "completed", "ongoing"]),
            ))
        if placement_rows:
            execute_values(
                cur,
                """INSERT INTO placement (offer_id, committee_id, start_date, end_date,
                        placement_status) VALUES %s""",
                placement_rows,
            )

    print("Demo data created.")
    print(f"  students        {len(STUDENTS)}")
    print(f"  vacancies       {len(new_vacancy_ids)}")
    print(f"  student skills  {student_skills}")
    print(f"  applications    {len(applications)}")
    print(f"  offers          {len(offers)}")
    print(f"  placements      {len(placement_rows)}")
    print(f"  login password  {DEMO_PASSWORD} (demo students only)")
    seed_activity()
    seed_resumes()
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Demo data for the analytics dashboards.")
    parser.add_argument("--seed", action="store_true", help="insert the demo rows")
    parser.add_argument("--clear", action="store_true", help="remove every demo row")
    parser.add_argument("--status", action="store_true", help="show current counts")
    parser.add_argument("--activity", action="store_true",
                        help="add status history and offer answers to the demo rows")
    parser.add_argument("--resumes", action="store_true",
                        help="write text resumes for the demo students")
    args = parser.parse_args()

    if args.activity:
        raise SystemExit(seed_activity())
    if args.resumes:
        raise SystemExit(seed_resumes())
    if args.clear:
        raise SystemExit(clear())
    if args.seed:
        raise SystemExit(seed())
    raise SystemExit(status())
