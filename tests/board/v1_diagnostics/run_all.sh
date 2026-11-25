#!/bin/bash
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
#
# Runs every V1 diagnostic on the board and collects one JSON line per test.
# Runs ON THE BOARD as root (the diagnostics map /dev/mem). The rootfs has no
# coreutils `timeout`, so a shell-level watchdog is implemented here as a
# second line of defence (each diagnostic also has its own --watchdog-s).
set -euo pipefail

usage() {
  cat <<'EOF'
usage: run_all.sh [options]

Runs the V1 diagnostics in order (a_clock, h_baseline, b..g), writes
  <out>/results.jsonl   one JSON line per diagnostic
  <out>/summary.txt     human-readable verdict table
  <out>/logs/<test>.log stderr of each diagnostic
  <out>/meta.txt        board facts (kernel, fpga state, DMA driver binding)

options:
  --bin-dir DIR      directory with the diagnostic binaries
                     (default: build/native/bin if present, else build/cross/bin)
  --out DIR          output directory (default: results/<UTC timestamp>)
  --only "a_clock h_baseline ..."   run only these diagnostics (same order)
  --diag-args "ARGS" extra arguments for every diagnostic (e.g. "--sim" on a host)
  --timeout-s N      shell watchdog per diagnostic (default 180)
  --force            run although /sys/class/fpga_manager/fpga0/state is not
                     exactly "operating" (passes --force to the diagnostics;
                     the final safety writes to the PL are then skipped)
  -h, --help         this help

Interlocks (board runs): the FPGA manager must report exactly "operating"
(on Zynq "unknown" means PCFG_DONE is clear, i.e. the PL is NOT configured,
and any PL access would hang the bus); then root is required. The EXIT safety
net (AXI DMA reset, rst_ni released) is armed only after these checks and is
disarmed when an identity check fails. If h_baseline does not report a
healthy baseline, every later JSON line gets "baseline_ok":false in its details
and its summary row is downgraded to inconclusive.
V1DIAG_FPGA_STATE_FILE overrides the state file path (tests).

Exit status: 0 every diagnostic produced a verdict, 1 at least one did not
(crash, watchdog), 2 usage or environment error.
EOF
}

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
order=(a_clock h_baseline b_pi_bundle_clip c_sim_rd_eq_rs1 d_search_state e_memld_prefill f_memstr_backpressure g_back_to_back)
bin_dir=""
out=""
only=""
diag_args=""
timeout_s=180
force=0

while [ $# -gt 0 ]; do
  case "$1" in
    --bin-dir) bin_dir="${2:?}"; shift 2 ;;
    --out) out="${2:?}"; shift 2 ;;
    --only) only="${2:?}"; shift 2 ;;
    --diag-args) diag_args="${2-}"; shift 2 ;;
    --timeout-s) timeout_s="${2:?}"; shift 2 ;;
    --force) force=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "run_all.sh: unknown argument '$1'" >&2; usage >&2; exit 2 ;;
  esac
done

case "$timeout_s" in ''|*[!0-9]*) echo "run_all.sh: --timeout-s needs an integer" >&2; exit 2 ;; esac

if [ -z "$bin_dir" ]; then
  if [ -x "$here/build/native/bin/h_baseline" ]; then bin_dir="$here/build/native/bin"; else bin_dir="$here/build/cross/bin"; fi
fi
if [ -z "$out" ]; then out="$here/results/$(date -u +%Y%m%dT%H%M%SZ)"; fi

if [ -n "$only" ]; then
  sel=()
  for t in "${order[@]}"; do
    case " $only " in *" $t "*) sel+=("$t") ;; esac
  done
  for t in $only; do
    case " ${order[*]} " in *" $t "*) ;; *) echo "run_all.sh: unknown diagnostic '$t'" >&2; exit 2 ;; esac
  done
  order=("${sel[@]}")
fi

simulated=0
case " $diag_args " in *" --sim"*) simulated=1 ;; esac

fpga_state_file="${V1DIAG_FPGA_STATE_FILE:-/sys/class/fpga_manager/fpga0/state}"
export V1DIAG_FPGA_STATE_FILE="$fpga_state_file"
if [ -r "$fpga_state_file" ]; then fpga_state="$(head -n1 "$fpga_state_file")"; else fpga_state="<missing>"; fi
pl_ok=0  # 1 = the PL is known to be configured: PL writes by this script are allowed
if [ "$simulated" -eq 0 ]; then
  if [ "$fpga_state" = "operating" ]; then
    pl_ok=1
  elif [ "$force" -eq 1 ]; then
    echo "run_all.sh: WARNING: fpga_manager state is '$fpga_state', continuing because of --force" >&2
  else
    echo "run_all.sh: PL not known to be configured (fpga_manager state '$fpga_state' from $fpga_state_file," >&2
    echo "  'unknown' means PCFG_DONE is clear); refusing to run (--force to override)" >&2
    exit 2
  fi
  if [ "$(id -u)" -ne 0 ]; then
    echo "run_all.sh: must run as root on the board (it maps /dev/mem); try: sudo $0 $*" >&2
    exit 2
  fi
  [ "$force" -eq 0 ] || diag_args="$diag_args --force"
fi

# Safety net, armed only once the PL is known to be configured: whatever
# happens to this script, reset the AXI DMA (both channels) and leave the
# accelerator out of reset. Disarmed (pl_ok=0) after an identity failure.
# shellcheck disable=SC2317  # invoked through the EXIT trap
safety_net() {
  [ "$pl_ok" -eq 1 ] || return 0
  command -v devmem >/dev/null 2>&1 || return 0
  devmem 0x40400000 32 4 >/dev/null 2>&1 || true
  devmem 0x41200000 32 1 >/dev/null 2>&1 || true
}
trap safety_net EXIT

mkdir -p "$out/logs"
results="$out/results.jsonl"
: > "$results"

{
  echo "date_utc: $(date -u +%Y-%m-%dT%H:%M:%SZ)"
  echo "hostname: $(hostname 2>/dev/null || true)"
  echo "uname: $(uname -a 2>/dev/null || true)"
  echo "uptime: $(cat /proc/uptime 2>/dev/null || true)"
  echo "cmdline: $(cat /proc/cmdline 2>/dev/null || true)"
  echo "fpga_manager_state: $fpga_state ($fpga_state_file)"
  echo "axi_dma_driver: $(readlink /sys/bus/platform/devices/40400000.dma/driver 2>/dev/null || echo none)"
  echo "simulated: $simulated"
  echo "bin_dir: $bin_dir"
  echo "diag_args: $diag_args"
  echo "--- /proc/interrupts (dma) ---"
  grep -i dma /proc/interrupts 2>/dev/null || true
} > "$out/meta.txt"

# busybox `sleep` may lack fractional support: detect it once.
if sleep 0.1 2>/dev/null; then tick=0.1; ticks_per_s=10; else tick=1; ticks_per_s=1; fi

json_escape() {
  local s="$1"
  s="${s//\\/\\\\}"; s="${s//\"/\\\"}"; s="${s//$'\n'/ }"; s="${s//$'\r'/ }"; s="${s//$'\t'/ }"
  printf '%s' "$s"
}

# Runs one binary with a watchdog; stdout -> $1.out, stderr -> log. Echoes rc.
run_watchdog() {
  local name="$1"; shift
  local outf="$out/logs/$name.out" errf="$out/logs/$name.log"
  "$@" > "$outf" 2> "$errf" &
  local pid=$! waited=0 rc=0
  while kill -0 "$pid" 2>/dev/null; do
    if [ "$waited" -ge $((timeout_s * ticks_per_s)) ]; then
      echo "run_all.sh: watchdog: $name exceeded ${timeout_s}s, sending TERM" >> "$errf"
      kill -TERM "$pid" 2>/dev/null || true
      sleep 2
      kill -KILL "$pid" 2>/dev/null || true
      break
    fi
    sleep "$tick"
    waited=$((waited + 1))
  done
  wait "$pid" 2>/dev/null || rc=$?
  echo "$rc"
}

# Adds "baseline_ok":false to the details of a JSON line.
mark_baseline_failed() {
  printf '%s' "$1" | sed -e 's/"details":{}/"details":{"baseline_ok":false}/;t' -e 's/"details":{/"details":{"baseline_ok":false,/'
}

failed=0
stop_reason=""
baseline="not-run"  # not-run | ok | failed
printf '%-24s %-20s %s\n' "test" "verdict" "observed" > "$out/summary.txt"
for t in "${order[@]}"; do
  bin="$bin_dir/$t"
  if [ -n "$stop_reason" ]; then
    printf '{"test":"%s","hypothesis":"","expected_if_bug":"","observed":"%s","verdict":"inconclusive","details":{"skipped":true}}\n' \
      "$t" "$(json_escape "skipped: $stop_reason")" >> "$results"
    printf '%-24s %-20s %s\n' "$t" "inconclusive" "skipped: $stop_reason" >> "$out/summary.txt"
    continue
  fi
  if [ ! -x "$bin" ]; then
    printf '{"test":"%s","hypothesis":"","expected_if_bug":"","observed":"%s","verdict":"inconclusive","details":{"missing_binary":true}}\n' \
      "$t" "$(json_escape "binary not found: $bin")" >> "$results"
    printf '%-24s %-20s %s\n' "$t" "inconclusive" "binary not found" >> "$out/summary.txt"
    failed=1
    continue
  fi
  echo "== $t" >&2
  # shellcheck disable=SC2086  # diag_args is a deliberate word list
  rc="$(run_watchdog "$t" "$bin" --watchdog-s "$((timeout_s > 10 ? timeout_s - 5 : timeout_s))" $diag_args)"
  line="$(grep -m1 '^{"test":' "$out/logs/$t.out" || true)"
  if [ -z "$line" ]; then
    line="$(printf '{"test":"%s","hypothesis":"","expected_if_bug":"","observed":"%s","verdict":"inconclusive","details":{"exit_code":%s}}' \
      "$t" "$(json_escape "no JSON output (exit code $rc), see logs/$t.log")" "${rc:-0}")"
    failed=1
  elif [ "$rc" != "0" ]; then
    failed=1
  fi
  verdict="$(printf '%s' "$line" | sed -n 's/.*"verdict":"\([a-z-]*\)".*/\1/p')"
  observed="$(printf '%s' "$line" | sed -n 's/.*"observed":"\(\([^"\\]\|\\.\)*\)".*/\1/p' | cut -c1-160)"
  shown="${verdict:-?}"
  if [ "$baseline" = "failed" ]; then
    line="$(mark_baseline_failed "$line")"
    shown="inconclusive*"
    observed="[baseline failed; raw verdict ${verdict:-?}] $observed"
  fi
  if [ "$t" = "h_baseline" ]; then
    if [ "$verdict" = "bug-not-reproduced" ]; then baseline="ok"; else baseline="failed"; fi
  fi
  echo "$line" >> "$results"
  printf '%-24s %-20s %s\n' "$t" "$shown" "$observed" >> "$out/summary.txt"
  sed 's/^/   /' "$out/logs/$t.log" >&2 || true
  # A wrong bitstream makes every further access meaningless: stop.
  if printf '%s' "$line" | grep -q '"matches_v9":false'; then
    stop_reason="identity check failed in $t (not the V9 bitstream?)"
    pl_ok=0  # never write to an unknown design
  fi
done
if [ "$baseline" = "failed" ]; then
  echo "* downgraded: h_baseline did not report a healthy baseline (details.baseline_ok=false in results.jsonl)" >> "$out/summary.txt"
fi

# Belt and braces: leave rst_ni released even if a diagnostic was killed.
if [ "$pl_ok" -eq 1 ] && command -v devmem >/dev/null 2>&1; then
  devmem 0x41200000 32 1 || true
  echo "final_gpio_readback: $(devmem 0x41200000 32 2>/dev/null || echo n/a)" >> "$out/meta.txt"
fi

echo >&2
cat "$out/summary.txt" >&2
echo "results: $results" >&2
exit "$failed"
