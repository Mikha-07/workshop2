"""AI matching engine for LI-Match AI.

Every match score in the platform comes from this file. The calculation itself
lives in MODULE3.compute_match and is imported rather than copied, so there is
exactly one implementation of the formula:

    skills      each skill the vacancy asks for counts by its own weight
                (required 1.00, nice to have 0.50), multiplied by how good the
                student is at it (basic 0.60, intermediate 0.85, advanced 1.00)
    CGPA        70-100 when it meets the vacancy minimum, below 50 when it does
                not
    programme   same programme 100, related programme 50, other 0
    experience  100 once the student has six months or more

Those four 0-100 parts are combined with the weights the employer saved for
that vacancy in match_config, so one student can rank differently for two
vacancies.

Everything here reads and writes the database only; there are no pages or
routes. Run it from the command line to see the ranking, or import the
functions from another module:

    python matching.py                      # published vacancies, top 5 each
    python matching.py --vacancy 4 --limit 10
    python matching.py --student 7
    python matching.py --all                # include draft and closed vacancies
    python matching.py --refresh            # rewrite the scores stored on applications
    python matching.py --csv ranking.csv

Notes
-----
* A part that cannot be checked - a vacancy with no skills attached, or no
  preferred programme - is left out of the total and its weight is shared
  among the other parts, so nobody collects free points for it. That part's
  score is left empty (None, shown as n/a) instead of a 100 nobody earned, and
  ``weights_used`` says what actually counted.
* Scores are stored on match_result when a student applies, and ``refresh``
  recomputes them after a profile, CV or employer weighting changes.
"""

import argparse
import csv
import sys
from collections import defaultdict

from psycopg2.extras import Json, execute_values

import MODULE3
from db import connection, query

# The four parts, in the order the breakdown is shown.
PARTS = (
    ("skill_score", "Skills", "skill_weight"),
    ("cgpa_score", "CGPA", "cgpa_weight"),
    ("programme_score", "Programme", "programme_weight"),
    ("experience_score", "Experience", "experience_weight"),
)


# ===================================================================
#  LOADING
# ===================================================================
STUDENT_SQL = """
    SELECT s.student_id, s.user_id, s.full_name, s.matric_no, s.programme,
           s.cgpa, s.profile_status, s.committee_id
    FROM student s
"""

SKILL_SQL = """
    SELECT student_id, skill_id, proficiency
    FROM student_skill
    WHERE is_confirmed AND student_id = ANY(%s)
"""

EXPERIENCE_SQL = """
    SELECT student_id, title, organisation, start_date, end_date, description
    FROM student_experience
    WHERE is_confirmed AND student_id = ANY(%s)
    ORDER BY start_date DESC NULLS LAST
"""

PREFERENCE_SQL = """
    SELECT student_id, pref_location, pref_industry, pref_duration_months, min_allowance
    FROM li_preference
    WHERE student_id = ANY(%s)
"""


def load_students(student_ids=None):
    """Every student with the parts the calculation needs, in four queries.

    The same shape MODULE3.load_student builds for one person, so the engine
    can score a whole cohort without a query per student.
    """
    sql = STUDENT_SQL + " WHERE TRUE"
    params = []

    if student_ids is not None:
        sql += " AND s.student_id = ANY(%s)"
        params.append(list(student_ids))

    rows = query(sql + " ORDER BY s.full_name", params)

    if not rows:
        return []

    ids = [r["student_id"] for r in rows]

    skills = defaultdict(dict)
    for r in query(SKILL_SQL, (ids,)):
        skills[r["student_id"]][r["skill_id"]] = r["proficiency"] or "basic"

    experience = defaultdict(list)
    for r in query(EXPERIENCE_SQL, (ids,)):
        experience[r["student_id"]].append(r)

    preferences = {
        r["student_id"]: {
            "pref_location": r["pref_location"],
            "pref_industry": r["pref_industry"],
            "pref_duration_months": r["pref_duration_months"],
            "min_allowance": MODULE3.num(r["min_allowance"]),
        }
        for r in query(PREFERENCE_SQL, (ids,))
    }

    return [{
        "student_id": r["student_id"],
        "user_id": r["user_id"],
        "full_name": r["full_name"] or "Student",
        "matric_no": r["matric_no"],
        "programme": r["programme"],
        "cgpa": MODULE3.num(r["cgpa"]),
        "profile_status": r["profile_status"],
        "committee_id": r["committee_id"],
        "skills": skills[r["student_id"]],
        "experience": experience[r["student_id"]],
        "preference": preferences.get(r["student_id"]),
        "cvs": [],
    } for r in rows]


def load_student(student_id):
    """One student, or None."""
    found = load_students([student_id])
    return found[0] if found else None


def load_vacancies(vacancy_ids=None, published_only=True):
    """Vacancies with their skills and the employer's weights (MODULE3's loader)."""
    return MODULE3.load_vacancies(vacancy_ids, published_only=published_only)


# ===================================================================
#  SCORING
# ===================================================================
def score(student, vacancy):
    """The match for one student and one vacancy, with the preference fit."""
    match = MODULE3.compute_match(student, vacancy)
    match["fit"] = MODULE3.pref_fit(vacancy, student.get("preference"))
    return match


def shown(value, width=7):
    """A part score for a table column: n/a when the factor could not be checked."""
    return ("%*.1f" % (width, value)) if value is not None else ("%*s" % (width, "n/a"))


def weights_of(vacancy):
    """The vacancy's four weights as percentages, for printing."""
    cgpa, skills, programme, experience = vacancy["weights"]
    return {"cgpa_weight": cgpa, "skill_weight": skills,
            "programme_weight": programme, "experience_weight": experience}


def rank_students(vacancy, students=None):
    """Everyone scored against one vacancy, best first.

    Returns a list of {"student", "match"} dicts. Ties fall back to the name so
    the order is stable between runs.
    """
    if students is None:
        students = load_students()

    ranked = [{"student": s, "match": score(s, vacancy)} for s in students]
    ranked.sort(key=lambda r: (-r["match"]["total_score"], r["student"]["full_name"]))
    return ranked


def rank_vacancies(student, published_only=True, vacancy_ids=None):
    """Every vacancy scored for one student, best first."""
    rows = [{"vacancy": v, "match": score(student, v)}
            for v in load_vacancies(vacancy_ids, published_only=published_only)]
    rows.sort(key=lambda r: (-r["match"]["total_score"], r["vacancy"]["title"]))
    return rows


def ranking(vacancy_id, published_only=False, limit=None):
    """Shorthand: rank every student against one vacancy id."""
    found = load_vacancies([vacancy_id], published_only=published_only)
    if not found:
        return None, []
    ranked = rank_students(found[0])
    return found[0], ranked[:limit] if limit else ranked


# ===================================================================
#  STORING
# ===================================================================
STORED_SQL = """
    SELECT m.match_id, a.application_id, a.student_id, a.vacancy_id
    FROM match_result m
    JOIN application a ON a.application_id = m.application_id
"""

UPDATE_SQL = """
    UPDATE match_result AS m
    SET total_score = v.total_score,
        skill_score = v.skill_score,
        cgpa_score = v.cgpa_score,
        programme_score = v.programme_score,
        experience_score = v.experience_score,
        matched_skills = v.matched_skills,
        missing_skills = v.missing_skills,
        computed_at = now()
    FROM (VALUES %s) AS v(match_id, total_score, skill_score, cgpa_score,
                          programme_score, experience_score,
                          matched_skills, missing_skills)
    WHERE m.match_id = v.match_id
"""


def refresh_stored_matches(vacancy_id=None):
    """Recompute the score saved on each application and write it back.

    The score is snapshotted when a student applies, so it can go stale when a
    skill is confirmed later or the employer changes the vacancy's weights.
    Returns the number of applications updated.
    """
    sql = STORED_SQL
    params = []
    if vacancy_id is not None:
        sql += " WHERE a.vacancy_id=%s"
        params.append(vacancy_id)

    stored = query(sql, params)
    if not stored:
        return 0

    students = {s["student_id"]: s for s in load_students({r["student_id"] for r in stored})}
    # every stored application, including ones on closed or draft vacancies
    vacancies = {v["vacancy_id"]: v
                 for v in load_vacancies({r["vacancy_id"] for r in stored}, published_only=False)}

    updates = []
    for r in stored:
        student, vacancy = students.get(r["student_id"]), vacancies.get(r["vacancy_id"])
        if not student or not vacancy:
            continue
        m = MODULE3.compute_match(student, vacancy)
        updates.append((r["match_id"], m["total_score"], m["skill_score"], m["cgpa_score"],
                        m["programme_score"], m["experience_score"],
                        Json(m["matched_skills"]), Json(m["missing_skills"])))

    if not updates:
        return 0

    with connection() as conn, conn.cursor() as cur:
        # A part score can be NULL (factor not checkable), so every column is
        # cast explicitly: execute_values otherwise types a NULL batch as text.
        execute_values(cur, UPDATE_SQL, updates,
                       template="(%s::int,%s::numeric,%s::numeric,%s::numeric,%s::numeric,%s::numeric,%s::jsonb,%s::jsonb)")

    return len(updates)


def application_match(application_id):
    """The score stored for one application, or None."""
    row = query("SELECT * FROM match_result WHERE application_id=%s", (application_id,), one=True)
    return MODULE3.match_from_row(row) if row else None


# ===================================================================
#  COMMAND LINE
# ===================================================================
def describe(vacancy):
    parts = ", ".join("%s %d%%" % (label, round(weights_of(vacancy)[key] * 100))
                      for _, label, key in PARTS)
    text = ("Vacancy %d  %s  ·  %s  ·  %s  ·  min CGPA %.2f\n"
            "  weights: %s%s" % (
                vacancy["vacancy_id"], vacancy["title"], vacancy["company_name"],
                vacancy["programme"] or "any programme", vacancy["min_cgpa"], parts,
                "" if vacancy["status"] == "published" else "  [%s]" % vacancy["status"]))
    if not vacancy["skills"]:
        text += "\n  note: no skills listed, so the skills weight is shared"
    if not (vacancy["programme"] or "").strip():
        text += "\n  note: no programme preference, so its weight is shared"
    return text


def print_vacancy_ranking(vacancy, ranked, limit):
    print(describe(vacancy))
    if not ranked:
        print("  no students to score yet\n")
        return

    print("  %-3s %-28s %-6s %7s %7s %6s %6s %7s  %s" %
          ("#", "Student", "CGPA", "Skills", "CGPA%", "Prog", "Exp", "Total", "Missing required"))
    for position, row in enumerate(ranked[:limit], start=1):
        s, m = row["student"], row["match"]
        print("  %-3d %-28s %-6.2f %s %s %s %s %7.1f  %s" % (
            position, ("%s (%s)" % (s["full_name"], s["programme"] or "no programme"))[:28],
            s["cgpa"], shown(m["skill_score"]), shown(m["cgpa_score"]),
            shown(m["programme_score"], 6), shown(m["experience_score"], 6),
            m["total_score"], ", ".join(m["missing_required"]) or "-"))
    print()


def print_student_ranking(student, rows):
    print("Student %d  %s  ·  %s  ·  CGPA %.2f  ·  %d confirmed skills%s\n" % (
        student["student_id"], student["full_name"], student["programme"] or "no programme",
        student["cgpa"], len(student["skills"]),
        "" if student["preference"] else "  ·  no LI preferences set"))
    if not rows:
        print("  no vacancies to score yet\n")
        return

    print("  %-3s %-30s %-18s %7s  %s" % ("#", "Vacancy", "Company", "Total", "Matched / missing skills"))
    for position, row in enumerate(rows, start=1):
        v, m = row["vacancy"], row["match"]
        print("  %-3d %-30s %-18s %7.1f  %d matched, %d missing" % (
            position, v["title"][:30], v["company_name"][:18], m["total_score"],
            len(m["matched_skills"]), len(m["missing_skills"])))
    print()


def write_csv(path, rows):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["vacancy_id", "vacancy", "company", "student_id", "student",
                         "programme", "cgpa", "skill_score", "cgpa_score", "programme_score",
                         "experience_score", "total_score", "missing_required"])
        for v, ranked in rows:
            for row in ranked:
                s, m = row["student"], row["match"]
                writer.writerow([v["vacancy_id"], v["title"], v["company_name"],
                                 s["student_id"], s["full_name"], s["programme"] or "",
                                 s["cgpa"], m["skill_score"], m["cgpa_score"],
                                 m["programme_score"], m["experience_score"],
                                 m["total_score"], "; ".join(m["missing_required"])])


def main(argv=None):
    parser = argparse.ArgumentParser(description="Score students against internship vacancies.")
    parser.add_argument("--vacancy", type=int, help="only this vacancy")
    parser.add_argument("--student", type=int, help="score every vacancy for this student")
    parser.add_argument("--limit", type=int, default=5, help="students shown per vacancy (default 5)")
    parser.add_argument("--all", action="store_true", help="include draft and closed vacancies")
    parser.add_argument("--refresh", action="store_true", help="recompute the scores saved on applications")
    parser.add_argument("--csv", metavar="PATH", help="write the full ranking to a CSV file")
    args = parser.parse_args(argv)

    if args.refresh:
        print("Refreshed %d stored match score(s)." % refresh_stored_matches(args.vacancy))

    if args.student is not None:
        student = load_student(args.student)
        if not student:
            print("No student with id %d." % args.student, file=sys.stderr)
            return 1
        ranked = rank_vacancies(student, published_only=not args.all,
                                vacancy_ids=[args.vacancy] if args.vacancy else None)
        print_student_ranking(student, ranked)
        if args.csv:
            write_csv(args.csv, [(r["vacancy"], [{"student": student, "match": r["match"]}])
                                 for r in ranked])
            print("Wrote %s." % args.csv)
        return 0

    vacancies = load_vacancies([args.vacancy] if args.vacancy else None,
                               published_only=not args.all and args.vacancy is None)
    if not vacancies:
        print("No vacancies to score.")
        return 0

    students = load_students()
    if not students:
        print("There are no student profiles yet, so there is nothing to match.\n"
              "Administer students from Admin → Accounts (or Import CSV) first.")

    everything = []
    for vacancy in vacancies:
        ranked = rank_students(vacancy, students)
        print_vacancy_ranking(vacancy, ranked, args.limit)
        everything.append((vacancy, ranked))

    if args.csv:
        write_csv(args.csv, everything)
        print("Wrote %s." % args.csv)

    return 0


if __name__ == "__main__":
    sys.exit(main())
