#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Check cocotb JUnit result files and fail if any test failed.

cocotb (1.9) always exits with status 0, even when tests fail, so the Makefile runs this script
after every simulation. A test declared with ``expect_fail=True`` that fails is written to the
XML as a pass ("failed as expected"); one that passes is written as a failure, so a bug test
that unexpectedly passes turns the run red.

Every result file is also checked against :data:`EXPECTED_TESTS`, the number of tests each
suite has: a test that disappears (renamed, a module that fails to import) turns the run red.
The count is not checked when TESTCASE is set (a run of a single test).

Usage::

    check_results.py results.xml                 # exit 1 if a test failed, errored or is missing
    check_results.py --summary build/sim/results/*.xml   # one line per file, exit 1 on failure
"""

from __future__ import annotations

import argparse
import os
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import List, Tuple

EXPECTED_TESTS = {
    "smoke": 4,
    "char": 12,
    "golden": 1,
    "bugs": 45,
    "unit_binding": 2,
    "unit_bundling": 2,
    "unit_clipping": 2,
    "unit_similarity": 3,
    "unit_search": 2,
    # P3: lockstep harness (sim/lockstep) and the functional units of rtl/fu/ (suites fu_*,
    # named apart from the v1 unit suites: unit_search exists for both). The FU module
    # registers every test for every unit and skips those of the other units, so each unit
    # run lists all of them (11, or 12 on the SIM unit, which adds the AS3 bug test; P4.3 adds
    # the CLIP test of the counters at the top of their range).
    "fuzz": 2,
    "fuzzself": 1,
    "fu_bind": 11,
    "fu_bundle": 11,
    "fu_clip": 11,
    "fu_sim": 12,
    "fu_search": 11,
    # P4.2: BSC algebra on the top level; checks of the results-only lockstep harness (the
    # module has one test for the normal build and one for the SELF_TEST build). P10 adds the
    # whole-bank SIM test (the largest distance).
    "bsc": 22,
    "contract": 23,
    "e2e": 1,
    "regs": 13,
    "lockres_self": 2,
    "lockres_fault": 2,
    # P4.3: the cycle formulas of docs/microarchitecture.md section 12 on every configuration.
    "cycles": 7,
}
"""Tests per suite. Update it in the commit that adds or removes a test."""


def suite_of(path: Path) -> str:
    """Suite of a result file ``<suite>_<rtl>_s<SIMD>_cb<CB>_aw<AW>.xml``."""
    parts = path.stem.split("_")
    return "_".join(parts[:-4]) if len(parts) > 4 else path.stem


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
        # A run of one test (make ... TESTCASE=<name>) is not checked against the full count.
        want = None if os.environ.get("TESTCASE") else EXPECTED_TESTS.get(suite_of(path))
        wrong_count = want is not None and tests != want
        # A run where every test was skipped checked nothing (for example the lockstep
        # self-check outside its self-test build): it fails.
        bad = failed or tests == skipped or wrong_count
        if bad:
            status = 1
        verdict = "FAIL" if bad else "PASS"
        print(f"{verdict} {path.stem}: {tests} tests, {failed} failed, {skipped} skipped, "
              f"{sim_ns / 1e6:.3f} ms simulated")
        if wrong_count:
            print(f"     expected {want} tests in suite {suite_of(path)!r}, found {tests}")
        for name in failures:
            print(f"     failed: {name}")
    if args.summary:
        print(f"TOTAL: {total[0]} tests, {total[1]} failed, {total[2]} skipped "
              f"in {len(args.files)} files")
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
