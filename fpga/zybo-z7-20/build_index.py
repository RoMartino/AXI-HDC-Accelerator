#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Index of the FPGA builds: build/INDEX.md.

Usage: build_index.py BUILD_FPGA_DIR [-o INDEX.md]

For every BUILD_FPGA_DIR/<CONFIG>/ with an XSA: configuration, provenance (git
commit of the build), timing verdict, resources (whole design and accelerator),
estimated power, results of the checks against V9, build time and the SHA-256 of
the files that can be loaded on the board.  It also checks that the bitstream
and ps7_init.tcl next to the XSA are those inside it (exit status 1 otherwise).
Reads only the files written by the flow (Makefile); needs no Vivado.
"""
from __future__ import print_function

import argparse
import datetime
import hashlib
import os
import re
import subprocess
import sys
import zipfile

FILES = ("hdc_zybo.bit", "hdc_zybo.xsa", "ps7_init.tcl", "boot/BOOT.BIN",
         "boot/hdc_zybo.bit.bin")
ACCEL = "HDC_HW_Accelerator_v_0"
# Sources that define the hardware: a build is current when none of them
# changed between its commit and the indexed tree.
HW_SOURCES = ("rtl", "hdl", "ip/package_ip.tcl", "fpga/zybo-z7-20/bd.tcl",
              "fpga/zybo-z7-20/ps7_v9.tcl", "fpga/zybo-z7-20/configs",
              "fpga/zybo-z7-20/constraints", "fpga/zybo-z7-20/tcl/common.tcl",
              "fpga/zybo-z7-20/tcl/ip.tcl", "fpga/zybo-z7-20/tcl/project.tcl",
              "fpga/zybo-z7-20/tcl/run.tcl")


def git(repo, *args):
    try:
        return subprocess.check_output(["git", "-C", repo] + list(args),
                                       stderr=subprocess.STDOUT, universal_newlines=True)
    except (OSError, subprocess.CalledProcessError):
        return None


def hardware_changes(repo, commit):
    """Hardware sources changed since COMMIT in the working tree of REPO:
    list of paths, or None when git cannot tell."""
    if not repo or not commit or commit == "?":
        return None
    out = git(repo, "diff", "--name-only", commit, "--", *HW_SOURCES)
    return None if out is None else out.split()


def read(path):
    try:
        with open(path) as f:
            return f.read()
    except IOError:
        return None


def key_values(path, sep):
    text = read(path) or ""
    return dict(line.partition(sep)[::2] for line in text.splitlines() if sep in line)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def last_line(path, prefix):
    lines = [l for l in (read(path) or "").splitlines() if l.startswith(prefix)]
    return lines[-1] if lines else None


def power(path):
    """Total, dynamic, PS7 and accelerator power (W) of report_power."""
    text = read(path) or ""
    out = {}
    for key, label in (("total", r"Total On-Chip Power \(W\)"), ("dynamic", r"Dynamic \(W\)"),
                       ("static", r"Device Static \(W\)")):
        m = re.search(r"\|\s*%s\s*\|\s*([0-9.]+)" % label, text)
        if m:
            out[key] = m.group(1)
    for key, name in (("ps7", "processing_system7_0"), ("accel", ACCEL)):
        m = re.search(r"\|\s+%s\s*\|\s*([<0-9.]+)\s*\|" % name, text)
        if m:
            out[key] = m.group(1)
    return out


def accel_utilization(path):
    """LUT, FF, RAMB36, RAMB18, DSP of the accelerator in utilization_hier.rpt."""
    for line in (read(path) or "").splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if cells and cells[0] == ACCEL and len(cells) >= 10:
            return {"LUT": cells[2], "FF": cells[6], "RAMB36": cells[7], "RAMB18": cells[8],
                    "DSP": cells[9]}
    return {}


def xsa_consistency(d):
    """Problems between the XSA and the bitstream / ps7_init.tcl next to it."""
    problems = []
    try:
        z = zipfile.ZipFile(os.path.join(d, "hdc_zybo.xsa"))
    except (IOError, zipfile.BadZipfile) as exc:
        return ["cannot read the XSA: %s" % exc]
    with z:
        names = z.namelist()
        bits = [n for n in names if n.endswith(".bit") and "/" not in n]
        for local, member in (("hdc_zybo.bit", bits[0] if len(bits) == 1 else None),
                              ("ps7_init.tcl", "ps7_init.tcl" if "ps7_init.tcl" in names
                               else None)):
            path = os.path.join(d, local)
            if member is None:
                problems.append("the XSA has no single %s" % local)
            elif not os.path.isfile(path):
                problems.append("%s missing" % local)
            else:
                with open(path, "rb") as f:
                    if f.read() != z.read(member):
                        problems.append("%s differs from %s in the XSA" % (local, member))
    return problems


def timing_cell(verdict, marked):
    if marked or verdict.startswith("ALLOWED"):
        return "**not met** (allowed)"
    if verdict.startswith("MET"):
        return "met"
    return verdict


def describe(build_dir, name, repo):
    d = os.path.join(build_dir, name)
    cfg = key_values(os.path.join(d, "config.txt"), "=")
    prov = key_values(os.path.join(d, "provenance.txt"), "=")
    summ = key_values(os.path.join(d, "reports", "summary.tsv"), "\t")
    verdict = (read(os.path.join(d, "reports", "timing.ok")) or "no timing verdict").strip()
    marked = os.path.exists(os.path.join(d, "TIMING_NOT_MET.txt"))
    pw = power(os.path.join(d, "reports", "power.rpt"))
    acc = accel_utilization(os.path.join(d, "reports", "utilization_hier.rpt"))
    times = [l.split("\t") for l in (read(os.path.join(d, "times.tsv")) or "").splitlines()
             if l.count("\t") >= 1]
    problems = xsa_consistency(d)
    rel = os.path.relpath(d, repo) if repo else d

    row = "| `%s` | `%s`%s | %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
        name, prov.get("git_commit", "?")[:7],
        "" if prov.get("git_dirty") == "no" else " (modified tree)",
        timing_cell(verdict, marked),
        summ.get("WNS", "?"), summ.get("WHS", "?"), summ.get("WPWS", "?"),
        summ.get("LUT", "?"), summ.get("FF", "?"), summ.get("BRAM", "?"), summ.get("DSP", "?"),
        pw.get("total", "?"))

    out = ["## `%s`" % name, ""]
    values = tuple(cfg.get(k, "?") for k in (
        "RTL", "PROFILE", "SIMD", "CB", "AW", "SPM_NUM", "PERF", "ACCEL_IRQ", "STREAM_RESET",
        "FCLK0_MHZ")) + (summ.get("FCLK0_PERIOD_NS", "?"), cfg.get("IP_VLNV", "?"))
    out.append("- Configuration: RTL `%s`, profile `%s`, SIMD %s, COUNTER_BITS %s, ADDR_WIDTH %s, "
               "SPM_NUM %s, PERF %s, ACCEL_IRQ `%s`, STREAM_RESET `%s`, FCLK0 `%s` (period %s ns), "
               "IP `%s`." % values)
    changes = hardware_changes(repo, prov.get("git_commit"))
    out.append("- Built from commit `%s` (tree %s), Vivado %s, implementation `%s`, "
               "post-route phys_opt %s; hardware sources since then: %s." % (
                   prov.get("git_commit", "?"),
                   "clean" if prov.get("git_dirty") == "no" else "MODIFIED",
                   prov.get("vivado", "?"), cfg.get("IMPL_STRATEGY", "?"),
                   cfg.get("POST_ROUTE_PHYS_OPT", "?"),
                   "unknown" if changes is None else
                   ("unchanged" if not changes else
                    "**changed** (%s)" % ", ".join("`%s`" % c for c in changes))))
    out.append("- Timing: %s%s. TNS %s, THS %s, TPWS %s; setup endpoints with slack < 1 ns: %s "
               "(`reports/top_paths.tsv`)." % (
                   verdict, " — products marked TIMING_NOT_MET.txt" if marked else "",
                   summ.get("TNS", "?"), summ.get("THS", "?"), summ.get("TPWS", "?"),
                   summ.get("SETUP_ENDPOINTS_LT_1NS", "?")))
    out.append("- Resources: %s LUT, %s FF, %s BRAM tiles, %s DSP; accelerator alone: %s LUT, "
               "%s FF, %s RAMB36 + %s RAMB18, %s DSP." % (
                   summ.get("LUT", "?"), summ.get("FF", "?"), summ.get("BRAM", "?"),
                   summ.get("DSP", "?"), acc.get("LUT", "?"), acc.get("FF", "?"),
                   acc.get("RAMB36", "?"), acc.get("RAMB18", "?"), acc.get("DSP", "?")))
    out.append("- Estimated power (`report_power`, default activity, information only): %s W "
               "total, %s W dynamic, PS7 %s W, accelerator %s W." % (
                   pw.get("total", "?"), pw.get("dynamic", "?"), pw.get("ps7", "?"),
                   pw.get("accel", "?")))
    checks = [last_line(os.path.join(d, "reports", "check_ps7.txt"), "check_ps7: 876"),
              last_line(os.path.join(d, "reports", "check_ps7.txt"), "check_ps7: ps7_init"),
              last_line(os.path.join(d, "reports", "compare_v9.txt"), "RESULT"),
              last_line(os.path.join(d, "reports", "check_warnings.txt"), "check-warnings")]
    out.append("- Checks: DRC %s errors, %s critical warnings; %s." % (
        summ.get("DRC_ERROR", "?"), summ.get("DRC_CRITICAL_WARNING", "?"),
        "; ".join("`%s`" % c for c in checks if c) or "not run"))
    if times:
        total = sum(int(t[1]) for t in times if t[1].isdigit())
        out.append("- Build time (wall clock): %s; %d s in Vivado steps." % (
            ", ".join("%s %s s" % (t[0], t[1]) for t in times), total))
    out += ["", "| File | Bytes | SHA-256 |", "|---|---|---|"]
    for f in FILES:
        path = os.path.join(d, f)
        if os.path.isfile(path):
            out.append("| `%s/%s` | %d | `%s` |" % (rel, f, os.path.getsize(path), sha256(path)))
        else:
            out.append("| `%s/%s` | — | missing |" % (rel, f))
    out += ["", "JTAG test bench (`tests/board/jtag`): `\"xsa\": \"%s/hdc_zybo.xsa\"` in the "
                "configuration, or `\"bitstream\": \"%s/hdc_zybo.bit\"` and "
                "`\"ps7_init\": \"%s/ps7_init.tcl\"`." % (rel, rel, rel)]
    if problems:
        out += [""] + ["**Problem:** %s." % p for p in problems]
    out.append("")
    return row, out, problems


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("build_dir", help="build/fpga")
    ap.add_argument("-o", "--output", default="-")
    ap.add_argument("--repo", default=os.path.abspath(
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")),
        help="paths in the index are relative to this directory")
    args = ap.parse_args(argv)

    def natural(name):
        return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", name)]
    names = sorted((n for n in os.listdir(args.build_dir)
                    if os.path.isfile(os.path.join(args.build_dir, n, "hdc_zybo.xsa"))),
                   key=natural)
    rows, sections, bad = [], [], []
    for n in names:
        row, sec, problems = describe(args.build_dir, n, args.repo)
        rows.append(row)
        sections += sec
        bad += ["%s: %s" % (n, p) for p in problems]
    now = datetime.datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC")
    head = (git(args.repo, "rev-parse", "HEAD") or "unknown").strip()
    text = ["# FPGA builds", "",
            "Generated by `fpga/zybo-z7-20/build_index.py` (`make -C fpga/zybo-z7-20 index`) on "
            "%s from the files of the flow in `%s`, repository at `%s`. Hardware sources: %s. "
            "Slack in ns, power in W (estimate)." % (
                now, os.path.relpath(args.build_dir, args.repo), head,
                ", ".join("`%s`" % h for h in HW_SOURCES)), "",
            "| Configuration | Commit | Timing | WNS | WHS | WPWS | LUT | FF | BRAM | DSP | Power |",
            "|---|---|---|---|---|---|---|---|---|---|---|"] + rows + [""] + sections
    if args.output == "-":
        sys.stdout.write("\n".join(text))
    else:
        with open(args.output, "w") as f:
            f.write("\n".join(text))
        print("build_index: %d builds in %s" % (len(names), args.output))
    for b in bad:
        print("build_index: PROBLEM " + b)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
