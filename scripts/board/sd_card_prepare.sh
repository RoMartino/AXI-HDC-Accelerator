#!/bin/bash
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
# FOR THE USER TO RUN WITH SUDO.  DESTRUCTIVE: ERASES THE SELECTED DEVICE.
#
# Prepares a microSD card for the Zybo Z7-20 from the prebuilt PetaLinux 2022.1
# images in petalinux/: partition 1 FAT32 (BOOT.BIN, boot.scr, image.ub),
# partition 2 ext4 (rootfs.tar.gz extracted; the kernel mounts it as
# root=/dev/mmcblk0p2).
set -euo pipefail

here="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
repo="$(cd "$here/../.." && pwd)"

usage() {
  cat <<EOF
usage: sudo $0 --device /dev/sdX [--yes] [options]

DRY RUN BY DEFAULT: checks the device and prints every command. With --yes it
asks you to type the device name, then ERASES IT and writes the card.

  --device DEV        whole-disk device of the card reader (e.g. /dev/sdb,
                      /dev/mmcblk0). Find it with: lsblk -o NAME,SIZE,MODEL,TRAN,RM
  --yes               really do it (after the typed confirmation)
  --boot-mib N        size of the FAT32 boot partition (default 512)
  --images DIR        directory with BOOT.BIN boot.scr image.ub
                      (default $repo/petalinux/boot)
  --rootfs TAR        root filesystem tarball
                      (default $repo/petalinux/rootfs/rootfs.tar.gz)
  --max-gib N         refuse devices larger than N GiB (default 128)
  --allow-fixed       accept a device that is neither removable nor USB/MMC
  --print-sfdisk      print the partition table script and exit
  -h, --help          this help

Refuses: non-block devices, partitions, any disk underneath / /boot /boot/efi
/home /usr /var or an active swap (full lsblk ancestry, so LVM/LUKS stacks are
covered), a card with a mounted partition (unmount it yourself first), NVMe
disks, devices larger than --max-gib, and (without --allow-fixed) disks that
are not removable/USB/MMC.
EOF
}

device="" yes=0 boot_mib=512 images="$repo/petalinux/boot" rootfs="$repo/petalinux/rootfs/rootfs.tar.gz"
max_gib=128 allow_fixed=0 print_sfdisk=0
while [ $# -gt 0 ]; do
  case "$1" in
    --device) device="${2:?}"; shift 2 ;;
    --yes) yes=1; shift ;;
    --boot-mib) boot_mib="${2:?}"; shift 2 ;;
    --images) images="${2:?}"; shift 2 ;;
    --rootfs) rootfs="${2:?}"; shift 2 ;;
    --max-gib) max_gib="${2:?}"; shift 2 ;;
    --allow-fixed) allow_fixed=1; shift ;;
    --print-sfdisk) print_sfdisk=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "sd_card_prepare.sh: unknown argument '$1'" >&2; usage >&2; exit 2 ;;
  esac
done
case "$boot_mib" in ''|*[!0-9]*) echo "--boot-mib must be an integer" >&2; exit 2 ;; esac
case "$max_gib" in ''|*[!0-9]*) echo "--max-gib must be an integer" >&2; exit 2 ;; esac
[ "$boot_mib" -ge 64 ] || { echo "--boot-mib must be >= 64" >&2; exit 2; }

sfdisk_script() {
  cat <<EOF
label: dos
unit: sectors

start=2048, size=$((boot_mib * 2048)), type=c, bootable
start=$((2048 + boot_mib * 2048)), type=83
EOF
}
if [ "$print_sfdisk" -eq 1 ]; then sfdisk_script; exit 0; fi

die() { echo "sd_card_prepare.sh: $*" >&2; exit 1; }
run() {  # prints, and executes only with --yes
  printf '+'
  printf ' %q' "$@"
  printf '\n'
  if [ "$yes" -eq 1 ]; then "$@"; fi
}

[ -n "$device" ] || { usage >&2; exit 2; }
for f in BOOT.BIN boot.scr image.ub; do [ -f "$images/$f" ] || die "missing $images/$f"; done
[ -f "$rootfs" ] || die "missing $rootfs"
for t in lsblk findmnt sfdisk wipefs mkfs.vfat mkfs.ext4 tar sha256sum blockdev; do
  command -v "$t" >/dev/null 2>&1 || die "missing tool: $t (dosfstools for mkfs.vfat, util-linux, e2fsprogs)"
done

# ---------------------------------------------------------------- checks ----
[ -b "$device" ] || die "$device is not a block device"
dev="$(readlink -f "$device")"
name="$(basename "$dev")"
type="$(lsblk -dno TYPE "$dev")"
[ "$type" = "disk" ] || die "$dev is a '$type', not a whole disk (give /dev/sdX, not /dev/sdX1)"
case "$name" in nvme*) die "$dev is an NVMe disk: refusing" ;; esac
size_b="$(lsblk -bdno SIZE "$dev")"
[ "$size_b" -gt 0 ] || die "$dev has size 0 (no card in the reader?)"
[ "$size_b" -le $((max_gib * 1024 * 1024 * 1024)) ] || die "$dev is $((size_b / 1024 / 1024 / 1024)) GiB > --max-gib $max_gib: refusing"
rm_flag="$(lsblk -dno RM "$dev" | tr -d ' ')"
tran="$(lsblk -dno TRAN "$dev" | tr -d ' ')"
if [ "$rm_flag" != "1" ] && [ "$tran" != "usb" ] && [ "$tran" != "mmc" ] && [[ "$name" != mmcblk* ]]; then
  [ "$allow_fixed" -eq 1 ] || die "$dev is not removable (RM=$rm_flag, TRAN=${tran:-none}): refusing (--allow-fixed to override)"
fi
# Every block device underneath $1 (itself, partitions, LVM/LUKS layers...).
ancestry() { lsblk -nrso NAME "$1" 2>/dev/null || true; }
for mp in / /boot /boot/efi /home /usr /var; do
  src="$(findmnt -no SOURCE "$mp" 2>/dev/null | head -n1 || true)"
  src="${src%%\[*}"  # btrfs: /dev/x[/subvol]
  case "$src" in /dev/*) ;; *) continue ;; esac
  if ancestry "$src" | grep -qx "$name"; then
    die "$dev is underneath $mp ($src): this is a system disk, refusing"
  fi
done
while read -r sw; do
  case "$sw" in /dev/*) ;; *) continue ;; esac
  if ancestry "$sw" | grep -qx "$name"; then die "$dev carries the active swap $sw: refusing"; fi
done < <(swapon --show=NAME --noheadings 2>/dev/null || true)
mounted="$(lsblk -lno NAME,MOUNTPOINT "$dev" | awk 'NF >= 2 { print "/dev/" $1 " on " $2 }')"
if [ -n "$mounted" ]; then
  die "partitions of $dev are mounted; unmount them yourself first (nothing is unmounted automatically):
$mounted"
fi
case "$name" in
  mmcblk*|loop*) p1="${dev}p1" p2="${dev}p2" ;;
  *) p1="${dev}1" p2="${dev}2" ;;
esac
[ "$((size_b / 1024 / 1024))" -gt $((boot_mib + 2048)) ] || die "$dev is too small (need > $((boot_mib + 2048)) MiB)"

echo "target device (EVERYTHING ON IT WILL BE ERASED):"
lsblk -o NAME,SIZE,MODEL,SERIAL,TRAN,RM,FSTYPE,LABEL,MOUNTPOINT "$dev" || true
echo "boot files: $images/{BOOT.BIN,boot.scr,image.ub}"
echo "rootfs:     $rootfs"

if [ "$yes" -eq 1 ]; then
  [ "$(id -u)" -eq 0 ] || die "run it with sudo"
  printf 'Type the device name (%s) to erase it, anything else aborts: ' "$dev"
  read -r answer
  [ "$answer" = "$dev" ] || die "aborted, nothing was written"
else
  echo
  echo "DRY RUN: nothing will be written. Commands that --yes would run:"
fi

# --------------------------------------------------------------- actions ----
run wipefs -a "$dev"
if [ "$yes" -eq 1 ]; then
  echo "+ sfdisk $dev <<EOF"; sfdisk_script; echo "EOF"
  sfdisk_script | sfdisk --wipe always "$dev"
else
  echo "+ sfdisk --wipe always $dev <<EOF"; sfdisk_script | sed 's/^/  /'; echo "EOF"
fi
run blockdev --rereadpt "$dev"
command -v udevadm >/dev/null && run udevadm settle
run mkfs.vfat -F 32 -n BOOT "$p1"
run mkfs.ext4 -F -q -L rootfs "$p2"
if [ "$yes" -eq 1 ]; then mnt="$(mktemp -d /tmp/zybo-sd.XXXXXX)"; else mnt="/tmp/zybo-sd.XXXXXX"; fi
trap 'mountpoint -q "$mnt/boot" && umount "$mnt/boot"; mountpoint -q "$mnt/root" && umount "$mnt/root"; rmdir "$mnt/boot" "$mnt/root" "$mnt" 2>/dev/null || true' EXIT
run mkdir -p "$mnt/boot" "$mnt/root"
run mount "$p1" "$mnt/boot"
run cp "$images/BOOT.BIN" "$images/boot.scr" "$images/image.ub" "$mnt/boot/"
run sync
if [ "$yes" -eq 1 ]; then
  for f in BOOT.BIN boot.scr image.ub; do
    a="$(sha256sum < "$images/$f")" b="$(sha256sum < "$mnt/boot/$f")"
    [ "$a" = "$b" ] || die "$f copy differs from the source"
  done
  echo "boot files verified (sha256)"
fi
run umount "$mnt/boot"
run mount "$p2" "$mnt/root"
run tar -xzpf "$rootfs" --numeric-owner -C "$mnt/root"
run sync
if [ "$yes" -eq 1 ]; then
  [ -f "$mnt/root/etc/hostname" ] || die "rootfs extraction looks wrong (no etc/hostname)"
  echo "rootfs hostname: $(cat "$mnt/root/etc/hostname")"
fi
run umount "$mnt/root"
if [ "$yes" -eq 1 ]; then
  echo "done: remove the card and insert it in the Zybo (boot jumper JP5 on SD)."
else
  echo "dry run complete."
fi
