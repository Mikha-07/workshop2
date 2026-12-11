"""Programme normalisation and compatibility for LI-Match AI.

Known title variants map to a small, reviewable academic taxonomy. Unknown
titles are not guessed. Qualification level remains separate and is enforced
by qualification.py; this module compares subject area only.
"""
import re
import unicodedata

_FAMILY_ALIASES = {
    "Software Engineering": {"software engineering", "software engineering technology", "software development"},
    "Computer Science": {"computer science", "computing science", "computer sciences", "computer science and technology"},
    "Information Systems": {"information systems", "management information systems", "information system"},
    "Database Management": {"database management", "database administration", "database systems", "database technology"},
    "Artificial Intelligence": {"artificial intelligence", "ai", "intelligent systems",
                              "baxi", "computer science artificial intelligence",
                              "applied artificial intelligence",
                              "bachelor of computer science artificial intelligence"},
    "Data Science": {"data science", "data analytics", "analytics and data science", "big data analytics",
                     "data science with business analytics"},
    "Computer Networking": {"computer networking", "computer networks", "networking", "network technology", "network and system administration"},
    "Cyber Security": {"cyber security", "cybersecurity", "information security", "computer security", "network security",
                       "baxz", "computer science computer security",
                       "bachelor of computer science computer security"},
    "Multimedia / Interactive Media": {"multimedia", "multimedia interactive media", "interactive media", "digital media", "multimedia computing"},
    "Information Technology": {"information technology", "it", "information technology management"},
}
_DISCIPLINE = {family: "Computing" for family in _FAMILY_ALIASES}
_RELATED_GROUPS = (
    {"Software Engineering", "Computer Science", "Information Systems", "Database Management"},
    {"Artificial Intelligence", "Data Science", "Computer Science"},
    {"Computer Networking", "Cyber Security", "Computer Science"},
    {"Multimedia / Interactive Media", "Software Engineering"},
)
_RELATED = {
    frozenset((left, right))
    for group in _RELATED_GROUPS
    for left in group for right in group if left != right
}


def _normalise_title(value):
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = text.casefold().replace("&", " and ")
    text = re.sub(r"[^a-z0-9]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    prefixes = (
        "bachelor of science in ", "bachelor of computing in ",
        "bachelor of information technology in ", "bachelor of ",
        "degree in ", "diploma in ", "diploma ", "bachelor in ", "bsc in ", "bsc ",
        "b it in ", "b it ", "bachelor s degree in ",
    )
    changed = True
    while changed:
        changed = False
        for prefix in prefixes:
            if text.startswith(prefix):
                text = text[len(prefix):].strip()
                changed = True
                break
    text = re.sub(r"\b(honours|honors|hons|with distinction)\b", " ", text)
    # "... with Honours" leaves a dangling "with" once Honours is removed.
    text = re.sub(r"\bwith\b\s*$", " ", text)
    return re.sub(r"\s+", " ", text).strip()


_ALIAS_TO_FAMILY = {
    _normalise_title(alias): family
    for family, aliases in _FAMILY_ALIASES.items()
    for alias in aliases | {family}
}


def classify(programme):
    """Return discipline, canonical family and award level; None if unknown."""
    raw = str(programme or "").strip()
    if not raw:
        return None
    family = _ALIAS_TO_FAMILY.get(_normalise_title(raw))
    if not family:
        return None
    return {
        "original": raw,
        "discipline": _DISCIPLINE[family],
        "family": family,
        "qualification_level": "diploma" if re.search(r"\bdiploma\b", raw, re.I) else "degree",
        "confidence": "rule",
        "method": "recognised title/alias",
    }


def compare(student_programme, vacancy_programme):
    """Explain fit using canonical families and explicitly reviewed links."""
    wanted = classify(vacancy_programme)
    mine = classify(student_programme)
    if not str(vacancy_programme or "").strip():
        return {"score": None, "status": "not_required", "student": mine, "vacancy": wanted}
    if not mine or not wanted:
        return {"score": 0.0, "status": "unclassified", "student": mine, "vacancy": wanted}
    left, right = mine["family"], wanted["family"]
    if left == right:
        return {"score": 100.0, "status": "same_family", "student": mine, "vacancy": wanted}
    if frozenset((left, right)) in _RELATED:
        return {"score": 50.0, "status": "related_family", "student": mine, "vacancy": wanted}
    return {"score": 0.0, "status": "different_family", "student": mine, "vacancy": wanted}


def score(student_programme, vacancy_programme):
    """Same canonical family 100, reviewed related family 50, otherwise 0."""
    return compare(student_programme, vacancy_programme)["score"]
