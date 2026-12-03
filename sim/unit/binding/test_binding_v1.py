# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Unit tests of the v1 binding unit (hdl/FUs/binding_unit.vhd) through its wrapper (P2.5).

The unit registers, per SIMD lane, ``op0 XOR op1`` when ``bind_en`` and either
``bind_stage_1_en`` or ``recover_state_wires`` are high and ``halt_hdc_lat`` is low; otherwise
it holds its output. Reset clears the output.
"""

import random

import cocotb
import numpy as np
from hdc_tb.unit import UnitBench, generics, int_to_words, words_to_int
from hdcref import ops

SIMD, CB = generics()
INPUTS = dict(halt_hdc_lat=0, bind_en=0, bind_stage_1_en=0, recover_state_wires=0, op0_i=0,
              op1_i=0)


@cocotb.test()
async def test_binding_cycle_model(dut):
    """2000 cycles of random enables, halts and operands against a cycle model."""
    rng = random.Random(cocotb.RANDOM_SEED)
    bench = UnitBench(dut, INPUTS)
    await bench.start()
    out = 0                                     # reset value
    width = 32 * SIMD
    for cycle in range(2000):
        v = dict(halt_hdc_lat=int(rng.random() < 0.1), bind_en=int(rng.random() < 0.8),
                 bind_stage_1_en=int(rng.random() < 0.6),
                 recover_state_wires=int(rng.random() < 0.1),
                 op0_i=rng.getrandbits(width), op1_i=rng.getrandbits(width))
        await bench.step(**v)
        if not v["halt_hdc_lat"] and v["bind_en"] and (v["bind_stage_1_en"]
                                                        or v["recover_state_wires"]):
            out = v["op0_i"] ^ v["op1_i"]
        got = bench.get("result_o")
        assert got == out, f"cycle {cycle}: result {got:#x}, model {out:#x} (inputs {v})"
        await bench.next()


@cocotb.test()
async def test_binding_rows_vs_hdcref(dut):
    """A stream of rows, one per cycle as the core feeds it, equals hdcref.ops.bind."""
    rng = np.random.default_rng(cocotb.RANDOM_SEED)
    bench = UnitBench(dut, INPUTS)
    await bench.start()
    rows = 16
    a = rng.integers(0, 2**32, size=rows * SIMD, dtype=np.uint64).astype(np.uint32)
    b = rng.integers(0, 2**32, size=rows * SIMD, dtype=np.uint64).astype(np.uint32)
    got = []
    for r in range(rows):
        await bench.step(bind_en=1, bind_stage_1_en=1,
                         op0_i=words_to_int(a[r * SIMD:(r + 1) * SIMD]),
                         op1_i=words_to_int(b[r * SIMD:(r + 1) * SIMD]))
        got += int_to_words(bench.get("result_o"), SIMD)
        await bench.next()
    assert np.array_equal(np.array(got, dtype=np.uint32), ops.bind(a, b))
