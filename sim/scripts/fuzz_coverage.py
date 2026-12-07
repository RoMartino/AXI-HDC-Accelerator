#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Coverage of a batch of lockstep fuzzer runs (sim/lockstep/test_lockstep_fuzz.py).

Every fuzzer run writes ``coverage/<run>_fuzz_seed<seed>.json`` under its build directory. This
script reads all of them, prints the totals per item and the configurations seen, and fails if
an item never happened in the batch, or if the batch did not include a run with the
performance counters off and a run with the AXI clock different from the core clock.

Usage::

    fuzz_coverage.py <build dir or json files>...    # exit 1 if something is missing
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Dict, List


def files(args: List[str]) -> List[Path]:
    out: List[Path] = []
    for a in args:
        p = Path(a)
        out += sorted(p.rglob("coverage/*.json")) if p.is_dir() else [p]
    return out


def main(argv: List[str]) -> int:
    paths = files(argv)
    if not paths:
        print("fuzz coverage: no coverage files found")
        return 1
    total: Dict[str, int] = {}
    runs_with: Dict[str, int] = {}
    perf_off = clock_skew = 0
    configs = set()
    for p in paths:
        d = json.loads(p.read_text())
        c = d["config"]
        configs.add(f"SIMD {c['simd']} CB {c['cb']} AW {c['aw']}")
        perf_off += c["perf"] != "true"
        clock_skew += c["aclk_ns"] != c["clk_ns"]
        for name, n in d["coverage"].items():
            total[name] = total.get(name, 0) + n
            runs_with[name] = runs_with.get(name, 0) + (n > 0)
    print(f"fuzz coverage: {len(paths)} runs, configurations: {', '.join(sorted(configs))}")
    print(f"  runs with PERFORMANCE_COUNTER=false: {perf_off}; runs with the AXI clock "
          f"different from the core clock: {clock_skew}")
    missing = []
    for name, n in total.items():
        print(f"  {name:34s} {n:9d} events in {runs_with[name]:4d} runs")
        if n == 0:
            missing.append(name)
    if perf_off == 0:
        missing.append("a run with PERFORMANCE_COUNTER=false")
    if clock_skew == 0:
        missing.append("a run with a different AXI clock")
    if missing:
        print("fuzz coverage: FAIL, never seen: " + "; ".join(missing))
        return 1
    print("fuzz coverage: every item seen")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
