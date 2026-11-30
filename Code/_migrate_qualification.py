"""Apply migrations/2026-11-30_qualification.sql and report the result.

Safe to run twice: every statement is guarded. Nothing is deleted or renamed.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from dotenv import load_dotenv

load_dotenv()
from db import connection, query

STATEMENTS = [
    """DO $$
       BEGIN
           CREATE TYPE qualification_level_t AS ENUM ('diploma', 'degree');
       EXCEPTION WHEN duplicate_object THEN NULL;
       END $$;""",
    """DO $$
       BEGIN
           CREATE TYPE vacancy_qualification_t AS ENUM ('degree', 'diploma', 'both');
       EXCEPTION WHEN duplicate_object THEN NULL;
       END $$;""",
    "ALTER TABLE student_education ADD COLUMN IF NOT EXISTS"
    " qualification_level qualification_level_t;",
    "ALTER TABLE vacancy ADD COLUMN IF NOT EXISTS eligible_qualification"
    " vacancy_qualification_t NOT NULL DEFAULT 'degree';",
    """UPDATE student_education
       SET qualification_level = CASE
               WHEN qualification ILIKE '%diploma%' THEN 'diploma'::qualification_level_t
               WHEN qualification ILIKE '%degree%'
                 OR qualification ILIKE '%bachelor%' THEN 'degree'::qualification_level_t
           END
       WHERE qualification_level IS NULL
         AND qualification IS NOT NULL
         AND (qualification ILIKE '%diploma%'
              OR qualification ILIKE '%degree%'
              OR qualification ILIKE '%bachelor%');""",
]

before = query(
    """SELECT count(*) AS vacancies,
              count(*) FILTER (WHERE eligible_qualification='degree') AS degree
       FROM vacancy""",
    one=True,
) if query("""SELECT 1 FROM information_schema.columns
              WHERE table_name='vacancy' AND column_name='eligible_qualification'""",
           one=True) else None

print("before:", dict(before) if before else "column not present yet")

with connection() as conn, conn.cursor() as cur:
    for statement in STATEMENTS:
        cur.execute(statement)

print("\n=== vacancy eligibility ===")
for row in query(
    """SELECT eligible_qualification::text AS level, count(*) AS n
       FROM vacancy GROUP BY 1 ORDER BY 1"""
):
    print(" ", row["level"], row["n"])

print("\n=== student_education levels ===")
for row in query(
    """SELECT COALESCE(qualification_level::text, 'unset') AS level, count(*) AS n
       FROM student_education GROUP BY 1 ORDER BY 1"""
):
    print(" ", row["level"], row["n"])

print("\n=== columns now present ===")
for row in query(
    """SELECT table_name, column_name, data_type, is_nullable, column_default
       FROM information_schema.columns
       WHERE (table_name='vacancy' AND column_name='eligible_qualification')
          OR (table_name='student_education' AND column_name='qualification_level')"""
):
    print(" ", dict(row))
