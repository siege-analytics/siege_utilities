# `changelog.d/` — per-PR changelog fragments

Every PR that changes library behaviour adds a small **fragment** file here
instead of editing the single `## [Unreleased]` block in
[`CHANGELOG.md`](../CHANGELOG.md). Because each PR touches a different file,
fragments never conflict with each other, and the release-time restructure
(`[Unreleased]` → `[X.Y.Z]`) no longer hard-conflicts every open PR
(siege-analytics/siege_utilities#1749).

## Fragment convention

One file per change:

```
changelog.d/<id>.<category>.md
```

- `<id>` — the issue or PR number the change belongs to (e.g. `1749`). Any
  `[A-Za-z0-9_-]+` token is accepted, so a short slug works when there is no
  number (e.g. `release-tooling`).
- `<category>` — one of the [Keep a Changelog](https://keepachangelog.com/)
  sections: `added`, `changed`, `deprecated`, `removed`, `fixed`, `security`,
  or the sentinel `none` (see below).
- An optional extra segment disambiguates multiple fragments of the same
  category for the same id: `changelog.d/1749.fixed.cli.md`.

The file body is the Markdown that will appear under the matching `###`
heading. A leading `- ` bullet is added if you omit it, so both of these are
fine:

```
Assemble per-PR changelog fragments at release time (#1749).
```
```
- Assemble per-PR changelog fragments at release time (#1749).
```

### When is a fragment required? (exemption matrix)

The CI guard (`scripts/check_changelog_fragment.py`) requires a fragment only
when the PR adds/modifies a **`.py` file under `siege_utilities/`**. Nothing
else triggers it:

| Your PR changes… | Fragment needed? |
|---|---|
| A `.py` file under `siege_utilities/` (user-facing change) | **Yes** — `<id>.<category>.md` |
| A `.py` file under `siege_utilities/`, but no user-facing effect (pure refactor, internal rename) | **Yes, a `none` fragment** — see below |
| Only tests (`tests/**`) | No — auto-exempt |
| Only docs (`*.md`, `docs/**`) | No — auto-exempt |
| Only CI / packaging / chore (`.github/**`, `scripts/**`, `pyproject.toml`, …) | No — auto-exempt |
| Only data files under `siege_utilities/` (`.sql`, `.json`, `.yaml`) | No — the guard is `.py`-only |

### The `none` escape hatch

A library-code change that genuinely needs no user-facing note satisfies the
guard with a `none` fragment, whose body is a one-line reason:

```
changelog.d/1812.none.md
  Internal-only refactor; no user-facing change.
```

`none` fragments are accepted by the guard but ignored by the assembler, so
they never appear in `CHANGELOG.md`. Delete them with the rest at release.

## Assembly (release time)

The fragments are assembled into `CHANGELOG.md` by
[`scripts/assemble_changelog.py`](../scripts/assemble_changelog.py):

```bash
# Preview the assembled [Unreleased] block without writing anything:
python scripts/assemble_changelog.py --preview

# Validate every fragment filename (what CI runs):
python scripts/assemble_changelog.py --check

# At release: promote fragments into a dated section and delete them:
python scripts/assemble_changelog.py --release X.Y.Z
```

See [RELEASING.md](../RELEASING.md) for where this fits in the release flow.
