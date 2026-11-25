#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
#
# Build the boot files of a new bitstream for the V9 Linux image (Zybo Z7-20):
#
#   OUT/BOOT.BIN       V9 BOOT.BIN with only the PL bitstream replaced (FSBL,
#                      U-Boot and device tree are taken unchanged from --ref)
#   OUT/<name>.bit.bin the bitstream for run-time loading with fpgautil
#                      ("fpgautil -b <name>.bit.bin"), bootgen -process_bitstream
#   OUT/parts/         partitions of --ref and the BIF used to rebuild it
#   OUT/bitbin/        input of the .bit.bin conversion
#   OUT/SHA256SUMS
#
# Usage: make_bootbin.sh --bit <design.bit> --out <dir> [--ref <BOOT.BIN>]
#   --ref defaults to petalinux/boot/BOOT.BIN (V9).  bootgen is taken from PATH
#   or from $VIVADO_SETTINGS (default ~/Programmi/Xilinx/Vivado/2022.1/settings64.sh).
# The result is verified: every partition except the bitstream must be
# identical to --ref, and the bitstream partition must equal <name>.bit.bin.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo="$(cd "$here/../.." && pwd)"
ref="$repo/petalinux/boot/BOOT.BIN"
bit=""
out=""

usage() { awk 'NR > 3 && /^#/ { sub(/^# ?/, ""); print; next } NR > 3 { exit }' "$0"; exit 2; }
while [ $# -gt 0 ]; do
  case "$1" in
    --bit) bit="$2"; shift 2 ;;
    --out) out="$2"; shift 2 ;;
    --ref) ref="$2"; shift 2 ;;
    -h|--help) usage ;;
    *) echo "make_bootbin: unknown argument $1" >&2; usage ;;
  esac
done
[ -n "$bit" ] && [ -n "$out" ] || usage
[ -f "$bit" ] || { echo "make_bootbin: bitstream $bit not found" >&2; exit 1; }
[ -f "$ref" ] || { echo "make_bootbin: reference boot image $ref not found" >&2; exit 1; }
case "$bit" in *.bit) ;; *) echo "make_bootbin: --bit must be a .bit file" >&2; exit 1 ;; esac

if ! command -v bootgen >/dev/null 2>&1; then
  settings="${VIVADO_SETTINGS:-$HOME/Programmi/Xilinx/Vivado/2022.1/settings64.sh}"
  [ -f "$settings" ] || { echo "make_bootbin: bootgen not in PATH and $settings missing" >&2; exit 1; }
  # shellcheck disable=SC1090
  source "$settings" >/dev/null
fi

python=(python3 -I "$here/bootbin.py")
bit="$(cd "$(dirname "$bit")" && pwd)/$(basename "$bit")"
ref="$(cd "$(dirname "$ref")" && pwd)/$(basename "$ref")"
name="$(basename "$bit" .bit)"
mkdir -p "$out"
out="$(cd "$out" && pwd)"
case "$bit" in "$out/parts/"*|"$out/bitbin/"*)
  echo "make_bootbin: --bit must not be inside $out/parts or $out/bitbin" >&2; exit 1 ;;
esac
rm -rf "$out/parts" "$out/bitbin" "$out/BOOT.BIN" "$out/$name.bit.bin" "$out/SHA256SUMS"

# 1. Partitions of the reference image and the BIF that rebuilds it.
"${python[@]}" split "$ref" "$out/parts"
[ -f "$out/parts/pl_partition" ] || { echo "make_bootbin: no PL partition in $ref" >&2; exit 1; }
pl_name="$(cat "$out/parts/pl_partition")"

# 2. Replace the bitstream (keeping the original image name) and rebuild.
cp "$bit" "$out/parts/$pl_name"
(cd "$out/parts" && bootgen -arch zynq -image boot.bif -o "$out/BOOT.BIN" -w on)

# 3. Bitstream for fpgautil (bootgen writes <name>.bit.bin next to the .bit).
mkdir -p "$out/bitbin"
cp "$bit" "$out/bitbin/$name.bit"
printf 'all:\n{\n  %s.bit\n}\n' "$name" > "$out/bitbin/$name.bif"
(cd "$out/bitbin" && bootgen -arch zynq -image "$name.bif" -process_bitstream bin -w on)
[ -f "$out/bitbin/$name.bit.bin" ] || { echo "make_bootbin: bootgen did not write $name.bit.bin" >&2; exit 1; }
mv "$out/bitbin/$name.bit.bin" "$out/$name.bit.bin"

# 4. Verification against the reference.
"${python[@]}" compare "$ref" "$out/BOOT.BIN" --pl-bin "$out/$name.bit.bin"

(cd "$out" && sha256sum BOOT.BIN "$name.bit.bin" > SHA256SUMS)
echo "make_bootbin: wrote $out/BOOT.BIN and $out/$name.bit.bin"
