# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Unit tests of the v1 similarity unit (hdl/FUs/similarity_unit.vhd) through its wrapper.

Per lane the unit accumulates popcount(op0 XOR op1) while active
(``sim_en`` and (``sim_stage_1_en`` or ``recover_state_wires``) and not ``halt_hdc_lat``); a
copy of the accumulators (``sim_temp_reg``) drives ``distance_o`` (sum of the lanes) and,
one cycle later, ``result_o``. The accumulators clear in every inactive cycle and, during a
SEARCH (opcode bit 5 of ``instr_lat_i``), in every active cycle with ``amsize_read_lat_i = 0``
(end of a class).
"""

import random

import cocotb
import numpy as np
from hdc_tb.bugs import bug_test, verdict
from hdc_tb.unit import MASK32, UnitBench, generics, words_to_int
from hdcref import ops

SIMD, CB = generics()
INPUTS = dict(halt_hdc_lat=0, sim_en=0, sim_stage_1_en=0, instr_lat_i=0, amsize_read_lat_i=0,
              recover_state_wires=0, op0_i=0, op1_i=0)
OP_SIM, OP_SEARCH = 0x10, 0x20


def lanes_pop(a: int, b: int):
    x = a ^ b
    return [bin((x >> (32 * i)) & MASK32).count("1") for i in range(SIMD)]


@cocotb.test()
async def test_similarity_cycle_model(dut):
    """2000 cycles of random enables, halts, opcodes and operands against a cycle model."""
    rng = random.Random(cocotb.RANDOM_SEED)
    bench = UnitBench(dut, INPUTS)
    await bench.start()
    measure = [0] * SIMD
    temp = [0] * SIMD
    result = 0
    for cycle in range(2000):
        v = dict(halt_hdc_lat=int(rng.random() < 0.05), sim_en=int(rng.random() < 0.9),
                 sim_stage_1_en=int(rng.random() < 0.8),
                 recover_state_wires=int(rng.random() < 0.05),
                 instr_lat_i=rng.choice([OP_SIM, OP_SEARCH, 0x01]),
                 amsize_read_lat_i=rng.choice([0, 64, 128]),
                 op0_i=rng.getrandbits(32 * SIMD), op1_i=rng.getrandbits(32 * SIMD))
        await bench.step(**v)
        active = (not v["halt_hdc_lat"] and v["sim_en"]
                  and (v["sim_stage_1_en"] or v["recover_state_wires"]))
        result = sum(temp) & MASK32                      # registered from the old copy
        if active:
            wire = [(m + p) & MASK32 for m, p in zip(measure, lanes_pop(v["op0_i"], v["op1_i"]))]
            temp = wire
            measure = wire
            if v["instr_lat_i"] & OP_SEARCH and v["amsize_read_lat_i"] == 0:
                measure = [0] * SIMD
        else:
            measure = [0] * SIMD
        assert bench.get("distance_o") == sum(temp) & MASK32, f"cycle {cycle}: distance"
        assert bench.get("result_o") == result, f"cycle {cycle}: result"
        await bench.next()


@cocotb.test()
async def test_similarity_rows_vs_hdcref(dut):
    """R consecutive rows give hdcref.ops.hamming of the two vectors."""
    rng = np.random.default_rng(cocotb.RANDOM_SEED)
    bench = UnitBench(dut, INPUTS)
    await bench.start()
    for rows in (1, 2, 5, 16):
        a = rng.integers(0, 2**32, size=rows * SIMD, dtype=np.uint64).astype(np.uint32)
        b = rng.integers(0, 2**32, size=rows * SIMD, dtype=np.uint64).astype(np.uint32)
        for r in range(rows):
            await bench.step(sim_en=1, sim_stage_1_en=1, instr_lat_i=OP_SIM,
                             op0_i=words_to_int(a[r * SIMD:(r + 1) * SIMD]),
                             op1_i=words_to_int(b[r * SIMD:(r + 1) * SIMD]))
            await bench.next()
        await bench.step(sim_en=0, sim_stage_1_en=0)
        assert bench.get("distance_o") == ops.hamming(a, b), f"{rows} rows"
        await bench.next()


@bug_test
async def test_bug_AS3_sim_gap_clears_accumulator(dut):
    """AS3 (suspected, audit A): a one-cycle gap in the enable keeps the rows already summed.

    v1: the accumulators clear in every inactive cycle (similarity_unit.vhd:86), so a gap in
    the read stream would drop the first rows. At the top level of v1 the read stream of SIM
    and SEARCH never stalls, so the defect is latent there; v2 must hold the sum.
    """
    rng = np.random.default_rng(cocotb.RANDOM_SEED)
    bench = UnitBench(dut, INPUTS)
    await bench.start()
    rows = 4
    a = rng.integers(0, 2**32, size=rows * SIMD, dtype=np.uint64).astype(np.uint32)
    b = rng.integers(0, 2**32, size=rows * SIMD, dtype=np.uint64).astype(np.uint32)
    for r in range(rows):
        if r == 2:                                       # one bubble between rows 1 and 2
            await bench.step(sim_en=1, sim_stage_1_en=0)
            await bench.next()
        await bench.step(sim_en=1, sim_stage_1_en=1, instr_lat_i=OP_SIM,
                         op0_i=words_to_int(a[r * SIMD:(r + 1) * SIMD]),
                         op1_i=words_to_int(b[r * SIMD:(r + 1) * SIMD]))
        await bench.next()
    await bench.step(sim_en=0, sim_stage_1_en=0)
    got = bench.get("distance_o")
    whole = ops.hamming(a, b)
    tail = ops.hamming(a[2 * SIMD:], b[2 * SIMD:])
    verdict(dut._log, "AS3 similarity gap", got == whole, signature=got == tail,
            observed=f"distance {got}: all rows {whole}, rows after the gap only {tail}")
