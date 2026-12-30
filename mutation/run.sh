#!/usr/bin/env bash
# Single-session mutation run for one config: init -> (optional sample) ->
# exec -> report. This is the primitive each hardening spoke (#2655 fan-out)
# runs for its module group. For large groups, shard with mutation/shard.sh
# (runs several of these in parallel over disjoint work-item subsets).
#
# Must run from the repo root under the project venv, e.g.:
#   export UV_TOOL_DIR=... UV_CACHE_DIR=... UV_PYTHON_DOWNLOADS=never
#   uv run --no-sync mutation/run.sh CONFIG.toml OUTDIR [SAMPLE_N] [SEED]
#
# cosmic-ray is a pinned dev tool, NOT a project dependency — install once:
#   uv pip install -r mutation/requirements.txt
set -euo pipefail

# venv on PATH (#2673): when run.sh is invoked WITHOUT `uv run` (e.g. a
# flock/orphan-proof direct launch), the config's bare `python -m pytest` would
# hit a missing/system python -> every mutant errors -> bogus all-killed dirty
# baseline. Prepend the project venv so `python` is always the venv interpreter.
[ -x "$PWD/.venv/bin/python" ] && export PATH="$PWD/.venv/bin:$PATH"

# GDAL/GEOS fallback (#2673): the live-PostGIS test lane needs django.contrib.gis
# to ctypes-load libgdal / libgeos_c. If the SYSTEM libs are absent (e.g. a pod
# image/restart without the geospatial system packages — observed 2026-12-29),
# the whole test-command errors ("requires GDAL") and cosmic-ray records a bogus
# all-killed dirty baseline. Point Django at the copies VENDORED in the pip
# wheels (pyogrio/shapely). Only when unset + the system lib is not discoverable.
if [ -z "${GDAL_LIBRARY_PATH:-}" ] && ! ldconfig -p 2>/dev/null | grep -q 'libgdal\.so'; then
  _wg="$(ls .venv/lib/python*/site-packages/pyogrio.libs/libgdal-*.so.* 2>/dev/null | head -1 || true)"
  [ -n "${_wg:-}" ] && export GDAL_LIBRARY_PATH="$PWD/${_wg#./}"
fi
if [ -z "${GEOS_LIBRARY_PATH:-}" ] && ! ldconfig -p 2>/dev/null | grep -q 'libgeos_c\.so'; then
  _wge="$(ls .venv/lib/python*/site-packages/shapely.libs/libgeos_c-*.so.* 2>/dev/null | head -1 || true)"
  [ -n "${_wge:-}" ] && export GEOS_LIBRARY_PATH="$PWD/${_wge#./}"
fi

CONFIG="${1:?usage: run.sh CONFIG.toml OUTDIR [SAMPLE_N] [SEED]}"
OUTDIR="${2:?missing OUTDIR}"
SAMPLE_N="${3:-0}"      # 0 = run every mutant (full module)
SEED="${4:-2656}"

mkdir -p "$OUTDIR"
name="$(basename "${CONFIG%.toml}")"
session="$OUTDIR/$name.sqlite"

echo "[run] init  $name"
rm -f "$session"
cosmic-ray init "$CONFIG" "$session"

if [ "$SAMPLE_N" -gt 0 ]; then
  echo "[run] sample $name -> $SAMPLE_N (seed $SEED)"
  python mutation/sample.py "$session" --n "$SAMPLE_N" --seed "$SEED"
fi

# MANDATORY BASELINE-GREEN GATE (#2675). cosmic-ray treats a non-green UNMUTATED
# baseline (a test that ERRORS on clean source — e.g. needs a DB/network it lacks)
# as every-mutant-KILLED, producing a vacuously ~100% score that certifies the
# OPPOSITE of substance. Run the config's own test-command on unmutated source
# FIRST; abort before exec if it is not green so no spoke can mint a fake score.
echo "[run] baseline $name (verify unmutated test set is GREEN)"
baseline_cmd="$(python - "$CONFIG" <<'PY'
import sys, tomllib
with open(sys.argv[1], "rb") as fh:
    print(tomllib.load(fh)["cosmic-ray"]["test-command"])
PY
)"
echo "[run] baseline cmd: $baseline_cmd"
if ! eval "$baseline_cmd"; then
  echo "[run] ABORT: baseline test set is NOT green on unmutated source for $name." >&2
  echo "       cosmic-ray would mark every mutant KILLED -> a vacuous ~100% score." >&2
  echo "       Prune infra-requiring/erroring tests (DB/network/django) from this" >&2
  echo "       config's test-command (see docs/testing/MUTATION_TESTING.md), or" >&2
  echo "       provide the service, then re-run. Refusing to exec." >&2
  exit 1
fi
echo "[run] baseline GREEN — proceeding to exec"

echo "[run] exec  $name"
# Fleet score serialization (#2673): cosmic-ray scoring is CPU-bound, so
# concurrent spokes give ZERO total speedup AND cause PostGIS-contention
# false-kills. Serialize the exec via a shared filesystem lock — full CPU +
# contention-clean. The subshell scopes the lock to exec only (released on its
# exit), giving fair round-robin across spokes. Census (proven non-DB) has a
# sanctioned dispensation and may run unlocked.
_SCORE_LOCK="${SIEGE_MUT_SCORE_LOCK:-/home/craftagents/.cache/siege-mut-score.lock}"
( exec 9>"$_SCORE_LOCK"; flock 9; cosmic-ray exec "$CONFIG" "$session" )

echo "[run] report $name"
python mutation/report.py "$session" --label "$name" --json "$OUTDIR/$name.json" | tee "$OUTDIR/$name.md"
echo "[run] done  $name -> $OUTDIR/$name.{md,json}"
