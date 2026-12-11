#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
#
# Assembles the files of a GitHub release in <out>/ (docs/getting-started.md describes them):
#
#   hdc-accel-<version>-zybo-z7-20-sd-card.zip     boot files, root file system, SD and clock scripts
#   hdc-accel-<version>-zybo-z7-20-bitstreams.zip  bitstream, XSA, ps7_init.tcl, BOOT.BIN per build
#   hdc-accel-<version>-sw-armhf.tar.gz            the programs built for the board, tutorial, Iris
#
#   scripts/release/make_release.sh --version 2.0.0 --out dist --sw-build build/sw-cross \
#       --bitstream simd4=build/fpga/rtl-simd4-cb16-aw16-100mhz \
#       --bitstream simd8=build/fpga/rtl-simd8-cb16-aw16-100mhz \
#       --bitstream simd16=build/fpga/rtl-simd16-cb16-aw16-100mhz --sd simd16
#
# Each --bitstream is NAME=<build directory of fpga/zybo-z7-20> (with a passed timing gate); --sd
# names the one whose BOOT.BIN goes on the SD card. --sw-build is a cross build of sw/ in
# Release (cmake/toolchains/arm-linux-gnueabihf-vitis.cmake). The source archives are the ones
# GitHub makes from the tag (.gitattributes, export-ignore).
set -euo pipefail
repo=$(cd "$(dirname "$(readlink -f "$0")")/../.." && pwd)
version="" out="" sw="" sd=""
declare -a bits=()
while [ $# -gt 0 ]; do
  case "$1" in
    --version) version=$2; shift 2 ;;
    --out) out=$2; shift 2 ;;
    --sw-build) sw=$2; shift 2 ;;
    --bitstream) bits+=("$2"); shift 2 ;;
    --sd) sd=$2; shift 2 ;;
    -h|--help) sed -n '4,19p' "$0"; exit 0 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done
if [ -z "$version" ] || [ -z "$out" ] || [ -z "$sw" ] || [ -z "$sd" ] || [ ${#bits[@]} -eq 0 ]; then
  echo "missing arguments (see --help)" >&2; exit 2
fi
programs=(hdc-info hdc-selftest hdc-train hdc-predict hdc-bench hdc-example-quickstart)
strip=${STRIP:-$HOME/Programmi/Xilinx/Vitis/2022.1/gnu/aarch32/lin/gcc-arm-linux-gnueabi/bin/arm-linux-gnueabihf-strip}

mkdir -p "$out"
out=$(cd "$out" && pwd)
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
sums() {
  local list
  list=$(cd "$1" && find . -type f -printf '%P\n' | sort)
  (cd "$1" && xargs -d '\n' sha256sum <<< "$list" > SHA256SUMS)
}
need() { [ -f "$1" ] || { echo "missing $1" >&2; exit 1; }; }

# --- bitstreams ------------------------------------------------------------------------------
name="hdc-accel-$version-zybo-z7-20-bitstreams"
b="$stage/$name"
sd_bootbin=""
for spec in "${bits[@]}"; do
  cfg=${spec%%=*} dir=${spec#*=}
  for f in hdc_zybo.bit hdc_zybo.xsa ps7_init.tcl boot/BOOT.BIN config.txt provenance.txt \
           reports/summary.tsv reports/timing.ok; do need "$dir/$f"; done
  [ ! -e "$dir/TIMING_NOT_MET.txt" ] || { echo "$dir: timing not met" >&2; exit 1; }
  mkdir -p "$b/$cfg"
  cp "$dir/hdc_zybo.bit" "$dir/hdc_zybo.xsa" "$dir/ps7_init.tcl" "$dir/boot/BOOT.BIN" \
     "$dir/provenance.txt" "$dir/reports/summary.tsv" "$b/$cfg/"
  grep -v -E '^(OUT|IP_REPO)=' "$dir/config.txt" > "$b/$cfg/config.txt"   # no local paths
  [ "$cfg" = "$sd" ] && sd_bootbin="$dir/boot/BOOT.BIN"
done
[ -n "$sd_bootbin" ] || { echo "--sd $sd is not one of the --bitstream names" >&2; exit 1; }
cat > "$b/README.txt" <<EOF
HDC accelerator $version: FPGA builds for the Digilent Zybo Z7-20 (xc7z020clg400-1)

One directory per configuration (SIMD = 32-bit lanes per row; COUNTER_BITS 16, 4 banks of 64 KiB):
  hdc_zybo.bit    bitstream (JTAG or fpgautil)
  hdc_zybo.xsa    hardware export (Vivado/Vitis 2022.1), bitstream included
  ps7_init.tcl    PS initialisation for JTAG loading
  BOOT.BIN        FSBL + U-Boot + this bitstream: copy it onto the FAT32 partition of the SD card
  config.txt      build configuration (profile, generics, clock)
  provenance.txt  Vivado version, board part, git commit
  summary.tsv     timing (WNS/WHS), resources, power estimate

Built with the scripted flow of fpga/zybo-z7-20 at FCLK0 = 100 MHz (timing met). The FSBL in
BOOT.BIN starts the PL at 50 MHz: run fclk0-100mhz.sh (in the SD-card archive) after boot.
See docs/getting-started.md and docs/hardware-build.md in the sources.
EOF
sums "$b"
(cd "$stage" && zip -qr "$out/$name.zip" "$name")

# --- SD card ---------------------------------------------------------------------------------
name="hdc-accel-$version-zybo-z7-20-sd-card"
s="$stage/$name"
mkdir -p "$s/boot"
for f in petalinux/boot/image.ub petalinux/boot/boot.scr petalinux/rootfs/rootfs.tar.gz \
         scripts/board/sd_card_prepare.sh scripts/release/fclk0-100mhz.sh; do need "$repo/$f"; done
cp "$sd_bootbin" "$s/boot/BOOT.BIN"
cp "$repo/petalinux/boot/image.ub" "$repo/petalinux/boot/boot.scr" "$s/boot/"
cp "$repo/petalinux/rootfs/rootfs.tar.gz" "$s/"
cp "$repo/scripts/board/sd_card_prepare.sh" "$repo/scripts/release/fclk0-100mhz.sh" "$s/"
cat > "$s/README.txt" <<EOF
HDC accelerator $version: bootable microSD files for the Digilent Zybo Z7-20

  boot/BOOT.BIN      FSBL, U-Boot and the v2 bitstream ($sd)
  boot/image.ub      Linux kernel 5.15 and device tree (reserved memory 0x30000000-0x37ffffff
                     for the DMA buffers)
  boot/boot.scr      U-Boot script
  rootfs.tar.gz      PetaLinux 2022.1 root file system (mounted as /dev/mmcblk0p2)
  sd_card_prepare.sh writes a card: sudo ./sd_card_prepare.sh --device /dev/sdX \\
                       --images boot --rootfs rootfs.tar.gz [--yes]   (dry run without --yes)
  fclk0-100mhz.sh    on the board, after boot: sets the PL clock to 100 MHz (the FSBL starts it
                     at 50 MHz)

Boot: jumper JP5 on SD, serial console /dev/ttyUSB1 at 115200 8N1, log in as "petalinux" (the
image asks for a new password at the first login; use sudo for /dev/mem).
Then follow docs/getting-started.md (programs in hdc-accel-$version-sw-armhf.tar.gz).

The Linux images contain GPL software (Linux, U-Boot, BusyBox and other packages of the
PetaLinux 2022.1 root file system, built with AMD/Xilinx PetaLinux 2022.1); their sources are
available from AMD/Xilinx. See NOTICE in the sources.
EOF
sums "$s"
(cd "$stage" && zip -qr "$out/$name.zip" "$name")

# --- programs for the board ------------------------------------------------------------------
name="hdc-accel-$version-sw-armhf"
w="$stage/$name"
mkdir -p "$w/bin" "$w/iris"
for p in "${programs[@]}"; do need "$sw/$p"; cp "$sw/$p" "$w/bin/"; done
if [ -x "$strip" ]; then "$strip" "$w"/bin/*; fi
file "$w/bin/hdc-selftest" | grep -q "ARM" || { echo "$sw is not an ARM build" >&2; exit 1; }
cp "$repo/docs/tutorial/hdc_tutorial.py" "$w/"
cp "$repo/datasets/iris/train.csv" "$repo/datasets/iris/test.csv" "$w/iris/"
cat > "$w/README.txt" <<EOF
HDC accelerator $version: programs for the Zybo Z7-20 (Linux armhf, PetaLinux 2022.1:
glibc >= 2.34, libstdc++.so.6.0.29), built with the g++ 11.2 of Vitis 2022.1 in Release.

  bin/hdc-info       identity and configuration (--hw), model header (--model)
  bin/hdc-selftest   every operation of the accelerator against the software model (--hw)
  bin/hdc-train      single-pass training from a CSV (--hw: on the accelerator)
  bin/hdc-predict    accuracy and confusion matrix of a model (--hw)
  bin/hdc-bench      time per instruction and transfer bandwidth (--hw)
  bin/hdc-example-quickstart   the example of sw/examples/quickstart.cpp (--hw iris)
  hdc_tutorial.py    step-by-step Python tutorial (in Italian, standard library only)
  iris/              the Iris example (datasets/prepare.py format)

All programs accept --help and --sim (a simulated accelerator, no hardware needed). On the board
run them as root (sudo): they map the registers through /dev/mem. Quick check:
  sudo ./bin/hdc-selftest --hw
  sudo ./bin/hdc-train --hw --train iris/train.csv --model iris.hdcm --seed 20261203
  sudo ./bin/hdc-predict --hw --model iris.hdcm --test iris/test.csv     # 90.0 % (27/30)
See docs/getting-started.md and docs/software.md in the sources.
EOF
sums "$w"
(cd "$stage" && tar -czf "$out/$name.tar.gz" --owner=0 --group=0 "$name")

(cd "$out" && sha256sum hdc-accel-"$version"-* | tee "SHA256SUMS-$version")
