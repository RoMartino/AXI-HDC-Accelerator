#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Timing gate: setup, hold and pulse-width slack of reports/summary.tsv must be >= 0.

Usage: check_timing.py SUMMARY.tsv [--stamp FILE] [--allow-failure]

Exit status 0 when WNS >= 0, WHS >= 0 and, if the summary records it, WPWS >= 0
(or --allow-failure is given),
1 when timing fails, 2 when the summary is missing or has no usable WNS/WHS.
With --stamp, FILE records the verdict ("MET ..." or "ALLOWED ..."); it is
rewritten only when its content changes (so make rebuilds only what depends on
a new verdict) and removed when the gate fails.
"""
from __future__ import print_function

import argparse
import os
import re
import sys

NUMBER = re.compile(r"^-?[0-9]+(\.[0-9]+)?$")


def read_summary(path):
    values = {}
    with open(path) as f:
        for line in f:
            key, _, value = line.rstrip("\n").partition("\t")
            values[key] = value
    return values


def write_if_changed(path, text):
    try:
        with open(path) as f:
            if f.read() == text:
                return
    except IOError:
        pass
    with open(path, "w") as f:
        f.write(text)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("summary")
    ap.add_argument("--stamp")
    ap.add_argument("--allow-failure", action="store_true",
                    help="let a design with negative slack through (ALLOW_TIMING_FAILURE=1)")
    args = ap.parse_args(argv)

    def fail(code, message):
        print("check-timing: " + message)
        if args.stamp and os.path.exists(args.stamp):
            os.remove(args.stamp)
        return code

    try:
        values = read_summary(args.summary)
    except IOError as exc:
        return fail(2, "cannot read %s: %s" % (args.summary, exc))
    # WPWS (pulse width) is recorded by the flow since P5.5; older summaries
    # have only WNS and WHS.
    keys = ("WNS", "WHS", "WPWS") if "WPWS" in values else ("WNS", "WHS")
    slack = {}
    for key in keys:
        if not NUMBER.match(values.get(key, "")):
            return fail(2, "%s missing or not a number in %s (%r)"
                        % (key, args.summary, values.get(key)))
        slack[key] = float(values[key])
    text = " ".join("%s=%s ns" % (k, values[k]) for k in keys)
    if all(v >= 0 for v in slack.values()):
        verdict = "MET " + text
    elif args.allow_failure:
        verdict = "ALLOWED (timing FAILED, ALLOW_TIMING_FAILURE=1) " + text
    else:
        return fail(1, "FAILED %s; set ALLOW_TIMING_FAILURE=1 to build boot files anyway" % text)
    print("check-timing: " + verdict)
    if args.stamp:
        write_if_changed(args.stamp, verdict + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
