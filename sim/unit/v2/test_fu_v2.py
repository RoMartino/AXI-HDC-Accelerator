# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Unit tests of the functional units of rtl/fu/, checked against ``hdcref``.

The units are driven through their uniform interface (docs/microarchitecture.md section 5).

All five FUs have the same ports, so one module drives any of them; ``HDC_FU`` (set by
``sim/Makefile``) says which one is the top level and selects its tests. The v1 behaviours that
P3 keeps on purpose are checked as such: the v1 counter layout (pi) in BUNDLE, the CLIP
threshold truncated to CB bits, the SEARCH state kept across instructions, and, as a strict
expected failure, the SIM sums cleared by a pause between rows (suspected AS3).
"""

from __future__ import annotations

import os
import random

import cocotb
import numpy as np
from hdc_tb.bugs import bug_test, verdict
from hdc_tb.unit import MASK32, UnitBench, generics, int_to_words, words_to_int
from hdcref import ops

SIMD, CB = generics()
FU = os.environ.get("HDC_FU", "bind")
CN = 32 // CB

COMMON = dict(start_i=0, en_i=0, sel_i=0, valid_i=0, last_i=0, scalar_i=0, a_i=0, b_i=0,
              v1_stall_i=0, v1_replay_i=0)
EXTRA = {
    "sim": dict(v1_rd_done_i=0, v1_class_end_i=0, v1_search_i=0, v1_hvsize_i=4 * SIMD),
    "search": dict(v1_rd_done_i=0, v1_class_end_i=0),
}
INPUTS = dict(COMMON, **EXTRA.get(FU, {}))


def only(name: str, **kwargs):
    """A cocotb test that runs only when the FU under test is ``name``."""
    def wrap(func):
        return cocotb.test(skip=name != FU, **kwargs)(func)
    return wrap


def rand_words(rng, n: int) -> np.ndarray:
    return rng.integers(0, 2**32, size=n, dtype=np.uint64).astype(np.uint32)


def row(words: np.ndarray, r: int) -> int:
    return words_to_int(words[r * SIMD:(r + 1) * SIMD])


# --- BIND --------------------------------------------------------------------------------------

@only("bind")
async def test_bind_vs_hdcref(dut):
    """Rows in, XOR rows out one cycle later with valid_o; the operand gate gives zeros."""
    rng = np.random.default_rng(cocotb.RANDOM_SEED)
    bench = UnitBench(dut, INPUTS)
    await bench.start()
    rows = 6
    a, b = rand_words(rng, rows * SIMD), rand_words(rng, rows * SIMD)
    got = []
    for r in range(rows):
        # the row is at the FU input in this cycle; result and strobe appear after the edge
        await bench.step(en_i=1, sel_i=1, valid_i=1, a_i=row(a, r), b_i=row(b, r))
        assert bench.get("valid_o") == 1, f"row {r}: valid_o"
        got += int_to_words(bench.get("result_o"), SIMD)
        await bench.next()
    await bench.step(en_i=1, sel_i=1, valid_i=0)
    assert bench.get("valid_o") == 0, "no strobe without a row"
    await bench.next()
    assert np.array_equal(np.array(got, dtype=np.uint32), ops.bind(a, b)), "XOR rows"
    await bench.step(en_i=1, sel_i=0, valid_i=1, a_i=row(a, 0), b_i=row(b, 0))
    assert bench.get("result_o") == 0, "a closed operand gate gives zero operands"
    await bench.next()
    await bench.step(en_i=1, sel_i=1, valid_i=1, v1_stall_i=1, a_i=row(a, 1), b_i=row(b, 0))
    assert bench.get("result_o") == 0, "stall holds the result"


# --- BUNDLE ------------------------------------------------------------------------------------

@only("bundle")
async def test_bundle_vs_hdcref(dut):
    """R hypervector rows over R*CB counter rows equal hdcref bundle in v1 layout (pi)."""
    rng = np.random.default_rng(cocotb.RANDOM_SEED)
    bench = UnitBench(dut, INPUTS)
    await bench.start()
    for trial, rows in enumerate((1, 2, 3)):
        d = 32 * SIMD * rows
        acc = rand_words(rng, d * CB // 32)
        hv = rand_words(rng, d // 32)
        if trial == 0:
            acc[:] = 0xFFFFFFFF                         # every counter wraps
            hv[:] = 0xFFFFFFFF
        got = []
        for c in range(rows * CB):
            await bench.step(en_i=1, sel_i=1, valid_i=1, a_i=row(acc, c), b_i=row(hv, c // CB))
            assert bench.get("valid_o") == 1, f"counter row {c}: valid_o"
            got += int_to_words(bench.get("result_o"), SIMD)
            await bench.next()
        expected, _ = ops.bundle(acc, hv, CB, "v1")
        assert np.array_equal(np.array(got, dtype=np.uint32), expected), f"trial {trial}"
        assert bench.get("v1_phase_o") == 0, "step counter back to 0 after whole rows"


@only("bundle")
async def test_bundle_phase_kept_across_instructions(dut):
    """v1 (A.6): the step counter is cleared only by the reset, not by start_i."""
    bench = UnitBench(dut, INPUTS)
    await bench.start()
    for _ in range(3):
        await bench.step(en_i=1, sel_i=1, valid_i=1)
        await bench.next()
    await bench.step(start_i=1, en_i=0, valid_i=0)
    assert bench.get("v1_phase_o") == 3 % CB


# --- CLIP --------------------------------------------------------------------------------------

@only("clip")
async def test_clip_vs_hdcref(dut):
    """R*CB counter rows give R hypervector rows equal to hdcref clip (v1 threshold rule)."""
    rng = np.random.default_rng(cocotb.RANDOM_SEED)
    bench = UnitBench(dut, INPUTS)
    await bench.start()
    for trial, rows in enumerate((1, 2, 3)):
        d = 32 * SIMD * rows
        values = rng.integers(0, 1 << CB, size=d)
        acc = ops.counters_from_list(values, CB, "v2")
        n = int(rng.integers(0, 1 << 20)) if trial == 2 else int(rng.integers(0, 1 << CB))
        got = []
        for c in range(rows * CB + 1):
            v = dict(en_i=1, sel_i=1, valid_i=int(c < rows * CB), scalar_i=n)
            if c < rows * CB:
                v.update(a_i=row(acc, c))
            await bench.step(**v)
            if bench.get("valid_o"):
                got += int_to_words(bench.get("result_o"), SIMD)
            await bench.next()
        expected = ops.clip(acc, n, CB, "v1")
        assert np.array_equal(np.array(got, dtype=np.uint32), expected), f"trial {trial}, N={n}"


# --- SIM ---------------------------------------------------------------------------------------

async def sim_rows(bench, a, b, rows, *, search=False, class_end_last=False):
    """Present ``rows`` rows (v1 rd_done on the last), then wait for valid_o; return word 0."""
    result = None
    for r in range(rows + 5):
        v = dict(en_i=1, sel_i=1, valid_i=int(r < rows), v1_search_i=int(search),
                 v1_rd_done_i=int(r == rows - 1),
                 v1_class_end_i=int(class_end_last and r == rows - 1))
        if r < rows:
            v.update(a_i=row(a, r), b_i=row(b, r))
        await bench.step(**v)
        if bench.get("valid_o"):
            result = bench.get("result_o") & MASK32
        await bench.next()
    return result


@only("sim")
async def test_sim_vs_hdcref(dut):
    """SIM: the distance of R rows is in word 0 of result_o, three cycles after the last row."""
    rng = np.random.default_rng(cocotb.RANDOM_SEED)
    bench = UnitBench(dut, INPUTS)
    await bench.start()
    for rows in (1, 2, 5):
        a, b = rand_words(rng, rows * SIMD), rand_words(rng, rows * SIMD)
        got = await sim_rows(bench, a, b, rows)
        assert got == ops.hamming(a, b), f"{rows} rows"
        assert bench.get("result_o") >> 32 == 0, "only word 0 carries the distance"


@only("sim")
async def test_sim_search_classes(dut):
    """SEARCH mode: the lane sums restart after the last row of each class."""
    rng = np.random.default_rng(cocotb.RANDOM_SEED)
    bench = UnitBench(dut, INPUTS)
    await bench.start()
    rows, classes = 2, 3
    q = rand_words(rng, rows * SIMD)
    cls = [rand_words(rng, rows * SIMD) for _ in range(classes)]
    seen = []
    for c in range(classes):
        for r in range(rows):
            await bench.step(en_i=1, sel_i=1, valid_i=1, v1_search_i=1,
                             v1_class_end_i=int(r == rows - 1), a_i=row(q, r), b_i=row(cls[c], r))
            await bench.next()
    for _ in range(4):
        await bench.step(en_i=1, valid_i=0, v1_search_i=1)
        seen.append(bench.get("result_o") & MASK32)
        await bench.next()
    assert ops.hamming(q, cls[-1]) in seen, "last class distance"


async def _as3_sim_gap(dut):
    """AS3 (suspected, audit A): a pause between rows must keep the rows already summed."""
    rng = np.random.default_rng(cocotb.RANDOM_SEED)
    bench = UnitBench(dut, INPUTS)
    await bench.start()
    rows = 4
    a, b = rand_words(rng, rows * SIMD), rand_words(rng, rows * SIMD)
    for r in range(rows):
        if r == 2:
            await bench.step(en_i=1, sel_i=1, valid_i=0)
            await bench.next()
        await bench.step(en_i=1, sel_i=1, valid_i=1, v1_rd_done_i=int(r == rows - 1),
                         a_i=row(a, r), b_i=row(b, r))
        await bench.next()
    got = None
    for _ in range(5):
        await bench.step(en_i=1, valid_i=0)
        if bench.get("valid_o"):
            got = bench.get("result_o") & MASK32
        await bench.next()
    whole, tail = ops.hamming(a, b), ops.hamming(a[2 * SIMD:], b[2 * SIMD:])
    verdict(dut._log, "AS3 similarity gap", got == whole, signature=got == tail,
            observed=f"distance {got}: all rows {whole}, rows after the pause only {tail}")


if FU == "sim":
    # A strict expected failure on rtl/ in P3 (the v1 behaviour is kept); registered only
    # when the SIM unit is the top level.
    _as3_sim_gap.__name__ = _as3_sim_gap.__qualname__ = "test_bug_AS3_sim_gap_clears_accumulator"
    test_bug_AS3_sim_gap_clears_accumulator = bug_test(_as3_sim_gap)


# --- SEARCH ------------------------------------------------------------------------------------

@only("search")
async def test_search_cycle_model(dut):
    """3000 random cycles against a cycle model of the v1 search path.

    At the clock edge of cycle t the compare uses: the enable of cycle t-2, the row strobe,
    class end and class index of cycle t-3, and the stall, replay and distance of cycle t.
    """
    rng = random.Random(cocotb.RANDOM_SEED)
    bench = UnitBench(dut, INPUTS)
    await bench.start()
    hist = []
    best, index = 8192, 0
    for cycle in range(3000):
        v = dict(en_i=int(rng.random() < 0.9), valid_i=int(rng.random() < 0.7),
                 v1_class_end_i=int(rng.random() < 0.4), scalar_i=rng.randrange(0, 64),
                 a_i=rng.randrange(0, 9000), v1_stall_i=int(rng.random() < 0.05),
                 v1_replay_i=int(rng.random() < 0.05))
        hist.append(v)
        await bench.step(**v)
        if cycle >= 3:
            en2, old = hist[-3]["en_i"], hist[-4]
            if (not v["v1_stall_i"] and en2 and (old["valid_i"] or v["v1_replay_i"])
                    and old["v1_class_end_i"] and best > v["a_i"]):
                best, index = v["a_i"], old["scalar_i"]
        assert bench.get("result_o") & MASK32 == index, f"cycle {cycle}"
        await bench.next()


@only("search")
async def test_search_first_minimum(dut):
    """A sequence of class distances: the first class at the minimum distance wins."""
    bench = UnitBench(dut, INPUTS)
    await bench.start()
    distances = [500, 300, 300, 410, 299, 299]
    # class m ends at cycle t_m: valid and class_end then, its distance on a_i three cycles later
    plan = {}
    for m, dist in enumerate(distances):
        plan.setdefault(2 * m, {}).update(valid_i=1, v1_class_end_i=1, scalar_i=m)
        plan.setdefault(2 * m + 3, {}).update(a_i=dist)
    for t in range(2 * len(distances) + 6):
        v = dict(en_i=1, valid_i=0, v1_class_end_i=0, scalar_i=0, a_i=0)
        v.update(plan.get(t, {}))
        if "a_i" not in plan.get(t, {}):
            v["a_i"] = 9999
        await bench.step(**v)
        await bench.next()
    assert bench.get("result_o") & MASK32 == 4, "first class at distance 299"
