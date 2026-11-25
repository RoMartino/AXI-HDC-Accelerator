#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Inspect and validate a Xilinx 7-series bitstream (.bit or bootgen .bit.bin).

Reads the .bit header (design, part, date) and, for both formats, the device
IDCODE written by the bitstream itself (type-1 write to the IDCODE register),
so a file built for another FPGA is refused before it gets near the board.

usage: bitinfo.py FILE [--expect-part xc7z020] [--fpga-manager] [--json]
exit:  0 valid (and matches --expect-part), 1 not a bitstream, 3 wrong part,
       4 --fpga-manager given and the file is a raw .bin that is not byte-swapped
         (the Zynq FPGA manager only accepts .bit or bootgen's .bit.bin)
"""
from __future__ import print_function

import argparse
import json
import struct
import sys

SYNC = b"\xaa\x99\x55\x66"
SYNC_SWAPPED = b"\x66\x55\x99\xaa"
IDCODE_WRITE = 0x30018001  # type 1, write, register IDCODE (0x0C), 1 word
IDCODES = {  # IDCODE with the version nibble cleared
    0x03722093: "xc7z010",
    0x03727093: "xc7z020",
    0x0362D093: "xc7a35t",
    0x03631093: "xc7a100t",
}


class BitError(Exception):
    pass


def _words(data, swapped):
    fmt = "<%dI" if swapped else ">%dI"
    n = len(data) // 4
    return struct.unpack(fmt % n, data[:4 * n])


def find_idcode(data, swapped):
    """IDCODE from the configuration packets after the sync word."""
    sync = SYNC_SWAPPED if swapped else SYNC
    pos = data.find(sync)
    if pos < 0:
        return None, -1
    # sync is word aligned relative to its own position
    words = _words(data[pos:pos + 4096], swapped)
    for i, w in enumerate(words[:-1]):
        if w == IDCODE_WRITE:
            return words[i + 1] & 0x0FFFFFFF, pos
    return None, pos


def parse_bit(data):
    if len(data) < 16 or data[:2] != b"\x00\x09" or data[2:11] != b"\x0f\xf0\x0f\xf0\x0f\xf0\x0f\xf0\x00":
        raise BitError("not a .bit file (bad header magic)")
    pos = 13  # 2 + 9 + 2 (0x0001)
    info = {"format": "bit"}
    names = {b"a": "design", b"b": "part", b"c": "date", b"d": "time"}
    while pos < len(data):
        key = data[pos:pos + 1]
        pos += 1
        if key == b"e":
            (n,) = struct.unpack(">I", data[pos:pos + 4])
            pos += 4
            info["data_offset"] = pos
            info["data_length"] = n
            if pos + n > len(data):
                raise BitError("truncated .bit file (data length %d, file has %d)" % (n, len(data) - pos))
            break
        if key not in names:
            raise BitError("unexpected .bit header field %r at %d" % (key, pos - 1))
        (n,) = struct.unpack(">H", data[pos:pos + 2])
        pos += 2
        info[names[key]] = data[pos:pos + n].rstrip(b"\x00").decode("ascii", "replace")
        pos += n
    if "data_offset" not in info:
        raise BitError("no bitstream data field in .bit file")
    payload = data[info["data_offset"]:info["data_offset"] + info["data_length"]]
    idc, _ = find_idcode(payload, swapped=False)
    info["idcode"] = idc
    return info


def parse_any(path):
    with open(path, "rb") as f:
        data = f.read()
    if data[:2] == b"\x00\x09":
        info = parse_bit(data)
    else:
        idc, pos = find_idcode(data[:1 << 20], swapped=True)
        if pos < 0:
            idc, pos = find_idcode(data[:1 << 20], swapped=False)
            if pos < 0:
                raise BitError("no sync word: not a bitstream")
            info = {"format": "bin (not byte-swapped: the Zynq FPGA manager needs bootgen -process_bitstream bin)"}
        else:
            info = {"format": "bit.bin"}
        info["idcode"] = idc
        info["data_length"] = len(data)
    info["file"] = path
    idc = info.get("idcode")
    info["device_from_idcode"] = IDCODES.get(idc, "unknown") if idc is not None else "unknown"
    if idc is not None:
        info["idcode"] = "0x%08x" % idc
    return info


def part_matches(info, expect):
    expect = expect.lower().replace("xc", "")
    dev = info.get("device_from_idcode", "unknown").replace("xc", "")
    hdr = info.get("part", "").lower().replace("xc", "")
    if dev != "unknown":
        return dev == expect, "idcode says %s" % info["device_from_idcode"]
    if hdr:
        return hdr.startswith(expect), "header part %s" % info["part"]
    return False, "device could not be determined"


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("file")
    p.add_argument("--expect-part", default=None, help="e.g. xc7z020")
    p.add_argument("--fpga-manager", action="store_true",
                   help="refuse raw .bin files that are not byte-swapped (exit 4)")
    p.add_argument("--json", action="store_true")
    a = p.parse_args(argv)
    try:
        info = parse_any(a.file)
    except (BitError, IOError, OSError, struct.error) as e:
        print("bitinfo: %s: %s" % (a.file, e), file=sys.stderr)
        return 1
    rc = 0
    if a.expect_part:
        ok, why = part_matches(info, a.expect_part)
        info["expected_part"] = a.expect_part
        info["part_ok"] = ok
        if not ok:
            print("bitinfo: %s is not for %s (%s)" % (a.file, a.expect_part, why), file=sys.stderr)
            rc = 3
    if a.fpga_manager and info.get("format") not in ("bit", "bit.bin"):
        print("bitinfo: %s is a raw bitstream that is not byte-swapped; the Zynq FPGA manager needs the "
              "bootgen -process_bitstream bin output (.bit.bin)" % a.file, file=sys.stderr)
        rc = 4
    if a.json:
        print(json.dumps(info, sort_keys=True))
    else:
        for k in sorted(info):
            print("%-20s %s" % (k, info[k]))
    return rc


if __name__ == "__main__":
    sys.exit(main())
