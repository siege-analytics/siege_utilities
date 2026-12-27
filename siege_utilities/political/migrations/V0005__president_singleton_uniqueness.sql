-- V0005 — align the SQL PRESIDENT rule with the Django singleton
--
-- Background (#1910, follow-up to #1623 / #1755):
--
-- The GeoDjango Seat model enforces `seat_president_singleton` — a partial
-- unique index on `office` keyed WHERE `office = 'PRESIDENT'` — so the ORM
-- admits exactly one PRESIDENT seat whatever its other fields
-- (siege_utilities/geo/django/migrations/0020_seat_uniqueness.py).
--
-- The SQL schema did not agree. `uq_seats_natural_key` (V0002) keys on
-- (office_code, COALESCE(state_code, ''), district_label,
--  COALESCE(senate_class, -1)), so under the SQL schema alone several
-- PRESIDENT rows could coexist as long as they differed by `district_label`
-- or `senate_class`. A consumer loading seats through the SQL migrations got
-- weaker PRESIDENT protection than one going through the ORM.
--
-- This migration closes that gap by adding the matching partial unique index
-- so the SQL schema and the Django model enforce the same single-PRESIDENT
-- rule. It changes nothing about `senate_class`: the natural-key index, the
-- `senate_class IN (1, 2, 3)` bound, and every other seat constraint are left
-- exactly as V0002 defined them.
--
-- NOTE: this index can fail to build on a table that already holds more than
-- one PRESIDENT row. Reconcile duplicate PRESIDENT seats before applying, the
-- same precondition the Django `0020_seat_uniqueness` precheck reports on.

CREATE UNIQUE INDEX uq_seats_president_singleton
    ON political.seats (office_code)
    WHERE office_code = 'PRESIDENT';
