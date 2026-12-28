#!/usr/bin/env bash
# Harness-honesty meta-tamper (#2656, requested by Hub 16 / Hub 2): prove the
# mutation engine can actually distinguish a caught mutant from an uncaught one
# BEFORE trusting any mutation score. Same failure class as a CI gate that can
# never go red — if the harness reports KILLED for everything (or SURVIVED for
# everything) regardless of the test, every score it produces is meaningless.
#
# Two controls over the SAME mutants of selftest/target.py, differing only in
# assertion strength:
#   A (test_strong.py)  — pins values -> engine MUST report >=1 KILLED.
#   B (test_vacuous.py) — presence-only asserts -> engine MUST report ALL SURVIVED.
# Exit non-zero (and say why) if either control fails.
#
#   uv run --no-sync bash mutation/selftest/selftest.sh
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
root="$(cd "$here/../.." && pwd)"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
cp "$here/target.py" "$here/test_strong.py" "$here/test_vacuous.py" "$work/"

run_control() {  # $1=test-file  -> echoes "killed survived generated"
  local testfile="$1" tag="$2"
  cat > "$work/cfg.toml" <<CFG
[cosmic-ray]
module-path = "target.py"
timeout = 30.0
excluded-modules = []
test-command = "python -m pytest $testfile -p no:cacheprovider -o addopts= -x -q"
[cosmic-ray.distributor]
name = "local"
CFG
  ( cd "$work" && rm -f "$tag.sqlite" \
      && cosmic-ray init cfg.toml "$tag.sqlite" >/dev/null 2>&1 \
      && cosmic-ray exec cfg.toml "$tag.sqlite" >/dev/null 2>&1 )
  python - "$work/$tag.sqlite" <<'PY'
import sqlite3, sys
c = sqlite3.connect(sys.argv[1])
k = c.execute("SELECT COUNT(*) FROM work_results WHERE test_outcome='KILLED'").fetchone()[0]
s = c.execute("SELECT COUNT(*) FROM work_results WHERE test_outcome='SURVIVED'").fetchone()[0]
g = c.execute("SELECT COUNT(*) FROM work_items").fetchone()[0]
print(k, s, g)
PY
}

read -r KA SA GA < <(run_control test_strong.py A)
read -r KB SB GB < <(run_control test_vacuous.py B)
echo "control A (strong):  killed=$KA survived=$SA generated=$GA"
echo "control B (vacuous): killed=$KB survived=$SB generated=$GB"

rc=0
if [ "$GA" -lt 1 ] || [ "$GB" -lt 1 ]; then
  echo "FAIL: no mutants generated — engine not running"; rc=1
fi
if [ "$KA" -lt 1 ]; then
  echo "FAIL: strong test killed NOTHING — engine cannot report KILLED"; rc=1
fi
if [ "$KB" -ne 0 ]; then
  echo "FAIL: vacuous test killed $KB mutant(s) — engine 'kills' without a real assertion"; rc=1
fi
if [ "$SB" -lt 1 ]; then
  echo "FAIL: vacuous test produced no survivors — engine cannot report SURVIVED"; rc=1
fi
[ "$rc" -eq 0 ] && echo "PASS: harness is honest (strong kills, vacuous survives)."
exit "$rc"
