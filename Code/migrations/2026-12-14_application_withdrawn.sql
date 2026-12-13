-- A student may withdraw their own application before the employer offers a
-- place. That state is separate from "closed" (the vacancy was removed) and
-- from "rejected" (the employer said no), so the employer can see who ended it.
--
-- Run this statement on its own (psql, or an autocommit connection):
-- PostgreSQL cannot use a new enum value in the same transaction that adds it.
--
-- Additive only: no row, column or table is dropped or renamed.

ALTER TYPE application_status_t ADD VALUE IF NOT EXISTS 'withdrawn';
