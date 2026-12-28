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

echo "[run] exec  $name"
cosmic-ray exec "$CONFIG" "$session"

echo "[run] report $name"
python mutation/report.py "$session" --label "$name" --json "$OUTDIR/$name.json" | tee "$OUTDIR/$name.md"
echo "[run] done  $name -> $OUTDIR/$name.{md,json}"
