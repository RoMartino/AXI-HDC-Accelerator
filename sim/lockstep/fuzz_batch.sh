#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
#
# A batch of lockstep fuzzer runs: every seed on every configuration, one run at a time (or
# JOBS in parallel), each in its own build directory; then the JUnit results and the coverage
# of the whole batch are checked (sim/scripts/check_results.py, sim/scripts/fuzz_coverage.py).
#
#   sim/lockstep/fuzz_batch.sh [FIRST_SEED] [LAST_SEED]
#
# Environment: CONFIGS (default "s4_cb4_aw16 s16_cb16_aw16"), ACTIONS (2000), JOBS (1),
# OUT (build/sim-fuzzbatch). Every fifth seed runs with PERFORMANCE_COUNTER=false.
set -uo pipefail
repo=$(cd "$(dirname "$0")/../.." && pwd)
first=${1:-1}; last=${2:-50}
configs=${CONFIGS:-"s4_cb4_aw16 s16_cb16_aw16"}
actions=${ACTIONS:-2000}
jobs=${JOBS:-1}
out=${OUT:-$repo/build/sim-fuzzbatch}
mkdir -p "$out"
# shellcheck disable=SC1090
source ~/opt/hdl-tools.env

list=()
for seed in $(seq "$first" "$last"); do
  for cfg in $configs; do
    list+=("$seed $cfg")
  done
done

run_one() {
  local seed=$1 cfg=$2 simd cb aw perf
  simd=${cfg#s}; simd=${simd%%_*}
  cb=${cfg#*_cb}; cb=${cb%%_*}
  aw=${cfg##*_aw}
  perf=true
  if [ $((seed % 5)) -eq 0 ]; then perf=false; fi
  make -C "$repo/sim" --no-print-directory fuzz SIMD="$simd" CB="$cb" AW="$aw" PERF="$perf" \
    SEED="$seed" FUZZ_ACTIONS="$actions" BUILD="$out/seed$seed" 2>&1 | grep -E "^(PASS|FAIL)"
}
export -f run_one
export repo out actions

# shellcheck disable=SC2016  # $0 $1 are expanded by the inner bash
printf '%s\n' "${list[@]}" | xargs -P "$jobs" -L 1 bash -c 'run_one $0 $1'

echo "--- results"
python3 "$repo/sim/scripts/check_results.py" --summary "$out"/seed*/results/*.xml | tail -1
python3 "$repo/sim/scripts/check_results.py" "$out"/seed*/results/*.xml > /dev/null; rc1=$?
echo "--- coverage"
python3 "$repo/sim/scripts/fuzz_coverage.py" "$out"; rc2=$?
halts=$(grep -h -o '"halt cycles (v1)": [0-9]*' "$out"/seed*/coverage/*.json | awk '{s += $NF; if ($NF == 0) z++} END {print s, z + 0}')
echo "halt cycles in the batch: ${halts% *} (runs without halt: ${halts#* })"
if [ $rc1 -ne 0 ] || [ $rc2 -ne 0 ]; then echo "fuzz batch: FAIL"; exit 1; fi
echo "fuzz batch: PASS"
