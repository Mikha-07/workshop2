""""Conservative CV skill suggestions based only on explicit text mentions.

The initial CV extractor remains the source of extracted skills. This module
only finds catalogue skills named through a small set of explicit aliases that
the initial extractor does not recognise. It does not infer skills from tasks,
projects, tools that imply a skill, or semantic similarity.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any

# Only aliases that are reasonably unambiguous names for the catalogue skill.
# Do not add broad related terms such as "frontend", "analytics", or "database".
MISSING_SKILL_ALIASES = {
    "JavaScript": ("ecmascript",),
    "React": ("reactjs",),
    "Vue.js": ("vuejs",),
    "C#": ("csharp",),
    "C++": ("cpp", "cplusplus"),
    "PostgreSQL": ("postgres", "psql"),
    "Object-Oriented Programming": ("oop",),
    "REST API Development": ("restful api",),
    "Database Design (ERD)": ("erd",),
    "UI/UX Design": ("user interface design", "user experience design"),
}


def _contains_term(text: str, term: str) -> bool:
    """Match an explicitly written skill name/alias as a whole token phrase."""
    term = str(term or "").strip()
    if not term:
        return False
    pattern = r"(?<![a-z0-9+#])" + re.escape(term) + r"(?![a-z0-9+#])"
    return bool(re.search(pattern, text, re.I))


def suggest_missing_skills(
    parsed_text: str,
    extracted_skill_ids: set[int] | list[int] | tuple[int, ...],
    catalogue_rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Return catalogue skills explicitly named in the CV but not extracted.

    Only canonical skill names and the conservative aliases above are checked.
    Skills already extracted by the initial pipeline are excluded. The returned
    items are optional add suggestions; callers must not auto-save them.
    """
    text = unicodedata.normalize("NFKC", str(parsed_text or ""))
    excluded = {int(value) for value in extracted_skill_ids}
    suggestions = []

    for row in catalogue_rows:
        skill_id = row.get("skill_id")
        name = str(row.get("skill_name") or "").strip()
        if not skill_id or not name:
            continue
        skill_id = int(skill_id)
        if skill_id in excluded:
            continue

        terms = (name, *MISSING_SKILL_ALIASES.get(name, ()))
        matched = next((term for term in terms if _contains_term(text, term)), None)
        if matched:
            suggestions.append({
                "skill_id": skill_id,
                "name": name,
                "matched_text": matched,
            })

    return suggestions
