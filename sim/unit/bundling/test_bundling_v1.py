# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Unit tests of the v1 bundling unit (hdl/FUs/bundling_unit.vhd) through its wrapper (P2.5).

One HV row (SIMD words) feeds CB consecutive counter rows: in step ``p`` (the phase counter
``bundle_processed_bytes``) counter slot ``k`` of lane ``i`` adds HV bit
``p * CN * SIMD + i * CN + k`` (CN = 32 / CB counters per word) and wraps modulo 2**CB. The
phase counter wraps after CB steps and is cleared only by reset. At this level the order is
natural: the v1 bit-group reversal (pi) is applied before the unit, in mappings.vhd.
"""

import random

import cocotb
import numpy as np
from hdc_tb.unit import UnitBench, generics, int_to_words, words_to_int
from hdcref import ops

SIMD, CB = generics()
CN = 32 // CB
INPUTS = dict(halt_hdc_lat=0, bundle_en=0, bundle_stage_1_en=0, recover_state_wires=0,
              counters_i=0, hv_i=0)


def model_step(counters: int, hv: int, phase: int) -> int:
    """Counter row after one step of the v1 unit (pure function of its inputs and phase)."""
    out = 0
    mask = (1 << CB) - 1
    for i in range(SIMD):
        for k in range(CN):
            shift = 32 * i + CB * k
            value = (counters >> shift) & mask
            value = (value + ((hv >> (phase * CN * SIMD + i * CN + k)) & 1)) & mask
            out |= value << shift
    return out


@cocotb.test()
async def test_bundling_cycle_model(dut):
    """2000 cycles of random enables, halts and operands against a cycle model."""
    rng = random.Random(cocotb.RANDOM_SEED)
    bench = UnitBench(dut, INPUTS)
    await bench.start()
    phase, out = 0, None                      # the result register has no reset
    for cycle in range(2000):
        v = dict(halt_hdc_lat=int(rng.random() < 0.1), bundle_en=int(rng.random() < 0.8),
                 bundle_stage_1_en=int(rng.random() < 0.6),
                 recover_state_wires=int(rng.random() < 0.1),
                 counters_i=rng.getrandbits(32 * SIMD), hv_i=rng.getrandbits(32 * SIMD))
        await bench.step(**v)
        if v["bundle_en"] and not v["halt_hdc_lat"] and (v["bundle_stage_1_en"]
                                                          or v["recover_state_wires"]):
            out = model_step(v["counters_i"], v["hv_i"], phase)
            phase = 0 if phase == CB - 1 else phase + 1
        assert bench.get("processed_o") == phase, f"cycle {cycle}: phase"
        if out is not None:
            got = bench.get("result_o")
            assert got == out, f"cycle {cycle}: result {got:#x}, model {out:#x}"
        await bench.next()


@cocotb.test()
async def test_bundling_row_vs_hdcref(dut):
    """CB steps on one HV row equal hdcref.ops.bundle on that row (natural layout here)."""
    rng = np.random.default_rng(cocotb.RANDOM_SEED)
    bench = UnitBench(dut, INPUTS)
    await bench.start()
    for trial in range(8):
        hv = rng.integers(0, 2**32, size=SIMD, dtype=np.uint64).astype(np.uint32)
        if trial == 0:
            acc = np.full(CB * SIMD, 0xFFFFFFFF, dtype=np.uint32)   # every counter wraps
            hv[:] = 0xFFFFFFFF
        else:
            acc = rng.integers(0, 2**32, size=CB * SIMD, dtype=np.uint64).astype(np.uint32)
        got = []
        for p in range(CB):
            await bench.step(bundle_en=1, bundle_stage_1_en=1, hv_i=words_to_int(hv),
                             counters_i=words_to_int(acc[p * SIMD:(p + 1) * SIMD]))
            got += int_to_words(bench.get("result_o"), SIMD)
            await bench.next()
        expected, _ = ops.bundle(acc, hv, CB, "v2")
        assert np.array_equal(np.array(got, dtype=np.uint32), expected), f"trial {trial}"
        assert bench.get("processed_o") == 0, "phase back to 0 after CB steps"
