-- 2026-12-02
-- Two additive changes, no column renamed or dropped:
--   1. student_experience.contact_person - the supervisor or contact named on a
--      work-experience record. Nullable, so every existing row is unchanged.
--   2. qualification_level_t gains 'secondary' so a school qualification can be
--      recorded. It ranks below diploma, and a student whose only education is
--      secondary still falls back to their programme for eligibility, so no
--      account loses access to vacancies it could see before.

ALTER TABLE student_experience
    ADD COLUMN IF NOT EXISTS contact_person VARCHAR(120);

ALTER TYPE qualification_level_t ADD VALUE IF NOT EXISTS 'secondary';
