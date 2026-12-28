-- V0006 — tie seat senate_class to U.S. Senate seats
--
-- Background (#1910, follow-up to #1623 / #1755):
--
-- The GeoDjango Seat model now enforces `seat_senate_class_matches_office`
-- (siege_utilities/geo/django/migrations/0024_seat_senate_class_matches_office.py):
-- every US_SENATE seat carries a class in 1..3, and no other office carries a
-- class at all.
--
-- V0002 bounded senate_class to `IS NULL OR IN (1, 2, 3)` but did not tie it
-- to the office, so under the SQL schema alone a US_SENATE row could be
-- classless (coexisting with classed US_SENATE rows for the same natural key)
-- and a non-Senate office could carry a spurious class. A consumer loading
-- seats through the SQL migrations got weaker protection than one going
-- through the ORM.
--
-- This migration adds the matching table CHECK so the SQL schema and the
-- Django model enforce the same rule. The V0002 bound CHECK and every other
-- seat constraint are left exactly as defined.
--
-- NOTE: this constraint can fail to add on a table that already holds a
-- classless US_SENATE row or a non-Senate row with a senate_class. Reconcile
-- those seats before applying — the same precondition the Django
-- `0024_seat_senate_class_matches_office` precheck reports on.

-- The `senate_class IS NOT NULL` guard matters: a bare
-- `senate_class IN (1, 2, 3)` is NULL for a classless US_SENATE row, and a
-- CHECK passes on NULL — the row would slip through. The guard forces the
-- first branch to FALSE (not NULL) so the constraint rejects it.
ALTER TABLE political.seats
    ADD CONSTRAINT seat_senate_class_matches_office
    CHECK (
        (office_code = 'US_SENATE' AND senate_class IS NOT NULL AND senate_class IN (1, 2, 3))
        OR (office_code <> 'US_SENATE' AND senate_class IS NULL)
    );
