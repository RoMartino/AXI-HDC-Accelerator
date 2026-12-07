# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Unit tests of the v1 search unit (hdl/FUs/search_unit.vhd) through its wrapper (P2.5).

In every active cycle (``as_en`` and (``as_stage_1_en`` or ``recover_state_wires``) and not
``halt_hdc_lat``) with ``amsize_read_lat_i = 0`` (end of a class) the unit keeps
``class_index_i`` if ``distance_i`` is strictly smaller than the best so far. The best distance
starts at 8192 and the best index at 0, and only reset restores them (audit A.2).
"""

import random

import cocotb
from hdc_tb.unit import UnitBench, generics

SIMD, CB = generics()
INPUTS = dict(halt_hdc_lat=0, as_en=0, as_stage_1_en=0, recover_state_wires=0,
              amsize_read_lat_i=0, distance_i=0, class_index_i=0)


@cocotb.test()
async def test_search_cycle_model(dut):
    """3000 cycles of random enables, distances and class boundaries against a cycle model."""
    rng = random.Random(cocotb.RANDOM_SEED)
    bench = UnitBench(dut, INPUTS)
    await bench.start()
    best, index = 8192, 0
    for cycle in range(3000):
        v = dict(halt_hdc_lat=int(rng.random() < 0.05), as_en=int(rng.random() < 0.9),
                 as_stage_1_en=int(rng.random() < 0.7),
                 recover_state_wires=int(rng.random() < 0.05),
                 amsize_read_lat_i=rng.choice([0, 0, 64]),
                 distance_i=rng.choice([rng.randrange(16384), rng.randrange(64)]),
                 class_index_i=rng.randrange(64))
        if cycle == 1500:                                  # reset restores 8192 / 0
            await bench.step(**v, rst_ni=0)
            best, index = 8192, 0
            await bench.next()
            bench.dut.rst_ni.value = 1
            continue
        await bench.step(**v)
        active = (not v["halt_hdc_lat"] and v["as_en"]
                  and (v["as_stage_1_en"] or v["recover_state_wires"]))
        if active and v["amsize_read_lat_i"] == 0 and best > v["distance_i"]:
            best, index = v["distance_i"], v["class_index_i"]
        got = bench.get("best_index_o")
        assert got == index, f"cycle {cycle}: best index {got}, model {index} (best {best})"
        await bench.next()


@cocotb.test()
async def test_search_first_minimum(dut):
    """A sequence of class distances selects the first minimum (strict comparison)."""
    bench = UnitBench(dut, INPUTS)
    await bench.start()
    for distances in ([30, 20, 20, 25], [5, 5, 5], [100, 99, 1, 0, 0], [8191], [9000, 8500]):
        for c, dist in enumerate(distances):
            await bench.step(as_en=1, as_stage_1_en=1, amsize_read_lat_i=0, distance_i=dist,
                             class_index_i=c)
            await bench.next()
        got = bench.get("best_index_o")
        candidates = [d for d in distances if d < 8192]
        expected = distances.index(min(candidates)) if candidates else 0
        assert got == expected, f"distances {distances}: index {got}, expected {expected}"
        await bench.step(rst_ni=0, as_en=0)      # the unit only forgets through reset
        await bench.next()
        dut.rst_ni.value = 1
