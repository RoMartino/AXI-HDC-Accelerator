#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
#
# Replay a pin trace (sim/cocotb/hdc_tb/trace.py) on the Vivado simulator (P4.4).
#
#   sim/xsim/run_xsim.sh rtl     <trace> [SIMD] [CB] [AW]   rtl/ compiled by xvhdl --2008
#   sim/xsim/run_xsim.sh netlist <trace> [SIMD] [CB] [AW]   post-synthesis functional netlist
#   sim/xsim/run_xsim.sh ghdl    <trace> [SIMD] [CB] [AW]   the same replay on GHDL (self-check)
#
# Defaults: the Zybo configuration (SIMD 16, CB 16, AW 16). The netlist is synthesised once per
# configuration and commit into build/xsim/netlist-s<SIMD>-cb<CB>-aw<AW>/ (synth_netlist.tcl).
# Exit status 0 only if the replay prints "REPLAY PASS". Log: build/xsim/<mode>-.../replay.log.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/../.." && pwd)
mode=${1:?usage: run_xsim.sh rtl|netlist|ghdl <trace> [SIMD] [CB] [AW]}
trace=$(realpath "${2:?missing trace file}")
simd=${3:-16}; cb=${4:-16}; aw=${5:-16}
cfg="s$simd-cb$cb-aw$aw"
gens="SIMD=$simd,COUNTER_BITS=$cb,ADDR_WIDTH=$aw,SPM_NUM=4,PERFORMANCE_COUNTER=true"
rtl_files=()
while read -r f; do
  case "$f" in ''|'#'*) continue ;; esac
  rtl_files+=("$repo/rtl/$f")
done < "$repo/rtl/sources.f"

work="$repo/build/xsim/$mode-$cfg"
rm -rf "$work"; mkdir -p "$work"; cd "$work"
log="$work/replay.log"

if [ "$mode" = ghdl ]; then
  for f in "${rtl_files[@]}" "$here/hdc_replay_dut_rtl.vhd" "$here/hdc_replay_tb.vhd"; do
    ghdl -a --std=08 --workdir=. "$f"
  done
  ghdl -r --std=08 --workdir=. hdc_replay_tb -gSIMD="$simd" -gCOUNTER_BITS="$cb" \
    -gADDR_WIDTH="$aw" -gTRACE="$trace" --ieee-asserts=disable > "$log" 2>&1 || true
else
  vivado_dir=${VIVADO_DIR:-$HOME/Programmi/Xilinx/Vivado/2022.1}
  # shellcheck disable=SC1091
  source "$vivado_dir/settings64.sh"
  libs=()
  if [ "$mode" = rtl ]; then
    xvhdl --2008 -work work "${rtl_files[@]}" "$here/hdc_replay_dut_rtl.vhd" > compile.log 2>&1 \
      || { tail -30 compile.log; exit 1; }
  elif [ "$mode" = netlist ]; then
    net="$repo/build/xsim/netlist-synth-$cfg"
    if [ ! -f "$net/hdc_accel_top_funcsim.vhd" ]; then
      mkdir -p "$net"
      (cd "$net" && vivado -mode batch -nojournal -log "$net/vivado.log" \
        -source "$here/synth_netlist.tcl" -tclargs "$net" "$gens" "${rtl_files[@]}" > /dev/null)
      git -C "$repo" rev-parse --short HEAD > "$net/commit.txt"
    fi
    xvhdl -work work "$net/hdc_accel_top_funcsim.vhd" > compile.log 2>&1 \
      || { tail -30 compile.log; exit 1; }
    xvhdl --2008 -work work "$here/hdc_replay_dut_netlist.vhd" >> compile.log 2>&1 \
      || { tail -30 compile.log; exit 1; }
    libs=(-L unisim)
  else
    echo "unknown mode '$mode' (rtl, netlist or ghdl)" >&2; exit 2
  fi
  xvhdl --2008 -work work "$here/hdc_replay_tb.vhd" >> compile.log 2>&1 \
    || { tail -30 compile.log; exit 1; }
  xelab -debug off "${libs[@]}" work.hdc_replay_tb -s replay \
    -generic_top "SIMD=$simd" -generic_top "COUNTER_BITS=$cb" -generic_top "ADDR_WIDTH=$aw" \
    -generic_top "TRACE=$trace" > elab.log 2>&1 || { tail -30 elab.log; exit 1; }
  xsim replay -R > "$log" 2>&1 || true
fi
grep -E "REPLAY (PASS|FAIL)|MISMATCH|rror" "$log" | head -25
grep -q "REPLAY PASS" "$log"
