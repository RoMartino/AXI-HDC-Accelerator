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
check() {   # check <expected message, "ok" or "fails"> <generics...>
  local want=$1; shift
  out=$(ghdl -e --std=08 --workdir=. "$@" hdc_accel_top 2>&1 &&
        ghdl -r --std=08 --workdir=. "$@" hdc_accel_top --stop-time=1ns 2>&1)
  status=$?
  if [ "$want" = ok ]; then
    if [ $status -ne 0 ]; then echo "FAIL $*: a legal configuration does not run"; echo "$out"; fail=1
    else echo "ok   $*: runs"; fi
  elif [ "$want" = fails ]; then   # stopped earlier by a width mismatch: any error will do
    if [ $status -eq 0 ]; then echo "FAIL $*: elaborates"; fail=1; else echo "ok   $*: fails"; fi
  elif [ $status -eq 0 ] || ! grep -q "hdc_accel_top: $want" <<< "$out"; then
    echo "FAIL $*: expected the assertion '$want'"; echo "$out" | tail -3; fail=1
  else
    echo "ok   $*: $want"
  fi
}
check "SIMD must be"         -gSIMD=3
check "SIMD must be"         -gSIMD=64
check "COUNTER_BITS must be" -gCOUNTER_BITS=5
check "COUNTER_BITS must be" -gCOUNTER_BITS=32
check "SPM_NUM must be"      -gSPM_NUM=1
check "SPM_NUM must be"      -gSPM_NUM=33
check "ADDR_WIDTH must be"   -gSIMD=16 -gCOUNTER_BITS=16 -gADDR_WIDTH=9
check "2\*ADDR_WIDTH - log2"  -gSIMD=1 -gCOUNTER_BITS=4 -gADDR_WIDTH=20
check fails                  -gC_S00_AXI_DATA_WIDTH=64
check fails                  -gC_S00_AXI_ADDR_WIDTH=7
check ok                     -gSIMD=16 -gCOUNTER_BITS=16 -gADDR_WIDTH=10
check ok                     -gSIMD=1 -gCOUNTER_BITS=4 -gADDR_WIDTH=4
check ok                     -gSIMD=4 -gCOUNTER_BITS=4 -gADDR_WIDTH=20
if [ $fail -ne 0 ]; then echo "generics: FAIL"; exit 1; fi
echo "generics: every illegal configuration stops with its message, the legal ones run"
