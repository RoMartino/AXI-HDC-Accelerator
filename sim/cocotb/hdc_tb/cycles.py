# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Cycles per instruction of the v2 RTL: the formulas of docs/microarchitecture.md section 12.

The busy cycles of an instruction are the clock cycles with ``busy_o`` (= STATUS.busy) high,
the issue cycle included; the performance counter of its type (PERF_*) grows by the same
number. With R = HVSIZE / (4 * SIMD) rows, CB = COUNTER_BITS and C = HVCLASS classes:

======================  ==========================
BIND                    R + 5
BUNDLE, CLIP            R * CB + 5
PERM, k < R             R + 4
PERM, k >= R            R + 4 + 33 (k mod R by restoring division, one bit of k per cycle)
SIM                     R + 7
SEARCH                  R * C + 8
raises at issue         1
======================  ==========================

The timing does not depend on the data, the bank or the address of any operand: only on the
opcode, R, CB, C and (PERM) whether k >= R. ``sim/top/test_cycles.py`` checks these formulas on
every configuration, and ``sim/scripts/check_cycles.py`` checks every instruction the
characterisation suite measured.
"""

from __future__ import annotations

PERM_MOD_CYCLES = 33
"""Cycles v2 spends on k mod R before a PERM with k >= R starts (the restoring division)."""

EXCEPTION_CYCLES = 1
"""Busy cycles of an instruction that raises an exception at issue (the issue cycle)."""

COMPUTE_OPS = ("bind", "bundle", "clip", "permute", "sim", "search")


def busy_cycles(op: str, rows: int, cb: int, classes: int = 1, k: int = 0) -> int:
    """Busy cycles of a compute instruction that ends with done.

    ``rows`` = R, ``cb`` = COUNTER_BITS, ``classes`` = C (SEARCH only), ``k`` = RS2 (PERM only).
    """
    if rows < 1:
        raise ValueError(f"R must be at least 1, got {rows}")
    if op == "bind":
        return rows + 5
    if op in ("bundle", "clip"):
        return rows * cb + 5
    if op == "permute":
        return rows + 4 + (PERM_MOD_CYCLES if k >= rows else 0)
    if op == "sim":
        return rows + 7
    if op == "search":
        if classes < 1:
            raise ValueError(f"SEARCH needs at least one class, got {classes}")
        return rows * classes + 8
    raise ValueError(f"no cycle formula for {op!r}")


def formula_text(op: str, k_ge_r: bool = False) -> str:
    """The formula as written in docs/microarchitecture.md (for messages)."""
    return {"bind": "R + 5", "bundle": "R*CB + 5", "clip": "R*CB + 5",
            "permute": "R + 4 + 33" if k_ge_r else "R + 4", "sim": "R + 7",
            "search": "R*C + 8"}[op]
