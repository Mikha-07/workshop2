"""Report a database schema that is behind the code.

The migrations in ``migrations/`` are applied by hand, so a checkout can hold
code that expects a column, table, index or enum label the database has not
been given yet. Nothing in the application fails until a request happens to
touch that object, and what the person then sees is a generic 500 whose
traceback appears far away from the real cause (see issue #11:
``column "committee_assignment_source" does not exist`` on a login).

This module holds one declaration per migration: the objects that migration is
responsible for. Comparing it with the live catalogue answers one question -
*which migrations has this database not had?* - before or after a request fails.

Usage from the command line, in ``Code/``::

    python schema_check.py

Exit status is 0 when every declared object is present, 1 when any is missing,
and 2 when the database could not be read at all.
"""

import json
import os
import sys

# One entry per file in migrations/, in the order they must be applied.
# A new migration is not finished until it has an entry here; the test suite
# fails when a migration file is missing from this list.
#
# Object syntax:
#   table:NAME
#   column:TABLE.COLUMN
#   index:INDEX_NAME
#   constraint:TABLE.CONSTRAINT_NAME
#   enum:TYPE.LABEL
#   type:TYPE_NAME
REQUIRED = [
    (
        "2026-11-23_committee_rename.sql",
        (
            "table:committee",
            "column:committee.committee_id",
            "column:student.committee_id",
            "column:placement.committee_id",
            "enum:user_role.committee",
            "enum:report_scope_t.committee_students",
            "enum:import_type_t.committee_assignment",
        ),
    ),
    (
        "2026-11-25_profile_and_chat.sql",
        (
            "table:user_profile",
            "table:conversation",
            "table:conversation_member",
            "table:message",
            "index:message_conversation_idx",
            "index:conversation_member_user_idx",
        ),
    ),
    (
        "2026-11-27_vacancy_soft_delete.sql",
        (
            "column:vacancy.deleted_at",
            "column:vacancy.deleted_by",
        ),
    ),
    (
        "2026-11-29_application_closed.sql",
        ("enum:application_status_t.closed",),
    ),
    (
        "2026-11-30_qualification.sql",
        (
            "type:qualification_level_t",
            "type:vacancy_qualification_t",
            "column:student_education.qualification_level",
            "column:vacancy.eligible_qualification",
        ),
    ),
    (
        "2026-12-02_experience_contact_and_levels.sql",
        (
            "column:student_experience.contact_person",
            "enum:qualification_level_t.secondary",
        ),
    ),
    (
        "2026-12-04_custom_skills.sql",
        ("enum:skill_category.OTHER",),
    ),
    (
        "2026-12-08_tuah_score.sql",
        (
            "column:student.tuah_score",
            "constraint:student.student_tuah_score_nonnegative",
        ),
    ),
    (
        "2026-12-08_committee_assignment_source.sql",
        (
            "column:student.committee_assignment_source",
            "constraint:student.student_committee_assignment_source_check",
        ),
    ),
    (
        "2026-12-08_match_cache.sql",
        (
            "table:match_cache",
            "index:ix_match_cache_vacancy_rank",
            "index:ix_match_cache_student_rank",
        ),
    ),
    (
        "2026-12-09_improvements.sql",
        (
            "enum:offer_status_t.withdrawn",
            "column:vacancy.offer_limit",
            "column:vacancy.city",
            "column:vacancy.postcode",
            "column:vacancy.duration_weeks",
            "column:li_preference.pref_duration_weeks",
            "column:notification.dedupe_key",
            "constraint:vacancy.vacancy_postcode_format",
            "table:vacancy_programme",
            "index:ix_vacancy_programme_programme",
            "index:ux_notification_dedupe",
        ),
    ),
    (
        "2026-12-11_resume_share_token.sql",
        (
            "column:student.resume_share_token",
            "index:ux_student_resume_share_token",
        ),
    ),
    (
        "2026-12-11_resume_sections.sql",
        (
            "column:student.resume_share_sections",
        ),
    ),
    (
        "2026-12-14_application_withdrawn.sql",
        ("enum:application_status_t.withdrawn",),
    ),
]

REMEDY = (
    "Apply the pending migration files listed above from the Code directory, "
    "earliest first:\n"
    "  psql \"$env:DATABASE_URL\" -v ON_ERROR_STOP=1 -f migrations/<file>.sql\n"
    "Every migration is additive: none drops a table, column or row. A file "
    "that runs ALTER TYPE ... ADD VALUE must run on its own, outside a "
    "transaction, because PostgreSQL cannot use the new value in the same "
    "transaction that adds it."
)

CATALOGUE_SQL = """
SELECT
    (SELECT coalesce(json_agg(table_name || '.' || column_name), '[]')
       FROM information_schema.columns
      WHERE table_schema = 'public')                       AS columns,
    (SELECT coalesce(json_agg(table_name), '[]')
       FROM information_schema.tables
      WHERE table_schema = 'public'
        AND table_type = 'BASE TABLE')                     AS tables,
    (SELECT coalesce(json_agg(indexname), '[]')
       FROM pg_indexes
      WHERE schemaname = 'public')                         AS indexes,
    (SELECT coalesce(json_agg(conrelid::regclass::text || '.' || conname), '[]')
       FROM pg_constraint
      WHERE connamespace = 'public'::regnamespace)          AS constraints,
    (SELECT coalesce(json_agg(t.typname || '.' || e.enumlabel), '[]')
       FROM pg_enum e
       JOIN pg_type t ON t.oid = e.enumtypid)              AS enums,
    (SELECT coalesce(json_agg(typname), '[]') FROM pg_type) AS types
"""

def read_catalogue():
    """The live catalogue, in the same shape ``REQUIRED`` is written in."""
    from db import query

    row = query(CATALOGUE_SQL, one=True)
    return {
        "table": set(row["tables"] or ()),
        "column": set(row["columns"] or ()),
        "index": set(row["indexes"] or ()),
        "constraint": set(row["constraints"] or ()),
        "enum": set(row["enums"] or ()),
        "type": set(row["types"] or ()),
    }

def _key(entry):
    """``kind:name`` -> (kind, name) with the separator normalised to a dot."""
    kind, _, name = entry.partition(":")
    return kind, name

def missing(catalogue):
    """Which declared objects the catalogue lacks, grouped by migration file.

    ``catalogue`` is the dict ``read_catalogue()`` returns. The result keeps
    ``REQUIRED`` order, so the first entry is always the earliest migration to
    run. An empty list means the schema is up to date.
    """
    gaps = []
    for migration, objects in REQUIRED:
        absent = []
        for entry in objects:
            kind, name = _key(entry)
            if name not in catalogue.get(kind, ()):  # unknown kind: report it
                absent.append(entry)
        if absent:
            gaps.append((migration, absent))
    return gaps

def pending_migrations():
    """Filenames of migrations the database has not had, earliest first.

    Returns ``None`` when the catalogue could not be read (database down), so a
    caller can tell "unknown" apart from "nothing pending".
    """
    try:
        catalogue = read_catalogue()
    except Exception:
        return None
    return [migration for migration, _ in missing(catalogue)]

def report(gaps):
    """Human-readable lines for ``missing()`` output."""
    if not gaps:
        return ["Database schema is up to date: every migrated object is present."]
    lines = [
        "%d migration(s) have not been applied to this database:" % len(gaps)
    ]
    for migration, absent in gaps:
        lines.append("  %s -- missing %d object(s):" % (migration, len(absent)))
        for entry in absent:
            lines.append("      " + entry)
    lines.append("")
    lines.extend(REMEDY.splitlines())
    return lines

def log_warning(logger):
    """Log pending migrations once, without raising and without secrets.

    Database errors are swallowed on purpose: a schema warning must never be
    the reason a page fails to load.
    """
    try:
        catalogue = read_catalogue()
    except Exception as error:  # database down, cold start, bad credentials
        logger.warning("could not check database schema: %s", type(error).__name__)
        return None
    gaps = missing(catalogue)
    if gaps:
        for line in report(gaps):
            logger.error("schema: %s", line)
    else:
        logger.info("schema: up to date (%d migrations)", len(REQUIRED))
    return gaps

def main():
    try:
        catalogue = read_catalogue()
    except Exception as error:
        print("Could not read the database schema: %s" % type(error).__name__)
        print("Set DATABASE_URL (or use the .env file) and try again.")
        return 2
    gaps = missing(catalogue)
    for line in report(gaps):
        print(line)
    return 1 if gaps else 0

if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    sys.exit(main())
