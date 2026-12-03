# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Cycle-by-cycle driver for the unit tests of single functional units (sim/unit/).

Inputs are changed just after the falling edge of the clock, the unit samples them on the
rising edge, and outputs are read in the read-only phase right after that edge, so a Python
model updated with the same inputs can be compared cycle by cycle.
"""

from __future__ import annotations

import os
from typing import Dict, Iterable, List

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, ReadOnly, RisingEdge

MASK32 = 0xFFFFFFFF


def generics():
    """(SIMD, COUNTER_BITS) of the run (HDC_SIMD, HDC_CB set by sim/Makefile)."""
    return int(os.environ.get("HDC_SIMD") or 16), int(os.environ.get("HDC_CB") or 16)


def words_to_int(words: Iterable[int]) -> int:
    """Pack 32-bit words into one integer, word 0 in the low bits (one scratchpad row)."""
    value = 0
    for i, w in enumerate(words):
        value |= (int(w) & MASK32) << (32 * i)
    return value


def int_to_words(value: int, n: int) -> List[int]:
    return [(value >> (32 * i)) & MASK32 for i in range(n)]


class UnitBench:
    """Clock, reset and per-cycle stepping of a wrapper entity."""

    def __init__(self, dut, inputs: Dict[str, int], period_ns: int = 10) -> None:
        self.dut = dut
        self.defaults = dict(inputs)
        self.period_ns = period_ns
        # Self-check of the checkers: HDC_TB_MUTATE=1 flips bit 0 of every output read, so
        # every comparison with a model must fail.
        self.mutate = os.environ.get("HDC_TB_MUTATE", "0") not in ("", "0")

    async def start(self) -> None:
        cocotb.start_soon(Clock(self.dut.clk_i, self.period_ns, units="ns").start())
        await FallingEdge(self.dut.clk_i)
        for name, value in self.defaults.items():
            getattr(self.dut, name).value = value
        self.dut.rst_ni.value = 0
        for _ in range(2):
            await RisingEdge(self.dut.clk_i)
        await FallingEdge(self.dut.clk_i)
        self.dut.rst_ni.value = 1

    async def step(self, **values: int) -> None:
        """Apply ``values`` (others keep their last value), clock once, enter read-only."""
        for name, value in values.items():
            getattr(self.dut, name).value = value
        await RisingEdge(self.dut.clk_i)
        await ReadOnly()

    async def next(self) -> None:
        """Leave the read-only phase: wait for the falling edge before the next step."""
        await FallingEdge(self.dut.clk_i)

    def get(self, name: str) -> int:
        value = int(getattr(self.dut, name).value)
        return value ^ 1 if self.mutate else value

    def resolvable(self, name: str) -> bool:
        return getattr(self.dut, name).value.is_resolvable
