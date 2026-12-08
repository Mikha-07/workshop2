-- Persistent cache for current student-vacancy match calculations.
-- Application-linked match_result rows remain historical application snapshots.
-- This table stores the latest reusable calculation for every evaluated pair.
CREATE TABLE IF NOT EXISTS match_cache (
    student_id       INTEGER NOT NULL REFERENCES student(student_id) ON DELETE CASCADE,
    vacancy_id       INTEGER NOT NULL REFERENCES vacancy(vacancy_id) ON DELETE CASCADE,
    total_score      NUMERIC(5,1) NOT NULL CHECK (total_score >= 0 AND total_score <= 100),
    input_hash       CHAR(64) NOT NULL,
    model_version    TEXT NOT NULL,
    formula_version  TEXT NOT NULL,
    payload          JSONB NOT NULL,
    status           TEXT NOT NULL DEFAULT 'completed'
                     CHECK (status IN ('pending', 'processing', 'completed', 'failed')),
    computed_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (student_id, vacancy_id)
);

-- These support the common employer/student ranking access patterns.
CREATE INDEX IF NOT EXISTS ix_match_cache_vacancy_rank
    ON match_cache (vacancy_id, total_score DESC)
    WHERE status = 'completed';

CREATE INDEX IF NOT EXISTS ix_match_cache_student_rank
    ON match_cache (student_id, total_score DESC)
    WHERE status = 'completed';
