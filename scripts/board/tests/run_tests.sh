#!/bin/bash
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
# Host tests of scripts/board (no board needed). External programs (ssh, scp,
# ip, nmcli, xsct, lsblk, findmnt) are replaced by stubs on PATH; bootgen and
# tclsh are used when installed. Runs in well under a minute.
# shellcheck disable=SC2016  # bash -c '...' checks receive their values as $1, $2
set -euo pipefail

tests_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
src="$(cd "$tests_dir/.." && pwd)"
repo="$(cd "$src/../.." && pwd)"
tmp="$(mktemp -d)"
cleanup() {
  [ -z "${banner_pid:-}" ] || kill "$banner_pid" 2>/dev/null || true
  rm -rf "$tmp"
}
trap cleanup EXIT
pass=0 fail=0
ok() { echo "  ok   $1"; pass=$((pass + 1)); }
ko() { echo "  FAIL $1"; fail=$((fail + 1)); }
check() { local d="$1"; shift; if "$@" >/dev/null 2>&1; then ok "$d"; else ko "$d"; fi; }

# A private copy of the tools, so board.env.local / .state of the real tree
# are never touched.
cp -a "$src" "$tmp/board"
T="$tmp/board"
rm -f "$T/board.env.local"
stub="$tmp/stub"
mkdir -p "$stub"
export STUB_LOG="$tmp/stub.log"
mkstub() {  # mkstub NAME EXIT_CODE [STDOUT]
  printf '#!/bin/bash\necho "%s $*" >> "$STUB_LOG"\nprintf "%%s" %q\nexit %s\n' "$1" "${3-}" "$2" > "$stub/$1"
  chmod +x "$stub/$1"
}
P="$stub:$PATH"
bash_tools=(board_run board_push board_pull board_discover board_fpga_load board_jtag_program board_console
  board_ssh_setup host_net_shared.sh sd_card_prepare.sh lib/common.sh tests/run_tests.sh)

echo "scripts/board tests"
echo "-- static checks"
for f in "${bash_tools[@]}"; do check "bash -n $f" bash -n "$T/$f"; done
for f in board_uart.py lib/bitinfo.py tests/test_board_uart.py; do check "py_compile $f" python3 -m py_compile "$T/$f"; done
if command -v shellcheck >/dev/null; then
  for f in "${bash_tools[@]}"; do check "shellcheck $f" shellcheck -x -P SCRIPTDIR "$T/$f"; done
else
  echo "  skip shellcheck (not installed)"
fi
for f in board_run board_push board_pull board_discover board_fpga_load board_jtag_program board_console \
  board_ssh_setup host_net_shared.sh sd_card_prepare.sh; do
  check "$f --help" bash -c '"$1" --help | grep -qi usage' _ "$T/$f"
  check "$f is executable" test -x "$T/$f"
done
check "board_uart.py --help" bash -c 'python3 "$1/board_uart.py" --help | grep -q install-key' _ "$T"

echo "-- quoting and configuration"
# shellcheck source=../lib/common.sh
. "$T/lib/common.sh"
rt=1
for s in "plain" "with space" "it's" 'dq"x' '$HOME' '`id`' 'a\b' $'tab\there' '*' '' "--opt=1;rm -rf /"; do
  got="$(eval "printf '%s' $(board_q "$s")")"
  [ "$got" = "$s" ] || { rt=0; echo "    quoting round trip failed for [$s] -> [$got]"; }
done
check "board_q round-trips special characters" test "$rt" -eq 1
mkstub ssh 0
out="$(PATH="$P" "$T/board_run" -n true 2>&1 || true)"
check "no BOARD_HOST: clear error" grep -q "BOARD_HOST is not set" <<< "$out"
echo 'BOARD_HOST="10.1.1.1"' > "$T/board.env.local"
out="$(PATH="$P" "$T/board_run" -n true)"
check "board.env.local overrides board.env" grep -q "petalinux@10.1.1.1" <<< "$out"
out="$(BOARD_HOST=10.2.2.2 BOARD_USER=root PATH="$P" "$T/board_run" -n true)"
check "environment overrides board.env.local" grep -q "root@10.2.2.2" <<< "$out"

echo "-- board_run (stub ssh)"
: > "$STUB_LOG"
mkstub ssh 7
rc=0; PATH="$P" "$T/board_run" ls -l "my dir" >/dev/null 2>&1 || rc=$?
check "remote exit status propagated (7)" test "$rc" -eq 7
check "ssh got port, target and quoted command" grep -q -- "-p 22 petalinux@10.1.1.1 -- 'ls' '-l' 'my dir'" "$STUB_LOG"
check "ssh BatchMode and private known_hosts" grep -q "BatchMode=yes.*UserKnownHostsFile=$T/.state/known_hosts" "$STUB_LOG"
: > "$STUB_LOG"
mkstub ssh 0
PATH="$P" "$T/board_run" --sudo -- cat /x >/dev/null
check "--sudo uses sudo -n" grep -q -- "-- sudo -n -- 'cat' '/x'" "$STUB_LOG"
: > "$STUB_LOG"
PATH="$P" "$T/board_run" --raw 'dmesg | tail -n 3' >/dev/null
check "--raw passes one string" grep -q -- "-- dmesg | tail -n 3" "$STUB_LOG"
mkstub ssh 255
err="$(PATH="$P" "$T/board_run" true 2>&1 >/dev/null || true)"
check "ssh failure (255) explained" grep -q "ssh to petalinux@10.1.1.1:22 failed" <<< "$err"

echo "-- board_push / board_pull (stub ssh, scp)"
mkstub ssh 0
mkstub scp 0
: > "$STUB_LOG"
echo data > "$tmp/f1"
mkdir -p "$tmp/d1"
PATH="$P" "$T/board_push" -r "$tmp/f1" "$tmp/d1" v1_diagnostics
check "push: remote mkdir under BOARD_REMOTE_DIR" grep -q "mkdir -p '/home/petalinux/lab/v1_diagnostics'" "$STUB_LOG"
check "push: scp -P 22 -p -r ... dest" grep -q -- "-P 22 -p -r $tmp/f1 $tmp/d1 petalinux@10.1.1.1:/home/petalinux/lab/v1_diagnostics/" "$STUB_LOG"
rc=0; PATH="$P" "$T/board_push" "$tmp/d1" x >/dev/null 2>&1 || rc=$?
check "push: directory without -r refused" test "$rc" -ne 0
: > "$STUB_LOG"
PATH="$P" "$T/board_pull" -r results/2026 /abs/file "$tmp/pulled"
check "pull: relative and absolute remotes" grep -q -- "petalinux@10.1.1.1:/home/petalinux/lab/results/2026 petalinux@10.1.1.1:/abs/file $tmp/pulled/" "$STUB_LOG"
check "pull: local dir created" test -d "$tmp/pulled"

echo "-- board_discover (stub ip, fake ssh banner server)"
port="$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1]); s.close()')"
python3 - "$port" <<'EOF' &
import socket, sys
s = socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
s.bind(("127.0.0.1", int(sys.argv[1]))); s.listen(5); s.settimeout(60)
while True:
    try:
        c, _ = s.accept()
    except socket.timeout:
        break
    c.sendall(b"SSH-2.0-dropbear_2020.81\r\n"); c.close()
EOF
banner_pid=$!
sleep 0.5
cat > "$stub/ip" <<'EOF'
#!/bin/bash
if [ "$1 $2 $3" = "-4 neigh show" ]; then
  echo "192.0.2.1 dev wlan9 lladdr 02:00:00:00:00:01 REACHABLE"
  echo "127.0.0.1 dev lab0 lladdr 00:0A:35:00:1E:53 STALE"
  echo "10.9.9.9 dev lab0  FAILED"
fi
EOF
chmod +x "$stub/ip"
out="$(PATH="$P" BOARD_SSH_PORT="$port" BOARD_NM_LEASES="$tmp/none*" "$T/board_discover" --write 2>&1)"
check "board found by MAC (case-insensitive) with dropbear banner" grep -q "SSH-2.0-dropbear" <<< "$out"
check "prints BOARD_HOST" grep -q "^BOARD_HOST=127.0.0.1$" <<< "$out"
check "--write updates board.env.local" grep -qx 'BOARD_HOST="127.0.0.1"' "$T/board.env.local"
check "--write keeps one BOARD_HOST line" test "$(grep -c '^BOARD_HOST=' "$T/board.env.local")" -eq 1
printf '#!/bin/bash\nexit 0\n' > "$stub/ip"
printf '1735000000 00:0a:35:00:1e:53 127.0.0.1 ZYNQ_HDC_HW_ACCL_V2 *\n' > "$tmp/dnsmasq-lab0.leases"
out="$(PATH="$P" BOARD_SSH_PORT="$port" BOARD_NM_LEASES="$tmp/dnsmasq-*.leases" "$T/board_discover" 2>&1)"
check "board found in NetworkManager leases" grep -q "lease:dnsmasq-lab0.leases" <<< "$out"
rc=0; PATH="$P" BOARD_NM_LEASES="$tmp/none*" "$T/board_discover" >/dev/null 2>&1 || rc=$?
check "no board: exit 1" test "$rc" -eq 1
echo 'BOARD_HOST="10.1.1.1"' > "$T/board.env.local"

echo "-- bitinfo.py / board_fpga_load"
python3 - "$repo/petalinux/hw/ZYNQ_HDC_HW_ACCL_V9.xsa" "$tmp/v9.bit" <<'EOF'
import sys, zipfile
z = zipfile.ZipFile(sys.argv[1])
name = [n for n in z.namelist() if n.endswith(".bit")][0]
open(sys.argv[2], "wb").write(z.read(name))
EOF
check "V9 .bit is an xc7z020 bitstream" python3 "$T/lib/bitinfo.py" "$tmp/v9.bit" --expect-part xc7z020
rc=0; python3 "$T/lib/bitinfo.py" "$tmp/v9.bit" --expect-part xc7a35t >/dev/null 2>&1 || rc=$?
check "wrong part refused (exit 3)" test "$rc" -eq 3
head -c 4096 /dev/urandom > "$tmp/garbage.bit"
rc=0; python3 "$T/lib/bitinfo.py" "$tmp/garbage.bit" >/dev/null 2>&1 || rc=$?
check "garbage refused (exit 1)" test "$rc" -eq 1
check "idcode read from the bitstream" bash -c 'python3 "$1" "$2" --json | grep -q "\"idcode\": \"0x03727093\""' _ "$T/lib/bitinfo.py" "$tmp/v9.bit"
rc=0; PATH="$P" "$T/board_fpga_load" "$tmp/garbage.bit" >/dev/null 2>&1 || rc=$?
check "board_fpga_load refuses garbage" test "$rc" -ne 0
if [ -x "${XILINX_VITIS:-/tools/Xilinx/Vitis/2022.1}/bin/bootgen" ]; then
  : > "$STUB_LOG"
  out="$(PATH="$P" "$T/board_fpga_load" --check-reg 0x4000002C=16 "$tmp/v9.bit" 2>&1)"
  check "dry run converts with bootgen and validates" grep -q "validated .* for xc7z020 (4045568 bytes as .bit.bin)" <<< "$out"
  check "dry run prints fpgautil -b ... -f Full under sudo" grep -q "sudo -n -- .*fpgautil.*-b.*/home/petalinux/lab/fpga/v9.bit.bin.*-f.*Full" <<< "$out"
  check "dry run does not call ssh/scp (only the scp -O probe)" test -z "$(grep -v '^scp -O$' "$STUB_LOG" || true)"
else
  echo "  skip bootgen conversion (Vitis not installed)"
fi
python3 - "$T/lib" "$tmp/v9.bit" "$tmp/raw.bin" <<'PYEOF2'
import sys
sys.path.insert(0, sys.argv[1])
import bitinfo
d = open(sys.argv[2], "rb").read()
info = bitinfo.parse_bit(d)  # the raw payload of a .bit is not byte-swapped
open(sys.argv[3], "wb").write(d[info["data_offset"]:info["data_offset"] + info["data_length"]])
PYEOF2
rc=0; python3 "$T/lib/bitinfo.py" "$tmp/raw.bin" --expect-part xc7z020 --fpga-manager >/dev/null 2>&1 || rc=$?
check "raw non-swapped .bin refused for the FPGA manager (exit 4)" test "$rc" -eq 4
rc=0; PATH="$P" "$T/board_fpga_load" "$tmp/raw.bin" >/dev/null 2>&1 || rc=$?
check "board_fpga_load refuses a non-swapped .bin" test "$rc" -ne 0
rc=0; PATH="$P" "$T/board_fpga_load" --check-reg 1234 "$tmp/v9.bit" >/dev/null 2>&1 || rc=$?
check "malformed --check-reg refused" test "$rc" -ne 0

echo "-- board_jtag_program"
tcl="$(PATH="$P" "$T/board_jtag_program" "$tmp/v9.bit" 2>/dev/null)"
check "dry run prints the xsct script" grep -q "fpga -file {$tmp/v9.bit}" <<< "$tcl"
rc=0; PATH="$P" "$T/board_jtag_program" "$tmp/garbage.bit" >/dev/null 2>&1 || rc=$?
check "refuses a non-xc7z020 file" test "$rc" -ne 0
if command -v tclsh >/dev/null; then
  run_tcl() {  # run_tcl SCENARIO -> output of the generated script with stubbed xsct commands
    { cat <<'EOF'
proc connect {args} {}
proc disconnect {args} {}
proc fpga {args} { puts "FPGA-CALLED $args" }
proc exit {{c 0}} { puts "EXIT $c"; return -code return }
proc targets {args} {
  global scenario
  if {[lindex $args 0] eq "-set"} { puts "SET [lindex $args 1]"; return }
  set basys {target_id 1 name xc7a35t jtag_cable_serial 2100000BA5E3A}
  set zybo1 {target_id 2 name APU jtag_cable_serial 210351A1B2C3A}
  set zybo2 {target_id 5 name xc7z020 jtag_cable_serial 210351A1B2C3A}
  set zybo3 {target_id 9 name xc7z020 jtag_cable_serial 210351FFFFFFA}
  switch $scenario {
    basys  { return [list $basys] }
    one    { return [list $basys $zybo1 $zybo2] }
    two    { return [list $zybo2 $zybo3] }
  }
}
EOF
      echo "set scenario $1"
      echo "proc main {} {"
      # shellcheck disable=SC2001  # a sed on a multi-line script is clearer here
      sed "s/^set want \"\"/set want \"$2\"/" <<< "$tcl"
      echo "}"
      echo "main"
    } > "$tmp/t.tcl"
    tclsh "$tmp/t.tcl"
  }
  out="$(run_tcl basys "")"
  check "Basys3 only: abort, fpga never called" bash -c 'grep -q "ABORT: expected exactly one xc7z020 target, found 0" <<< "$1" && ! grep -q FPGA-CALLED <<< "$1"' _ "$out"
  out="$(run_tcl one "")"
  check "one Zybo: selects target 5 and programs" bash -c 'grep -q "SET 5" <<< "$1" && grep -q "FPGA-CALLED -file" <<< "$1"' _ "$out"
  out="$(run_tcl two "")"
  check "two Zybos, no serial: abort" bash -c 'grep -q "found 2" <<< "$1" && ! grep -q FPGA-CALLED <<< "$1"' _ "$out"
  out="$(run_tcl two "210351FF")"
  check "two Zybos, --serial picks one" bash -c 'grep -q "SET 9" <<< "$1" && grep -q FPGA-CALLED <<< "$1"' _ "$out"
else
  echo "  skip Tcl selection logic (no tclsh)"
fi
# --list parsing with a stub xsct and an already-listening "hw_server"
cat > "$stub/xsct" <<'EOF'
#!/bin/bash
grep -q "read-only listing" "$1" || { echo "unexpected script" >&2; exit 9; }
grep -q "fpga" "$1" && { echo "listing script must not program" >&2; exit 9; }
echo "CABLE|Digilent Basys3 2100000BA5E3A|2100000BA5E3A"
echo "DEVICE|xc7a35t|0362d093|2100000BA5E3A"
if [ -n "${XSCT_WITH_ZYBO:-}" ]; then
  echo "CABLE|Digilent Zybo Z7 210351A1B2C3A|210351A1B2C3A"
  echo "DEVICE|arm_dap|4ba00477|210351A1B2C3A"
  echo "DEVICE|xc7z020|23727093|210351A1B2C3A"
fi
EOF
chmod +x "$stub/xsct"
rc=0; out="$(BOARD_XSCT="$stub/xsct" "$T/board_jtag_program" --list --hw-server "TCP:127.0.0.1:$port" 2>&1)" || rc=$?
check "--list: Basys3 only -> exit 1 and explanation" bash -c '[ "$1" -eq 1 ] && grep -q "no xc7z020" <<< "$2"' _ "$rc" "$out"
rc=0; out="$(XSCT_WITH_ZYBO=1 BOARD_XSCT="$stub/xsct" "$T/board_jtag_program" --list --hw-server "TCP:127.0.0.1:$port" 2>&1)" || rc=$?
check "--list: Zybo recognised" bash -c '[ "$1" -eq 0 ] && grep -q "Zynq-7020" <<< "$2"' _ "$rc" "$out"
check "--list: reuses a listening hw_server" grep -q "using the hw_server already listening" <<< "$out"

echo "-- host_net_shared.sh / sd_card_prepare.sh"
printf '#!/bin/bash\necho "nmcli must not run in print mode" >&2\nexit 9\n' > "$stub/nmcli"
chmod +x "$stub/nmcli"
out="$(PATH="$P" BOARD_NET_IF=lab0 "$T/host_net_shared.sh")"
check "net: print mode shows the shared connection command" grep -q "nmcli connection add type ethernet ifname lab0 con-name zybo-lab ipv4.method shared" <<< "$out"
check "net: print mode adds autoconnect priority" grep -q "connection.autoconnect-priority 100" <<< "$out"
rc=0; BOARD_NET_IF='' "$T/host_net_shared.sh" >/dev/null 2>&1 || rc=$?
check "net: no interface configured -> clear error" test "$rc" -ne 0
rc=0; "$T/sd_card_prepare.sh" --device "$tmp/f1" >/dev/null 2>&1 || rc=$?
check "sd: non-block device refused" test "$rc" -eq 1
if command -v sfdisk >/dev/null; then
  truncate -s 4G "$tmp/sd.img"
  "$T/sd_card_prepare.sh" --print-sfdisk | sfdisk -q "$tmp/sd.img" >/dev/null 2>&1 || true
  layout="$(sfdisk -d "$tmp/sd.img" 2>/dev/null || true)"
  check "sd: p1 FAT32 LBA, 512 MiB at 1 MiB, bootable" grep -Eq "start= *2048, size= *1048576, type=c, bootable" <<< "$layout"
  check "sd: p2 Linux, rest of the card" grep -Eq "start= *1050624, size= *7337984, type=83" <<< "$layout"
fi
blk=""
for d in /dev/loop0 /dev/loop1 /dev/loop2; do [ -b "$d" ] && { blk="$d"; break; }; done
if [ -n "$blk" ]; then
  # Fake lsblk/findmnt describe $blk as a removable 8 GiB card; without --yes
  # nothing is executed, so this only exercises the plan.
  cat > "$stub/lsblk" <<EOF
#!/bin/bash
case "\$*" in
  *"-dno TYPE"*) echo disk ;;
  *"-bdno SIZE"*) echo 8053063680 ;;
  *"-dno RM"*) echo 1 ;;
  *"-dno TRAN"*) echo usb ;;
  *"-nrso NAME /dev/sys0p2"*) printf 'sys0p2\nsys0\n' ;;
  *"-nrso NAME /dev/lvsys"*) printf 'lvsys\ncrypt0\n%sp3\n%s\n' "$(basename "$blk")" "$(basename "$blk")" ;;
  *"-nrso NAME /dev/swapdev"*) printf 'swapdev\n%sp9\n%s\n' "$(basename "$blk")" "$(basename "$blk")" ;;
  *"-nrso NAME"*) echo other ;;
  *"-lno NAME,MOUNTPOINT"*) if [ -n "\${FAKE_MOUNTED:-}" ]; then printf '%s\n%s /media/x\n' "$(basename "$blk")" "$(basename "$blk")p1"; else printf '%s\n' "$(basename "$blk")"; fi ;;
  *) echo "fake lsblk \$*" ;;
esac
EOF
  printf '#!/bin/bash\necho "${FAKE_ROOT_SRC:-/dev/sys0p2}"\n' > "$stub/findmnt"
  printf '#!/bin/bash\n[ -n "${FAKE_SWAP:-}" ] && echo "$FAKE_SWAP"\nexit 0\n' > "$stub/swapon"
  chmod +x "$stub/lsblk" "$stub/findmnt" "$stub/swapon"
  imgs=(--images "$repo/petalinux/boot" --rootfs "$repo/petalinux/rootfs/rootfs.tar.gz")
  out="$(PATH="$P" "$T/sd_card_prepare.sh" --device "$blk" "${imgs[@]}" 2>&1 || true)"
  check "sd: dry run says so" grep -q "DRY RUN: nothing will be written" <<< "$out"
  check "sd: plan wipes and partitions, never unmounts" bash -c 'grep -q "+ wipefs -a $2" <<< "$1" && grep -q "sfdisk --wipe always" <<< "$1" && ! grep -q "umount /dev" <<< "$1"' _ "$out" "$blk"
  check "sd: plan formats FAT32 BOOT and ext4 rootfs" bash -c 'grep -q "mkfs.vfat -F 32 -n BOOT ${2}p1" <<< "$1" && grep -q "mkfs.ext4 -F -q -L rootfs ${2}p2" <<< "$1"' _ "$out" "$blk"
  check "sd: plan copies the 3 boot files and extracts the rootfs" bash -c 'grep -q "BOOT.BIN .*boot.scr .*image.ub" <<< "$1" && grep -q "tar -xzpf .*rootfs.tar.gz --numeric-owner" <<< "$1"' _ "$out"
  rc=0; err="$(PATH="$P" FAKE_ROOT_SRC=/dev/lvsys "$T/sd_card_prepare.sh" --device "$blk" "${imgs[@]}" 2>&1)" || rc=$?
  check "sd: disk underneath / through LVM+LUKS refused" bash -c '[ "$1" -eq 1 ] && grep -q "underneath /" <<< "$2"' _ "$rc" "$err"
  rc=0; err="$(PATH="$P" FAKE_SWAP=/dev/swapdev "$T/sd_card_prepare.sh" --device "$blk" "${imgs[@]}" 2>&1)" || rc=$?
  check "sd: disk with active swap refused" bash -c '[ "$1" -eq 1 ] && grep -q "active swap" <<< "$2"' _ "$rc" "$err"
  rc=0; err="$(PATH="$P" FAKE_MOUNTED=1 "$T/sd_card_prepare.sh" --device "$blk" "${imgs[@]}" 2>&1)" || rc=$?
  check "sd: mounted partition refused, not unmounted" bash -c '[ "$1" -eq 1 ] && grep -q "unmount them yourself" <<< "$2"' _ "$rc" "$err"
fi

echo "-- board_uart.py (fake console on a pty)"
if python3 "$T/tests/test_board_uart.py" > "$tmp/uart.log" 2>&1; then ok "test_board_uart.py ($(grep -o 'Ran [0-9]* tests' "$tmp/uart.log"))"; else ko "test_board_uart.py"; cat "$tmp/uart.log"; fi

echo "scripts/board tests: $pass passed, $fail failed"
[ "$fail" -eq 0 ]
