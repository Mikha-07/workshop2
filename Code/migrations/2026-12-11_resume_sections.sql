-- 2026-12-11 - Choose which Digital Resume sections are shared.
--
-- Additive only. NULL means "share every confirmed section", which keeps the
-- behaviour of existing rows unchanged.
--
-- The value is a comma-separated list of section keys:
--   skills,education,experience,projects,certifications
--
-- A student can hide a section from the public page without deleting the
-- confirmed record. The private Digital Resume shows the same selection, so
-- the student sees what an employer will see.

ALTER TABLE student
    ADD COLUMN IF NOT EXISTS resume_share_sections VARCHAR(120);

COMMENT ON COLUMN student.resume_share_sections IS
    'Comma-separated Digital Resume sections to share; NULL shares all sections.';
