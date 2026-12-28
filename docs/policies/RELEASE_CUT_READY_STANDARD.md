# Release Cut-Ready Standard

Ratified 2026-12-28 (Dheeraj). This defines when a `siege_utilities` release is
**CUT-READY** — eligible for the tag. It exists because "cut-ready" had drifted
to mean "PRs merged and CI green." **Green CI and issues-to-zero are necessary
but NOT sufficient.** A green suite full of pro-forma tests certifies nothing.

## A release is CUT-READY only when ALL of the following hold

1. **Issues-to-zero.** No open cut-blocker issue remains for the milestone.
   Every still-open issue is either an explicit labeled defer
   (`post-9.0` / `BREAKING-next-major` / `blocked:env`) or `<x>.<y>.z-immediate-follow`,
   each with a reason recorded on the issue.

2. **Hostile architecture review complete**, and every refactor it discovered is
   dispositioned (fixed, or deferred with a reason).

3. **Unit tests audited for substance, not pro-forma.** Every change is
   tamper-verified — break the guarded behaviour, watch the test go RED, restore —
   *and* the suite has had a risk-tiered vacuity sweep for the known hollow shapes
   (presence-only assertions, self-matching greps, tests that stay green on broken
   code). Findings are fixed, and a ratchet/guard is added where feasible so the
   vacuity cannot regress.

4. **End-to-end coverage.** E2E tests and notebooks demonstrate a broad,
   representative sample of the library's functionality exercised in **real
   workflows**, with **asserted outcomes**, executing green under CI — not merely
   parsing or importing cleanly. Every major subsystem is reachable end-to-end in
   at least one asserted rig.

5. **Docs current.** The Sphinx / `docs/source` pass reflects **all** changes in
   the release, including every BREAKING entry and all new public surface. The
   migration guide is complete. Docs build clean (no new actionable warnings).

6. **README and wiki current.** `README.md` is refreshed for the release. The
   GitHub wiki is current, or is a deliberate thin pointer to `docs/` as the
   source of truth (do not scatter the source of truth across both).

7. **CI green on the pinned toolchain**, `develop` green, and `CHANGELOG.md`
   complete with all BREAKING notes.

8. **Tag authority.** The release coordinator drives the work to cut-ready and
   **flags** it. The tag itself is reserved for Dheeraj / Steve. The coordinator
   never self-tags: "cut-ready" is the coordinator's deliverable; the tag is theirs.

## How to use this

Before flagging any release cut-ready, verify all eight explicitly and **state
what was not exercised as carefully as what was**. If any bar is only partially
met (for example docs at a "floor", or E2E at a "foundation"), say so plainly and
do **not** call it cut-ready. Partial is not cut-ready.

See also `CHANGE_CLASSIFICATION_AND_RELEASE_POLICY.md` and `PR_REVIEW_RUBRIC.md`.
