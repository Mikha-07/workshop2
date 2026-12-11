"""Populate the LI-Match AI Singapore *import* branch with demo data.

Target (hard-checked before anything is written):

    project  Li-Match AI Singapore  (empty-pond-53909113)
    branch   import                 (br-twilight-lake-bi51c0fi)
    database neondb

The production branch is never touched.  Every row is tagged with the
@li-match.demo email domain, so a second run detects the existing demo data and
stops instead of creating duplicates.

Usage, from the Code directory:

    python demo_dataset_seed.py            # insert the demo data
    python demo_dataset_seed.py --status   # show what is there
    python demo_dataset_seed.py --csv PATH # write the account list elsewhere

Identity columns are always omitted from INSERT and their generated values are
captured with RETURNING.  Nothing assumes an id starts at 1.
"""

import argparse
import csv
import os
import random
import sys
from datetime import date, datetime, timedelta, timezone

import psycopg2
from psycopg2.extras import RealDictCursor, execute_values
from werkzeug.security import generate_password_hash

from demo_seed import write_text_pdf

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ENV_FILE = os.path.join(BASE_DIR, ".env")
PRIVATE_ROOT = os.path.join(BASE_DIR, "private_uploads")
CV_DIR = os.path.join(PRIVATE_ROOT, "cvs")
SSM_DIR = os.path.join(PRIVATE_ROOT, "ssm")

# The import branch endpoint.  A mismatch aborts before any write.
EXPECTED_ENDPOINT = "ep-little-morning-bi0pd5ao"

DEMO_DOMAIN = "@li-match.demo"
DEMO_PASSWORD = "Demo@1234"
VACANCY_TAG = "[workshop-demo]"
SEED = 20261210
RNG = random.Random(SEED)

PROGRAMMES = [
    "Artificial Intelligence",
    "Cyber Security",
    "Software Engineering",
    "Data Engineering",
    "Game Technology",
]

SOFT_SKILLS = [
    "Communication", "Teamwork", "Problem Solving", "Analytical Thinking",
    "Time Management", "Collaboration", "Critical Thinking", "Adaptability",
]

SKILL_POOL = {
    "Artificial Intelligence": [
        "Artificial Intelligence", "Machine Learning", "Deep Learning", "Python",
        "TensorFlow", "PyTorch", "Natural Language Processing", "Computer Vision",
        "Scikit-learn", "Pandas", "NumPy", "SQL", "Model Evaluation",
        "Generative AI", "Prompt Engineering",
    ],
    "Cyber Security": [
        "Cybersecurity", "Network Security", "Ethical Hacking", "Penetration Testing",
        "Linux & Command Line", "Python", "Computer Networking", "Firewall Configuration",
        "Vulnerability Assessment", "Security Operations", "TCP/IP",
        "Information Security", "Bash Scripting", "Cybersecurity Fundamentals", "Docker",
    ],
    "Software Engineering": [
        "Python", "Java", "JavaScript", "Git", "GitHub", "Software Testing",
        "Unit Testing", "Agile & Scrum", "REST API Development", "React", "Node.js",
        "SQL", "Docker", "Design Patterns", "Object-Oriented Programming", "CI/CD",
        "TypeScript", "Flask",
    ],
    "Data Engineering": [
        "Python", "SQL", "ETL", "Data Engineering", "Apache Spark", "Apache Kafka",
        "PostgreSQL", "Data Warehousing", "Big Data Processing", "Data Cleaning",
        "Pandas", "Database Design", "Cloud Computing", "Docker", "Microsoft Azure",
        "Data Analysis",
    ],
    "Game Technology": [
        "Unity", "Unity Game Development", "Unreal Engine", "Game Development",
        "C#", "C++", "3D Modelling", "Blender", "Animation", "Adobe Photoshop",
        "UI/UX Design", "Git", "JavaScript", "Mobile App Development",
    ],
}

EXPERIENCE_TITLES = {
    "Artificial Intelligence": [
        ("AI Research Assistant", "Centre for AI Research (Demo)"),
        ("Machine Learning Intern", "TechNova Solutions (Demo)"),
    ],
    "Cyber Security": [
        ("SOC Analyst Intern", "CyberRange Lab (Demo)"),
        ("IT Security Assistant", "DataBridge Analytics (Demo)"),
    ],
    "Software Engineering": [
        ("Junior Web Developer", "Digital Labs Sdn Bhd (Demo)"),
        ("Software Engineering Intern", "TechNova Solutions (Demo)"),
    ],
    "Data Engineering": [
        ("Data Analyst Intern", "Analytics Hub Sdn Bhd (Demo)"),
        ("Data Engineering Assistant", "DataBridge Analytics (Demo)"),
    ],
    "Game Technology": [
        ("Game Developer Intern", "PixelForge Studio (Demo)"),
        ("QA Tester (Games)", "PixelForge Studio (Demo)"),
    ],
}

PROJECTS = {
    "Artificial Intelligence": [
        ("Campus Chatbot with RAG", "AI Developer",
         "Python, Flask, Sentence Embeddings, PostgreSQL",
         "A question-answering chatbot over the faculty handbook. Retrieves passages, ranks them and answers with citations."),
        ("Recycling Image Classifier", "Machine Learning Engineer",
         "Python, TensorFlow, OpenCV, Keras",
         "A CNN that sorts waste photos into six classes. Reached 91% validation accuracy on a 4,000-image set."),
    ],
    "Cyber Security": [
        ("Home Lab Intrusion Detection", "Security Analyst",
         "Linux, Snort, Wireshark, Python",
         "A small SOC lab that captures traffic, raises alerts and documents the triage steps for each alert."),
        ("Phishing Awareness Simulation", "Project Lead",
         "Python, HTML, SQL",
         "A consent-based awareness exercise with a fake login page, a training page and an anonymised result dashboard."),
    ],
    "Software Engineering": [
        ("Internship Portal", "Full-Stack Developer",
         "Python, Flask, PostgreSQL, HTML & CSS",
         "A placement portal with student profiles, employer vacancies and an application tracker. Uses parameterised SQL."),
        ("Habit Tracker Mobile App", "Android Developer",
         "Kotlin, Android Studio, SQLite",
         "An offline-first habit tracker with reminders, streaks and a weekly summary chart."),
    ],
    "Data Engineering": [
        ("Retail Sales Data Pipeline", "Data Engineer",
         "Python, Apache Spark, PostgreSQL, ETL",
         "A batch pipeline that cleans daily sales files, loads a star schema and refreshes a Power BI report."),
        ("Student Performance Dashboard", "Data Analyst",
         "SQL, Python, Power BI, Pandas",
         "A dashboard that joins results, attendance and programme data, with filters for cohort and semester."),
    ],
    "Game Technology": [
        ("2D Platformer Prototype", "Game Programmer",
         "Unity, C#, Aseprite",
         "A short platformer with three levels, checkpoints, enemy AI and a save system. Built for a game jam."),
        ("AR Campus Tour Mini-Game", "Unity Developer",
         "Unity, C#, AR Foundation, Blender",
         "A location-based tour that shows 3D models of campus landmarks and awards points for each visit."),
    ],
}

CERTIFICATIONS = {
    "Artificial Intelligence": "Workshop Certificate - Applied Machine Learning",
    "Cyber Security": "Workshop Certificate - Network Defence Basics",
    "Software Engineering": "Workshop Certificate - Clean Code and Testing",
    "Data Engineering": "Workshop Certificate - Data Pipelines with Spark",
    "Game Technology": "Workshop Certificate - Unity Game Development",
}

# name, programme, cgpa, tuah
STUDENTS = [
    ("Aisyah Nur Rahman", "Artificial Intelligence", 3.82, 285),
    ("Muhammad Haziq Zulkifli", "Artificial Intelligence", 3.41, 190),
    ("Nur Farahin Aziz", "Artificial Intelligence", 3.90, 340),
    ("Tan Wei Ming", "Artificial Intelligence", 3.55, 150),
    ("Kavitha Rajendran", "Artificial Intelligence", 3.28, 95),
    ("Arif Zulkarnain", "Artificial Intelligence", 3.66, 275),
    ("Chong Mei Ling", "Artificial Intelligence", 3.74, 310),
    ("Syafiq Iskandar", "Artificial Intelligence", 3.12, 60),
    ("Priya Nair", "Cyber Security", 3.95, 365),
    ("Amirul Hakim", "Cyber Security", 3.47, 210),
    ("Goh Jia Hui", "Cyber Security", 3.33, 120),
    ("Farah Aqilah", "Cyber Security", 3.61, 250),
    ("Daniel Lim", "Cyber Security", 3.20, 85),
    ("Nadia Salleh", "Cyber Security", 3.69, 300),
    ("Harpreet Kaur", "Cyber Security", 3.08, 45),
    ("Zulhilmi Osman", "Cyber Security", 3.52, 175),
    ("Lim Wei Jie", "Software Engineering", 3.88, 330),
    ("Siti Zulaikha", "Software Engineering", 3.44, 205),
    ("Ahmad Firdaus", "Software Engineering", 3.19, 110),
    ("Michelle Ong", "Software Engineering", 3.72, 290),
    ("Rajesh Kumar", "Software Engineering", 3.35, 165),
    ("Nurul Izzati", "Software Engineering", 3.57, 240),
    ("Kelvin Chua", "Software Engineering", 2.95, 40),
    ("Hazwan Rahim", "Software Engineering", 3.64, 260),
    ("Sharifah Aliya", "Data Engineering", 3.79, 320),
    ("Wong Kai Sheng", "Data Engineering", 3.51, 230),
    ("Muhammad Irfan", "Data Engineering", 3.26, 135),
    ("Anushka Menon", "Data Engineering", 3.84, 345),
    ("Faiz Roslan", "Data Engineering", 3.09, 70),
    ("Cheryl Teo", "Data Engineering", 3.62, 255),
    ("Azlan Shah", "Data Engineering", 3.38, 180),
    ("Divya Pillai", "Data Engineering", 3.93, 370),
    ("Adam Iskandar", "Game Technology", 3.46, 200),
    ("Lee Xin Yi", "Game Technology", 3.71, 295),
    ("Rizal Hamzah", "Game Technology", 3.14, 100),
    ("Tanvi Sharma", "Game Technology", 3.59, 235),
    ("Fikri Azman", "Game Technology", 3.02, 55),
    ("Jasmine Koh", "Game Technology", 3.67, 265),
    ("Hakim Danish", "Game Technology", 3.31, 145),
    ("Elena Rodrigues", "Game Technology", 3.85, 350),
]

COMMITTEES = [
    ("DEMO-CMT-001", "Dr. Nurul Huda binti Ismail", "Artificial Intelligence",
     "011-2400 1001"),
    ("DEMO-CMT-002", "Assoc. Prof. Dr. Lee Chong Wei", "Cyber Security",
     "011-2400 1002"),
]

# Which committee looks after which programme.
COMMITTEE_OF_PROGRAMME = {
    "Artificial Intelligence": 0,
    "Data Engineering": 0,
    "Game Technology": 0,
    "Cyber Security": 1,
    "Software Engineering": 1,
}

COMPANIES = [
    {
        "company_name": "TechNova Solutions (Demo)",
        "email": "demo.employer.technova@li-match.demo",
        "ssm_no": "DEMO-SSM-TECHNOVA-0001",
        "industry": "Information Technology",
        "address": "Level 8, Menara Demo, Jalan Ampang, 50450 Kuala Lumpur",
        "contact_person": "Faridah binti Yusof",
        "phone": "03-2000 1001",
        "profile": ("A fictional technology consultancy used for the LI-Match AI workshop. "
                    "It builds web, data and AI products for Malaysian clients. This is "
                    "demonstration data, not a real company."),
    },
    {
        "company_name": "DataBridge Analytics (Demo)",
        "email": "demo.employer.databridge@li-match.demo",
        "ssm_no": "DEMO-SSM-DATABRIDGE-0002",
        "industry": "Information Technology",
        "address": "Level 12, Bayan Demo Tower, 10200 Penang",
        "contact_person": "Kevin Tan",
        "phone": "04-3000 2002",
        "profile": ("A fictional analytics firm used for the LI-Match AI workshop. "
                    "It works on data platforms, dashboards and machine-learning pilots. "
                    "This is demonstration data, not a real company."),
    },
]

# company index, title, programmes, skills (name, required, weight), min_cgpa,
# location, city, postcode, weeks, allowance, quota, status
VACANCIES = [
    (0, "AI Engineer Intern",
     ["Artificial Intelligence", "Data Engineering"],
     [("Machine Learning", True, 0.30), ("Python", True, 0.25),
      ("TensorFlow", False, 0.20), ("SQL", True, 0.15), ("Model Evaluation", False, 0.10)],
     3.20, "Kuala Lumpur", "Kuala Lumpur", "50450", 24, 1200, 3, "published",
     "Join the applied AI team to build and evaluate machine-learning prototypes. "
     "You will clean datasets, train models and write short evaluation reports."),
    (0, "Cybersecurity Analyst Intern",
     ["Cyber Security", "Software Engineering"],
     [("Cybersecurity", True, 0.30), ("Network Security", True, 0.25),
      ("Linux & Command Line", True, 0.20), ("Python", False, 0.15),
      ("Vulnerability Assessment", False, 0.10)],
     3.00, "Selangor", "Cyberjaya", "63000", 20, 1000, 2, "published",
     "Support the security operations team with alert triage, asset checks and "
     "short vulnerability reports. You will work under a senior analyst."),
    (0, "Full-Stack Developer Intern",
     ["Software Engineering", "Artificial Intelligence"],
     [("Python", True, 0.25), ("Flask", True, 0.20), ("React", True, 0.20),
      ("SQL", True, 0.20), ("Git", False, 0.15)],
     2.90, "Kuala Lumpur", "Kuala Lumpur", "50450", 24, 950, 4, "published",
     "Build internal web features from design to deployment. The team uses Flask, "
     "React and PostgreSQL, with code review on every change."),
    (0, "Data Engineer Intern",
     ["Data Engineering", "Artificial Intelligence"],
     [("Python", True, 0.25), ("SQL", True, 0.25), ("ETL", True, 0.20),
      ("Apache Spark", False, 0.20), ("PostgreSQL", False, 0.10)],
     3.10, "Selangor", "Subang Jaya", "47500", 24, 1100, 3, "published",
     "Help build batch pipelines that move partner data into the warehouse. "
     "You will write SQL checks, fix data quality issues and document each pipeline."),
    (0, "Game Developer Intern",
     ["Game Technology", "Software Engineering"],
     [("Unity", True, 0.30), ("C#", True, 0.30), ("Game Development", True, 0.20),
      ("3D Modelling", False, 0.10), ("Git", False, 0.10)],
     2.80, "Selangor", "Cyberjaya", "63000", 20, 900, 2, "published",
     "Work with the serious-games team on training simulations. You will build "
     "small Unity features, fix bugs and test builds on desktop and mobile."),
    (0, "Machine Learning Intern",
     ["Artificial Intelligence", "Data Engineering"],
     [("Machine Learning", True, 0.30), ("Python", True, 0.30),
      ("Pandas", True, 0.20), ("Data Cleaning", False, 0.20)],
     3.30, "Kuala Lumpur", "Kuala Lumpur", "50450", 16, 1000, 2, "draft",
     "A draft vacancy for a machine-learning intern. The description is still "
     "being reviewed by the hiring manager."),
    (0, "Cloud and DevOps Intern",
     ["Software Engineering", "Cyber Security"],
     [("Docker", True, 0.30), ("CI/CD", True, 0.30), ("Linux & Command Line", True, 0.20),
      ("Cloud Computing", False, 0.20)],
     2.95, "Selangor", "Petaling Jaya", "47810", 20, 950, 2, "draft",
     "A draft vacancy for a cloud and DevOps intern. The team is still confirming "
     "the project scope."),
    (0, "Business Analyst Intern",
     ["Software Engineering", "Data Engineering", "Artificial Intelligence"],
     [("Business Analysis", True, 0.30), ("SQL", True, 0.25),
      ("Communication", True, 0.25), ("Requirements Analysis", False, 0.20)],
     2.85, "Kuala Lumpur", "Kuala Lumpur", "50450", 16, 800, 2, "published",
     "Work between clients and the delivery team. You will gather requirements, "
     "write user stories and prepare short progress reports."),
    (1, "Data Analyst Intern",
     ["Data Engineering", "Artificial Intelligence"],
     [("SQL", True, 0.30), ("Power BI", True, 0.25), ("Data Visualization", True, 0.20),
      ("Microsoft Excel", False, 0.15), ("Statistics", False, 0.10)],
     3.00, "Penang", "George Town", "10200", 20, 900, 3, "published",
     "Turn partner data into clear dashboards and short written findings. "
     "You will work with the analytics team on live client reports."),
    (1, "Data Engineering Intern",
     ["Data Engineering", "Software Engineering"],
     [("Python", True, 0.25), ("ETL", True, 0.25), ("PostgreSQL", True, 0.20),
      ("Apache Kafka", False, 0.15), ("Data Warehousing", False, 0.15)],
     3.10, "Penang", "Bayan Lepas", "11900", 24, 1000, 2, "published",
     "Support the platform team with ingestion jobs and warehouse models. "
     "You will monitor pipelines and help fix failed loads."),
    (1, "AI Product Intern",
     ["Artificial Intelligence", "Game Technology"],
     [("Python", True, 0.25), ("Natural Language Processing", True, 0.25),
      ("Prompt Engineering", True, 0.20), ("Generative AI", False, 0.20),
      ("Communication", False, 0.10)],
     3.25, "Remote / Work from home", "Remote", None, 16, 850, 2, "published",
     "Help test and improve an internal assistant that answers questions over "
     "client documents. You will build test sets and record failure cases."),
    (1, "Cybersecurity Intern",
     ["Cyber Security", "Software Engineering"],
     [("Vulnerability Assessment", True, 0.30), ("Network Security", True, 0.25),
      ("Linux & Command Line", True, 0.20), ("Information Security", False, 0.15),
      ("Python", False, 0.10)],
     2.95, "Kuala Lumpur", "Kuala Lumpur", "50000", 20, 950, 2, "published",
     "Assist the security team with hardening checks, access reviews and "
     "documentation of findings. All testing is done in a controlled lab."),
    (1, "Software Engineer Intern",
     ["Software Engineering", "Data Engineering"],
     [("Java", True, 0.25), ("Spring Boot", True, 0.20), ("SQL", True, 0.25),
      ("Git", True, 0.15), ("Unit Testing", False, 0.15)],
     3.00, "Selangor", "Petaling Jaya", "47810", 24, 900, 3, "published",
     "Join a backend squad that maintains APIs for analytics products. You will "
     "write services, tests and small migration scripts."),
    (1, "Game Analytics Intern",
     ["Game Technology", "Data Engineering"],
     [("Python", True, 0.25), ("SQL", True, 0.25), ("Tableau", True, 0.20),
      ("Statistics", True, 0.15), ("Data Cleaning", False, 0.15)],
     2.90, "Selangor", "Cyberjaya", "63000", 16, 800, 2, "published",
     "Study player behaviour in a demo game and build a small analytics "
     "dashboard. You will define events, clean logs and present findings."),
    (1, "Junior Data Scientist",
     ["Artificial Intelligence", "Data Engineering"],
     [("Machine Learning", True, 0.30), ("Python", True, 0.25),
      ("Statistics", True, 0.25), ("Data Visualization", False, 0.20)],
     3.20, "Penang", "George Town", "10200", 24, 1050, 2, "draft",
     "A draft vacancy for a junior data scientist. The team is still finalising "
     "the project and the allowance."),
]

STATUS_PLAN = (["applied"] * 32 + ["shortlisted"] * 20 +
               ["interview"] * 16 + ["rejected"] * 12)


def load_dsn():
    """DATABASE_URL from the environment, else from Code/.env."""
    dsn = os.environ.get("DATABASE_URL")
    if not dsn and os.path.isfile(ENV_FILE):
        with open(ENV_FILE, "r", encoding="utf-8") as handle:
            for line in handle:
                if line.strip().startswith("DATABASE_URL="):
                    dsn = line.split("=", 1)[1].strip().strip('"').strip("'")
                    break
    if not dsn:
        raise SystemExit("DATABASE_URL is not set and Code/.env has no DATABASE_URL.")
    return dsn


def connect():
    dsn = load_dsn()
    conn = psycopg2.connect(dsn, cursor_factory=RealDictCursor)
    conn.autocommit = False
    with conn.cursor() as cur:
        cur.execute("SELECT current_database() AS db")
        db = cur.fetchone()["db"]
        cur.execute("SHOW port")
        cur.execute("SELECT inet_server_addr()::text AS host")
        host = (cur.fetchone()["host"] or "")
    # inet_server_addr() is the server address, not the pooler hostname, so
    # check the configured host instead.
    configured = dsn.split("@", 1)[-1].split("/", 1)[0]
    if EXPECTED_ENDPOINT not in configured:
        conn.rollback()
        conn.close()
        raise SystemExit(
            "Refusing to write: DATABASE_URL does not point at the import branch "
            "endpoint (%s). Configure the import branch first." % EXPECTED_ENDPOINT
        )
    if db != "neondb":
        conn.rollback()
        conn.close()
        raise SystemExit("Refusing to write: database is %r, expected neondb." % db)
    return conn


def demo_counts(cur):
    cur.execute("SELECT COUNT(*) AS n FROM users WHERE email LIKE %s",
                ("demo.%" + DEMO_DOMAIN,))
    return cur.fetchone()["n"]


def pdf_lines_cv(student, skills, experience, project, certification):
    name, programme, cgpa, tuah = student
    lines = [
        name.upper(),
        "%s | Matric no: %s" % (programme, student_matric(name)),
        "Email: %s | CGPA: %.2f / 4.00 | TUAH score: %d" % (
            student_email(name), cgpa, tuah),
        "",
        "FICTIONAL WORKSHOP DEMONSTRATION DATA - NOT A REAL PERSON",
        "",
        "PROFILE",
        "Final-year %s student seeking an industrial training placement." % programme,
        "",
        "EDUCATION",
        "Universiti Teknikal Malaysia Melaka",
        "Bachelor of Computer Science (Hons) - %s" % programme,
        "CGPA %.2f / 4.00 | Expected graduation 2026" % cgpa,
        "",
        "TECHNICAL SKILLS",
    ]
    for level, label in (("adv", "Advanced"), ("inter", "Intermediate"), ("basic", "Basic")):
        group = [s for s, p in skills if p == level]
        if group:
            lines.append("%s: %s" % (label, ", ".join(group)))
    lines += ["", "EXPERIENCE"]
    for title, org, start, end, description in experience:
        lines.append("%s - %s (%s - %s)" % (
            title, org, start.strftime("%b %Y"),
            end.strftime("%b %Y") if end else "Present"))
        lines.append("  " + description)
    lines += ["", "PROJECTS"]
    lines.append("%s (%s)" % (project[0], project[1]))
    lines.append("  Technologies: %s" % project[2])
    lines.append("  " + project[3])
    lines += ["", "CERTIFICATIONS", certification,
              "", "REFERENCES", "Available on request."]
    return lines


def student_email(name):
    index = [s[0] for s in STUDENTS].index(name) + 1
    return "demo.student%03d%s" % (index, DEMO_DOMAIN)


def student_matric(name):
    index = [s[0] for s in STUDENTS].index(name) + 1
    return "DEMO2026%03d" % index


def seed():
    conn = connect()
    written_files = []
    try:
        with conn.cursor() as cur:
            if demo_counts(cur):
                print("Demo rows already exist (%d users with %s)."
                      % (demo_counts(cur), DEMO_DOMAIN))
                print("Nothing was changed. Use --status to inspect them.")
                return 0

            cur.execute("SELECT COUNT(*) AS n FROM skill")
            skill_count = cur.fetchone()["n"]
            if skill_count != 272:
                print("Warning: skill catalogue has %d rows, expected 272." % skill_count)

            cur.execute("SELECT skill_id, skill_name FROM skill")
            skill_id = {row["skill_name"]: row["skill_id"] for row in cur.fetchall()}

            now = datetime.now(timezone.utc)
            password = generate_password_hash(DEMO_PASSWORD)

            # ---------------------------------------------------------- users
            accounts = []
            for index, (name, programme, cgpa, tuah) in enumerate(STUDENTS, 1):
                accounts.append((
                    "demo.student%03d%s" % (index, DEMO_DOMAIN),
                    password, "student", "active", False,
                ))
            accounts.append(("demo.admin@li-match.demo", password, "admin", "active", False))
            for committee in COMMITTEES:
                accounts.append(("demo.committee%s@li-match.demo" % committee[0][-3:],
                                 password, "committee", "active", False))
            for company in COMPANIES:
                accounts.append((company["email"], password, "employer", "active", False))

            users = execute_values(
                cur,
                """INSERT INTO users (email, password_hash, role, account_status,
                                      must_change_password)
                   VALUES %s RETURNING user_id, email, role""",
                accounts, fetch=True,
            )
            user_id = {row["email"]: row["user_id"] for row in users}

            # ------------------------------------------------------- admin row
            admin_user = user_id["demo.admin@li-match.demo"]
            cur.execute(
                """INSERT INTO admin (user_id, full_name, phone)
                   VALUES (%s, %s, %s) RETURNING admin_id""",
                (admin_user, "Siti Aminah binti Hassan", "011-2400 2000"),
            )
            admin_id = cur.fetchone()["admin_id"]

            # ---------------------------------------------------- committees
            committee_ids = []
            for staff_no, full_name, department, phone in COMMITTEES:
                email = "demo.committee%s@li-match.demo" % staff_no[-3:]
                cur.execute(
                    """INSERT INTO committee (user_id, staff_no, full_name, department, phone)
                       VALUES (%s, %s, %s, %s, %s) RETURNING committee_id""",
                    (user_id[email], staff_no, full_name, department, phone),
                )
                committee_ids.append(cur.fetchone()["committee_id"])

            # ------------------------------------------------------- students
            student_rows = []
            for index, (name, programme, cgpa, tuah) in enumerate(STUDENTS):
                email = "demo.student%03d%s" % (index + 1, DEMO_DOMAIN)
                committee_id = committee_ids[COMMITTEE_OF_PROGRAMME[programme]]
                student_rows.append((
                    user_id[email], committee_id, name,
                    "DEMO2026%03d" % (index + 1), programme, cgpa,
                    "011-2400 %04d" % (3000 + index), None, "confirmed",
                    now - timedelta(days=RNG.randint(5, 60)), tuah, "manual",
                ))
            students = execute_values(
                cur,
                """INSERT INTO student (user_id, committee_id, full_name, matric_no,
                        programme, cgpa, phone, portfolio_url, profile_status,
                        profile_confirmed_at, tuah_score, committee_assignment_source)
                   VALUES %s RETURNING student_id, matric_no, full_name""",
                student_rows, fetch=True,
            )
            student_id = {row["matric_no"]: row["student_id"] for row in students}
            student_of = {row["full_name"]: row for row in students}

            # ------------------------------------------- profiles/preferences
            profile_rows = []
            pref_rows = []
            for index, (name, programme, cgpa, tuah) in enumerate(STUDENTS):
                sid = student_of[name]["student_id"]
                profile_rows.append((
                    user_id["demo.student%03d%s" % (index + 1, DEMO_DOMAIN)],
                    "Final-year %s student" % programme,
                    "Workshop demonstration profile. %s student at UTeM looking for "
                    "an industrial training placement in %s." % (programme, programme),
                    "Melaka", "011-2400 %04d" % (3000 + index),
                ))
                pref_rows.append((
                    sid, RNG.choice(["Melaka", "Kuala Lumpur", "Selangor", "Penang",
                                     "Remote / Work from home"]),
                    "Information Technology", None, None,
                    RNG.choice([16, 20, 24]),
                ))
            execute_values(
                cur,
                """INSERT INTO user_profile (user_id, headline, bio, location, phone)
                   VALUES %s""",
                profile_rows,
            )
            execute_values(
                cur,
                """INSERT INTO li_preference (student_id, pref_location, pref_industry,
                        pref_duration_months, min_allowance, pref_duration_weeks)
                   VALUES %s""",
                pref_rows,
            )

            # ---------------------------------------------------- CV text + rows
            cv_plan = {}
            for index, (name, programme, cgpa, tuah) in enumerate(STUDENTS):
                sid = student_of[name]["student_id"]
                pool = [s for s in SKILL_POOL[programme] if s in skill_id]
                chosen = RNG.sample(pool, 5)
                soft = RNG.sample([s for s in SOFT_SKILLS if s in skill_id], 2)
                skills = [(s, RNG.choices(["basic", "inter", "adv"], [3, 5, 3])[0])
                          for s in chosen + soft]
                exp_titles = EXPERIENCE_TITLES[programme]
                experience = []
                for title, org in RNG.sample(exp_titles, RNG.randint(1, 2)):
                    start = date(2025, RNG.randint(1, 9), 1)
                    end = start + timedelta(days=RNG.randint(90, 180))
                    experience.append((
                        title, org, start, end,
                        "Worked on %s tasks with %s." % (
                            programme.lower(), ", ".join(chosen[:3])),
                    ))
                project = PROJECTS[programme][index % len(PROJECTS[programme])]
                certification = CERTIFICATIONS[programme]
                relative = "private_uploads/cvs/cv_demo_%s.pdf" % student_matric(name)
                lines = pdf_lines_cv((name, programme, cgpa, tuah), skills,
                                     experience, project, certification)
                parsed_text = "\n".join(lines)
                cv_plan[name] = {
                    "relative": relative,
                    "lines": lines,
                    "skills": skills,
                    "experience": experience,
                    "project": project,
                    "certification": certification,
                }

            cv_rows = [(student_of[name]["student_id"], plan["relative"], "PDF",
                        "\n".join(plan["lines"]), "parsed", True,
                        now - timedelta(days=RNG.randint(10, 90)))
                       for name, plan in cv_plan.items()]
            cvs = execute_values(
                cur,
                """INSERT INTO student_cv (student_id, file_path, file_type,
                        parsed_text, parse_status, is_active, uploaded_at)
                   VALUES %s RETURNING cv_id, student_id""",
                cv_rows, fetch=True,
            )
            cv_of_student = {row["student_id"]: row["cv_id"] for row in cvs}

            # ------------------------------------------------- minimal profile rows
            execute_values(
                cur,
                """INSERT INTO student_education (student_id, institution, qualification,
                        field_of_study, start_date, end_date, description, source,
                        is_confirmed, qualification_level)
                   VALUES %s""",
                [(student_of[name]["student_id"], "Universiti Teknikal Malaysia Melaka",
                  "Bachelor of Computer Science (Hons)", programme,
                  date(2022, 9, 1), date(2026, 6, 30),
                  "Workshop demonstration education record.", "manual", True, "degree")
                 for name, programme, cgpa, tuah in STUDENTS],
            )
            execute_values(
                cur,
                """INSERT INTO student_skill (student_id, skill_id, proficiency,
                        source, is_confirmed) VALUES %s""",
                [(student_of[name]["student_id"], skill_id[skill], level,
                  "manual", True)
                 for name, plan in cv_plan.items()
                 for skill, level in plan["skills"]],
            )
            execute_values(
                cur,
                """INSERT INTO student_experience (student_id, title, organisation,
                        start_date, end_date, description, source, is_confirmed)
                   VALUES %s""",
                [(student_of[name]["student_id"], title, org, start, end,
                  description, "manual", True)
                 for name, plan in cv_plan.items()
                 for (title, org, start, end, description) in plan["experience"]],
            )
            execute_values(
                cur,
                """INSERT INTO student_project (student_id, project_name, role,
                        technologies, description, start_date, end_date, source,
                        is_confirmed) VALUES %s""",
                [(student_of[name]["student_id"], plan["project"][0], plan["project"][1],
                  plan["project"][2], plan["project"][3],
                  date(2025, 3, 1), date(2025, 8, 31), "manual", True)
                 for name, plan in cv_plan.items()],
            )
            execute_values(
                cur,
                """INSERT INTO student_certification (student_id, certification_name,
                        issuing_organisation, issue_date, description, source,
                        is_confirmed) VALUES %s""",
                [(student_of[name]["student_id"], plan["certification"],
                  "LI-Match AI Workshop (Demo)", date(2025, 11, 15),
                  "Fictional certificate for workshop demonstration data.", "manual", True)
                 for name, plan in cv_plan.items()],
            )

            # ------------------------------------------------------ companies
            company_id = {}
            for company in COMPANIES:
                ssm_relative = "private_uploads/ssm/ssm_demo_%s.pdf" % (
                    company["ssm_no"].split("-")[2].lower())
                company_id[company["company_name"]] = None
                cur.execute(
                    """INSERT INTO company (user_id, company_name, ssm_no, ssm_doc_path,
                            industry, address, contact_person, verification_status,
                            verified_by, verified_at)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, 'approved', %s, %s)
                       RETURNING company_id""",
                    (user_id[company["email"]], company["company_name"],
                     company["ssm_no"], ssm_relative, company["industry"],
                     company["address"], company["contact_person"], admin_user, now),
                )
                company_id[company["company_name"]] = cur.fetchone()["company_id"]
                execute_values(
                    cur,
                    """INSERT INTO user_profile (user_id, headline, bio, location, phone)
                       VALUES %s""",
                    [(user_id[company["email"]], company["company_name"],
                      company["profile"], company["address"].split(",")[-1].strip()
                      if "," in company["address"] else "Malaysia", company["phone"])],
                )

            # ------------------------------------------------------ vacancies
            vacancy_rows = []
            for (company_index, title, programmes, skills, min_cgpa, location,
                 city, postcode, weeks, allowance, quota, status, description) in VACANCIES:
                company_name = COMPANIES[company_index]["company_name"]
                start = date(2026, 3, 2)
                end = start + timedelta(weeks=weeks)
                vacancy_rows.append((
                    company_id[company_name], title,
                    description + " " + VACANCY_TAG,
                    programmes[0], min_cgpa, location, round(weeks / 4.345),
                    start, end, allowance, quota, status,
                    now - timedelta(days=RNG.randint(2, 45)) if status == "published" else None,
                    "degree", min(quota, 3), city, postcode, weeks,
                ))
            vacancies = execute_values(
                cur,
                """INSERT INTO vacancy (company_id, title, description, programme,
                        min_cgpa, location, duration_months, start_date, end_date,
                        allowance, quota, status, published_at, eligible_qualification,
                        offer_limit, city, postcode, duration_weeks)
                   VALUES %s RETURNING vacancy_id, title""",
                vacancy_rows, fetch=True,
            )
            vacancy_id = {row["title"]: row["vacancy_id"] for row in vacancies}

            programme_rows = []
            skill_rows = []
            for (company_index, title, programmes, skills, min_cgpa, location,
                 city, postcode, weeks, allowance, quota, status, description) in VACANCIES:
                vid = vacancy_id[title]
                for programme in programmes:
                    programme_rows.append((vid, programme))
                for name, required, weight in skills:
                    skill_rows.append((vid, skill_id[name], required, weight))
            execute_values(
                cur,
                "INSERT INTO vacancy_programme (vacancy_id, programme) VALUES %s",
                programme_rows,
            )
            execute_values(
                cur,
                """INSERT INTO vacancy_skill (vacancy_id, skill_id, is_required, weight)
                   VALUES %s""",
                skill_rows,
            )

            # ---------------------------------------------------- applications
            published = {}
            for (company_index, title, programmes, skills, min_cgpa, location,
                 city, postcode, weeks, allowance, quota, status, description) in VACANCIES:
                if status == "published":
                    published[title] = programmes
            published_titles = list(published)

            rng = random.Random(SEED + 1)
            pairs = []
            for index, (name, programme, cgpa, tuah) in enumerate(STUDENTS):
                eligible = [t for t in published_titles if programme in published[t]]
                if len(eligible) < 2:
                    eligible = published_titles
                picks = rng.sample(eligible, min(2, len(eligible)))
                for title in picks:
                    pairs.append((name, title))
            if len(pairs) > 80:
                pairs = pairs[:80]

            statuses = list(STATUS_PLAN[:len(pairs)])
            rng.shuffle(statuses)
            app_rows = []
            for (name, title), status in zip(pairs, statuses):
                sid = student_of[name]["student_id"]
                applied = now - timedelta(days=rng.randint(1, 120),
                                          hours=rng.randint(0, 23))
                app_rows.append((sid, vacancy_id[title], cv_of_student[sid], status,
                                 applied, applied + timedelta(hours=rng.randint(1, 48))))
            apps = execute_values(
                cur,
                """INSERT INTO application (student_id, vacancy_id, cv_id, status,
                        applied_at, updated_at)
                   VALUES %s RETURNING application_id, student_id, vacancy_id,
                        status, applied_at""",
                app_rows, fetch=True,
            )

            interview_rows = []
            for app in apps:
                if app["status"] != "interview":
                    continue
                when = app["applied_at"] + timedelta(days=rng.randint(5, 18),
                                                     hours=rng.randint(0, 8))
                status = "completed" if when < now else "scheduled"
                mode = rng.choice(["online", "onsite"])
                venue = "Google Meet" if mode == "online" else "Meeting Room BK-3"
                interview_rows.append((app["application_id"], when, mode, venue,
                                       status, "Workshop demonstration interview."))
            if interview_rows:
                execute_values(
                    cur,
                    """INSERT INTO interview (application_id, scheduled_at, mode,
                            venue_or_link, interview_status, notes)
                       VALUES %s""",
                    interview_rows,
                )

            # ---------------------------------------------------------- PDFs
            os.makedirs(CV_DIR, exist_ok=True)
            os.makedirs(SSM_DIR, exist_ok=True)
            for name, plan in cv_plan.items():
                path = os.path.join(CV_DIR, os.path.basename(plan["relative"]))
                write_text_pdf(path, [" ".join(line.split()) for line in plan["lines"]])
                written_files.append(path)
            for company in COMPANIES:
                ssm_name = "ssm_demo_%s.pdf" % company["ssm_no"].split("-")[2].lower()
                path = os.path.join(SSM_DIR, ssm_name)
                lines = [
                    "FICTIONAL SAMPLE - NOT AN OFFICIAL SSM CERTIFICATE",
                    "",
                    "This document is workshop demonstration data.",
                    "It is NOT a certificate from the Companies Commission of Malaysia.",
                    "The reference below is NOT a real company registration number.",
                    "",
                    "Company: " + company["company_name"],
                    "Demo reference: " + company["ssm_no"],
                    "Industry: " + company["industry"],
                    "Address: " + company["address"],
                    "Contact: " + company["contact_person"],
                    "Phone: " + company["phone"],
                    "",
                    "Issued only to exercise the LI-Match AI upload and review screens.",
                ]
                write_text_pdf(path, lines)
                written_files.append(path)

        conn.commit()

    except Exception:
        conn.rollback()
        for path in written_files:
            try:
                os.remove(path)
            except OSError:
                pass
        conn.close()
        raise
    conn.close()

    write_accounts_csv()
    report()
    return 0


def write_accounts_csv(path=None):
    path = path or os.path.join(BASE_DIR, "demo_accounts.csv")
    rows = [("demo.admin@li-match.demo", "admin", DEMO_PASSWORD,
             "Siti Aminah binti Hassan")]
    for staff_no, name, department, phone in COMMITTEES:
        rows.append(("demo.committee%s@li-match.demo" % staff_no[-3:], "committee",
                     DEMO_PASSWORD, name))
    for company in COMPANIES:
        rows.append((company["email"], "employer", DEMO_PASSWORD,
                     company["company_name"]))
    for index, (name, programme, cgpa, tuah) in enumerate(STUDENTS, 1):
        rows.append(("demo.student%03d%s" % (index, DEMO_DOMAIN), "student",
                     DEMO_PASSWORD, name))
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["email", "role", "temporary_password", "display_name"])
        writer.writerows(rows)
    print("Account list written to %s (%d accounts)." % (path, len(rows)))


def status():
    conn = connect()
    with conn.cursor() as cur:
        cur.execute("SELECT role, COUNT(*) AS n FROM users GROUP BY role ORDER BY role")
        print("Users:", {r["role"]: r["n"] for r in cur.fetchall()})
        cur.execute("SELECT COUNT(*) AS n FROM student")
        print("Students:", cur.fetchone()["n"])
        cur.execute("SELECT status, COUNT(*) AS n FROM vacancy GROUP BY status")
        print("Vacancies:", {r["status"]: r["n"] for r in cur.fetchall()})
        cur.execute("SELECT status, COUNT(*) AS n FROM application GROUP BY status")
        print("Applications:", {r["status"]: r["n"] for r in cur.fetchall()})
        cur.execute("SELECT COUNT(*) AS n FROM student_cv")
        print("CV rows:", cur.fetchone()["n"])
    conn.close()
    return 0


def report():
    conn = connect()
    checks = []
    with conn.cursor() as cur:
        cur.execute("SELECT role, COUNT(*) AS n FROM users GROUP BY role ORDER BY role")
        print("\nUsers by role:",
              {r["role"]: r["n"] for r in cur.fetchall()})
        cur.execute("SELECT COUNT(*) AS n FROM student")
        students = cur.fetchone()["n"]
        cur.execute("SELECT COUNT(*) AS n FROM student WHERE committee_id IS NOT NULL")
        assigned = cur.fetchone()["n"]
        print("Students: %d (with committee: %d)" % (students, assigned))
        cur.execute("SELECT COUNT(*) AS n FROM company")
        print("Companies:", cur.fetchone()["n"])
        cur.execute("SELECT status, COUNT(*) AS n FROM vacancy GROUP BY status ORDER BY status")
        print("Vacancies:", {r["status"]: r["n"] for r in cur.fetchall()})
        for table in ("vacancy_skill", "vacancy_programme", "student_skill",
                      "student_education", "student_experience", "student_project",
                      "student_certification"):
            cur.execute("SELECT COUNT(*) AS n FROM %s" % table)
            print("%-22s %d" % (table + ":", cur.fetchone()["n"]))
        cur.execute("SELECT status, COUNT(*) AS n FROM application GROUP BY status ORDER BY status")
        print("Applications:", {r["status"]: r["n"] for r in cur.fetchall()})
        cur.execute("SELECT COUNT(*) AS n FROM interview")
        print("Interviews:", cur.fetchone()["n"])
        cur.execute("SELECT COUNT(*) AS n FROM student_cv")
        cv_rows = cur.fetchone()["n"]
        cur.execute("SELECT file_path FROM student_cv")
        cv_files = [r["file_path"] for r in cur.fetchall()]
        on_disk = sum(1 for p in cv_files
                      if os.path.isfile(os.path.join(BASE_DIR, *p.split("/"))))
        print("CV rows: %d (PDF files on disk: %d)" % (cv_rows, on_disk))
        cur.execute("SELECT ssm_doc_path FROM company")
        ssm_files = [r["ssm_doc_path"] for r in cur.fetchall()]
        ssm_on_disk = sum(1 for p in ssm_files if p and os.path.isfile(
            os.path.join(BASE_DIR, *p.split("/"))))
        print("Company SSM demo PDFs on disk:", ssm_on_disk)

        # integrity checks
        cur.execute("""SELECT COUNT(*) AS n FROM application a
                       JOIN vacancy v ON v.vacancy_id=a.vacancy_id
                       WHERE v.status <> 'published'""")
        checks.append(("applications on draft vacancies",
                       cur.fetchone()["n"] == 0))
        cur.execute("""SELECT COUNT(*) AS n FROM application a
                       LEFT JOIN student s ON s.student_id=a.student_id
                       LEFT JOIN vacancy v ON v.vacancy_id=a.vacancy_id
                       LEFT JOIN student_cv c ON c.cv_id=a.cv_id
                       WHERE s.student_id IS NULL OR v.vacancy_id IS NULL
                          OR c.cv_id IS NULL OR c.student_id <> a.student_id""")
        checks.append(("bad application relationships",
                       cur.fetchone()["n"] == 0))
        cur.execute("""SELECT COUNT(*) AS n FROM vacancy v
                       JOIN company c ON c.company_id=v.company_id
                       WHERE (v.title='AI Engineer Intern' AND c.company_name LIKE 'TechNova%')
                          OR (v.title='Data Analyst Intern' AND c.company_name LIKE 'DataBridge%')""")
        checks.append(("employers own intended vacancies",
                       cur.fetchone()["n"] == 2))
        cur.execute("""SELECT c.company_name, COUNT(v.vacancy_id) AS n
                       FROM company c LEFT JOIN vacancy v ON v.company_id=c.company_id
                       GROUP BY c.company_name ORDER BY c.company_name""")
        split = {r["company_name"]: r["n"] for r in cur.fetchall()}
        checks.append(("vacancy split 8 + 7",
                       sorted(split.values()) == [7, 8]))
        cur.execute("""SELECT COUNT(*) AS n FROM student_cv c
                       WHERE NOT EXISTS (
                         SELECT 1 FROM application a WHERE a.cv_id=c.cv_id)""")
        checks.append(("every CV linked to an application",
                       cur.fetchone()["n"] == 0))
        cur.execute("""SELECT COUNT(*) AS n FROM (
                         SELECT email FROM users GROUP BY email HAVING COUNT(*)>1
                       ) d""")
        checks.append(("duplicate emails", cur.fetchone()["n"] == 0))
        cur.execute("""SELECT COUNT(*) AS n FROM (
                         SELECT matric_no FROM student GROUP BY matric_no HAVING COUNT(*)>1
                       ) d""")
        checks.append(("duplicate matric numbers", cur.fetchone()["n"] == 0))
        cur.execute("""SELECT COUNT(*) AS n FROM student s
                       WHERE NOT EXISTS (SELECT 1 FROM student_cv c WHERE c.student_id=s.student_id)""")
        checks.append(("students without a CV", cur.fetchone()["n"] == 0))
        cur.execute("""SELECT COUNT(*) AS n FROM student s
                       WHERE NOT EXISTS (SELECT 1 FROM student_skill k WHERE k.student_id=s.student_id)""")
        checks.append(("students without skills", cur.fetchone()["n"] == 0))
        cur.execute("SELECT COUNT(*) AS n FROM skill")
        checks.append(("skill catalogue is 272 rows", cur.fetchone()["n"] == 272))

    conn.close()
    print("\nChecks:")
    for label, ok in checks:
        print("  %-34s %s" % (label, "OK" if ok else "FAILED"))
    if not all(ok for _, ok in checks):
        return 1
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="LI-Match AI workshop demo dataset")
    parser.add_argument("--status", action="store_true", help="show current counts")
    parser.add_argument("--verify", action="store_true", help="run the integrity checks")
    parser.add_argument("--csv", help="path for the account CSV")
    args = parser.parse_args()
    if args.status:
        raise SystemExit(status())
    if args.verify:
        raise SystemExit(report())
    if args.csv:
        write_accounts_csv(args.csv)
        raise SystemExit(0)
    raise SystemExit(seed())
