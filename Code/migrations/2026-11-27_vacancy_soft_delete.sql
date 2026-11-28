-- Soft-delete vacancies while keeping application history for 30 days.

ALTER TABLE vacancy ADD COLUMN IF NOT EXISTS deleted_at TIMESTAMPTZ;
ALTER TABLE vacancy ADD COLUMN IF NOT EXISTS deleted_by INTEGER;
