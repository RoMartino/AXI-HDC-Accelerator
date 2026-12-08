#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Check that every instruction a characterisation run measured lies on the v2 cycle formulas.

The characterisation suite (``sim/top/test_characterization.py``) records, per configuration,
operation, D (and classes for SEARCH, and whether k >= R for PERM) every distinct number of
busy cycles it measured, over thousands of instructions with random data, banks, rows and
aliases. On v2 each of them must equal :func:`hdc_tb.cycles.busy_cycles` (the formulas of
docs/microarchitecture.md section 12): one value per entry, on the formula.

Usage::

    check_cycles.py build/sim/cycles/char_v2_s16_cb16_aw16.json [...]   # exit 1 on a violation
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

# hdc_tb/cycles.py alone (the package itself imports cocotb and hdcref)
_SPEC = importlib.util.spec_from_file_location(
    "hdc_tb_cycles", Path(__file__).resolve().parents[1] / "cocotb" / "hdc_tb" / "cycles.py")
_CYCLES = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_CYCLES)
busy_cycles, formula_text = _CYCLES.busy_cycles, _CYCLES.formula_text


def check(path: Path) -> int:
    data = json.loads(path.read_text())
    cfg = data["config"]
    cb = int(cfg["cb"])
    bad = []
    points = 0
    instrs = data.get("instructions", {})
    for key, entry in sorted(instrs.items()):
        op = entry["op"]
        rows = int(entry["rows"])
        k_ge_r = bool(entry.get("k_ge_r"))
        want = busy_cycles(op, rows, cb, classes=max(1, int(entry.get("classes") or 1)),
                           k=rows if k_ge_r else 0)
        got = entry["busy_cycles"]
        points += 1
        if got != [want]:
            bad.append(f"  {key}: R={rows}, {formula_text(op, k_ge_r)} = {want}, measured {got}")
    name = path.stem
    if not instrs:
        print(f"FAIL {name}: no instruction recorded")
        return 1
    if bad:
        print(f"FAIL {name}: {len(bad)} of {points} (operation, D) points off the formula")
        print("\n".join(bad[:40]))
        return 1
    ops = sorted({e["op"] for e in instrs.values()})
    print(f"PASS {name}: {points} (operation, D) points on the formulas ({', '.join(ops)})")
    return 0


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    return max(check(Path(p)) for p in sys.argv[1:])


if __name__ == "__main__":
    sys.exit(main())
