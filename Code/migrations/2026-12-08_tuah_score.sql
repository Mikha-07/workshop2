-- Store the TUAH Index score reported by the student.
-- LI-Match does not calculate or verify the Index; NULL means not supplied.
-- The original value is retained. Matching maps the official star band to 0, 20, 40, 60, 80, or 100 points.
BEGIN;
ALTER TABLE student
    ADD COLUMN IF NOT EXISTS tuah_score NUMERIC(10,2);
DO $$
BEGIN
    ALTER TABLE student
        ADD CONSTRAINT student_tuah_score_nonnegative
        CHECK (tuah_score IS NULL OR (tuah_score >= 0 AND tuah_score <= 100000 AND tuah_score <> 'NaN'::numeric));
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;
COMMENT ON COLUMN student.tuah_score IS
    'Student-reported UTeM TUAH Index score; calculated outside LI-Match and not independently verified.';
COMMIT;
