# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Unit tests of the v1 clipping unit (hdl/FUs/clipping_unit.vhd) through its wrapper (P2.5).

Each step compares the SIMD * CN counters of one counter row with the threshold
``(n >> 1) mod 2**CB`` (bit = counter > threshold), shifts the result register right by
SIMD * CN bits and puts the new block on top; after CB steps the register holds one output
row in natural order. The step counter wraps after CB steps and is cleared by any cycle without
a step.
"""

import random

import cocotb
import numpy as np
from hdc_tb.unit import UnitBench, generics, int_to_words, words_to_int
from hdcref import ops

SIMD, CB = generics()
CN = 32 // CB
BLOCK = SIMD * CN
WIDTH = 32 * SIMD
INPUTS = dict(halt_hdc_lat=0, clip_en=0, clip_stage_1_en=0, recover_state_wires=0,
              counters_i=0, n_i=0)


def block_bits(counters: int, n: int) -> int:
    thr = (n >> 1) & ((1 << CB) - 1)
    bits = 0
    for i in range(SIMD):
        for k in range(CN):
            if (counters >> (32 * i + CB * k)) & ((1 << CB) - 1) > thr:
                bits |= 1 << (i * CN + k)
    return bits


@cocotb.test()
async def test_clipping_cycle_model(dut):
    """2000 cycles of random enables, halts, counters and thresholds against a cycle model."""
    rng = random.Random(cocotb.RANDOM_SEED)
    bench = UnitBench(dut, INPUTS)
    await bench.start()
    out, cnt = 0, 0
    for cycle in range(2000):
        v = dict(halt_hdc_lat=int(rng.random() < 0.1), clip_en=int(rng.random() < 0.8),
                 clip_stage_1_en=int(rng.random() < 0.7),
                 recover_state_wires=int(rng.random() < 0.1),
                 counters_i=rng.getrandbits(WIDTH),
                 n_i=rng.choice([rng.getrandbits(32), rng.randrange(1 << CB)]))
        await bench.step(**v)
        if not v["halt_hdc_lat"] and v["clip_en"] and (v["clip_stage_1_en"]
                                                        or v["recover_state_wires"]):
            out = (block_bits(v["counters_i"], v["n_i"]) << (WIDTH - BLOCK)) | (out >> BLOCK)
            cnt = 0 if cnt == CB - 1 else cnt + 1
        else:
            cnt = 0
        assert bench.get("processed_o") == cnt, f"cycle {cycle}: step counter"
        got = bench.get("result_o")
        assert got == out, f"cycle {cycle}: result {got:#x}, model {out:#x}"
        await bench.next()


@cocotb.test()
async def test_clipping_row_vs_hdcref(dut):
    """CB steps equal hdcref.ops.clip(..., layout='v1'), ties and truncated N included."""
    rng = np.random.default_rng(cocotb.RANDOM_SEED)
    bench = UnitBench(dut, INPUTS)
    await bench.start()
    for trial, n in enumerate([0, 1, 2, 10, (1 << CB) - 1, (1 << (CB + 1)) + 4, 2**32 - 1, 7]):
        half = (n >> 1) & ((1 << CB) - 1)
        values = np.clip(half + rng.integers(-2, 3, size=32 * SIMD), 0, (1 << CB) - 1)
        acc = ops.counters_from_list(values.astype(np.int64), CB, "v2")
        for p in range(CB):
            await bench.step(clip_en=1, clip_stage_1_en=1, n_i=n,
                             counters_i=words_to_int(acc[p * SIMD:(p + 1) * SIMD]))
            if p < CB - 1:
                await bench.next()
        got = np.array(int_to_words(bench.get("result_o"), SIMD), dtype=np.uint32)
        assert np.array_equal(got, ops.clip(acc, n, CB, "v1")), f"trial {trial}, n={n}"
        await bench.next()
        await bench.step(clip_en=0)              # one idle cycle: step counter back to 0
        await bench.next()
