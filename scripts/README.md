# Scripts

This directory contains maintenance and validation scripts for `siege_utilities`.

## Supported Scripts

These scripts are part of the expected contributor workflow and are maintained.

### Test execution

- `python scripts/check_test_file_hygiene.py`
  - Enforces tracked test naming/location conventions.
- `python scripts/check_lint_ratchet_phase1.py`
  - Phase 1 lint ratchet (`E722,F601,F403,F405`) on touched Python files.
- `python scripts/check_lint_ratchet.py --phase phase2`
  - Phase 2 lint ratchet (`F401,F841,F541`) on touched Python files.
- `python scripts/check_lint_ratchet.py --phase phase3`
  - Phase 3 lint ratchet (full-module checks when `config/geo/files` domains are touched).
- `python scripts/check_lint_ratchet.py --phase phase4`
  - Phase 4 full-repo ratchet against the committed baseline.

### Release support

- `python scripts/release_manager.py --help`
  - Release orchestration and release checks.

### API contract regression tools

- `python scripts/contracts/generate_public_api_contract.py --output /tmp/contract.json`
  - Generates a public API manifest for a package import surface.
- `python scripts/contracts/compare_public_api_contracts.py --baseline /tmp/base.json --candidate /tmp/candidate.json --release-impact patch --allowlist scripts/contracts/contract_allowlist.json`
  - Compares two manifests and enforces release-impact rules.
  - `--baseline` should come from a released package state (for example `siege-utilities==3.8.0`), and `--candidate` from the current branch output.
  - Use `--release-impact minor` when intentionally adding public symbols and update `scripts/contracts/contract_allowlist.json` in the same PR.
  - Lazily exported names also carry a `static_signature` read from the source, so a changed parameter or default is reported even when a missing extra turns the runtime object into the `(*args, **kwargs)` optional-dependency wrapper (#2087).
  - A name whose signature cannot be observed on a side (a wrapper or unresolved symbol with no static signature) is counted as unverified and fails the check unless listed under `unverified_symbols` in the allow-list.
  - Each manifest records the Python version, platform and installed extras it was generated in; the comparison prints them, and prints every allow-listed change with its before and after signatures.

### Source guards

`.github/workflows/ci.yml` runs every `scripts/check_*.py` guard except the
four local-only tools listed below. Blocking security/correctness guards run in
the `static guards` job (a failure there fails `ci` and blocks a `publish-tag`
release); advisory robustness guards run in the `static guards (advisory)` job,
where each step is `continue-on-error` so a carried red is recorded but never
blocks a release (#2214). The remaining guards run in `test file hygiene`,
`lint ratchet`, `notebook governance + pure execution`, the `test` job
(`check_test_litter.py`) and `api, security and build` / `publish-tag` build
(`check_wheel_contents.py`).

#### Coverage: every `check_*` script and where CI runs it

| Script | CI job | Blocking? |
|---|---|---|
| `check_secret_literals.py` | `static guards` | yes |
| `check_exception_contracts.py` | `static guards` | yes |
| `check_unsafe_deserialization.py` | `static guards` | yes |
| `check_no_stub_docstrings.py` | `static guards` | yes |
| `check_subprocess_safety.py` | `static guards` | yes |
| `check_atomic_writes.py` | `static guards` | yes |
| `check_secure_writes.py` | `static guards` | yes |
| `check_secret_repr.py` | `static guards` | yes |
| `check_credential_urls.py` | `static guards` | yes |
| `check_sql_fstring.py` | `static guards` | yes |
| `check_lazy_imports.py` | `static guards` | yes |
| `check_lazy_categorization.py --list` | `static guards` | yes |
| `check_unbounded_io.py` | `static guards (advisory)` | no (advisory) |
| `check_error_path_coverage.py` | `static guards (advisory)` | no (advisory) |
| `check_hollow_work.py --strict` | `static guards` | yes |
| `check_test_file_hygiene.py` | `test file hygiene` | yes |
| `check_lint_ratchet_phase1.py` | `lint ratchet` | yes |
| `check_lint_ratchet.py` | `lint ratchet` | yes |
| `check_notebook_inventory.py` | `notebook governance + pure execution` | yes |
| `check_notebook_capability_coverage.py` | `notebook governance + pure execution` | yes |
| `check_test_litter.py` | `test` | yes |
| `check_wheel_contents.py` | `api, security and build`, `publish-tag` build | yes |
| `check_broad_except.py` | local-only (see below) | — |
| `check_imports.py` | local-only (see below) | — |
| `check_symbol_test_coverage.py` | local-only (see below) | — |
| `check_social_review_fidelity.py` | local-only (see below) | — |

### Local-only tools

CI does not run these four. Each one duplicates a check CI already runs, is a
report with no failing mode, or has its guarded behaviour exercised by the test
suite — so wiring it into CI would add nothing enforceable (and a can't-fail
advisory step is itself an anti-pattern, #1986).

- `python scripts/check_broad_except.py`
  - Reports broad exception handlers without a reviewed entry. It delegates to
    `check_exception_contracts.py`, which CI runs **hard-blocking** in `static
    guards` using the same rules and allow-list; a broad-handler regression is
    therefore already caught (and blocks) in CI. Running this too would
    duplicate that step. (Exits 1 on findings, 0 clean.)
- `python scripts/check_imports.py`
  - Import diagnostic for `siege_utilities`: prints which modules fail to import
    and why. `main()` has no `sys.exit`, so it **always exits 0** — it cannot
    gate. Import integrity is enforced in CI by `check_lazy_imports` (`static
    guards`), the `core-only` job's import, and the test suite.
- `python scripts/check_symbol_test_coverage.py`
  - Per-symbol test and docstring coverage report (`--markdown`, `--json`,
    `--csv`). **Always exits 0** by design (a report, not a ratchet); wiring it
    would be a can't-fail advisory step.
- `python scripts/check_social_review_fidelity.py`
  - Fidelity oracle comparing the current social modules against PR #1812's
    reviewed baseline. Run with the repository on `PYTHONPATH`. Its guarded
    behaviour runs in CI via `tests/test_social_report_fidelity_oracle.py`
    (`test_unmutated_audit_is_green` executes the real `audit()` against the
    current modules), so the regression it protects against already fails CI.

## Experimental / One-off Scripts

These scripts are useful for diagnostics or ad hoc local work, but are not part of the stable automation surface.

- `scripts/run_overnight_comprehensive.sh`
  - The `battle-test` job runs it, on manual (`workflow_dispatch`) CI runs only.
- `scripts/archive/diagnose_pyspark.py`
- `scripts/archive/verify_bivariate_choropleth.py`
- `scripts/archive/create_notebook.py`
- `scripts/archive/run_tests.py`
- `scripts/archive/verify_round6_hardening.py` through
  `scripts/archive/verify_round9_hardening.py`, and
  `scripts/archive/verify_batch1_1373.py`
  - One-off verifiers for earlier hardening rounds. The evidence transcripts
    under `docs/testing/` record them at their former `scripts/` paths.
- `scripts/archive/check_security.py`
  - Former bandit wrapper, archived as broken. Its baseline file
    `security_baselines/bandit_baseline.json` does not exist. It builds its
    severity flag as `-i` plus a letter (`-il`, `-im`, `-ih`), but `-i` is
    bandit's confidence flag, so `--severity` does not set the severity. It
    discards a bandit report that is not valid JSON and continues with no
    findings. It never checks bandit's exit code, so a bandit error with no
    report passes as a clean scan. The bandit step in the
    `api, security and build` CI job replaces it.

Use experimental scripts manually and verify outputs before relying on them in CI or release workflows.

## Contributing Rules for Scripts

- Keep new scripts narrowly scoped.
- Document whether a script is `Supported` or `Experimental` in this file.
- Avoid adding references to scripts that do not exist in the repository.
