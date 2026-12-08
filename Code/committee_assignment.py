"""Conservative programme-to-committee assignment.

Only known AI and Computer/Cyber Security programmes are mapped. An account
is assigned automatically only when exactly one active committee member has
an explicitly recognised department label for that group. Existing manual
assignments are never overwritten.
"""

import re
import unicodedata


PROGRAMME_GROUPS = {
    "baxi": "ai",
    "artificial intelligence": "ai",
    "computer science artificial intelligence with honours": "ai",
    "bachelor of computer science artificial intelligence with honours": "ai",
    "bachelor of computer science ai with honours": "ai",
    "baxz": "cyber_security",
    "cyber security": "cyber_security",
    "cybersecurity": "cyber_security",
    "computer security": "cyber_security",
    "computer science computer security with honours": "cyber_security",
    "bachelor of computer science computer security with honours": "cyber_security",
}

DEPARTMENT_LABELS = {
    "ai": (
        "ai",
        "artificial intelligence",
        "faculty of artificial intelligence",
        "computer science artificial intelligence",
    ),
    "cyber_security": (
        "cyber security",
        "cybersecurity",
        "computer security",
        "faculty of cyber security",
        "computer science computer security",
    ),
}


def normalise_label(value):
    """Case/punctuation-insensitive label used only for explicit aliases."""
    value = unicodedata.normalize("NFKC", str(value or "")).casefold()
    return re.sub(r"[^a-z0-9]+", " ", value).strip()


_NORMALISED_PROGRAMMES = {
    normalise_label(label): group for label, group in PROGRAMME_GROUPS.items()
}
_NORMALISED_DEPARTMENTS = {
    group: tuple(normalise_label(label) for label in labels)
    for group, labels in DEPARTMENT_LABELS.items()
}


def programme_group(programme):
    """Return 'ai', 'cyber_security', or None for an unmapped programme."""
    label = normalise_label(programme)
    direct = _NORMALISED_PROGRAMMES.get(label)
    if direct:
        return direct
    # Some legacy imports store a programme code followed by its full title.
    if re.search(r"\bbaxi\b", label):
        return "ai"
    if re.search(r"\bbaxz\b", label):
        return "cyber_security"
    return None


def department_labels(group):
    """Recognised exact department labels for a known programme group."""
    return _NORMALISED_DEPARTMENTS.get(group, ())


def find_committee_id(cursor, programme):
    """Find the unique active committee account for a programme, or None.

    Ambiguous groups (zero or multiple active accounts) are deliberately left
    for an administrator to resolve. No department substring matching.
    """
    group = programme_group(programme)
    labels = department_labels(group)
    if not labels:
        return None

    cursor.execute(
        """
        SELECT c.committee_id
        FROM committee c
        JOIN users u ON u.user_id = c.user_id
        WHERE u.account_status = 'active'
          AND lower(regexp_replace(trim(c.department), '[^a-zA-Z0-9]+', ' ', 'g'))
              = ANY(%s)
        ORDER BY c.committee_id
        LIMIT 2
        """,
        (list(labels),),
    )
    rows = cursor.fetchall()
    return rows[0]["committee_id"] if len(rows) == 1 else None



def resolve_admin_assignment(cursor, programme, selected_committee_id):
    """Return (committee_id, provenance) for an administrator profile edit.

    An explicit selection is manual. A blank selection requests the unique
    programme mapping; unknown, missing, or ambiguous mappings clear it.
    """
    if selected_committee_id is not None:
        return selected_committee_id, "manual"
    mapped_id = find_committee_id(cursor, programme)
    return mapped_id, "automatic" if mapped_id is not None else None



def sync_student_placements(cursor, student_id, committee_id):
    """Keep existing placement supervision aligned with a changed student assignment."""
    cursor.execute(
        """
        UPDATE placement AS p
        SET committee_id=%s
        FROM offer AS o
        JOIN application AS a ON a.application_id=o.application_id
        WHERE p.offer_id=o.offer_id
          AND a.student_id=%s
          AND p.committee_id IS DISTINCT FROM %s
        """,
        (committee_id, student_id, committee_id),
    )
