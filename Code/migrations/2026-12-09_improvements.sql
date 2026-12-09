-- 2026-12-09 - Employer offers, multiple programmes, city/postcode, weeks.
--
-- Additive only. Nothing is dropped, renamed or deleted, so every existing
-- vacancy, offer, application and student record keeps working:
--
-- 1. vacancy.offer_limit - how many offers may be out at once. NULL means
--    "the same as the number of positions" (vacancy.quota), which is what
--    every vacancy meant before this migration. The application enforces the
--    upper bound (three times the positions); the column only stores it.
--
-- 2. offer_status_t gains 'withdrawn' so an employer can take back a pending
--    offer and free that position for another applicant. Existing rows are
--    untouched.
--
-- 3. vacancy_programme - the programmes one vacancy accepts. A vacancy with
--    no row here keeps the single vacancy.programme behaviour, so the
--    back-fill below only copies what is already there.
--
-- 4. vacancy.city and vacancy.postcode - where the internship is. The state
--    stays in vacancy.location. The postcode must be five digits when set.
--
-- 5. vacancy.duration_weeks - the same duration measured in weeks. The old
--    duration_months column is kept and back-filled, so nothing that reads it
--    breaks. A month is taken as 4.345 weeks (365.25 / 12 / 7).
--
-- 6. li_preference.pref_duration_weeks - the student's preferred duration on
--    the same scale, so the preference fit compares like with like.
--
-- 7. notification.dedupe_key - lets a status change send its message once,
--    even when two requests race. NULL keeps every existing notification.

ALTER TYPE offer_status_t ADD VALUE IF NOT EXISTS 'withdrawn';

ALTER TABLE vacancy
    ADD COLUMN IF NOT EXISTS offer_limit INTEGER;

ALTER TABLE vacancy
    ADD COLUMN IF NOT EXISTS city VARCHAR(80);

ALTER TABLE vacancy
    ADD COLUMN IF NOT EXISTS postcode VARCHAR(5);

ALTER TABLE vacancy
    ADD COLUMN IF NOT EXISTS duration_weeks INTEGER;

ALTER TABLE li_preference
    ADD COLUMN IF NOT EXISTS pref_duration_weeks INTEGER;

ALTER TABLE notification
    ADD COLUMN IF NOT EXISTS dedupe_key VARCHAR(160);


DO $$
BEGIN
    ALTER TABLE vacancy
        ADD CONSTRAINT vacancy_offer_limit_range
        CHECK (offer_limit IS NULL OR (offer_limit >= 1 AND offer_limit <= 300));
EXCEPTION
    WHEN duplicate_object THEN NULL;
END $$;

DO $$
BEGIN
    ALTER TABLE vacancy
        ADD CONSTRAINT vacancy_postcode_format
        CHECK (postcode IS NULL OR postcode ~ '^[0-9]{5}$');
EXCEPTION
    WHEN duplicate_object THEN NULL;
END $$;

DO $$
BEGIN
    ALTER TABLE vacancy
        ADD CONSTRAINT vacancy_duration_weeks_range
        CHECK (duration_weeks IS NULL OR (duration_weeks >= 1 AND duration_weeks <= 260));
EXCEPTION
    WHEN duplicate_object THEN NULL;
END $$;

-- The same duration, in weeks. Only rows that have months and no weeks are
-- touched, so re-running this changes nothing.
UPDATE vacancy
SET duration_weeks = GREATEST(1, ROUND(duration_months * 4.345))
WHERE duration_weeks IS NULL
  AND duration_months IS NOT NULL;

UPDATE li_preference
SET pref_duration_weeks = GREATEST(1, ROUND(pref_duration_months * 4.345))
WHERE pref_duration_weeks IS NULL
  AND pref_duration_months IS NOT NULL;


CREATE TABLE IF NOT EXISTS vacancy_programme (
    vacancy_id INTEGER NOT NULL REFERENCES vacancy(vacancy_id) ON DELETE CASCADE,
    programme  VARCHAR(50) NOT NULL,
    PRIMARY KEY (vacancy_id, programme)
);

INSERT INTO vacancy_programme (vacancy_id, programme)
SELECT vacancy_id, programme
FROM vacancy
WHERE programme IS NOT NULL
  AND btrim(programme) <> ''
ON CONFLICT DO NOTHING;

CREATE INDEX IF NOT EXISTS ix_vacancy_programme_programme
    ON vacancy_programme (programme);

CREATE INDEX IF NOT EXISTS ix_vacancy_city_postcode
    ON vacancy (lower(city), postcode)
    WHERE deleted_at IS NULL;

-- One message per user per key. A notification without a key (an older row or
-- an ad-hoc message) is not covered, so nothing existing is rejected.
CREATE UNIQUE INDEX IF NOT EXISTS ux_notification_dedupe
    ON notification (user_id, dedupe_key)
    WHERE dedupe_key IS NOT NULL;

-- Offers are counted per vacancy on every applicant page.
CREATE INDEX IF NOT EXISTS ix_offer_application
    ON offer (application_id);
