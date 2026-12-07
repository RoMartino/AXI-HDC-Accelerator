#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
#
# Out-of-context synthesis of hdl/ (v1) or rtl/ (v2) on the Zybo Z7-20 part, for the P3
# check "resources and WNS within 5 % of hdl/".
#
#   scripts/synth/run_ooc.sh v1|v2 [SIMD] [CB] [AW] [PERIOD_NS]
#
# Defaults: the Zybo configuration, SIMD 16, CB 16, AW 16, 11.0 ns (90.909 MHz).
# Results: build/synth/<v1|v2>-s<SIMD>-cb<CB>-aw<AW>/summary.tsv and the reports.
set -euo pipefail
repo=$(cd "$(dirname "$0")/../.." && pwd)
rtl=${1:?usage: run_ooc.sh v1|v2 [SIMD] [CB] [AW] [PERIOD_NS]}
simd=${2:-16}; cb=${3:-16}; aw=${4:-16}; period=${5:-11.0}
vivado_dir=${VIVADO_DIR:-$HOME/Programmi/Xilinx/Vivado/2022.1}
# shellcheck disable=SC1091
source "$vivado_dir/settings64.sh"

out="$repo/build/synth/$rtl-s$simd-cb$cb-aw$aw"
mkdir -p "$out"
gens="SIMD=$simd,COUNTER_BITS=$cb,ADDR_WIDTH=$aw,SPM_NUM=4,PERFORMANCE_COUNTER=true"
if [ "$rtl" = v1 ]; then
  top=HDC_HW_Accelerator_v1_0_wrapper
  files=()
  for f in Packages/HDC_PKG.vhd Controllers/mappings.vhd Controllers/axi_regs.vhd \
           Controllers/exec_ctrl.vhd Controllers/exception_ctrl.vhd Controllers/pipeline_ctrl.vhd \
           FUs/binding_unit.vhd FUs/bundling_unit.vhd FUs/clipping_unit.vhd \
           FUs/similarity_unit.vhd FUs/search_unit.vhd HDC_Scratchpad_Memory.vhd \
           HDC_Scratchpad_Memory_Interface.vhd HDC_HW_Accelerator_v1_0_S00_AXI.vhd \
           HDC_HW_Accelerator_v1_0.vhd HDC_HW_Accelerator_v1_0_wrapper.vhd; do
    files+=("$repo/hdl/$f")
  done
elif [ "$rtl" = v2 ]; then
  top=hdc_accel_top
  files=()
  while read -r f; do
    case "$f" in ''|'#'*) continue ;; esac
    files+=("$repo/rtl/$f")
  done < "$repo/rtl/sources.f"
else
  echo "unknown RTL '$rtl' (v1 or v2)" >&2; exit 2
fi
cd "$out"
vivado -mode batch -nojournal -log "$out/vivado.log" \
  -source "$repo/scripts/synth/ooc.tcl" -tclargs "$out" "$top" "$period" "$gens" "${files[@]}" \
  > /dev/null
# Which sources: commit and whether the tree had local changes (modified, untracked or ignored
# files in hdl/ or rtl/).
commit=$(git -C "$repo" rev-parse --short HEAD)
if git -C "$repo" diff --quiet HEAD -- hdl rtl && [ -z "$(git -C "$repo" ls-files -o -- hdl rtl)" ]; then
  dirty=no
else
  dirty=yes
fi
{ echo -e "COMMIT\t$commit"; echo -e "LOCAL_CHANGES\t$dirty"; echo -e "RTL\t$rtl"; } >> "$out/summary.tsv"
cat "$out/summary.tsv"
