"""Diploma and Degree students on one platform.

A student's qualification is read from their education records, which the
profile page (and the CV review page) already collect.  The structured column
``student_education.qualification_level`` holds the level of one record; rows
written before that column existed are read from the free-text
``qualification`` ("Diploma in ...", "Bachelor of ...").

Nothing here is stored twice: a vacancy states which levels it accepts
(``vacancy.eligible_qualification``) and a student's level is the highest level
found in their education records.  A student who has not filled the education
form in yet falls back to their programme name, and then to Degree, which is
what every account in the system was before Diploma students could register,
so no existing student loses access to any existing vacancy.

Eligibility is a filter applied before the matching engine runs; it is never
turned into a score, so the matching weights and thresholds are untouched.
"""

import re

from db import query

DEGREE = "degree"
DIPLOMA = "diploma"
SECONDARY = "secondary"
BOTH = "both"

# Level of one education record, and the label shown for it.
LEVELS = {SECONDARY: "Secondary School", DIPLOMA: "Diploma", DEGREE: "Degree"}

# What an employer may choose for a vacancy.
VACANCY_CHOICES = {
    DEGREE: "Degree only",
    DIPLOMA: "Diploma only",
    BOTH: "Both Degree and Diploma",
}

# Higher ranks first: a student with a degree and a diploma counts as a degree.
# Secondary school ranks below a diploma. It is recorded, but it never
# decides placement eligibility on its own: a student whose only record is
# secondary still falls back to the programme rule they had before.
_RANK = {SECONDARY: 0, DIPLOMA: 1, DEGREE: 2}

# The order the three vacancy choices are shown in.
VACANCY_ORDER = (DEGREE, DIPLOMA, BOTH)

def label(level):
    """'Degree only' style label for a vacancy, 'Degree' for a student."""
    return VACANCY_CHOICES.get(level) or LEVELS.get(level) or (level or "").title()

def from_text(text):
    """The level stated in a free-text qualification, or None when unclear."""
    low = (text or "").lower()

    if "secondary" in low or "high school" in low or re.search(r"\bspm\b", low):
        return SECONDARY
    if "diploma" in low:
        return DIPLOMA
    if "degree" in low or "bachelor" in low or "degree" in low.replace(" ", ""):
        return DEGREE
    return None

def of_programme(programme):
    """Diploma programmes are named 'Diploma in ...' like every other programme."""
    return DIPLOMA if "diploma" in (programme or "").lower() else DEGREE

def from_education(rows):
    """The highest level among a student's education rows, or None."""
    found = [row.get("qualification_level") or from_text(row.get("qualification"))
             for row in rows or []]

    # Secondary school is not a placement level, so it never becomes the
    # student's level on its own; it only loses to a diploma or a degree.
    levels = [level for level in found if _RANK.get(level, 0) > 0]
    return max(levels, key=lambda level: _RANK[level]) if levels else None

def levels_for(student_ids):
    """{student_id: level} for many students, in two queries.

    Used by the employer screens, which list applicants in bulk.
    """
    ids = list({student_id for student_id in student_ids if student_id})
    if not ids:
        return {}

    found = {}

    for row in query(
        """SELECT student_id, qualification, qualification_level
           FROM student_education WHERE student_id = ANY(%s)""",
        (ids,),
    ):
        found.setdefault(row["student_id"], []).append(row)

    levels = {student_id: from_education(rows) for student_id, rows in found.items()}

    missing = [student_id for student_id in ids if not levels.get(student_id)]

    if missing:
        for row in query(
            "SELECT student_id, programme FROM student WHERE student_id = ANY(%s)",
            (missing,),
        ):
            levels[row["student_id"]] = of_programme(row["programme"])

    return {student_id: levels.get(student_id) or DEGREE for student_id in ids}

def of_student(student_id, programme=None):
    """One student's qualification, with where it came from.

    ``source`` is 'education' when an education record said so, 'programme' for
    the programme-name fallback and 'default' for a profile with neither, so
    the dashboard can be honest about it instead of guessing silently.
    """
    rows = query(
        """SELECT qualification, qualification_level, institution, field_of_study,
                  start_date, end_date
           FROM student_education WHERE student_id=%s
           ORDER BY (start_date IS NULL), start_date DESC, education_id""",
        (student_id,),
    )

    level = from_education(rows)

    if level:
        source = "education"
    elif "diploma" in (programme or "").lower():
        level, source = DIPLOMA, "programme"
    else:
        level, source = (DIPLOMA if rows and of_programme(rows[0].get("field_of_study")) == DIPLOMA
                         else DEGREE), ("programme" if rows else "default")

    return {"level": level, "label": LEVELS[level], "source": source, "education": rows}

def student_level(student_id, programme=None):
    return of_student(student_id, programme)["level"]

def vacancy_level_error(eligible, programmes):
    """A message when the chosen level contradicts every chosen programme.

    A vacancy that lists only Diploma programmes but accepts Degree
    students only would be shown to nobody who can apply to it. The
    employer is asked to state the level that matches the programmes
    instead of publishing a vacancy that cannot be filled.
    """
    levels = {of_programme(programme) for programme in programmes or []}

    if levels == {DIPLOMA} and eligible == DEGREE:
        return ('Every programme you selected is a Diploma programme, so '
                'Degree students cannot apply. Choose "Diploma only" or '
                '"Both Degree and Diploma".')

    if levels == {DEGREE} and eligible == DIPLOMA:
        return ('Every programme you selected is a Degree programme, so '
                'Diploma students cannot apply. Choose "Degree only" or '
                '"Both Degree and Diploma".')

    return None


def eligible(vacancy_level, student_level):
    """Degree students may apply to Degree and Both, Diploma students to Diploma and Both."""
    wanted = vacancy_level or DEGREE
    return wanted == BOTH or wanted == (student_level or DEGREE)

def ineligible_message(vacancy_level, student_label=None):
    """A sentence a student can act on."""
    if vacancy_level == DIPLOMA:
        return ("This vacancy is open to Diploma students only. "
                "Your profile is recorded as %s." % (student_label or "Degree"))
    return ("This vacancy is open to Degree students only. "
            "Your profile is recorded as %s." % (student_label or "Diploma"))
