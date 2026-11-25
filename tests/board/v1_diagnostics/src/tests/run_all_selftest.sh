#!/bin/bash
# Host self-test of run_all.sh: runs the real diagnostics against the
# behavioural model (--sim), then checks the watchdog, the missing-JSON path and
# the identity stop with fake diagnostic binaries. Needs no board, < 60 s.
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

rc=0
./run_all.sh --only "nonexistent" --diag-args "--sim" --out "$tmp/x" 2>/dev/null || rc=$?
check "unknown diagnostic is a usage error" test "$rc" -eq 2
./run_all.sh --help | grep -q "results.jsonl"
check "--help" test $? -eq 0

if [ "$fail" -ne 0 ]; then echo "run_all_selftest: FAILED"; exit 1; fi
echo "run_all_selftest: all checks passed"
