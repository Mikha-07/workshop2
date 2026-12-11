-- 2026-12-11 - Optional, revocable sharing for the Digital Resume.
--
-- Additive only. Existing student rows keep a NULL value, which means the
-- Digital Resume is not shared.
--
-- The column stores a SHA-256 hex hash of a random 32-byte token, never the
-- link or the token itself. The student is shown the raw link once, when it is
-- created. The public page hashes the token it receives and looks up that
-- hash, so a copy of the database cannot be used to open a resume.
--
-- Revoking sets the column back to NULL, so the old link stops working
-- immediately and cannot be reused.
--
-- No other column, table or row is changed.

ALTER TABLE student
    ADD COLUMN IF NOT EXISTS resume_share_token VARCHAR(64);

COMMENT ON COLUMN student.resume_share_token IS
    'SHA-256 hex hash of the Digital Resume share token; NULL means sharing is off.';

-- Two students must never share a token, and the public lookup is by hash.
CREATE UNIQUE INDEX IF NOT EXISTS ux_student_resume_share_token
    ON student (resume_share_token)
    WHERE resume_share_token IS NOT NULL;
