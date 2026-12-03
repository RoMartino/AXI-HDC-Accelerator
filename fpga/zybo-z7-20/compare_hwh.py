#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Compare a rebuilt hardware export with the reference (V9) export.

Checks, in order: the set of IP cells (instance name and VLNV), the IP
parameters (PS7 PCW_* excluded: see check_ps7.py), port connectivity (as a set
of edges "CELL.PORT -- CELL.PORT"), bus interface connectivity, the address
map and, for .xsa inputs with recorded resources, the used resources
(LUT, FF, BRAM, DSP) within a tolerance.

Expected differences come from expected-differences files (expected_diffs.py,
fpga/zybo-z7-20/expected/) or from --ignore-* globs; they are listed as
"ignored" and do not count.

Usage:
  compare_hwh.py REF DUT [--expected FILE ...] [--config FILE] [--tolerance PCT]
                 [--ignore-param CELL.PARAM ...] [--ignore-port CELL.PORT ...]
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
from check_ps7 import load_hwh  # noqa: E402
from expected_diffs import (InputError, is_expected, read_config,  # noqa: E402
                            read_expected, unmet_values)

EXTERNAL = "<external>"
UNCONNECTED = "<unconnected>"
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


def edge(a, b):
    return " -- ".join(sorted((a, b))) if b != UNCONNECTED else "%s -- %s" % (a, b)


def port_edges(root, mods):
    """Every connection as an edge between two endpoints; unconnected ports
    appear as "CELL.PORT -- <unconnected>"."""
    names = set(mods)
    edges = set()
    for inst, m in mods.items():
        ports = m.find("PORTS")
        for p in (ports if ports is not None else []):
            here = "%s.%s" % (inst, p.get("NAME"))
            peers = ["%s.%s" % (peer_name(c.get("INSTANCE"), names), c.get("PORT"))
                     for c in p.iter("CONNECTION")]
            edges.update(edge(here, q) for q in (peers or [UNCONNECTED]))
    ext = root.find("EXTERNALPORTS")
    for p in (ext if ext is not None else []):
        here = "%s.%s" % (EXTERNAL, p.get("NAME"))
        peers = ["%s.%s" % (c.get("INSTANCE"), c.get("PORT")) for c in p.iter("CONNECTION")]
        edges.update(edge(here, q) for q in (peers or [UNCONNECTED]))
    return edges


def endpoints(e):
    return [x for x in e.split(" -- ") if x != UNCONNECTED]


def diff_ports(ref, dut):
    """Edges present on one side only, as (edge, ref, dut) with "connected" or
    None.  An unconnected port that does not exist at all on the other side is
    equivalent (an IP revision may expose extra, unconnected ports)."""
    def ports_of(edges):
        return set(x for e in edges for x in endpoints(e))
    ref_ports, dut_ports = ports_of(ref), ports_of(dut)
    out = []
    for e in sorted(ref ^ dut):
        if e.endswith(" -- " + UNCONNECTED):
            port = endpoints(e)[0]
            if port not in (dut_ports if e in ref else ref_ports):
                continue
        out.append((e, "connected" if e in ref else None, "connected" if e in dut else None))
    return out


def edge_matches(e, globs):
    return any(fnmatch.fnmatchcase(x, g) for x in endpoints(e) for g in globs)


def edge_is(e, pair):
    """True when the two endpoints of connection E match the two globs of PAIR."""
    ends = e.split(" -- ")
    if UNCONNECTED in ends:
        return False
    return any(fnmatch.fnmatchcase(a, pair[0]) and fnmatch.fnmatchcase(b, pair[1])
               for a, b in (ends, ends[::-1]))


def unmet_edges(ref, dut, exp):
    """Lines for the "edge" entries missing in DUT and the "cut" entries that
    are not a V9 connection removed in DUT."""
    out = []
    for pair in exp["edge"]:
        if not any(edge_is(e, pair) for e in dut):
            out.append("REQUIRED edge %s %s: not in the design" % pair)
    for pair in exp["cut"]:
        if not any(edge_is(e, pair) for e in ref - dut) or any(edge_is(e, pair) for e in dut):
            out.append("REQUIRED cut %s %s: not a removed connection" % pair)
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
        out[key] = "%s %s -> %s" % (typ, vlnv, ", ".join(peers) or UNCONNECTED)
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
    """Resources recorded in sysdef.xml, or None (plain .hwh, or an export
    written without an implemented design open)."""
    if not zipfile.is_zipfile(path):
        return None
    with zipfile.ZipFile(path) as z:
        if "sysdef.xml" not in z.namelist():
            return None
        node = ET.fromstring(z.read("sysdef.xml")).find("USEDRESOURCES")
    if node is None or not node.attrib:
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


def report(title, diffs, total, is_ignored, unmet=()):
    """Print one section; differences for which is_ignored(key) holds are
    listed but do not count.  UNMET lines (required changes that are missing)
    count too.  Return True when something counts."""
    ignored = [d for d in diffs if is_ignored(d[0])]
    counted = [d for d in diffs if not is_ignored(d[0])]
    n = len(counted) + len(unmet)
    status = "%d differences" % n if n else "OK"
    print("[%s] %s (%d compared, %d ignored)" % (title, status, total, len(ignored)))
    for key, a, b in counted:
        print("   DIFF    %s: reference=%s design=%s" % (key, show(a), show(b)))
    for line in unmet:
        print("   " + line)
    for key, a, b in ignored:
        print("   ignored %s: reference=%s design=%s" % (key, show(a), show(b)))
    return n > 0


def report_map(title, ref, dut, exp, section, extra=(), skip=()):
    """Compare two {name: value} maps against the SECTION entries of EXP."""
    required = exp["require"].get(section, [])
    globs = exp[section] + list(extra)
    unmet = ["REQUIRED %s = %s: design=%s" % (k, w, show(f))
             for k, w, f in unmet_values(dut, required)]
    return report(title, diff_maps(ref, dut, skip), len(set(ref) | set(dut)),
                  lambda key: is_expected(key, dut, globs, required), unmet)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("ref")
    ap.add_argument("dut")
    ap.add_argument("--expected", action="append", default=[], metavar="FILE",
                    help="expected-differences file (fpga/zybo-z7-20/expected/*.txt)")
    ap.add_argument("--config", metavar="FILE",
                    help="OUT/config.txt: values of ${KEY} in the expected files")
    ap.add_argument("--tolerance", type=float, default=5.0,
                    help="allowed utilization difference in percent (default 5)")
    ap.add_argument("--ignore-param", action="append", default=[], metavar="CELL.PARAM",
                    help="expected parameter difference (glob)")
    ap.add_argument("--ignore-port", action="append", default=[], metavar="CELL.PORT",
                    help="expected connectivity difference: edge endpoint glob")
    args = ap.parse_args(argv)
    try:
        exp = read_expected(args.expected, read_config(args.config) if args.config else None)
        roots = [load_hwh(p) for p in (args.ref, args.dut)]
    except InputError as exc:
        print("compare_hwh: error: %s" % exc, file=sys.stderr)
        return 2
    mods = [modules(r) for r in roots]
    print("compare_hwh: %s (reference) vs %s" % (args.ref, args.dut))
    for f in exp["files"]:
        print("compare_hwh: expected differences from %s" % f)
    bad = False
    bad |= report_map("cells", cell_set(mods[0]), cell_set(mods[1]), exp, "cell")
    bad |= report_map("parameters", parameters(mods[0]), parameters(mods[1]), exp, "param",
                      args.ignore_param, IGNORED_PARAMS)
    a, b = port_edges(roots[0], mods[0]), port_edges(roots[1], mods[1])
    port_globs = exp["port"] + args.ignore_port

    def edge_expected(e):
        pairs = exp["edge"] if e in b else exp["cut"]
        return edge_matches(e, port_globs) or any(edge_is(e, p) for p in pairs)

    bad |= report("ports", diff_ports(a, b), len(a | b), edge_expected, unmet_edges(a, b, exp))
    bad |= report_map("bus interfaces", bus_connectivity(mods[0]), bus_connectivity(mods[1]),
                      exp, "bus")
    bad |= report_map("address map", address_map(mods[0]), address_map(mods[1]), exp, "addr")

    ua, ub = used_resources(args.ref), used_resources(args.dut)
    if exp["skip_utilization"]:
        print("[utilization] skipped (expected differences: utilization skip)")
    elif ua is None or ub is None:
        print("[utilization] skipped (needs two .xsa with resources in sysdef.xml)")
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
