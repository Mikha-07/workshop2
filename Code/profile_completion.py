"""Profile completeness, and the penalty the matching engine applies for it.

The four match factors already score missing data honestly: a skill that is not
on the profile earns nothing, and a missing CGPA scores 0. This module adds the
other half: the profile itself has to be complete enough for those numbers to
mean anything.

"Essential" is the six items the engine reads for every match:

    CGPA, programme, phone number, at least one confirmed skill,
    at least one education record, and the self-reported TUAH Index.

The TUAH Index is on the list because the engine uses it as a match factor. A
student who leaves it empty still has the factor left out of the weighted
average (see MODULE3.combine), but the profile counts as incomplete, so the same
penalty applies as for any other missing essential item. Students are told this
on their profile page and on their dashboard.

Everything else a student may genuinely not have yet (work experience,
projects, certifications, internship preferences, a portfolio link) is
optional and is never penalised.

    factor = 0.90 + 0.10 x (essential filled / essential total)

so a complete profile is exactly 1.00 and the worst case is 0.90. With six
items, each missing one costs about 1.7 points of the total, and the cap stays
at 10 points. The penalty is applied once, to the weighted total, so it cannot
change the employer's weights or the score of any individual factor.
"""

ESSENTIAL = (
    ("cgpa", "CGPA"),
    ("programme", "Programme"),
    ("phone", "Phone number"),
    ("skills", "At least one confirmed skill"),
    ("education", "At least one education record"),
    ("tuah", "TUAH Index (self-reported)"),
)

# Shown to the student as things that help but are not required.
OPTIONAL = (
    "Work experience",
    "Projects",
    "Certifications",
    "Preferred location, industry and duration",
)

MAX_LOSS = 0.10


def _has_cgpa(student):
    value = student.get("cgpa_value", student.get("cgpa"))
    return value is not None


def _has_tuah(student):
    value = student.get("tuah_score")
    return value is not None


def check(student):
    """The six essential items, with the completion ratio and the penalty factor.

    ``student`` is the dict load_student()/load_students() builds, so this works
    for one profile and for a whole cohort without another query.
    """
    student = student or {}

    filled = {
        "cgpa": _has_cgpa(student),
        "programme": bool((student.get("programme") or "").strip()),
        "phone": bool((student.get("phone") or "").strip()),
        "skills": bool(student.get("skills")),
        "education": bool(student.get("education")),
        "tuah": _has_tuah(student),
    }

    items = [
        {"key": key, "label": label, "filled": filled[key]}
        for key, label in ESSENTIAL
    ]

    done = sum(1 for item in items if item["filled"])
    total = len(items)
    ratio = done / total if total else 1.0

    return {
        "items": items,
        "done": done,
        "total": total,
        "percent": round(ratio * 100),
        "ratio": ratio,
        "factor": round(1.0 - MAX_LOSS + MAX_LOSS * ratio, 3),
        "missing": [item["label"] for item in items if not item["filled"]],
        "optional": list(OPTIONAL),
    }


def factor(completeness):
    """The multiplier for a result of check(), between 0.90 and 1.00."""
    return completeness.get("factor", 1.0) if completeness else 1.0


def summary(completeness):
    """One sentence explaining the penalty, for a page or a flash message."""
    missing = completeness.get("missing") or []

    if not missing:
        return "Your profile is complete, so your match scores are not reduced."

    return ("Your profile is %d%% complete. Missing: %s. Match scores are "
            "reduced by %.1f points until these are filled in."
            % (completeness["percent"], ", ".join(missing),
               MAX_LOSS * 100 * (1 - completeness["ratio"])))
