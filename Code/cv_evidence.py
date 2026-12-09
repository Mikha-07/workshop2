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


def extract_skill_proficiency(parsed_text: str, skill_terms: list[str] | tuple[str, ...]) -> str | None:
    """Return a level only when the CV explicitly labels a named skill.

    Stored values match the existing profile taxonomy: basic, inter, and adv.
    Years of use or project descriptions are not converted into guesses.
    """
    text = unicodedata.normalize("NFKC", str(parsed_text or ""))
    found_levels = set()
    levels = {
        "basic": r"beginner|basic|elementary|novice|familiar",
        "inter": r"intermediate|working[- ]knowledge|proficient",
        "adv": r"advanced|expert|highly[- ]proficient|expertise",
    }
    for term in skill_terms:
        term = str(term or "").strip()
        if not term:
            continue
        pattern = re.compile(
            r"(?<![a-z0-9+#])" + re.escape(term) + r"(?![a-z0-9+#])",
            re.I,
        )
        for match in pattern.finditer(text):
            left_start = max(
                text.rfind(mark, 0, match.start())
                for mark in (".", "!", "?", ";", "\n")
            ) + 1
            right_candidates = [
                text.find(mark, match.end())
                for mark in (".", "!", "?", ";", "\n")
            ]
            right_candidates = [pos for pos in right_candidates if pos >= 0]
            right_end = min(right_candidates) if right_candidates else len(text)
            before = text[left_start:match.start()][-65:].lower()
            after = text[match.end():right_end][:45].lower()
            for level, words in levels.items():
                before_pattern = (
                    r"(?:\b(?:" + words + r")\b)"
                    r"(?:[\s-]+(?:level|proficiency|knowledge|skills?|experience))?"
                    r"\s*(?:in|of|with)?\s*[:,-]?\s*$"
                )
                after_pattern = (
                    r"^\s*(?:[:(,-]\s*)?"
                    r"(?:(?:level|proficiency|skill)\s*[:=]\s*)?"
                    r"(?:" + words + r")\b"
                )
                if re.search(before_pattern, before):
                    found_levels.add(level)
                if re.match(after_pattern, after):
                    found_levels.add(level)

    # Conflicting explicit labels are left for the student to resolve.
    return next(iter(found_levels)) if len(found_levels) == 1 else None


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
                "proficiency": extract_skill_proficiency(text, (matched,)),
            })

    return suggestions
