"""Tests for schema_check: the manifest, the drift detection and the report.

Read-only: it compares the manifest with migrations/ on disk and with the live
catalogue. It never writes and never prints connection details.
Run from Code/: python _schema_check_test.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from dotenv import load_dotenv

load_dotenv()

import schema_check

PASSED, FAILED = [], []


def check(name, ok, detail=""):
    (PASSED if ok else FAILED).append(name)
    print(("  ok   " if ok else "  FAIL ") + name +
          (("  <- " + str(detail)) if detail and not ok else ""))


HERE = os.path.dirname(os.path.abspath(__file__))
MIGRATIONS_DIR = os.path.join(HERE, "migrations")
FILES = sorted(
    name for name in os.listdir(MIGRATIONS_DIR) if name.endswith(".sql")
)
DECLARED = [migration for migration, _ in schema_check.REQUIRED]


def complete_catalogue():
    """A catalogue containing exactly what the manifest requires."""
    catalogue = {"table": set(), "column": set(), "index": set(),
                 "constraint": set(), "enum": set(), "type": set()}
    for _, objects in schema_check.REQUIRED:
        for entry in objects:
            kind, name = schema_check._key(entry)
            catalogue[kind].add(name)
    return catalogue


print("manifest")
check("every migration file is declared", set(FILES) == set(DECLARED),
      sorted(set(FILES) ^ set(DECLARED)))
# Same-day files are ordered by dependency (TUAH before committee before
# cache), not alphabetically, so the order check is by date only.
dates = [name[:10] for name in DECLARED]
check("declared in migration-date order", dates == sorted(dates), dates)
check("the manifest covers every file on disk", sorted(DECLARED) == FILES,
      sorted(set(DECLARED) ^ set(FILES)))
check("no duplicate migration entries", len(DECLARED) == len(set(DECLARED)))

kinds = {"table", "column", "index", "constraint", "enum", "type"}
bad = []
for migration, objects in schema_check.REQUIRED:
    if not objects:
        bad.append("%s declares no objects" % migration)
    for entry in objects:
        if entry.split(":", 1)[0] not in kinds:
            bad.append("%s uses unknown kind in %r" % (migration, entry))
check("every entry uses a known kind", not bad, bad)

print("\ndetection")
gaps = schema_check.missing(complete_catalogue())
check("a complete catalogue reports no drift", gaps == [], gaps)

partial = complete_catalogue()
partial["column"].discard("student.committee_assignment_source")
gaps = schema_check.missing(partial)
check("a missing column is reported", len(gaps) == 1, gaps)
check("the right migration is blamed",
      gaps and gaps[0][0] == "2026-12-08_committee_assignment_source.sql", gaps)
check("the exact object is named",
      gaps and "column:student.committee_assignment_source" in gaps[0][1], gaps)

partial = complete_catalogue()
partial["table"].discard("match_cache")
gaps = schema_check.missing(partial)
check("a missing table is reported",
      len(gaps) == 1 and "table:match_cache" in gaps[0][1], gaps)

partial = complete_catalogue()
partial["enum"].discard("skill_category.OTHER")
gaps = schema_check.missing(partial)
check("a missing enum label is reported",
      len(gaps) == 1 and "enum:skill_category.OTHER" in gaps[0][1], gaps)

empty = {kind: set() for kind in kinds}
gaps = schema_check.missing(empty)
check("an empty catalogue reports every migration",
      len(gaps) == len(schema_check.REQUIRED), len(gaps))

print("\nreport")
lines = schema_check.report(schema_check.missing(partial))
text = "\n".join(lines)
check("report names the migration file",
      "2026-12-04_custom_skills.sql" in text, text)
check("report names the missing object", "enum:skill_category.OTHER" in text, text)
check("report gives the psql command", "psql" in text and "migrations/" in text)
check("report is quiet when nothing is missing",
      len(schema_check.report([])) == 1)

print("\nlive database")
try:
    catalogue = schema_check.read_catalogue()
except Exception as error:
    print("  skip  live catalogue unavailable (%s)" % type(error).__name__)
else:
    gaps = schema_check.missing(catalogue)
    check("live schema has every migrated object", gaps == [], gaps)
    check("pending_migrations() is empty against the live schema",
          schema_check.pending_migrations() == [],
          schema_check.pending_migrations())
    check("the CLI exits 0 on a current schema", schema_check.main() == 0)


class _FailingLogger:
    def __init__(self):
        self.warnings, self.errors, self.infos = [], [], []

    def warning(self, *args):
        self.warnings.append(args)

    def error(self, *args):
        self.errors.append(args)

    def info(self, *args):
        self.infos.append(args)


print("\nfailure handling")
logger = _FailingLogger()
original = schema_check.read_catalogue
schema_check.read_catalogue = lambda: (_ for _ in ()).throw(RuntimeError("down"))
try:
    result = schema_check.log_warning(logger)
finally:
    schema_check.read_catalogue = original
check("a database failure returns None instead of raising", result is None)
check("a database failure is a warning, not an error",
      len(logger.warnings) == 1 and not logger.errors, logger.warnings)

logger = _FailingLogger()
schema_check.log_warning(logger)
check("a current schema logs no error", not logger.errors, logger.errors)

print("\napp integration")
import logging

import psycopg2

import app as application

flask_app = application.app
flask_app.config["TESTING"] = True
flask_app.config["PROPAGATE_EXCEPTIONS"] = False
# The probe route is not a real page; let it through the sign-in gate.
application.OPEN_ENDPOINTS.add("schema_probe")


@flask_app.route("/__schema_probe", endpoint="schema_probe")
def schema_probe():
    raise psycopg2.errors.UndefinedColumn(
        'column "probe_column" does not exist'
    )


messages = []


class _Capture(logging.Handler):
    def emit(self, record):
        messages.append(record.getMessage())


handler = _Capture()
flask_app.logger.addHandler(handler)
try:
    response = flask_app.test_client().get("/__schema_probe")
finally:
    flask_app.logger.removeHandler(handler)

logged = "\n".join(messages)
check("an unapplied column answers 500, not a broken page",
      response.status_code == 500, response.status_code)
check("the log names the missing object", "probe_column" in logged, logged)
check("the log gives the migration command", "psql" in logged, logged)
check("the log reports pending migrations", "pending migrations" in logged,
      logged)

print("\n%d passed, %d failed" % (len(PASSED), len(FAILED)))
sys.exit(1 if FAILED else 0)
