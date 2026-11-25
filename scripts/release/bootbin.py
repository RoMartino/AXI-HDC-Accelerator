#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Split, describe and compare Zynq-7000 boot images (BOOT.BIN).

bootgen 2022.1 can split partitions only while it builds an image from a BIF
("-split"), not out of an existing BOOT.BIN, so this tool reads the header
tables (UG585 "Boot and Configuration", UG1283 "Bootgen User Guide") itself.

  bootbin.py info BOOT.BIN
  bootbin.py split BOOT.BIN DIR
      Writes every partition into DIR under its original image name and
      DIR/boot.bif, which rebuilds the same image with bootgen:
        - ELF images (FSBL, U-Boot) are re-wrapped into a one-segment ELF with
          the original load and execution address;
        - the device tree is trimmed back to its FDT size, so that bootgen
          pads it exactly as in the original;
        - the PL bitstream is written as <name>.bin (the stored, byte-swapped
          form) and its name into DIR/pl_partition; the BIF names <name>
          (e.g. system.bit), which the caller provides (make_bootbin.sh copies
          the new .bit there).
  bootbin.py compare REF NEW [--pl-bin FILE]
      Exit 0 when every partition (name, data, load/exec address, attributes)
      is identical; with --pl-bin the PL partition of NEW must instead equal
      FILE (a .bit.bin from "bootgen -process_bitstream bin").
"""
from __future__ import print_function

import argparse
import collections
import os
import struct
import sys

Partition = collections.namedtuple(
    "Partition", "name offset data load exec_addr attributes is_bootloader")

FDT_MAGIC = b"\xd0\x0d\xfe\xed"
DEST_PL = 2


class BootImageError(Exception):
    pass


def _u32(data, off):
    if off < 0 or off + 4 > len(data):
        raise BootImageError("offset 0x%x outside the image" % off)
    return struct.unpack_from("<I", data, off)[0]


def _image_name(data, off):
    """Image names are stored as big-endian 32-bit words, NUL terminated."""
    out = b""
    pos = off
    while pos + 4 <= len(data):
        word = data[pos:pos + 4][::-1]
        out += word
        if b"\0" in word:
            break
        pos += 4
    return out.split(b"\0")[0].decode("ascii")


def parse(data):
    """Return the partitions of a Zynq-7000 boot image, in image order."""
    if _u32(data, 0x20) != 0xAA995566 or data[0x24:0x28] != b"XNLX":
        raise BootImageError("not a Zynq-7000 boot image (no width detection / XNLX)")
    fsbl_offset = _u32(data, 0x30)
    iht = _u32(data, 0x98)
    total_images = _u32(data, iht + 0x04)
    ih_off = _u32(data, iht + 0x0C) * 4
    parts = []
    while ih_off:
        next_ih, first_pht, _, count = struct.unpack_from("<4I", data, ih_off)
        name = _image_name(data, ih_off + 0x10)
        if count != 1:
            raise BootImageError("image %s has %d partitions (only 1 supported)" % (name, count))
        e = struct.unpack_from("<16I", data, first_pht * 4)
        enc_len, unenc_len, total_len, load, exe, poff, attr = e[:7]
        if enc_len != unenc_len or attr & (1 << 15):
            raise BootImageError("partition %s is encrypted or authenticated" % name)
        off = poff * 4
        payload = data[off:off + total_len * 4]
        if len(payload) != total_len * 4:
            raise BootImageError("partition %s is truncated" % name)
        parts.append(Partition(name, off, payload, load, exe, attr, off == fsbl_offset))
        ih_off = next_ih * 4
        if len(parts) > total_images:
            raise BootImageError("image header chain longer than total_images")
    if len(parts) != total_images:
        raise BootImageError("found %d images, header says %d" % (len(parts), total_images))
    return parts


def read(path):
    with open(path, "rb") as f:
        return parse(f.read())


def destination(p):
    return (p.attributes >> 4) & 0xF


def elf32_arm(payload, load, entry):
    """A minimal executable ELF32 (ARM, little endian) with one PT_LOAD."""
    data_off = 0x1000
    ident = b"\x7fELF" + bytes([1, 1, 1, 0]) + bytes(8)
    header = ident + struct.pack("<HHIIIIIHHHHHH", 2, 40, 1, entry, 52, 0, 0x05000200,
                                 52, 32, 1, 40, 0, 0)
    phdr = struct.pack("<8I", 1, data_off, load, load, len(payload), len(payload), 7, 0x1000)
    head = header + phdr
    return head + bytes(data_off - len(head)) + payload


def split(path, outdir):
    parts = read(path)
    if not os.path.isdir(outdir):
        os.makedirs(outdir)
    bif = ["the_ROM_image:", "{"]
    for p in parts:
        target = os.path.join(outdir, p.name)
        if destination(p) == DEST_PL:
            if not p.name.endswith(".bit"):
                raise BootImageError("PL partition %s is not named *.bit" % p.name)
            with open(target + ".bin", "wb") as f:
                f.write(p.data)
            with open(os.path.join(outdir, "pl_partition"), "w") as f:
                f.write(p.name + "\n")
            bif.append("  %s" % p.name)
            continue
        if p.name.endswith(".elf"):
            with open(target, "wb") as f:
                f.write(elf32_arm(p.data, p.load, p.exec_addr))
            bif.append("  %s%s" % ("[bootloader] " if p.is_bootloader else "", p.name))
            continue
        if p.is_bootloader:
            raise BootImageError("bootloader %s is not an ELF image" % p.name)
        payload = p.data
        if payload[:4] == FDT_MAGIC:
            size = struct.unpack_from(">I", payload, 4)[0]
            if size <= len(payload):
                payload = payload[:size]
        with open(target, "wb") as f:
            f.write(payload)
        attrs = ["load=0x%x" % p.load]
        if p.exec_addr:
            attrs.append("startup=0x%x" % p.exec_addr)
        bif.append("  [%s] %s" % (", ".join(attrs), p.name))
    bif.append("}")
    with open(os.path.join(outdir, "boot.bif"), "w") as f:
        f.write("\n".join(bif) + "\n")
    return parts


def describe(p):
    return ("%-16s offset=0x%08x size=%8d load=0x%08x exec=0x%08x attr=0x%08x%s%s"
            % (p.name, p.offset, len(p.data), p.load, p.exec_addr, p.attributes,
               " bootloader" if p.is_bootloader else "",
               " PL" if destination(p) == DEST_PL else ""))


def compare(ref_parts, new_parts, pl_bin=None):
    """Return a list of human-readable differences."""
    diffs = []
    if len(ref_parts) != len(new_parts):
        return ["partition count %d vs %d" % (len(ref_parts), len(new_parts))]
    for a, b in zip(ref_parts, new_parts):
        for field in ("name", "load", "exec_addr", "attributes", "is_bootloader"):
            if getattr(a, field) != getattr(b, field):
                diffs.append("%s: %s %r vs %r" % (a.name, field, getattr(a, field),
                                                  getattr(b, field)))
        expected = pl_bin if (pl_bin is not None and destination(a) == DEST_PL) else a.data
        if b.data != expected:
            what = "PL partition differs from --pl-bin" if expected is pl_bin else "data differ"
            diffs.append("%s: %s (%d vs %d bytes)" % (a.name, what, len(expected), len(b.data)))
    return diffs


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd")
    i = sub.add_parser("info")
    i.add_argument("image")
    s = sub.add_parser("split")
    s.add_argument("image")
    s.add_argument("outdir")
    c = sub.add_parser("compare")
    c.add_argument("ref")
    c.add_argument("new")
    c.add_argument("--pl-bin")
    args = ap.parse_args(argv)
    try:
        if args.cmd == "info":
            for p in read(args.image):
                print(describe(p))
            return 0
        if args.cmd == "split":
            for p in split(args.image, args.outdir):
                print("split: " + describe(p))
            print("split: wrote %s" % os.path.join(args.outdir, "boot.bif"))
            return 0
        if args.cmd == "compare":
            pl = None
            if args.pl_bin:
                with open(args.pl_bin, "rb") as f:
                    pl = f.read()
            ref, new = read(args.ref), read(args.new)
            diffs = compare(ref, new, pl)
            for p in new:
                print("compare: " + describe(p))
            for d in diffs:
                print("compare: DIFF " + d)
            print("compare: %d partitions, %d differences%s"
                  % (len(new), len(diffs), " (PL checked against --pl-bin)" if pl else ""))
            return 1 if diffs else 0
    except (BootImageError, IOError, OSError) as exc:
        print("bootbin: error: %s" % exc, file=sys.stderr)
        return 2
    ap.print_usage()
    return 2


if __name__ == "__main__":
    sys.exit(main())
