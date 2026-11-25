#!/bin/bash
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
# Host self-test of run_all.sh: runs the real diagnostics against the
# behavioural model (--sim), then checks the watchdog, the missing-JSON path and
# the identity stop with fake diagnostic binaries. Needs no board, < 60 s.
# shellcheck disable=SC2016  # bash -c '...' checks receive their values as $1, $2
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$here"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
fail=0
check() {  # check <description> <command...>
  local d="$1"; shift
  if "$@"; then echo "  ok   $d"; else echo "  FAIL $d"; fail=1; fi
}

echo "run_all_selftest: building host binaries (build/host-sim)"
make -s CROSS_COMPILE= BUILD=build/host-sim all >/dev/null

echo "run_all_selftest: full run against the RTL-faithful model"
rc=0
./run_all.sh --bin-dir build/host-sim/bin --diag-args "--sim" --out "$tmp/sim" --timeout-s 60 2>"$tmp/sim.err" || rc=$?
check "exit status 0" test "$rc" -eq 0
check "8 JSON lines" test "$(grep -c '^{"test":' "$tmp/sim/results.jsonl")" -eq 8
check "every line parses as JSON with the 6 keys" python3 -c '
import json,sys
keys={"test","hypothesis","expected_if_bug","observed","verdict","details"}
for l in open(sys.argv[1]):
    j=json.loads(l)
    assert set(j)==keys, j.keys()
    assert j["verdict"] in ("bug-confirmed","bug-not-reproduced","inconclusive")
' "$tmp/sim/results.jsonl"
check "verdicts match the RTL model" python3 -c '
import json,sys
v={json.loads(l)["test"]:json.loads(l)["verdict"] for l in open(sys.argv[1])}
exp={"a_clock":"bug-confirmed","h_baseline":"bug-not-reproduced","b_pi_bundle_clip":"bug-confirmed",
     "c_sim_rd_eq_rs1":"bug-confirmed","d_search_state":"bug-confirmed","e_memld_prefill":"bug-confirmed",
     "f_memstr_backpressure":"bug-confirmed","g_back_to_back":"bug-confirmed"}
assert v==exp, v
' "$tmp/sim/results.jsonl"
check "order: a_clock first, h_baseline second" python3 -c '
import json,sys
t=[json.loads(l)["test"] for l in open(sys.argv[1])]
assert t[:2]==["a_clock","h_baseline"], t
' "$tmp/sim/results.jsonl"
check "summary and meta written" test -s "$tmp/sim/summary.txt" -a -s "$tmp/sim/meta.txt"

echo "run_all_selftest: watchdog, missing JSON, identity stop (fake binaries)"
mkdir -p "$tmp/fake"
cat > "$tmp/fake/a_clock" <<'EOF'
#!/bin/sh
sleep 30
EOF
cat > "$tmp/fake/h_baseline" <<'EOF'
#!/bin/sh
echo "garbage, no json"
exit 7
EOF
cat > "$tmp/fake/b_pi_bundle_clip" <<'EOF'
#!/bin/sh
echo '{"test":"b_pi_bundle_clip","hypothesis":"h","expected_if_bug":"e","observed":"o","verdict":"inconclusive","details":{"identity":{"matches_v9":false}}}'
EOF
cat > "$tmp/fake/c_sim_rd_eq_rs1" <<'EOF'
#!/bin/sh
echo "must not run" >&2
exit 99
EOF
chmod +x "$tmp/fake/"*
start=$(date +%s)
rc=0
./run_all.sh --bin-dir "$tmp/fake" --diag-args "--sim" --out "$tmp/fk" --timeout-s 2 \
  --only "a_clock h_baseline b_pi_bundle_clip c_sim_rd_eq_rs1" 2>"$tmp/fk.err" || rc=$?
elapsed=$(( $(date +%s) - start ))
check "exit status 1 when a diagnostic gives no verdict" test "$rc" -eq 1
check "watchdog fired within 12 s" test "$elapsed" -lt 12
check "watchdog logged" grep -q "watchdog" "$tmp/fk/logs/a_clock.log"
check "4 lines" test "$(wc -l < "$tmp/fk/results.jsonl")" -eq 4
check "synthesised inconclusive for the crash" grep -q '"test":"h_baseline".*no JSON output (exit code 7)' "$tmp/fk/results.jsonl"
check "identity failure stops the run" grep -q '"test":"c_sim_rd_eq_rs1".*skipped: identity check failed' "$tmp/fk/results.jsonl"
check "lines are valid JSON" python3 -c 'import json,sys; [json.loads(l) for l in open(sys.argv[1])]' "$tmp/fk/results.jsonl"

echo "run_all_selftest: baseline gate (fake h fails, later diagnostics annotated)"
mkdir -p "$tmp/gate"
cat > "$tmp/gate/h_baseline" <<'FAKE'
#!/bin/sh
echo '{"test":"h_baseline","hypothesis":"h","expected_if_bug":"e","observed":"load/store 1/13","verdict":"bug-confirmed","details":{"x":1}}'
FAKE
cat > "$tmp/gate/b_pi_bundle_clip" <<'FAKE'
#!/bin/sh
echo '{"test":"b_pi_bundle_clip","hypothesis":"h","expected_if_bug":"e","observed":"pi","verdict":"bug-confirmed","details":{}}'
FAKE
cat > "$tmp/gate/c_sim_rd_eq_rs1" <<'FAKE'
#!/bin/sh
echo '{"test":"c_sim_rd_eq_rs1","hypothesis":"h","expected_if_bug":"e","observed":"o","verdict":"bug-confirmed","details":{"k":"v"}}'
FAKE
chmod +x "$tmp/gate/"*
rc=0
./run_all.sh --bin-dir "$tmp/gate" --diag-args "--sim" --out "$tmp/g" --only "h_baseline b_pi_bundle_clip c_sim_rd_eq_rs1" 2>/dev/null || rc=$?
check "gate run exit 0" test "$rc" -eq 0
check "later lines carry baseline_ok:false (empty and non-empty details)" python3 -c '
import json,sys
L=[json.loads(l) for l in open(sys.argv[1])]
assert "baseline_ok" not in L[0]["details"], L[0]
assert L[1]["details"]=={"baseline_ok":False}, L[1]
assert L[2]["details"]=={"baseline_ok":False,"k":"v"}, L[2]
' "$tmp/g/results.jsonl"
check "summary rows downgraded" bash -c 'grep -q "^b_pi_bundle_clip *inconclusive\* *\[baseline failed; raw verdict bug-confirmed\]" "$1" && grep -q "downgraded" "$1"' _ "$tmp/g/summary.txt"

for fault in "drop:7" "zero-s2mm"; do
  echo "run_all_selftest: model fault injection --sim-fault=$fault (no confirmed verdict may survive)"
  rc=0
  ./run_all.sh --bin-dir build/host-sim/bin --diag-args "--sim --sim-fault=$fault" --out "$tmp/f-$fault" --timeout-s 60 2>/dev/null || rc=$?
  check "[$fault] all diagnostics produced a line" test "$(wc -l < "$tmp/f-$fault/results.jsonl")" -eq 8
  check "[$fault] h_baseline flags the broken data path, later lines annotated" python3 -c '
import json,sys
v={json.loads(l)["test"]:json.loads(l) for l in open(sys.argv[1])}
assert v["h_baseline"]["verdict"]!="bug-not-reproduced", v["h_baseline"]["observed"]
for t,j in v.items():
    if t not in ("a_clock","h_baseline"):
        assert j["details"].get("baseline_ok") is False, t
' "$tmp/f-$fault/results.jsonl"
  check "[$fault] no bug-confirmed row for b..g in the summary" bash -c '! grep -E "^(b_|c_|d_|e_|f_|g_)[a-z0-9_]* +bug-confirmed" "$1"' _ "$tmp/f-$fault/summary.txt"
done

echo "run_all_selftest: PL interlocks (fake fpga_manager state, devmem stub, never as root)"
if [ "$(id -u)" -eq 0 ]; then
  echo "  skip: do not run the interlock tests as root"
else
  mkdir -p "$tmp/stub"
  printf '#!/bin/sh\necho "devmem $*" >> "%s/devmem.log"\n' "$tmp" > "$tmp/stub/devmem"
  chmod +x "$tmp/stub/devmem"
  for st in unknown "<missing>" "write init"; do
    if [ "$st" = "<missing>" ]; then sf="$tmp/no-such-state"; else printf '%s\n' "$st" > "$tmp/state"; sf="$tmp/state"; fi
    rc=0
    err="$(PATH="$tmp/stub:$PATH" V1DIAG_FPGA_STATE_FILE="$sf" ./run_all.sh --bin-dir "$tmp/fake" --out "$tmp/pl" 2>&1 >/dev/null)" || rc=$?
    check "state '$st': run_all refuses (exit 2)" bash -c '[ "$1" -eq 2 ] && grep -q "refusing to run" <<< "$2"' _ "$rc" "$err"
  done
  printf 'operating\n' > "$tmp/state"
  rc=0
  err="$(PATH="$tmp/stub:$PATH" V1DIAG_FPGA_STATE_FILE="$tmp/state" ./run_all.sh --bin-dir "$tmp/fake" --out "$tmp/pl" 2>&1 >/dev/null)" || rc=$?
  check "state 'operating' but not root: refused before any PL access" bash -c '[ "$1" -eq 2 ] && grep -q "must run as root" <<< "$2"' _ "$rc" "$err"
  check "devmem never invoked by refused runs" test ! -e "$tmp/devmem.log"
  printf 'unknown\n' > "$tmp/state"
  rc=0; out="$(V1DIAG_FPGA_STATE_FILE="$tmp/state" build/host-sim/bin/h_baseline 2>/dev/null)" || rc=$?
  check "C++ interlock: state 'unknown' refused (exit 3)" bash -c '[ "$1" -eq 3 ] && grep -q "PL not known to be configured" <<< "$2"' _ "$rc" "$out"
  rc=0; out="$(V1DIAG_FPGA_STATE_FILE="$tmp/no-such-state" build/host-sim/bin/h_baseline 2>/dev/null)" || rc=$?
  check "C++ interlock: missing state file refused (exit 3)" bash -c '[ "$1" -eq 3 ] && grep -q "<missing>" <<< "$2"' _ "$rc" "$out"
  printf 'operating\n' > "$tmp/state"
  rc=0; out="$(V1DIAG_FPGA_STATE_FILE="$tmp/state" build/host-sim/bin/h_baseline 2>/dev/null)" || rc=$?
  check "host build never opens /dev/mem" bash -c '[ "$1" -eq 3 ] && grep -q "only in ARM (Zynq) builds" <<< "$2"' _ "$rc" "$out"
  rc=0; build/host-sim/bin/a_clock --sim --watchdog-s 0 >/dev/null 2>&1 || rc=$?
  check "--watchdog-s 0 rejected (exit 2)" test "$rc" -eq 2
fi

rc=0
./run_all.sh --only "nonexistent" --diag-args "--sim" --out "$tmp/x" 2>/dev/null || rc=$?
check "unknown diagnostic is a usage error" test "$rc" -eq 2
./run_all.sh --help | grep -q "results.jsonl"
check "--help" test $? -eq 0

if [ "$fail" -ne 0 ]; then echo "run_all_selftest: FAILED"; exit 1; fi
echo "run_all_selftest: all checks passed"
