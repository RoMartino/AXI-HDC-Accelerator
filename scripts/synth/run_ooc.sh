#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
#
# Out-of-context synthesis of rtl/ (v2) on the Zybo Z7-20 part (resources and WNS). The v1 RTL
# (hdl/), the P3 baseline of the comparison, is at the tag v1.0.0.
#
#   scripts/synth/run_ooc.sh v2 [SIMD] [CB] [AW] [PERIOD_NS]
#
# Defaults: the Zybo configuration, SIMD 16, CB 16, AW 16, 11.0 ns (90.909 MHz).
# Results: build/synth/<v1|v2>-s<SIMD>-cb<CB>-aw<AW>/summary.tsv and the reports.
set -euo pipefail
repo=$(cd "$(dirname "$0")/../.." && pwd)
rtl=${1:?usage: run_ooc.sh v2 [SIMD] [CB] [AW] [PERIOD_NS]}
simd=${2:-16}; cb=${3:-16}; aw=${4:-16}; period=${5:-11.0}
vivado_dir=${VIVADO_DIR:-$HOME/Programmi/Xilinx/Vivado/2022.1}
# shellcheck disable=SC1091
source "$vivado_dir/settings64.sh"

out="$repo/build/synth/$rtl-s$simd-cb$cb-aw$aw"
mkdir -p "$out"
gens="SIMD=$simd,COUNTER_BITS=$cb,ADDR_WIDTH=$aw,SPM_NUM=4,PERFORMANCE_COUNTER=true"
if [ "$rtl" = v2 ]; then
  top=hdc_accel_top
  files=()
  while read -r f; do
    case "$f" in ''|'#'*) continue ;; esac
    files+=("$repo/rtl/$f")
  done < "$repo/rtl/sources.f"
else
  echo "unknown RTL '$rtl': only v2 (rtl/); v1 (hdl/) is at the tag v1.0.0" >&2; exit 2
fi
cd "$out"
vivado -mode batch -nojournal -log "$out/vivado.log" \
  -source "$repo/scripts/synth/ooc.tcl" -tclargs "$out" "$top" "$period" "$gens" "${files[@]}" \
  > /dev/null
# Which sources: commit and whether the tree had local changes (modified, untracked or ignored
# files in rtl/).
commit=$(git -C "$repo" rev-parse --short HEAD)
if git -C "$repo" diff --quiet HEAD -- rtl && [ -z "$(git -C "$repo" ls-files -o -- rtl)" ]; then
  dirty=no
else
  dirty=yes
fi
{ echo -e "COMMIT\t$commit"; echo -e "LOCAL_CHANGES\t$dirty"; echo -e "RTL\t$rtl"; } >> "$out/summary.tsv"
cat "$out/summary.tsv"
