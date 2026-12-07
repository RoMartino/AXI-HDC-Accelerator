#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Merge the per-run cycle files of the characterisation into one JSON file (information only).

Every characterisation run writes ``build/sim/cycles/<run>.json`` with, for each instruction
kind and vector size, the cycles during which ``busy_hdc_o`` was high (and the value of the v1
performance counter when enabled). This script collects them into ``build/sim/cycles_<rtl>.json``
keyed by configuration (``s<SIMD>_cb<CB>_aw<AW>``). The v2 timing is specified separately
(docs/microarchitecture.md); these numbers only describe v1.

Usage: ``merge_cycles.py <cycles dir> <output json>``
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Dict


def main(argv) -> int:
    if len(argv) != 2:
        print(__doc__.strip().splitlines()[-1])
        return 2
    src, out = Path(argv[0]), Path(argv[1])
    merged: Dict[str, object] = {
        "description": "Cycles per instruction of the accelerator under test, measured in "
                       "simulation as the number of rising edges with busy_hdc_o high "
                       "(perf_cycles: the v1 performance counter). Information only.",
        "configurations": {},
    }
    for path in sorted(src.glob("*.json")):
        try:
            data = json.loads(path.read_text())
        except ValueError:
            print(f"cycles: skipping unreadable {path}")
            continue
        cfg = data.get("config", {})
        key = f"s{cfg.get('simd')}_cb{cfg.get('cb')}_aw{cfg.get('aw')}"
        entry = merged["configurations"].setdefault(key, {"config": cfg, "instructions": {}})
        for name, rec in sorted(data.get("instructions", {}).items()):
            dst = entry["instructions"].setdefault(name, dict(rec, busy_cycles=[],
                                                              perf_cycles=[]))
            for field in ("busy_cycles", "perf_cycles"):
                dst[field] = sorted(set(dst[field]) | set(rec.get(field, [])))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(merged, indent=1, sort_keys=True) + "\n")
    n = sum(len(c["instructions"]) for c in merged["configurations"].values())
    print(f"cycles: {n} instruction kinds in {len(merged['configurations'])} configurations "
          f"-> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
