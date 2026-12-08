#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Warning gate: no DRC error or critical warning, and no critical warning in
the flow logs other than the known ones.

Usage: check_warnings.py SUMMARY.tsv CRITICAL_WARNINGS.txt [--known ID ...]

SUMMARY.tsv is reports/summary.tsv (DRC_ERROR, DRC_CRITICAL_WARNING);
CRITICAL_WARNINGS.txt is reports/critical_warnings.txt, one "CRITICAL WARNING:
[<id>] ..." line of a log per line.  Exit status 0 when the gate passes, 1 when
it fails, 2 when an input is missing or unreadable.
"""
from __future__ import print_function

import argparse
import collections
import re
import sys

ID = re.compile(r"CRITICAL WARNING: \[([^\]]+)\]")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("summary")
    ap.add_argument("critical_warnings")
    ap.add_argument("--known", nargs="*", default=[],
                    help="message ids accepted in the logs, e.g. PSU-1")
    args = ap.parse_args(argv)

    try:
        with open(args.summary) as f:
            summary = dict(line.rstrip("\n").partition("\t")[::2] for line in f)
        with open(args.critical_warnings) as f:
            lines = [line.rstrip("\n") for line in f if line.strip()]
    except IOError as exc:
        print("check-warnings: %s" % exc)
        return 2

    bad = []
    for key in ("DRC_ERROR", "DRC_CRITICAL_WARNING"):
        if not summary.get(key, "").isdigit():
            print("check-warnings: %s missing or not a number in %s" % (key, args.summary))
            return 2
        if int(summary[key]) != 0:
            bad.append("%s = %s (reports/drc.rpt)" % (key, summary[key]))
    known = collections.Counter()
    for line in lines:
        m = ID.search(line)
        if m and m.group(1) in args.known:
            known[m.group(1)] += 1
        else:
            bad.append("unexpected: " + line)

    counts = ", ".join("%s x%d" % kv for kv in sorted(known.items()))
    if bad:
        print("check-warnings: FAILED")
        for b in bad:
            print("  " + b)
        return 1
    print("check-warnings: %d critical warnings, all known%s; DRC 0 errors, "
          "0 critical warnings" % (len(lines), " (%s)" % counts if counts else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
