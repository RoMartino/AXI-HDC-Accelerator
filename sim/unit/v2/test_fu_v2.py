# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Unit tests of the functional units of rtl/fu/, checked against ``hdcref``.

The units are driven through their uniform interface (docs/microarchitecture.md section 5).

All five FUs have the same ports, so one module drives any of them; ``HDC_FU`` (set by
``sim/Makefile``) says which one is the top level and selects its tests.
``test_bug_AS3_sim_gap_clears_accumulator`` (the SIM sums cleared by a pause between rows,
fixed in P4.2.2) is a strict expected failure where the RTL still has it.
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

COMMON = dict(start_i=0, en_i=0, sel_i=0, valid_i=0, last_i=0, scalar_i=0, a_i=0, b_i=0)
EXTRA = {
    "sim": dict(final_i=0),
    "search": dict(final_i=0),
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


# --- BUNDLE ------------------------------------------------------------------------------------

@only("bundle")
async def test_bundle_vs_hdcref(dut):
    """R hypervector rows over R*CB counter rows equal hdcref bundle (natural layout)."""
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
        expected, _ = ops.bundle(acc, hv, CB, "v2")
        assert np.array_equal(np.array(got, dtype=np.uint32), expected), f"trial {trial}"


@only("bundle")
async def test_bundle_phase_restarts_with_start(dut):
    """P4.2.4 (A.6): start_i restarts the step counter, whatever rows came before it."""
    rng = np.random.default_rng(cocotb.RANDOM_SEED)
    bench = UnitBench(dut, INPUTS)
    await bench.start()
    for _ in range(3):                                  # leave the step counter at 3
        await bench.step(en_i=1, sel_i=1, valid_i=1, a_i=0, b_i=0)
        await bench.next()
    await bench.step(start_i=1, en_i=0, valid_i=0)
    await bench.next()
    d = 32 * SIMD
    acc, hv = rand_words(rng, d * CB // 32), rand_words(rng, d // 32)
    got = []
    for c in range(CB):
        await bench.step(start_i=0, en_i=1, sel_i=1, valid_i=1, a_i=row(acc, c), b_i=row(hv, 0))
        got += int_to_words(bench.get("result_o"), SIMD)
        await bench.next()
    expected, _ = ops.bundle(acc, hv, CB, "v2")
    assert np.array_equal(np.array(got, dtype=np.uint32), expected), "rows from step 0"


@only("bundle")
async def test_bundle_overflow_flag(dut):
    """P4.2.7: overflow_o is high with the result of a row in which some counter wrapped."""
    rng = np.random.default_rng(cocotb.RANDOM_SEED)
    bench = UnitBench(dut, INPUTS)
    await bench.start()
    top = (1 << CB) - 1
    d = 32 * SIMD
    for wrap in (False, True, False):
        values = rng.integers(0, top, size=d)                  # below the top: no wrap
        if wrap:
            values[int(rng.integers(0, d))] = top
        acc = ops.counters_from_list(values.astype(np.int64), CB)
        hv = np.full(d // 32, 0xFFFFFFFF, dtype=np.uint32)     # every counter adds 1
        flags_ = []
        await bench.step(start_i=1, en_i=0, valid_i=0)        # a new instruction
        await bench.next()
        for c in range(CB):
            await bench.step(start_i=0, en_i=1, sel_i=1, valid_i=1, a_i=row(acc, c),
                             b_i=row(hv, 0))
            flags_.append(bench.get("overflow_o"))
            await bench.next()
        assert any(flags_) == wrap, f"wrap {wrap}: overflow_o {flags_}"


# --- CLIP --------------------------------------------------------------------------------------

@only("clip")
async def test_clip_vs_hdcref(dut):
    """R*CB counter rows give R hypervector rows equal to hdcref clip (count > floor(N/2))."""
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
        # count > floor(N/2) with the whole N (P4.2.7; the core never runs N >= 2**CB)
        expected = ops.bits_to_hv((ops.counters_to_list(acc, d, CB) > n // 2).astype(np.uint8))
        assert np.array_equal(np.array(got, dtype=np.uint32), expected), f"trial {trial}, N={n}"


@only("clip")
async def test_clip_top_counters(dut):
    """Counters at the top of their range (2**CB - 1, 2**(CB-1), 2**(CB-1) - 1) against small
    and large N: the comparison with floor(N/2) uses every bit of the counter (P4.3: at
    COUNTER_BITS = 32 a 31-bit comparison dropped bit 31 and gave 0 for counters >= 2**31)."""
    bench = UnitBench(dut, INPUTS)
    await bench.start()
    top = (1 << CB) - 1
    pattern = [top, 1 << (CB - 1), (1 << (CB - 1)) - 1, 0, top - 1, 1]
    d = 32 * SIMD
    values = np.array([pattern[i % len(pattern)] for i in range(d)], dtype=np.int64)
    acc = ops.counters_from_list(values, CB, "v2")
    for n in (0, 1, 2, 3, top - 1, top):
        got = []
        for c in range(CB + 1):
            v = dict(en_i=1, sel_i=1, valid_i=int(c < CB), scalar_i=n)
            if c < CB:
                v.update(a_i=row(acc, c))
            await bench.step(**v)
            if bench.get("valid_o"):
                got += int_to_words(bench.get("result_o"), SIMD)
            await bench.next()
        expected = ops.bits_to_hv((values > n // 2).astype(np.uint8))
        assert np.array_equal(np.array(got, dtype=np.uint32), expected), \
            f"N={n}: counters {pattern[:3]} vs floor(N/2) = {n // 2}"


# --- SIM ---------------------------------------------------------------------------------------

async def sim_rows(bench, a, b, rows):
    """Present ``rows`` rows (last and final on the last one); return the written distance."""
    result = None
    for r in range(rows + 5):
        v = dict(en_i=1, sel_i=1, valid_i=int(r < rows), last_i=int(r == rows - 1),
                 final_i=int(r == rows - 1))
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
    """SEARCH mode: the sums restart after the last row of each class; every class distance
    comes out with its index and the last/final tags."""
    rng = np.random.default_rng(cocotb.RANDOM_SEED)
    bench = UnitBench(dut, INPUTS)
    await bench.start()
    rows, classes = 2, 3
    q = rand_words(rng, rows * SIMD)
    cls = [rand_words(rng, rows * SIMD) for _ in range(classes)]
    seen = []
    for cycle in range(classes * rows + 5):
        c, r = divmod(cycle, rows)
        v = dict(en_i=1, sel_i=1, valid_i=int(c < classes), last_i=int(r == rows - 1),
                 final_i=int(c == classes - 1 and r == rows - 1), scalar_i=min(c, classes - 1))
        if c < classes:
            v.update(a_i=row(q, r), b_i=row(cls[c], r))
        await bench.step(**v)
        if bench.get("dist_valid_o") and bench.get("dist_end_o"):
            seen.append((bench.get("dist_index_o"), bench.get("result_o") & MASK32,
                         bench.get("dist_final_o")))
        await bench.next()
    want = [(c, ops.hamming(q, cls[c]), int(c == classes - 1)) for c in range(classes)]
    assert seen == want, f"class distances {seen}, expected {want}"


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
        await bench.step(en_i=1, sel_i=1, valid_i=1, last_i=int(r == rows - 1),
                         final_i=int(r == rows - 1), a_i=row(a, r), b_i=row(b, r))
        await bench.next()
    got = None
    for _ in range(5):
        await bench.step(en_i=1, valid_i=0, last_i=0, final_i=0)
        if bench.get("valid_o"):
            got = bench.get("result_o") & MASK32
        await bench.next()
    whole, tail = ops.hamming(a, b), ops.hamming(a[2 * SIMD:], b[2 * SIMD:])
    verdict(dut._log, "AS3 similarity gap", got == whole, signature=got == tail,
            observed=f"distance {got}: all rows {whole}, rows after the pause only {tail}")


@only("sim")
async def test_sim_start_clears(dut):
    """start_i clears the sums: rows of an unfinished vector do not leak into the next one."""
    rng = np.random.default_rng(cocotb.RANDOM_SEED)
    bench = UnitBench(dut, INPUTS)
    await bench.start()
    junk = rand_words(rng, SIMD)
    await bench.step(en_i=1, sel_i=1, valid_i=1, a_i=row(junk, 0), b_i=0)   # no last row
    await bench.next()
    await bench.step(start_i=1, valid_i=0)
    await bench.next()
    await bench.step(start_i=0)
    await bench.next()
    a, b = rand_words(rng, 2 * SIMD), rand_words(rng, 2 * SIMD)
    assert await sim_rows(bench, a, b, 2) == ops.hamming(a, b)


if FU == "sim":
    # P2/P3: a strict expected failure where the v1 behaviour is kept; registered only when the
    # SIM unit is the top level.
    _as3_sim_gap.__name__ = _as3_sim_gap.__qualname__ = "test_bug_AS3_sim_gap_clears_accumulator"
    test_bug_AS3_sim_gap_clears_accumulator = bug_test(_as3_sim_gap)


# --- SEARCH ------------------------------------------------------------------------------------

@only("search")
async def test_search_model(dut):
    """3000 random cycles against a model of the search unit (P4.2.2).

    At the clock edge of cycle t: start_i resets the best distance to all ones and the index to
    0; otherwise a strobe with last_i compares the distance (strict "<"), and a strobe with
    final_i raises the write strobe valid_o for cycle t+1, when the result holds the best index.
    """
    rng = random.Random(cocotb.RANDOM_SEED)
    bench = UnitBench(dut, INPUTS)
    await bench.start()
    best, index, wr = MASK32, 0, 0
    for cycle in range(3000):
        v = dict(start_i=int(rng.random() < 0.03), en_i=int(rng.random() < 0.9),
                 valid_i=int(rng.random() < 0.7), last_i=int(rng.random() < 0.4),
                 final_i=int(rng.random() < 0.1), scalar_i=rng.randrange(0, 64),
                 a_i=rng.randrange(0, 2**20))
        await bench.step(**v)
        if v["start_i"]:
            best, index, wr = MASK32, 0, 0
        else:
            wr = 0
            if v["en_i"] and v["valid_i"]:
                if v["last_i"] and v["a_i"] < best:
                    best, index = v["a_i"], v["scalar_i"]
                wr = v["final_i"]
        assert bench.get("result_o") & MASK32 == index, f"cycle {cycle}: best index"
        assert bench.get("index_o") == index and bench.get("dist_o") == best, f"cycle {cycle}"
        assert bench.get("valid_o") == wr, f"cycle {cycle}: write strobe"
        await bench.next()


@only("search")
async def test_search_first_minimum(dut):
    """A sequence of class distances: the first class at the minimum distance wins; the next
    instruction (start_i) starts again from all ones and index 0 (audit A.2)."""
    bench = UnitBench(dut, INPUTS)
    await bench.start()
    for distances, want in (([500, 300, 300, 410, 299, 299], (4, 299)), ([9000, 8800], (1, 8800))):
        await bench.step(start_i=1)
        await bench.next()
        for m, dist in enumerate(distances):
            await bench.step(start_i=0, en_i=1, valid_i=1, last_i=1, scalar_i=m, a_i=dist,
                             final_i=int(m == len(distances) - 1))
            await bench.next()
            await bench.step(en_i=1, valid_i=0, last_i=0, final_i=0, a_i=0)
            await bench.next()
        assert (bench.get("index_o"), bench.get("dist_o")) == want, f"{distances}"
