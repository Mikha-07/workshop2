-- Applications whose vacancy was removed must not stay "in progress".
--
-- Adds a terminal "closed" state, closes the applications left open on
-- soft-deleted vacancies, cancels interviews that can no longer happen, fills
-- in the missing first entries of the status history, and keeps each placement
-- with the student's current committee member.
--
-- Run each statement separately (psql or an autocommit connection): PostgreSQL
-- cannot use a new enum value in the same transaction that adds it.

ALTER TYPE application_status_t ADD VALUE IF NOT EXISTS 'closed';


-- 1. Legacy applications with no history at all: record the submission.
INSERT INTO application_status_log
    (application_id, old_status, new_status, changed_by, changed_at)
SELECT a.application_id, NULL, 'applied', NULL, a.applied_at
FROM application a
WHERE NOT EXISTS (
    SELECT 1 FROM application_status_log l
    WHERE l.application_id = a.application_id
);


-- 2. Those applications now have one row: record the status they reached later.
--    (Applications that are still only "applied" need nothing more.)
INSERT INTO application_status_log
    (application_id, old_status, new_status, changed_by, changed_at)
SELECT a.application_id, 'applied', a.status::text, NULL, a.updated_at
FROM application a
WHERE a.status <> 'applied'
  AND (SELECT COUNT(*) FROM application_status_log l
       WHERE l.application_id = a.application_id) = 1
  AND EXISTS (
      SELECT 1 FROM application_status_log l
      WHERE l.application_id = a.application_id
        AND l.old_status IS NULL
        AND l.new_status = 'applied'
        AND l.changed_by IS NULL
  );


-- 3. Applications still open on a removed vacancy are closed, with history.
WITH closing AS (
    SELECT a.application_id, a.status AS old_status
    FROM application a
    JOIN vacancy v ON v.vacancy_id = a.vacancy_id
    WHERE v.deleted_at IS NOT NULL
      AND a.status IN ('applied', 'shortlisted', 'interview', 'offered')
), updated AS (
    UPDATE application a
    SET status = 'closed', updated_at = now()
    FROM closing c
    WHERE a.application_id = c.application_id
    RETURNING a.application_id
)
INSERT INTO application_status_log
    (application_id, old_status, new_status, changed_by, changed_at)
SELECT c.application_id, c.old_status::text, 'closed', NULL, now()
FROM closing c;


-- 4. Interviews booked for those removed vacancies cannot go ahead.
UPDATE interview i
SET interview_status = 'cancelled'
WHERE i.interview_status = 'scheduled'
  AND EXISTS (
      SELECT 1
      FROM application a
      JOIN vacancy v ON v.vacancy_id = a.vacancy_id
      WHERE a.application_id = i.application_id
        AND v.deleted_at IS NOT NULL
  );


-- 5. A placement is supervised by the student's current committee member.
UPDATE placement p
SET committee_id = s.committee_id
FROM offer o
JOIN application a ON a.application_id = o.application_id
JOIN student s ON s.student_id = a.student_id
WHERE p.offer_id = o.offer_id
  AND p.committee_id IS DISTINCT FROM s.committee_id;


-- 6. A pending offer on a closed application can no longer be answered.
UPDATE offer o
SET offer_status = 'expired', responded_at = COALESCE(o.responded_at, now())
FROM application a
WHERE o.application_id = a.application_id
  AND a.status = 'closed'
  AND o.offer_status = 'pending';
