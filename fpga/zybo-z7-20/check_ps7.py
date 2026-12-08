#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Compare the Zynq PS7 configuration of two hardware exports.

The deployed Linux image (FSBL, U-Boot, device tree of the V9 build) assumes
one exact PS7 configuration.  This tool checks that a rebuilt design keeps
every ``PCW_*`` parameter of the ``processing_system7`` cell identical to the
reference export, and generates ``ps7_v9.tcl`` from that export.

Usage:
  check_ps7.py compare REF DUT [--ignore PCW_NAME ...] [--expected FILE ...]
                    [--config FILE]
      REF, DUT: a Vivado .xsa (the hardware handoff inside is read) or a .hwh.
      With two .xsa, the generated ps7_init files are compared byte for byte too;
      with 'ps7init' entries in the expected files, a file may differ in the
      code lines that hold one of those texts (comments are then not compared).
      Exit status: 0 identical, 1 differences found, 2 unreadable input.
  check_ps7.py extract REF --defaults DEFAULTS.tsv -o ps7_v9.tcl
      DEFAULTS.tsv: "<PCW_NAME>\\t<value>" lines with the default values of a
      freshly created processing_system7 cell (tcl/ps7_defaults.tcl).
"""
from __future__ import print_function

import argparse
import hashlib
import os
import sys
import xml.etree.ElementTree as ET
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from expected_diffs import (InputError, is_expected, read_config,  # noqa: E402
                            read_expected, unmet_values)

# Parameters that Vivado 2022.1 refuses to set by hand (BD 41-737): they are
# propagated from the clock and interrupt nets connected to the PS7.  They are
# still compared, but never written into ps7_v9.tcl.
READ_ONLY = frozenset([
    "PCW_M_AXI_GP0_FREQMHZ", "PCW_M_AXI_GP1_FREQMHZ",
    "PCW_S_AXI_GP0_FREQMHZ", "PCW_S_AXI_GP1_FREQMHZ",
    "PCW_S_AXI_ACP_FREQMHZ",
    "PCW_S_AXI_HP0_FREQMHZ", "PCW_S_AXI_HP1_FREQMHZ",
    "PCW_S_AXI_HP2_FREQMHZ", "PCW_S_AXI_HP3_FREQMHZ",
    "PCW_NUM_F2P_INTR_INPUTS",
])


def read_hwh_bytes(path):
    """Return (name, bytes) of the top-level hardware handoff of PATH."""
    if not os.path.isfile(path):
        raise InputError("%s: no such file" % path)
    if not zipfile.is_zipfile(path):
        with open(path, "rb") as f:
            return os.path.basename(path), f.read()
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        name = None
        if "sysdef.xml" in names:
            root = ET.fromstring(z.read("sysdef.xml"))
            for f in root.iter("File"):
                if f.get("Type") == "HW_HANDOFF":
                    name = f.get("Name")
                    break
        if name is None:
            hwhs = [n for n in names if n.endswith(".hwh")]
            if len(hwhs) != 1:
                raise InputError("%s: cannot locate the hardware handoff" % path)
            name = hwhs[0]
        return name, z.read(name)


def load_hwh(path):
    """Parse the hardware handoff of PATH (.xsa or .hwh) into an XML root."""
    name, data = read_hwh_bytes(path)
    try:
        return ET.fromstring(data)
    except ET.ParseError as exc:
        raise InputError("%s (%s): %s" % (path, name, exc))


def ps7_params(path):
    """Return {PCW_NAME: value} of the processing_system7 cell in PATH."""
    root = load_hwh(path)
    cells = [m for m in root.iter("MODULE")
             if m.get("MODTYPE") == "processing_system7"]
    if len(cells) != 1:
        raise InputError("%s: expected one processing_system7, found %d"
                         % (path, len(cells)))
    params = {}
    for p in cells[0].find("PARAMETERS"):
        name = p.get("NAME")
        if name.startswith("PCW_"):
            params[name] = p.get("VALUE")
    return params


def compare(ref, dut, ignore=(), required=()):
    """Return (differences, ignored) between two {name: value} maps.

    Each difference is (name, ref_value, dut_value); a missing parameter is
    reported with the value None.
    """
    diffs, ignored = [], []
    for name in sorted(set(ref) | set(dut)):
        a, b = ref.get(name), dut.get(name)
        if a == b:
            continue
        expected = is_expected(name, dut, ignore, required)
        (ignored if expected else diffs).append((name, a, b))
    return diffs, ignored


PS7_INIT_FILES = ("ps7_init.c", "ps7_init.h", "ps7_init.tcl",
                  "ps7_init_gpl.c", "ps7_init_gpl.h")


def ps7_init_diffs(ref, dut, tokens=()):
    """Compare the PS initialisation files of two .xsa.

    Return None if the inputs are not both .xsa, else (differing, absent,
    tolerated): files that differ or exist on one side only, files absent from
    both, and {file: [(ref line, dut line)]} of the files that differ only in
    code lines allowed by TOKENS (see code_line_diffs).  These files (register
    writes for clocks, DDR, MIO) are generated from the PS7 configuration; the
    FSBL is built from them.
    """
    if not (zipfile.is_zipfile(ref) and zipfile.is_zipfile(dut)):
        return None
    diffs, absent, tolerated = [], [], {}
    with zipfile.ZipFile(ref) as za, zipfile.ZipFile(dut) as zb:
        for name in PS7_INIT_FILES:
            a = za.read(name) if name in za.namelist() else None
            b = zb.read(name) if name in zb.namelist() else None
            if a is None and b is None:
                absent.append(name)
            elif a != b:
                lines = None
                if a is not None and b is not None and tokens:
                    lines = code_line_diffs(name, a, b, tokens)
                if lines is None:
                    diffs.append(name)
                else:
                    tolerated[name] = lines
    return diffs, absent, tolerated


def code_lines(name, data):
    """The code lines of a ps7_init file: comment lines ("#" in Tcl, "//" in
    C) are left out; they describe the register values in words."""
    comment = "#" if name.endswith(".tcl") else "//"
    return [line for line in data.decode("latin-1").splitlines()
            if not line.strip().startswith(comment)]


def code_line_diffs(name, ref, dut, tokens):
    """[(ref line, dut line)] when REF and DUT, the bytes of one ps7_init file,
    have the same code lines except lines that contain one of TOKENS on both
    sides (expected 'ps7init' entries: a register address such as 0XF8000170,
    a define such as FPGA0_FREQ); None when any other code line differs."""
    a, b = code_lines(name, ref), code_lines(name, dut)
    if len(a) != len(b):
        return None
    pairs = []
    for x, y in zip(a, b):
        if x == y:
            continue
        if not any(t in x and t in y for t in tokens):
            return None
        pairs.append((x.strip(), y.strip()))
    return pairs


def tcl_brace(value):
    if "{" in value or "}" in value or "\\" in value:
        raise ValueError("value cannot be braced safely: %r" % value)
    return "{%s}" % value


def render_tcl(params, defaults, source):
    """Render ps7_v9.tcl: the settable parameters that differ from default."""
    keys = [k for k in sorted(params)
            if k not in READ_ONLY and defaults.get(k) != params[k]]
    lines = [
        "# SPDX-License-Identifier: Apache-2.0",
        "# Copyright (c) 2025-2026 Rocco Martino",
        "#",
        "# PS7 configuration of the deployed V9 hardware (Zybo Z7-20).",
        "# GENERATED by 'make ps7-tcl' (check_ps7.py extract) - do not edit.",
        "# Source: %s" % source,
        "# Content: every PCW_* parameter whose V9 value differs from the default",
        "# of a new processing_system7:5.5 cell in Vivado 2022.1, except the",
        "# read-only ones that Vivado propagates from the connected nets",
        "# (%d parameters)." % len(keys),
        "",
        "proc ps7_v9_config {} {",
        "  return [list \\",
    ]
    for k in keys:
        lines.append("    CONFIG.%s %s \\" % (k, tcl_brace(params[k])))
    lines += ["  ]", "}", ""]
    return "\n".join(lines)


def read_defaults(path):
    defaults = {}
    with open(path) as f:
        for line in f:
            line = line.rstrip("\n")
            if not line or line.startswith("#"):
                continue
            name, _, value = line.partition("\t")
            defaults[name] = value
    return defaults


def show(value):
    return "<missing>" if value is None else repr(value)


def cmd_compare(args):
    exp = read_expected(args.expected, read_config(args.config) if args.config else None)
    ref = ps7_params(args.ref)
    dut = ps7_params(args.dut)
    required = exp["require"]["pcw"]
    diffs, ignored = compare(ref, dut, list(args.ignore) + exp["pcw"], required)
    unmet = unmet_values(dut, required)
    print("check_ps7: %s (reference) vs %s" % (args.ref, args.dut))
    for f in exp["files"]:
        print("check_ps7: expected differences from %s" % f)
    print("check_ps7: %d PCW_* parameters compared, %d differences, %d ignored"
          % (len(set(ref) | set(dut)), len(diffs), len(ignored)))
    for name, a, b in diffs:
        print("  DIFF    %s: reference=%s design=%s" % (name, show(a), show(b)))
    for name, a, b in ignored:
        print("  ignored %s: reference=%s design=%s" % (name, show(a), show(b)))
    for name, wanted, found in unmet:
        print("  REQUIRED %s = %s: design=%s" % (name, wanted, show(found)))
    init = ps7_init_diffs(args.ref, args.dut, exp["ps7init"])
    if init is None:
        print("check_ps7: ps7_init: not compared (needs two .xsa)")
        return 1 if diffs or unmet else 0
    differing, absent, tolerated = init
    for name in differing:
        print("  DIFF    %s differs (or exists in one export only)" % name)
    for name in sorted(tolerated):
        lines = tolerated[name]
        print("  ignored %s: %d code lines differ, all expected (ps7init %s)"
              % (name, len(lines), " ".join(exp["ps7init"])))
        for x, y in sorted(set(lines)):
            print("            reference: %s" % x)
            print("            design:    %s" % y)
    same = len(PS7_INIT_FILES) - len(differing) - len(absent) - len(tolerated)
    if absent:
        print("check_ps7: ps7_init: %s absent in both exports (not compared)" % ", ".join(absent))
    if same:
        print("check_ps7: ps7_init: %d files identical" % same)
    return 1 if diffs or unmet or differing else 0


def cmd_extract(args):
    name, data = read_hwh_bytes(args.ref)
    params = ps7_params(args.ref)
    defaults = read_defaults(args.defaults)
    source = "%s:%s (sha256 %s)" % (os.path.basename(args.ref), name,
                                    hashlib.sha256(data).hexdigest()[:16])
    text = render_tcl(params, defaults, source)
    with open(args.output, "w") as f:
        f.write(text)
    print("check_ps7: wrote %s" % args.output)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd")
    c = sub.add_parser("compare", help="compare PCW_* of REF and DUT")
    c.add_argument("ref")
    c.add_argument("dut")
    c.add_argument("--ignore", action="append", default=[], metavar="PCW_NAME",
                   help="expected difference (glob), reported but not counted")
    c.add_argument("--expected", action="append", default=[], metavar="FILE",
                   help="expected-differences file; its 'pcw' entries are expected")
    c.add_argument("--config", metavar="FILE",
                   help="OUT/config.txt: values of ${KEY} in the expected files")
    e = sub.add_parser("extract", help="write ps7_v9.tcl from REF")
    e.add_argument("ref")
    e.add_argument("--defaults", required=True)
    e.add_argument("-o", "--output", required=True)
    args = ap.parse_args(argv)
    if args.cmd is None:
        ap.print_usage()
        return 2
    try:
        return cmd_compare(args) if args.cmd == "compare" else cmd_extract(args)
    except InputError as exc:
        print("check_ps7: error: %s" % exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
