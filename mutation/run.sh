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
cosmic-ray exec "$CONFIG" "$session"

echo "[run] report $name"
python mutation/report.py "$session" --label "$name" --json "$OUTDIR/$name.json" | tee "$OUTDIR/$name.md"
echo "[run] done  $name -> $OUTDIR/$name.{md,json}"
