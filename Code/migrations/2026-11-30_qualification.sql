-- 2026-11-30 - Diploma and Degree students on one platform.
--
-- Two small additions, no column is renamed or dropped and no key changes:
--
-- 1. qualification_level_t - the level of one education record.
--    student_education.qualification_level is nullable: a record whose level
--    has not been stated yet stays NULL instead of being guessed, and the
--    free-text `qualification` keeps working exactly as before.
--
-- 2. vacancy_qualification_t - what a vacancy accepts: Degree only, Diploma
--    only, or both. vacancy.eligible_qualification is NOT NULL with DEFAULT
--    'degree', so every vacancy that exists now keeps the eligibility it
--    always had (Degree students). The default also applies to inserts that
--    do not mention the column, so older code paths cannot create an
--    ineligible-by-accident vacancy.

BEGIN;

DO $$
BEGIN
    CREATE TYPE qualification_level_t AS ENUM ('diploma', 'degree');
EXCEPTION
    WHEN duplicate_object THEN NULL;
END $$;

DO $$
BEGIN
    CREATE TYPE vacancy_qualification_t AS ENUM ('degree', 'diploma', 'both');
EXCEPTION
    WHEN duplicate_object THEN NULL;
END $$;

ALTER TABLE student_education
    ADD COLUMN IF NOT EXISTS qualification_level qualification_level_t;

ALTER TABLE vacancy
    ADD COLUMN IF NOT EXISTS eligible_qualification vacancy_qualification_t
    NOT NULL DEFAULT 'degree';

-- Back-fill only where the existing text states the level; anything else is
-- left NULL for the student to set on their profile.
UPDATE student_education
SET qualification_level = CASE
        WHEN qualification ILIKE '%diploma%' THEN 'diploma'::qualification_level_t
        WHEN qualification ILIKE '%degree%'
          OR qualification ILIKE '%bachelor%' THEN 'degree'::qualification_level_t
    END
WHERE qualification_level IS NULL
  AND qualification IS NOT NULL
  AND (qualification ILIKE '%diploma%'
       OR qualification ILIKE '%degree%'
       OR qualification ILIKE '%bachelor%');

COMMIT;
