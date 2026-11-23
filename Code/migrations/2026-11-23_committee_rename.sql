-- Rename "supervisor" to "committee" across the schema.
--
-- The committee member is the staff member who supervises their own assigned
-- students. The role, profile table and every foreign key that points at it are
-- renamed together, so existing data keeps working.
--
-- Run this once against the database, in order. It is not re-runnable: each
-- ALTER fails if the old name is already gone, which is a safe way to notice
-- that it has already been applied.

ALTER TYPE user_role RENAME VALUE 'supervisor' TO 'committee';

ALTER TABLE supervisor RENAME TO committee;
ALTER TABLE committee RENAME COLUMN supervisor_id TO committee_id;

ALTER TABLE student RENAME COLUMN supervisor_id TO committee_id;
ALTER TABLE placement RENAME COLUMN supervisor_id TO committee_id;

ALTER TYPE report_scope_t RENAME VALUE 'supervisor_students' TO 'committee_students';
ALTER TYPE import_type_t RENAME VALUE 'supervisor_assignment' TO 'committee_assignment';
