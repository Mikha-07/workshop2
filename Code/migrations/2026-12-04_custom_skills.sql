-- 2026-12-04 - a skill a student types that the taxonomy does not have yet.
--
-- Additive only: the skill_category enum gains one value and nothing else
-- changes. A custom skill is stored as a normal skill row so it is shown,
-- counted and scored like every other skill instead of being dropped, and the
-- matching engine keeps reading the same table it always has.

ALTER TYPE skill_category ADD VALUE IF NOT EXISTS 'OTHER';
