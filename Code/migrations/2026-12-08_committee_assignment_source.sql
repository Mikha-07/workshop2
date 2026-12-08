-- Track how a student's committee assignment was made.
-- Existing assignments are intentionally left NULL: their origin cannot be
-- reliably inferred, so they are treated as administrator-controlled.
BEGIN;

ALTER TABLE student
    ADD COLUMN IF NOT EXISTS committee_assignment_source varchar(16);

DO $$
BEGIN
    ALTER TABLE student
        ADD CONSTRAINT student_committee_assignment_source_check
        CHECK (
            committee_assignment_source IS NULL
            OR committee_assignment_source IN ('automatic', 'manual')
        );
EXCEPTION
    WHEN duplicate_object THEN NULL;
END $$;

-- Unassigned rows cannot have an assignment source.
UPDATE student
SET committee_assignment_source = NULL
WHERE committee_id IS NULL;

COMMIT;
