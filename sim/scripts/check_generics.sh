#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
#
# The generic checks of rtl/hdc_accel_top.vhd (P4.2.9): every illegal configuration stops the
# simulation at time 0 with its assertion message; a legal one runs.
#
#   sim/scripts/check_generics.sh <work dir> <rtl sources...>
set -uo pipefail
work=$1; shift
mkdir -p "$work" && cd "$work" && rm -f ./*.cf
for f in "$@"; do ghdl -a --std=08 --workdir=. "$f" || exit 1; done
fail=0
check() {   # check <expected message or "ok"> <generics...>
  local want=$1; shift
  out=$(ghdl -e --std=08 --workdir=. "$@" hdc_accel_top 2>&1 &&
        ghdl -r --std=08 --workdir=. "$@" hdc_accel_top --stop-time=1ns 2>&1)
  status=$?
  if [ "$want" = ok ]; then
    if [ $status -ne 0 ]; then echo "FAIL $*: a legal configuration does not run"; echo "$out"; fail=1
    else echo "ok   $*: runs"; fi
  elif [ $status -eq 0 ] || ! grep -q "hdc_accel_top: $want" <<< "$out"; then
    echo "FAIL $*: expected the assertion '$want'"; echo "$out" | tail -3; fail=1
  else
    echo "ok   $*: $want"
  fi
}
check "SIMD must be"         -gSIMD=3
check "SIMD must be"         -gSIMD=64
check "COUNTER_BITS must be" -gCOUNTER_BITS=5
check "COUNTER_BITS must be" -gCOUNTER_BITS=64
check "COUNTER_BITS must be" -gCOUNTER_BITS=2
check ok                     -gSIMD=16 -gCOUNTER_BITS=32 -gADDR_WIDTH=16
check "SPM_NUM must be"      -gSPM_NUM=1
check "SPM_NUM must be"      -gSPM_NUM=33
check "ADDR_WIDTH must be"   -gSIMD=16 -gCOUNTER_BITS=16 -gADDR_WIDTH=9
check "2\*ADDR_WIDTH - log2"  -gSIMD=1 -gCOUNTER_BITS=4 -gADDR_WIDTH=20
check "the AXI4-Lite slave"  -gC_S00_AXI_DATA_WIDTH=64
check "the AXI4-Lite slave"  -gC_S00_AXI_ADDR_WIDTH=7
check ok                     -gSIMD=16 -gCOUNTER_BITS=16 -gADDR_WIDTH=10
check ok                     -gSIMD=1 -gCOUNTER_BITS=4 -gADDR_WIDTH=4
check ok                     -gSIMD=4 -gCOUNTER_BITS=4 -gADDR_WIDTH=20
# P4.3: the nearest illegal neighbours of the v2 matrix (SIMD {4, 8, 16, 32} x CB {4, 8, 16, 32}
# x AW {16, 20}, every configuration of which runs in make matrix-v2) stop on the right
# assertion. The 40-bit bound 2*AW - log2(4*SIMD) <= 37 is pinned on both sides at AW 20 (SIMD 2:
# 37, legal; SIMD 1: 38, illegal); its other boundaries (AW 21 at SIMD 4, AW 22 at SIMD 8 and 16,
# AW 23 at SIMD 32) are not elaborated here: GHDL allocates the 4 banks before the assertion
# runs, about 10 GB per MiB of bank, 20-80 GB there. ADDR_WIDTH one below log2(4*SIMD*CB)
# stops; COUNTER_BITS 32 is accepted since P4.3 (2, 5 and 64 are not).
check ok                     -gSIMD=2 -gCOUNTER_BITS=4 -gADDR_WIDTH=20
check "2\*ADDR_WIDTH - log2"  -gSIMD=1 -gCOUNTER_BITS=16 -gADDR_WIDTH=20
check ok                     -gSIMD=32 -gCOUNTER_BITS=32 -gADDR_WIDTH=16
check ok                     -gSIMD=4 -gCOUNTER_BITS=4 -gADDR_WIDTH=6
check "ADDR_WIDTH must be"   -gSIMD=4 -gCOUNTER_BITS=4 -gADDR_WIDTH=5
check ok                     -gSIMD=32 -gCOUNTER_BITS=16 -gADDR_WIDTH=11
check "ADDR_WIDTH must be"   -gSIMD=32 -gCOUNTER_BITS=16 -gADDR_WIDTH=10
check ok                     -gSIMD=32 -gCOUNTER_BITS=32 -gADDR_WIDTH=12
check "ADDR_WIDTH must be"   -gSIMD=32 -gCOUNTER_BITS=32 -gADDR_WIDTH=11
if [ $fail -ne 0 ]; then echo "generics: FAIL"; exit 1; fi
echo "generics: every illegal configuration stops with its message, the legal ones run"
