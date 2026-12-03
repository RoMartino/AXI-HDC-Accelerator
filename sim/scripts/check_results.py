#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Check cocotb JUnit result files and fail if any test failed.

cocotb (1.9) always exits with status 0, even when tests fail, so the Makefile runs this script
after every simulation. A test declared with ``expect_fail=True`` that fails is written to the
XML as a pass ("failed as expected"); one that passes is written as a failure, so a bug test
that unexpectedly passes turns the run red.

Usage::

    check_results.py results.xml                 # exit 1 if a test failed, errored or is missing
    check_results.py --summary build/sim/results/*.xml   # one line per file, exit 1 on failure
"""

from __future__ import annotations

import argparse
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import List, Tuple


def count(path: Path) -> Tuple[int, int, int, float, List[str]]:
    """Return (tests, failed, skipped, simulated time in ns, names of the failed tests)."""
    root = ET.parse(str(path)).getroot()
    tests = failed = skipped = 0
    sim_ns = 0.0
    failures = []
    for case in root.iter("testcase"):
        tests += 1
        sim_ns += float(case.get("sim_time_ns", "0") or 0)
        if case.find("failure") is not None or case.find("error") is not None:
            failed += 1
            failures.append(case.get("name", "?"))
        elif case.find("skipped") is not None:
            skipped += 1
    return tests, failed, skipped, sim_ns, failures


def main(argv: List[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("files", nargs="+", type=Path)
    parser.add_argument("--summary", action="store_true", help="one line per file")
    args = parser.parse_args(argv)
    status = 0
    total = [0, 0, 0]
    for path in args.files:
        if not path.is_file():
            print(f"MISSING {path}")
            status = 1
            continue
        tests, failed, skipped, sim_ns, failures = count(path)
        total[0] += tests
        total[1] += failed
        total[2] += skipped
        if tests == 0:
            status = 1
        if failed:
            status = 1
        verdict = "FAIL" if failed or tests == 0 else "PASS"
        print(f"{verdict} {path.stem}: {tests} tests, {failed} failed, {skipped} skipped, "
              f"{sim_ns / 1e6:.3f} ms simulated")
        for name in failures:
            print(f"     failed: {name}")
    if args.summary:
        print(f"TOTAL: {total[0]} tests, {total[1]} failed, {total[2]} skipped "
              f"in {len(args.files)} files")
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
