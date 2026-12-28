# Contributing to Siege Utilities

## Quick Start (Fork → Clone → Install → Test)

### 1. Fork and Clone

```bash
# Fork on GitHub, then:
git clone https://github.com/<your-user>/siege_utilities.git
cd siege_utilities
git remote add upstream https://github.com/siege-analytics/siege_utilities.git
```

### 2. Set Up Your Python Environment

Siege Utilities requires **Python 3.11+**. We recommend using `pyenv` to manage Python versions.

```bash
# Install Python 3.11 (if not already installed)
pyenv install 3.11.11

# Create a virtual environment
python3.11 -m venv .venv
source .venv/bin/activate

# Verify
python --version  # Should show 3.11.x
```

### 3. Install the Package Locally

```bash
# Core + dev tools (minimal — enough to run tests)
pip install -e ".[dev]"

# Full install (all extras — geo, analytics, reporting, etc.)
# No system GDAL needed; [all] does not pull the native osgeo bindings.
pip install -e ".[all,dev]"

# Geospatial work — [geo] is pure-Python (bundled-GDAL wheels), no system GDAL.
pip install -e ".[geo,dev]"

# Native OSGeo bindings (only if you import `osgeo` directly) — needs system
# GDAL, pinned to the wheel version (the path CI exercises):
# macOS: brew install gdal | Ubuntu: sudo apt-get install gdal-bin libgdal-dev libgeos-dev libproj-dev
pip install -e ".[geo,dev]" && pip install "gdal==$(gdal-config --version)"
```

The `-e` flag installs in **editable mode** — your code changes take effect immediately without reinstalling.

### 4. Run the Tests

```bash
# Full test suite
python -m pytest tests/ -v

# Quick smoke test (no network, no GDAL)
python -m pytest tests/ -m smoke -v --no-cov

# Core-only tests (no heavy dependencies)
python -m pytest tests/test_backward_compat.py tests/test_pydantic_v1_compat.py tests/test_sql_safety.py -v --no-cov

# By marker
python -m pytest tests/ -m core          # Core modules only
python -m pytest tests/ -m geo           # Geospatial tests
python -m pytest tests/ -m "not requires_gdal"  # Skip GDAL-dependent tests

# With coverage
python -m pytest tests/ -v --cov=siege_utilities --cov-report=term-missing
```

#### macOS: GDAL + pyarrow `file`-scheme collision (local dev only)

On macOS with a Homebrew GDAL, importing `django.contrib.gis.gdal` (which
loads the system libgdal) and then calling a pyarrow writer such as
`DataFrame.to_parquet` after `django.setup()` can raise:

```
pyarrow.lib.ArrowKeyError: Could not register filesystem with scheme 'file': already registered
```

Homebrew's GDAL and pyarrow both register a `file` filesystem handler in the
same process, and the second registration fails. **This is a local-dev
binary-linkage pathology only** — it does not affect CI or production. Linux
CI runs the same code path green: the 3.11–3.14 matrix exercises the census
parquet-cache tests on manylinux wheels that do not collide. No library code
change is warranted (#1367).

Workarounds for local runs that hit it:

```bash
# Run the affected tests without the plugin that triggers the early GDAL import,
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python -m pytest tests/ -m "not requires_gdal"
# or use a non-GDAL local env (skip the [geodjango]/[gdal] extras) for parquet work.
```

See `docs/source/installation_troubleshooting.rst` for the full entry.

### 5. Using UV (Alternative)

If you prefer [UV](https://docs.astral.sh/uv/) for faster dependency resolution:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
uv sync --extra all --extra dev
uv run pytest tests/ -v
```

#### Lockfile (`uv.lock`) — relock on any dependency change (#1848)

`uv.lock` is committed for reproducible resolution, and CI installs with
`uv sync --locked`. **Any change to `pyproject.toml` dependencies/extras must be
followed by a relock, or every `--locked` sync leg in CI goes red**
("The lockfile at `uv.lock` needs to be updated"):

```bash
uv lock          # regenerate uv.lock after editing dependencies
```

Use the **CI-pinned uv version (0.14.0)** to regenerate — a lock written by a
different uv version can red CI's `--locked` even when your deps are correct.
The GDAL CI legs are the one exception: they pin `gdal` to the runner's
`libgdal` at runtime, which invalidates the lock by design, so those legs
fresh-resolve (no `--locked`); do not add `--locked` to a `--extra gdal` leg.

## Development Workflow

### Branch Strategy (Gitflow)

We use **gitflow**: `develop` is the integration branch, `main` is release-only.

```bash
# Start from develop
git checkout develop
git pull upstream develop

# Create your feature branch
git checkout -b feature/my-change

# ... make changes, commit ...

# Push to your fork
git push origin feature/my-change
```

### Pre-PR Validation

Run these before opening a pull request:

```bash
# 1. Tests pass
python -m pytest tests/ -v --no-cov

# 2. Test file hygiene (naming/location conventions)
python scripts/check_test_file_hygiene.py

# 3. Lint — phase 1 (runtime-safety errors)
flake8 siege_utilities --count --select=E9,F63,F7,F82 --show-source --statistics

# 4. Lint — phases 2-4 (hygiene + module ratchet + full-repo fingerprint)
#    Local aggregate equivalent; CI runs phase2, phase3, phase4 as separate
#    steps with explicit --base-sha/--head-sha. Skipping this is the most
#    common reason a PR passes locally but fails CI lint.
python scripts/check_lint_ratchet.py --phase all

# 5. API contract check (if you changed public API)
python -m venv /tmp/.venv_baseline
/tmp/.venv_baseline/bin/pip install siege-utilities==3.8.0
/tmp/.venv_baseline/bin/python scripts/contracts/generate_public_api_contract.py \
  --output /tmp/contract_baseline.json

python scripts/contracts/generate_public_api_contract.py \
  --output /tmp/contract_candidate.json

# Infer the impact level automatically
IMPACT=$(python scripts/release_manager.py --infer-impact --baseline-version 3.8.0)
python scripts/contracts/compare_public_api_contracts.py \
  --baseline /tmp/contract_baseline.json \
  --candidate /tmp/contract_candidate.json \
  --release-impact "$IMPACT" \
  --allowlist scripts/contracts/contract_allowlist.json

# 6. Changelog fragment (if you changed siege_utilities/** — see below)
python scripts/assemble_changelog.py --check     # fragment filenames valid
python scripts/assemble_changelog.py --preview    # see the assembled block
```

### Changelog fragments (`changelog.d/`)

Do **not** edit the `## [Unreleased]` block in `CHANGELOG.md` directly. Every
PR that changes `siege_utilities/**` adds a small fragment file under
[`changelog.d/`](changelog.d/README.md) instead:

```
changelog.d/<id>.<category>.md
```

`<id>` is the issue/PR number (or a short slug); `<category>` is one of
`added`, `changed`, `deprecated`, `removed`, `fixed`, `security`. The file body
is the Markdown bullet(s) for your change. Because each PR touches a distinct
file, fragments never conflict across concurrent PRs, and the release-time
restructure no longer hard-conflicts every open PR (#1749).

A source change that genuinely needs no user-facing note adds a `none`
fragment (`changelog.d/<id>.none.md`) with a one-line reason; the assembler
ignores it. CI (`static guards`) rejects a `siege_utilities/**` PR that adds
no fragment, and rejects malformed fragment filenames. At release time
`scripts/assemble_changelog.py --release X.Y.Z` folds the fragments into a
dated section of `CHANGELOG.md` and deletes them (see
[RELEASING.md](RELEASING.md)).

### Notebooks

Notebooks in `notebooks/` demonstrate real-world usage. If your change affects user-facing workflows or APIs, update the impacted notebooks.

```bash
# Validate notebook output policy
python -m pytest -q --no-cov tests/test_notebooks_output_policy.py

# Run notebook inventory and local path-leak checks
python3 scripts/check_notebook_inventory.py --check

# Run a specific current notebook headlessly (requires papermill)
pip install papermill
papermill notebooks/reports/03_polling_survey_analysis.ipynb /tmp/reports03_output.ipynb --execution-timeout 300
```

## CI Pipeline

Every push, PR and merge-queue entry runs the CI pipeline (`.github/workflows/ci.yml`):

| Job | What it checks |
|-----|----------------|
| **test** | Full test suite on Python 3.11, 3.12, 3.13 and 3.14 (3.14 is continue-on-error); on 3.11 it then re-runs the Pydantic v1 compatibility tests with pydantic 1.x installed |
| **test-core** | Core-only install (no heavy deps) |
| **test-geo-no-gdal** | Test suite without GDAL system libraries, including the smoke and Databricks tests |
| **test-postgis** | Database tests against live PostGIS |
| **lint-ratchet** | Lint quality gate, phases 1-4 (violations can only go down) |
| **api-security-build** | Public API contract vs. the last release; pip-audit of the resolved dependencies; bandit (fails on any high-severity finding without a line-level `# nosec`, see #1754); package build, twine check and wheel contents |
| **static-guards** | Single-script source guards (credential literals and URLs, exception contracts, subprocess safety, atomic and secure writes, ...); the error-path coverage report is advisory |
| **test-file-hygiene** | Test naming and location conventions |
| **notebook-governance** | Notebook inventory and pure-notebook execution |
| **makemigrations-check** | Django models in `siege_geo` match their migrations |
| **griffe-api-diff** | Advisory symbol-level API diff against the base branch; never fails |
| **battle-test** | Manual runs only (`workflow_dispatch`): reruns the 3.11 suite with a slowest-tests report and coverage artifacts |

Only the checks the `develop` ruleset marks as required block the merge queue: `test file hygiene`, `core-only (no heavy deps)`, `geo without GDAL`, `test (3.11)`, `test (3.12)`, `test-postgis`, `lint ratchet` and `api, security and build`. A failure in any other job, except the advisory ones and the 3.14 entries, still fails the workflow run, and maintainers check every such job before merging, not only the eight required ones.

**Tiered `pull_request` CI (#1849).** To stop concurrent PR pushes from starving the `develop` merge queue (each run holds ~20 jobs against the org's ~20-job cap, so one run executes at a time), the non-required compat/advisory lanes — `static guards (advisory)`, `pandas floor (2.0.x)`, `msal floor (1.27.x)`, `parsons connector tests` and `griffe api-diff` — are **skipped on `pull_request`** (`if: github.event_name != 'pull_request'`) and run on `merge_group`, `push` (develop/main/release/hotfix) and the `publish-tag` release build instead. They therefore still gate before anything lands on `develop`/`main` (a failure there ejects the merge-queue entry, never produces a bad merge) and the release build runs the full suite. All eight required contexts plus `static guards`, `makemigrations-check` and the full `test`/`notebook-governance` Python matrices still run on every `pull_request`, so PR-time multi-version signal is unchanged. This is the conservative tier; the matrices can be trimmed too if the cap still saturates (reversible).

In `ci.yml` the build steps do not depend on the test jobs, and `ci.yml` never uploads. Publishing happens only in `publish-tag.yml` on a `v*` tag, after the whole of `ci.yml` passes on the tagged commit. Manual uploads to PyPI are prohibited; see [RELEASING.md](RELEASING.md).

### API Contract Policy

The contract regression check enforces semver compatibility:

- **Patch** releases: no new symbols, no signature changes, no removals
- **Minor** releases: new symbols OK, no signature changes or removals (unless allowlisted)
- **Major** releases: anything goes (removals require allowlist entry)

The impact level is **inferred automatically** from the version delta between the baseline and the candidate. If your PR adds public API symbols, classify it as `minor` and update `scripts/contracts/contract_allowlist.json` in the same PR.

The contract also covers the public surface of each **tracked subpackage** that re-exports names through its own lazy registry (currently `siege_utilities.geo`). Those names are compared under `<subpackage>:<name>` keys (e.g. `geo:CrosswalkUnavailable`), so adding a public name to `siege_utilities.geo.__all__` counts as an addition exactly like a top-level one — classify it `minor` and, if you need an allow-list entry, key it by the `geo:<name>` name. See `scripts/contracts/README.md`.

Signatures are compared both at runtime and from the source of lazily exported names, so a change behind a missing optional dependency is still reported. A name whose signature cannot be observed at all fails the check unless it is listed under `unverified_symbols`. Allow-listed changes pass but are printed in the job output with their before and after signatures, and each side's Python version and installed extras are printed too (#2087).

Because lazily exported names are now compared from their source, a PR that changes the parameters or defaults of such a name fails the check even when CI has none of that name's extras installed. Before such a PR merges, list each changed name under `signature_changes` in `scripts/contracts/contract_allowlist.json` and show its before and after signatures in the PR body. To see what CI will report, generate both contracts in a venv without extras (baseline `pip install siege-utilities==<latest PyPI release>`, candidate `pip install -e .`) and run the comparison, as above.

The comparison also lists allow-list entries that match no change against the current baseline, in a warning ("WARNING: N allow-list entries matched no change") that does not fail the check. Add only entries your change needs. Re-prune the allow-list in each release PR to the entries the new baseline still needs; the warning lists the ones to remove (see RELEASING.md).

`signature_changes` and `kind_changes` entries are **pinned and expiring** (#2107): each is an object recording the exact `baseline` release and the `before`/`after` values it permits, e.g. `{"name": "create_bar_chart", "baseline": "6.0.0", "before": {"runtime": "...", "static": "..."}, "after": {...}}`. An entry exempts its name only against that baseline and only for that exact change — a *different* later change to the same name is reported as unallowlisted and fails. An entry written for any other baseline is reported as **expired** and no longer applies, so entries drop out automatically at the next release even if the re-prune is missed. You never write these by hand: generate them from a comparison run with `--emit-pinned` and paste the output:

```bash
python scripts/contracts/compare_public_api_contracts.py \
  --baseline baseline_contract.json --candidate candidate_contract.json \
  --release-impact major --emit-pinned
```

A plain string entry is still accepted (name-only, back-compat) but is reported as a legacy unpinned entry; convert it with `--emit-pinned`.

### Lint Ratchet

The lint ratchet is a one-way quality gate — the total violation count can only go **down**, never up. If you touch a file, clean up any existing lint violations in that file before submitting.

See [docs/policies/LINT_POLICY.md](docs/policies/LINT_POLICY.md) for root-cause analysis of common CI lint failures, baseline update procedures, and the full rule reference.

The ratchet enforces `F401` (unused imports) among its rules, so a PR can pass a
narrow local `flake8 --select=E9,F63,F7,F82` subset yet red on `lint ratchet` in CI.
Run the full pre-PR lint commands above rather than a hand-picked subset.

### A stale merge conflict silently suppresses CI

If a PR branch drifts to `mergeable: CONFLICTING` (its base advanced — commonly
`scripts/exception_contracts_allowlist.json`; `CHANGELOG.md` is no longer a source
of this since per-PR fragments replaced the shared `[Unreleased]` block, #1749),
GitHub Actions **stops creating CI runs for new pushes to that branch**: the run never
registers and `gh pr checks` shows only the external checks. Pushing empty commits or
closing/reopening the PR does not help while it stays conflicting. Clear it by merging the
base back in and resolving the conflict:

```bash
git fetch origin && git merge origin/develop   # resolve CHANGELOG/allowlist as a UNION, then push
```

Resolving the conflict both unblocks the PR and lets the next push trigger CI again.
Before blaming runner-pool lag for a missing run, check `gh pr view <n> --json mergeable` first.

## Pull Request Guidelines

1. Branch from `develop`, not `main`
2. Include tests for new functionality
3. Run the pre-PR validation commands above
4. Keep PRs focused — one logical change per PR
5. Update notebooks and documentation if you changed user-facing behavior
6. If you add public API symbols, update the contract allowlist
7. Add a `changelog.d/` fragment if you changed `siege_utilities/**` (see above)

## Project Structure

```
siege_utilities/
├── config/              # Census registry, Hydra/Pydantic configs, client management
├── geo/                 # Census API, GEOID utils, geocoding, spatial ops
│   ├── census_files/    # PL 94-171, TIGER/Line downloaders
│   └── django/          # GeoDjango models, services, management commands
├── distributed/         # Spark, HDFS, Databricks utilities
├── reporting/           # PDF, PowerPoint, choropleth, GA reports
├── analytics/           # GA4, Google Workspace, Snowflake connectors
├── data/                # Data sources (Redistricting Data Hub, NLRB, etc.)
├── files/               # File operations, hashing, remote downloads
├── core/                # Logging, string utilities
├── testing/             # Test environment helpers
└── development/         # Architecture analysis, package management

scripts/
├── release_manager.py   # Release workflow (version bump, build, publish)
├── contracts/           # API contract generation and comparison
└── check_*.py           # Lint and hygiene validation scripts

tests/                   # 3058+ tests across all modules
notebooks/               # 41 notebooks: 29 live, 12 archived; all 29 live notebooks governed/canonical after #1227/#1225/#1226
docs/                    # Sphinx documentation + policy docs
```

## Policy Documents

- [`docs/policies/CODING_STYLE.md`](docs/policies/CODING_STYLE.md)
- [`docs/policies/PR_REVIEW_RUBRIC.md`](docs/policies/PR_REVIEW_RUBRIC.md)
- [`docs/policies/CHANGE_CLASSIFICATION_AND_RELEASE_POLICY.md`](docs/policies/CHANGE_CLASSIFICATION_AND_RELEASE_POLICY.md)
- [`docs/policies/CONTRIBUTOR_GOVERNANCE.md`](docs/policies/CONTRIBUTOR_GOVERNANCE.md)

## License

`siege_utilities` is licensed under the [Apache License, Version 2.0](LICENSE).
Contributions are accepted on the same terms (inbound = outbound): by
submitting a contribution, you license it under Apache-2.0, as described in
section 5 of the license. See [`docs/LICENSE_MODEL.md`](docs/LICENSE_MODEL.md)
for the license history.
