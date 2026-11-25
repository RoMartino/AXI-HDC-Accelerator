#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Compare a rebuilt hardware export with the reference (V9) export.

Checks, in order: the set of IP cells (instance name and VLNV), the IP
parameters (PS7 PCW_* excluded: see check_ps7.py), port connectivity, bus
interface connectivity, the address map and, for .xsa inputs, the used
resources recorded by Vivado (LUT, FF, BRAM, DSP) within a tolerance.

Usage:
  compare_hwh.py REF DUT [--tolerance PCT] [--ignore-param CELL.PARAM ...]
Exit status: 0 equivalent, 1 differences, 2 unreadable input.
"""
from __future__ import print_function

import argparse
import fnmatch
import os
import sys
import xml.etree.ElementTree as ET
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from check_ps7 import InputError, load_hwh  # noqa: E402

EXTERNAL = "<external>"
IGNORED_PARAMS = ("*.Component_Name", "processing_system7_0.PCW_*")


def modules(root):
    return {m.get("INSTANCE"): m for m in root.iter("MODULE")}


def peer_name(inst, names):
    if inst in names:
        return inst
    return EXTERNAL  # External_Ports or the "<design>_imp" top level


def cell_set(mods):
    return {inst: m.get("VLNV") for inst, m in mods.items()}


def parameters(mods):
    out = {}
    for inst, m in mods.items():
        ps = m.find("PARAMETERS")
        for p in (ps if ps is not None else []):
            out["%s.%s" % (inst, p.get("NAME"))] = p.get("VALUE")
    return out


def port_connectivity(root, mods):
    names = set(mods)
    out = {}
    for inst, m in mods.items():
        ports = m.find("PORTS")
        for p in (ports if ports is not None else []):
            peers = sorted("%s.%s" % (peer_name(c.get("INSTANCE"), names), c.get("PORT"))
                           for c in p.iter("CONNECTION"))
            out["%s.%s" % (inst, p.get("NAME"))] = ", ".join(peers) or "<unconnected>"
    ext = root.find("EXTERNALPORTS")
    for p in (ext if ext is not None else []):
        peers = sorted("%s.%s" % (c.get("INSTANCE"), c.get("PORT")) for c in p.iter("CONNECTION"))
        out["%s.%s" % (EXTERNAL, p.get("NAME"))] = ", ".join(peers) or "<unconnected>"
    return out


def bus_connectivity(mods):
    members = {}
    ifs = []
    for inst, m in mods.items():
        bis = m.find("BUSINTERFACES")
        for b in (bis if bis is not None else []):
            key = "%s.%s" % (inst, b.get("NAME"))
            ifs.append((key, b.get("BUSNAME"), b.get("TYPE"), b.get("VLNV")))
            if b.get("BUSNAME") not in (None, "__NOC__"):
                members.setdefault(b.get("BUSNAME"), []).append(key)
    out = {}
    for key, bus, typ, vlnv in ifs:
        peers = sorted(k for k in members.get(bus, []) if k != key)
        out[key] = "%s %s -> %s" % (typ, vlnv, ", ".join(peers) or "<unconnected>")
    return out


def address_map(mods):
    out = {}
    for inst, m in mods.items():
        mm = m.find("MEMORYMAP")
        for r in (mm if mm is not None else []):
            key = "%s.%s -> %s.%s/%s" % (inst, r.get("MASTERBUSINTERFACE"), r.get("INSTANCE"),
                                         r.get("SLAVEBUSINTERFACE"), r.get("ADDRESSBLOCK"))
            out[key] = "%s-%s" % (r.get("BASEVALUE"), r.get("HIGHVALUE"))
    return out


def used_resources(path):
    if not zipfile.is_zipfile(path):
        return None
    with zipfile.ZipFile(path) as z:
        if "sysdef.xml" not in z.namelist():
            return None
        node = ET.fromstring(z.read("sysdef.xml")).find("USEDRESOURCES")
    if node is None:
        return None
    return {k: float(v) for k, v in node.attrib.items()}


def diff_maps(ref, dut, ignore=()):
    diffs = []
    for key in sorted(set(ref) | set(dut)):
        if any(fnmatch.fnmatchcase(key, pat) for pat in ignore):
            continue
        if ref.get(key) != dut.get(key):
            diffs.append((key, ref.get(key), dut.get(key)))
    return diffs


def show(v):
    return "<missing>" if v is None else repr(v)


def report(title, diffs, total):
    if diffs:
        print("[%s] %d differences (of %d)" % (title, len(diffs), total))
        for key, a, b in diffs:
            print("   DIFF %s: reference=%s design=%s" % (key, show(a), show(b)))
    else:
        print("[%s] OK (%d compared)" % (title, total))
    return bool(diffs)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("ref")
    ap.add_argument("dut")
    ap.add_argument("--tolerance", type=float, default=5.0,
                    help="allowed utilization difference in percent (default 5)")
    ap.add_argument("--ignore-param", action="append", default=[], metavar="CELL.PARAM",
                    help="parameter excluded from the comparison (glob)")
    args = ap.parse_args(argv)
    try:
        roots = [load_hwh(p) for p in (args.ref, args.dut)]
    except InputError as exc:
        print("compare_hwh: error: %s" % exc, file=sys.stderr)
        return 2
    mods = [modules(r) for r in roots]
    print("compare_hwh: %s (reference) vs %s" % (args.ref, args.dut))
    bad = False
    a, b = cell_set(mods[0]), cell_set(mods[1])
    bad |= report("cells", diff_maps(a, b), len(set(a) | set(b)))
    a, b = parameters(mods[0]), parameters(mods[1])
    ignore = list(IGNORED_PARAMS) + args.ignore_param
    bad |= report("parameters", diff_maps(a, b, ignore), len(set(a) | set(b)))
    a, b = port_connectivity(roots[0], mods[0]), port_connectivity(roots[1], mods[1])
    bad |= report("ports", diff_maps(a, b), len(set(a) | set(b)))
    a, b = bus_connectivity(mods[0]), bus_connectivity(mods[1])
    bad |= report("bus interfaces", diff_maps(a, b), len(set(a) | set(b)))
    a, b = address_map(mods[0]), address_map(mods[1])
    bad |= report("address map", diff_maps(a, b), len(set(a) | set(b)))

    ua, ub = used_resources(args.ref), used_resources(args.dut)
    if ua is None or ub is None:
        print("[utilization] skipped (needs two .xsa with sysdef.xml)")
    else:
        for key in sorted(set(ua) | set(ub)):
            r, d = ua.get(key, 0.0), ub.get(key, 0.0)
            pct = 0.0 if r == d else (float("inf") if r == 0 else 100.0 * (d - r) / r)
            ok = abs(pct) <= args.tolerance
            bad |= not ok
            print("[utilization] %-4s reference=%g design=%g (%+.1f %%) %s"
                  % (key, r, d, pct, "OK" if ok else "OUT OF +-%g %%" % args.tolerance))
    print("RESULT: %s" % ("DIFFERENT" if bad else "EQUIVALENT"))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
