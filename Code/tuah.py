"""Published UTeM TUAH 2023 scoring reference.

This module deliberately scores individual rubric indicators only. It does not
assume that indicators from one event may be stacked, how often CGPA is
re-awarded, or how international E6 awards are scored. Those policy choices
must be confirmed by HEPA before application/database integration.

All point values below are transcribed from the UTeM HEPA 2023 TUAH handbook.
"""
from collections import defaultdict

RUBRIC_VERSION = "UTeM-HEPA-TUAH-2023"

DIMENSIONS = (
    "Academic and Career",
    "Management and Leadership",
    "Sports and Recreation",
    "Culture and National Identity",
    "Volunteering",
    "Technical and Innovation",
    "Entrepreneurship",
    "Ethics and Spirituality",
)

E1_ROLE_POINTS = {
    "participant": 2,
    "ajk": 6,
    "treasurer": 7,
    "secretary": 7,
    "deputy_director": 8,
    "director": 10,
}

E2_LEVEL_POINTS = {
    "faculty": 2,
    "college": 2,
    "university": 3,
    "state": 5,
    "national": 8,
    "international": 15,
}

E3_PLACEMENT_POINTS = {
    "1st": 10,
    "2nd": 7,
    "3rd": 6,
    "4th": 5,
    "5th": 4,
    "top_10": 2,
}

E4_SCOPE_POINTS = {
    "faculty_college": 5,
    "university": 10,
    "state": 12,
    "national": 15,
    "international": 20,
}

# Organisation category -> office -> points.
E5_ORGANISATION_POINTS = {
    "recognised_external_agency": {
        "ajk": 4, "bureau": 5, "treasurer": 7, "secretary": 7,
        "deputy_chair": 9, "chair": 12,
    },
    "jaksis": {
        "ajk": 4, "bureau": 5, "treasurer": 7, "secretary": 7,
        "deputy_chair": 9, "chair": 12,
    },
    "club_society_uniformed_body": {
        "ajk": 3, "bureau": 4, "treasurer": 6, "secretary": 6,
        "deputy_chair": 8, "chair": 11,
    },
    "mpp": {
        "ajk": 6, "bureau": 8, "treasurer": 10, "secretary": 10,
        "deputy_chair": 12, "chair": 15,
    },
    "faculty_society": {
        "ajk": 4, "bureau": 5, "treasurer": 7, "secretary": 7,
        "deputy_chair": 9, "chair": 12,
    },
}

E6_CGPA_BANDS = (
    (2.00, 2.50, 4),
    (2.50, 3.00, 6),
    (3.00, 3.50, 8),
    (3.50, 4.01, 10),
)
E6_AWARD_POINTS = {
    "university": 5,
    "state": 7,
    "national": 10,
    # The 2023 handbook leaves international award points blank.
    "international": None,
}


def _lookup(table, key, label):
    try:
        return table[key]
    except KeyError:
        raise ValueError("Unsupported %s: %r" % (label, key))


def score_e1(role):
    return _lookup(E1_ROLE_POINTS, role, "E1 role")


def score_e2(level):
    return _lookup(E2_LEVEL_POINTS, level, "E2 programme level")


def score_e3(placement):
    return _lookup(E3_PLACEMENT_POINTS, placement, "E3 placement")


def score_e4(scope):
    return _lookup(E4_SCOPE_POINTS, scope, "E4 expertise scope")


def score_e5(organisation, office):
    offices = _lookup(E5_ORGANISATION_POINTS, organisation, "E5 organisation")
    return _lookup(offices, office, "E5 office")


def score_e6_cgpa(cgpa):
    if cgpa is None:
        return None
    value = float(cgpa)
    if not 0.0 <= value <= 4.0:
        raise ValueError("CGPA must be between 0.00 and 4.00")
    for lower, upper, points in E6_CGPA_BANDS:
        if lower <= value < upper:
            return points
    return None


def score_e6_award(scope):
    return _lookup(E6_AWARD_POINTS, scope, "E6 award scope")


def competency_level(total):
    """Return the published band; scores below 20 remain explicitly unclassified."""
    if total < 20:
        return None
    if total <= 20:
        return "Novice"
    if total <= 50:
        return "Intermediate"
    if total <= 80:
        return "Advanced"
    return "Distinguished"


def star_tier(total):
    """Return 1-5 stars for the published >80 band, otherwise None."""
    if total <= 80:
        return None
    if total <= 100:
        return 1
    if total <= 200:
        return 2
    if total <= 300:
        return 3
    if total <= 400:
        return 4
    return 5


def calculate_totals(records, academic_year=None):
    """Sum already-scored, approved ledger records cumulatively.

    Each record must contain points, dimension, and status. An optional
    academic_year filters the ledger. This function intentionally does not
    generate points or infer indicator stacking from raw event descriptions.
    """
    total = 0
    by_dimension = defaultdict(int)
    included = 0
    for record in records:
        if record.get("status") != "approved":
            continue
        if academic_year is not None and record.get("academic_year") != academic_year:
            continue
        dimension = record.get("dimension")
        if dimension not in DIMENSIONS:
            raise ValueError("Unsupported TUAH dimension: %r" % dimension)
        points = record.get("points")
        if points is None or int(points) < 0:
            raise ValueError("Approved ledger records need non-negative points")
        points = int(points)
        total += points
        by_dimension[dimension] += points
        included += 1

    return {
        "rubric_version": RUBRIC_VERSION,
        "academic_year": academic_year,
        "total": total,
        "competency": competency_level(total),
        "stars": star_tier(total),
        "by_dimension": dict(by_dimension),
        "approved_records": included,
    }
