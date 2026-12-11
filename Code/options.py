"""Dropdown choices shared by the whole system. Edit the lists here and every page updates.
Keep PROGRAMMES identical to the programme names students use, so matching works."""

# The programmes LI-Match AI offers today. They are the degrees and the
# diploma of FAIX, the Faculty of Artificial Intelligence and Cyber Security.
PROGRAMMES = [
    "BAXI",
    "BAXZ",
    "Bachelor in Applied Artificial Intelligence with Honours",
    "Bachelor in Data Science with Business Analytics with Honours",
]

# Values saved before the faculty change. They are still accepted and are
# shown on an existing student or vacancy, but they are no longer offered.
LEGACY_PROGRAMMES = [
    "Software Engineering", "Artificial Intelligence", "Data Science", "Computer Science",
    "Computer Networking", "Cyber Security", "Computer Security", "Database Management",
    "Bachelor of Computer Science (Artificial Intelligence) with Honours",
    "Bachelor of Computer Science (Computer Security) with Honours",
    "Multimedia / Interactive Media", "Information Systems",
]

LOCATIONS = [
    "Johor", "Kedah", "Kelantan", "Melaka", "Negeri Sembilan", "Pahang", "Penang", "Perak",
    "Perlis", "Sabah", "Sarawak", "Selangor", "Terengganu", "Kuala Lumpur", "Putrajaya",
    "Labuan", "Remote / Work from home",
]

# Internship duration is measured in weeks. A month is 4.345 weeks, so
# 3 months is 13 weeks. The lists below are only quick choices; any whole
# number of weeks from 1 to MAX_WEEKS is accepted.
WEEKS = [4, 6, 8, 10, 12, 13, 14, 16, 17, 18, 20, 22, 24, 26, 28, 30,
         32, 36, 40, 44, 48, 52]
MAX_WEEKS = 260

# Kept for pages that still read the old name.
DURATIONS = WEEKS


def weeks_label(weeks):
    """'12 weeks' for one value, and '-' when it is not set."""
    if not weeks:
        return '-'
    return '%d week%s' % (weeks, '' if weeks == 1 else 's')
CGPA_OPTIONS = ["2.00", "2.50", "2.75", "3.00", "3.25", "3.50"]

INDUSTRIES = [
    "Information Technology", "Software Development", "Finance & Banking", "Telecommunications",
    "Manufacturing", "Education", "Healthcare", "E-commerce / Retail",
    "Government / Public Sector", "Consulting", "Other",
]

# Keys are the codes stored in the database enum skill_category; values are the names shown on the form.
SKILL_CATEGORIES = {
    "PROG": "Programming Languages",
    "SE": "Software Engineering",
    "CS": "Computer Science Fundamentals",
    "DB": "Database Management",
    "WEB": "Web Development",
    "DS": "Data Science and Analysis",
    "AI": "Artificial Intelligence and Machine Learning",
    "NET": "Networking and Cybersecurity",
    "DESIGN": "Design and Multimedia",
    "SOFT": "Communication and Soft Skills",
    "BIZ": "Business and Management",
    # A skill a student typed that the seed list did not have. It is stored
    # like any other skill so it is shown, counted and scored.
    "OTHER": "Other skills",
}

# "What matters most?"  weights = (cgpa, skills, programme, tuah), each set adds up to 1.00
PRIORITIES = {
    "skills":     {"label": "Technical skills",  "desc": "Students who have the skills I list.",       "weights": (0.20, 0.50, 0.10, 0.20)},
    "cgpa":       {"label": "Academic results",  "desc": "Students with the strongest CGPA.",          "weights": (0.50, 0.25, 0.10, 0.15)},
    "programme":  {"label": "Programme fit",     "desc": "Students from the right course of study.",   "weights": (0.20, 0.30, 0.40, 0.10)},
    "tuah": {"label": "TUAH Index",   "desc": "Students with a higher self-reported TUAH Index score.", "weights": (0.15, 0.30, 0.10, 0.45)},
    "balanced":   {"label": "Balanced",          "desc": "Treat everything equally.",                  "weights": (0.25, 0.25, 0.25, 0.25)},
}
DEFAULT_PRIORITY = "skills"

# The four factors the matching engine scores. Each vacancy stores one weight per factor
# in match_config, so the employer's ranking is turned into weights before saving.
# This is the order shown on the form, not the column order.
FACTORS = [
    ("skills", "Technical skills", "The skills you selected for this vacancy."),
    ("cgpa", "Academic results", "Students with the strongest CGPA."),
    ("programme", "Programme fit", "Students from the course you prefer."),
    ("tuah", "TUAH Index", "The student-reported TUAH Index score."),
]

# Base weight of each position in the ranking, best first.
# 0.40 + 0.30 + 0.20 + 0.10 = 1.00
RANK_WEIGHTS = {1: 0.40, 2: 0.30, 3: 0.20, 4: 0.10}

# Order of the weight columns in match_config
WEIGHT_ORDER = ("cgpa", "skills", "programme", "tuah")

FACTOR_KEYS = tuple(key for key, _, _ in FACTORS)

def parse_ranking(raw):
    """Read the ranking posted by the form, e.g. "skills|cgpa,tuah".

    "|" separates positions and "," separates factors that share a position.
    Returns a list of groups, or None when a factor is unknown or repeated.
    """
    groups = []
    seen = set()

    for part in (raw or "").split("|"):
        group = [key.strip() for key in part.split(",") if key.strip()]

        if not group:
            continue

        for key in group:
            if key not in FACTOR_KEYS or key in seen:
                return None
            seen.add(key)

        groups.append(group)

    return groups

def ranking_string(groups):
    """Turn [["skills"], ["cgpa", "tuah"]] into "skills|cgpa,tuah"."""
    return "|".join(",".join(group) for group in groups)

def weights_from_groups(groups):
    """Turn an ordered ranking into a weights tuple in WEIGHT_ORDER.

    Each position has a base weight. Factors that share a position split that
    weight equally, and everything is rescaled to 1.00. Factors left out of the
    ranking get 0, so they do not affect the match score.
    """
    shares = {}

    for position, group in enumerate(groups, start=1):
        base = RANK_WEIGHTS.get(position, 0) * 100

        for key in group:
            shares[key] = base / len(group)

    total = sum(shares.values())

    if not total:
        return None

    weights = {
        key: round(value / total, 2)
        for key, value in shares.items()
    }

    # Keep the total at exactly 1.00. The rounding difference goes to a factor
    # that stands alone, so factors sharing a position stay exactly equal.
    left = round(1 - sum(weights.values()), 2)

    if left:
        for group in groups:
            if len(group) == 1:
                weights[group[0]] = round(weights[group[0]] + left, 2)
                break

    return tuple(weights.get(key, 0) for key in WEIGHT_ORDER)

def groups_from_weights(weights):
    """Turn a stored weights tuple back into a ranking for the form.

    Factors with the same weight end up in the same group, which is how ties
    such as the "balanced" preset (0.25 each) are shown side by side.
    """
    stored = dict(zip(WEIGHT_ORDER, weights))
    chosen = [
        (key, float(stored[key]))
        for key in FACTOR_KEYS
        if float(stored[key]) > 0
    ]
    chosen.sort(key=lambda pair: pair[1], reverse=True)

    groups = []

    for key, weight in chosen:
        if groups and abs(groups[-1][1] - weight) < 0.005:
            groups[-1][0].append(key)
        else:
            groups.append(([key], weight))

    return [group for group, _ in groups]

# One-click starting orders for the drag-to-rank list.
QUICK_STARTS = [
    ("Skills first", "skills|cgpa,tuah|programme"),
    ("CGPA first", "cgpa|skills|tuah|programme"),
    ("Programme fit first", "programme|skills|cgpa|tuah"),
    ("TUAH first", "tuah|skills|cgpa|programme"),
    ("Everything equal", "cgpa,skills,programme,tuah"),
]

def pairs(items):
    return [(str(i), str(i)) for i in items]

# ---------------------------------------------------------------------------
#  Programmes, including the diplomas
# ---------------------------------------------------------------------------
# A diploma is the same kind of record as a degree: it is stored in
# student.programme and in the vacancy's preferred programme, so there is one
# list of programmes rather than a second qualification system. The diploma
# names are spelled out because the education form and the filter lists show
# them; the level itself is read from the education records (see
# qualification.py).

# The programmes LI-Match AI supports today: the FAIX degrees and the FAIX
# diploma. Values use the short UTeM code when FAIX publishes one, else the
# programme name.
FAIX_PROGRAMMES = [
    ("BAXI", "Bachelor of Computer Science (Artificial Intelligence) with Honours"),
    ("BAXZ", "Bachelor of Computer Science (Computer Security) with Honours"),
    ("Diploma in Applied Artificial Intelligence",
     "Diploma in Applied Artificial Intelligence"),
    ("Bachelor in Applied Artificial Intelligence with Honours",
     "Bachelor in Applied Artificial Intelligence with Honours"),
    ("Bachelor in Data Science with Business Analytics with Honours",
     "Bachelor in Data Science with Business Analytics with Honours"),
]

DIPLOMA_PROGRAMMES = [
    "Diploma in Applied Artificial Intelligence",
]

ALL_PROGRAMMES = PROGRAMMES + DIPLOMA_PROGRAMMES
KNOWN_PROGRAMMES = ALL_PROGRAMMES + LEGACY_PROGRAMMES

# Full names for the values that are stored as a short code.
FAIX_LABELS = dict(FAIX_PROGRAMMES)

def is_programme(value):
    """True for a programme the system knows, degree or diploma."""
    return value in KNOWN_PROGRAMMES

def programme_groups():
    """"(label, options) pairs, so one <select> can show both levels."""
    return [
        ("Degree programmes", [(v, FAIX_LABELS.get(v, v)) for v in PROGRAMMES]),
        ("Diploma programmes", [(v, FAIX_LABELS.get(v, v)) for v in DIPLOMA_PROGRAMMES]),
    ]