#!/bin/bash
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
# End-to-end host test of collect.sh: ssh/scp/sudo are replaced by stubs that
# run the "board" side locally in a sandbox directory (standing for
# /home/petalinux), with --build-on-board (host binaries) and --sim, so the
# full push / unpack / build / run_all / pull chain is exercised without a board.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
repo="$(cd "$here/../../.." && pwd)"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
fail=0
check() { local d="$1"; shift; if "$@" >/dev/null 2>&1; then echo "  ok   $d"; else echo "  FAIL $d"; fail=1; fi; }

board="$tmp/board_home"   # stands for /home/petalinux on the board
mkdir -p "$board" "$tmp/stub"
cp -a "$repo/scripts/board" "$tmp/tools"
rm -f "$tmp/tools/board.env.local"

cat > "$tmp/stub/ssh" <<EOF
#!/bin/bash
# ssh stub: drop options, run the remote command locally with paths remapped.
while [ \$# -gt 0 ]; do
  case "\$1" in -o|-p|-i) shift 2 ;; -t) shift ;; --) shift; break ;; *@*) shift ;; *) break ;; esac
done
cmd="\${*//\/home\/petalinux/$board}"
echo "ssh: \$cmd" >> "$tmp/ssh.log"
cd "$board" && exec bash -c "\$cmd"
EOF
cat > "$tmp/stub/scp" <<EOF
#!/bin/bash
# scp stub: local copy, user@host:/home/petalinux/... mapped into the sandbox.
args=()
for a in "\$@"; do
  case "\$a" in -O|-p|-r|-P|-o|-i) continue ;; esac
  args+=("\$a")
done
# drop option values that followed -P/-o/-i
clean=(); skip=0; prev=""
for a in "\$@"; do
  if [ \$skip -eq 1 ]; then skip=0; continue; fi
  case "\$a" in -P|-o|-i) skip=1; continue ;; -O|-p|-r) continue ;; esac
  a="\${a#*@*:}"
  clean+=("\${a//\/home\/petalinux/$board}")
done
[ \${#clean[@]} -ge 2 ] || exit 0   # the 'scp -O' probe
echo "scp: \${clean[*]}" >> "$tmp/ssh.log"
exec cp -a "\${clean[@]}"
EOF
cat > "$tmp/stub/sudo" <<'EOF'
#!/bin/bash
[ "$1" = "-n" ] && shift
[ "$1" = "--" ] && shift
exec "$@"
EOF
chmod +x "$tmp/stub/"*

# A manual run left results inside the old tree: they must survive the update.
mkdir -p "$board/lab/v1_diagnostics/results/20261126T080000Z"
echo '{"manual":true}' > "$board/lab/v1_diagnostics/results/20261126T080000Z/results.jsonl"

echo "collect_selftest: collect.sh with a simulated board (sandbox + --sim)"
rc=0
PATH="$tmp/stub:$PATH" BOARD_TOOLS="$tmp/tools" BOARD_HOST=sim.board BOARD_SSH_KEY=/nonexistent \
  "$here/collect.sh" --build-on-board --diag-args "--sim" --timeout-s 60 > "$tmp/out.log" 2>&1 || rc=$?
check "collect.sh exit 0" test "$rc" -eq 0
res="$(find "$here/results" -mindepth 1 -maxdepth 1 -type d -name '2*' 2>/dev/null | sort | tail -n1)"
[ -z "$res" ] || res="$res/"
check "results pulled into results/<timestamp>/" test -n "$res" -a -f "${res}results.jsonl"
check "8 verdicts pulled" test "$(grep -c '"verdict"' "${res}results.jsonl" 2>/dev/null || echo 0)" -eq 8
check "host.txt records the revision" grep -q "repo_revision:" "${res}host.txt"
check "remote tree unpacked atomically" test -x "$board/lab/v1_diagnostics/run_all.sh" -a ! -e "$board/lab/v1diag.tgz"
check "native build happened on the 'board'" test -x "$board/lab/v1_diagnostics/build/native/bin/h_baseline"
check "run_all ran through sudo -n sh -c" grep -q "sudo -n sh -c" "$tmp/ssh.log"
check "results of an earlier manual run were kept" grep -q manual "$board/lab/results/20261126T080000Z/results.jsonl"
if [ "$fail" -ne 0 ]; then cat "$tmp/out.log"; fi
# The pulled results of this self-test are not real board data.
[ -z "$res" ] || rm -rf "$res"
rmdir "$here/results" 2>/dev/null || true
if [ "$fail" -ne 0 ]; then echo "collect_selftest: FAILED"; exit 1; fi
echo "collect_selftest: all checks passed"
