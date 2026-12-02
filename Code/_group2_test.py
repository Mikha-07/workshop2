"""Targeted checks for requirements 8, 12, 13, 14, 17, 18, 23.

Run from Code/:  python _group2_test.py
"""
import sys
from datetime import date, datetime, timezone

import db
import qualification
import MODULE3
import committee
import MODULE1

fails = []


def check(label, ok, detail=""):
    print(("PASS  " if ok else "FAIL  ") + label + (("  -- " + str(detail)) if detail and not ok else ""))
    if not ok:
        fails.append(label)


# --- 12. Secondary School is a level, and it never sets placement eligibility --
check("12: 'secondary' is an offered education level",
      qualification.LEVELS.get("secondary") == "Secondary School", qualification.LEVELS)
check("12: 'SPM' reads as secondary", qualification.from_text("SPM 2020") == "secondary")
check("12: 'Secondary School' reads as secondary",
      qualification.from_text("Secondary School Certificate") == "secondary")
check("12: a secondary-only record does not become the student level",
      qualification.from_education([{"qualification": "SPM", "qualification_level": None}]) is None)
check("12: a degree still outranks a recorded secondary level",
      qualification.from_education([{"qualification_level": "secondary"},
                                    {"qualification_level": "degree"}]) == "degree")
check("12: Diploma still outranks secondary",
      qualification.from_education([{"qualification_level": "secondary"},
                                    {"qualification_level": "diploma"}]) == "diploma")

# --- 8. Education dates accept a bare year -------------------------------------
check("8: '2021' parses to 1 January 2021", MODULE1.as_date("2021") == date(2021, 1, 1))
check("8: a full date still parses", MODULE1.as_date("2021-03-04") == date(2021, 3, 4))
check("8: junk is still rejected", MODULE1.as_date("abcd") is None)

# --- 18. Timestamps are shown in Malaysia time, not UTC ------------------------
utc = datetime(2026, 1, 1, 0, 30, tzinfo=timezone.utc)
check("18: fdt converts UTC to +8", MODULE3.fdt(utc) == "01 Jan 2026, 08:30 AM", MODULE3.fdt(utc))
check("18: fdate converts UTC to +8", MODULE3.fdate(utc) == "01 Jan 2026", MODULE3.fdate(utc))

# --- 14. Committee reads an issued offer as 'Offered' --------------------------
check("14: committee status label is 'Offered'",
      committee.APPLICATION_STATUS.get("offered") == "Offered",
      committee.APPLICATION_STATUS.get("offered"))

# --- 13. Work experience has a contact person ---------------------------------
cols = {r["column_name"] for r in db.query(
    "SELECT column_name FROM information_schema.columns WHERE table_name='student_experience'")}
check("13: student_experience.contact_person exists", "contact_person" in cols, sorted(cols))
check("13: the profile entry spec saves it",
      "contact_person" in MODULE1.ENTRY_SPECS["experience"]["fields"],
      MODULE1.ENTRY_SPECS["experience"]["fields"])

# --- 17. A vacancy carries its publication date -------------------------------
rows = db.query("SELECT vacancy_id, published_at FROM vacancy ORDER BY vacancy_id LIMIT 1")
check("17: vacancy rows expose published_at", not rows or "published_at" in rows[0])

# --- 23b. The profile page can list the student's offers ----------------------
student = db.query("SELECT student_id FROM student ORDER BY student_id LIMIT 1", one=True)
if student:
    offers = db.query(
        """
        SELECT o.offer_id, o.offer_status, v.title AS vacancy_title, c.company_name
        FROM offer o
        JOIN application a ON a.application_id = o.application_id
        JOIN vacancy v ON v.vacancy_id = a.vacancy_id
        JOIN company c ON c.company_id = v.company_id
        WHERE a.student_id=%s ORDER BY o.issued_at DESC
        """, (student["student_id"],))
    check("23: profile offers query runs", isinstance(offers, list), offers)

print("\n%d checks, %d failed" % (len(fails) + 0, len(fails)) if False else
      "\n%d failed" % len(fails))
sys.exit(1 if fails else 0)
