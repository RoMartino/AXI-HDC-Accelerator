# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""The algebra of Binary Spatter Codes, checked on the accelerator top level.

User ruling of 7 December 2026: the algebraic correctness of the BSC operations is the first
acceptance criterion of v2. Every test drives the accelerator through AXI4-Lite and AXI-Stream
(the protocol of the run, :mod:`hdc_tb.protocol`), computes with the RTL only (the results of
one instruction are the operands of the next), reads the results back and checks

* one rule of the algebra, computed from the RTL results themselves (involution,
  commutativity, majority, rotation, inverse, nearest class ...), and
* bit-exactness against ``hdcref`` with the **v2 specification** (natural counter layout), not
  the layout of the RTL under test.

Rules (design section 4):

* BIND is the XOR of the dimensions: involutive (``a ^ a = 0``, ``(a ^ b) ^ b = a``),
  commutative, associative, and it preserves the Hamming distance (``d(a^c, b^c) = d(a, b)``);
* BUNDLE + CLIP is the bitwise majority: counters added in the natural layout (the same bit
  order in BUNDLE and CLIP, which is the pi defect of v1), ``bit = count > floor(N/2)`` (a tie
  gives 0, documented tie-break); the majority is similar to its addends and BIND distributes
  over it;
* PERM is a cyclic rotation of the D dimensions by ``k`` whole rows (``32 * SIMD * k`` modulo
  D, so ``k`` counts modulo ``R``), with the opposite rotation as inverse; it preserves
  distances;
* SIM is the Hamming distance; random vectors are quasi-orthogonal (``~D/2``);
* SEARCH returns the first class at minimum Hamming distance (on a tie the first of the tied
  classes), with the right index also with one row per class, for class 0, right after another
  instruction, and for D > 8192.

Where an RTL still violates a rule the test is a strict expected failure
(:data:`hdc_tb.bsc.BSC_EXPECTED_FAILURES`); the fix of that rule removes the name.
Statistical bounds are 6 standard deviations (a false alarm has probability below 1e-8 per
check), with fixed seeds.
"""

from __future__ import annotations

import math
from typing import List, Sequence

import numpy as np
from hdc_tb import Allocator, HdcEnv, is_v2_hardware
from hdc_tb.bsc import bsc_test, check_expected_names, rule
from hdcref import ops
from hdcref import regmap as rm

SPEC = "v2"           # counter layout of the specification


# --- helpers ------------------------------------------------------------------------------------

async def setup(dut) -> HdcEnv:
    env = HdcEnv(dut)
    await env.start()
    return env


def d_of(env: HdcEnv, rows: int) -> int:
    return rows * env.cfg.row_bits


def d_near(env: HdcEnv, bits: int) -> int:
    """The largest whole-row D not above ``bits`` (at least one row)."""
    return max(1, bits // env.cfg.row_bits) * env.cfg.row_bits


def rows_of_d(env: HdcEnv, d: int) -> int:
    return d // env.cfg.row_bits


def space(env: HdcEnv) -> Allocator:
    """Row-aligned regions in every bank, a guard row between them, from row 0."""
    return Allocator(env.cfg, guard_rows=1)


def hv_bytes(d: int) -> int:
    return d // 8


def counter_bytes(env: HdcEnv, d: int) -> int:
    return d * env.cfg.cb // 8


def rotate(hv: np.ndarray, shift: int) -> np.ndarray:
    """Dimension ``i`` of ``hv`` moved to ``(i + shift) mod D`` (computed bit by bit)."""
    bits = ops.hv_to_bits(hv)
    return ops.bits_to_hv(np.roll(bits, shift % bits.size))


def majority(hvs: Sequence[np.ndarray]) -> np.ndarray:
    """Bitwise majority of ``hvs`` with the specified tie-break (a tie gives 0)."""
    counts = np.sum([ops.hv_to_bits(h).astype(np.int64) for h in hvs], axis=0)
    return ops.bits_to_hv((counts > len(hvs) // 2).astype(np.uint8))


def flip(env: HdcEnv, hv: np.ndarray, bits: int) -> np.ndarray:
    out = hv.copy()
    for i in env.rng.sample(range(32 * hv.size), bits):
        out[i // 32] ^= np.uint32(1 << (i % 32))
    return out


def first_argmin(values: Sequence[int]) -> int:
    best = 0
    for i, v in enumerate(values):
        if v < values[best]:
            best = i
    return best


async def read(env: HdcEnv, addr: int, nbytes: int) -> np.ndarray:
    return await env.store_region(addr, nbytes)


async def read_word(env: HdcEnv, addr: int) -> int:
    return int((await env.store_region(addr, env.cfg.row_bytes))[0])


def same(got: np.ndarray, want: np.ndarray, what: str) -> None:
    if not np.array_equal(got, want):
        diff = int(np.count_nonzero(ops.hv_to_bits(np.bitwise_xor(got, want))))
        rule(False, f"{what}: {diff} of {32 * want.size} bits differ")


async def bundle_n(env: HdcEnv, acc_addr: int, hv_addrs: Sequence[int], d: int) -> None:
    """Zero the counter block at ``acc_addr`` and BUNDLE every HV into it, in place."""
    await env.load_region(acc_addr, ops.zero_counters(d, env.cfg.cb))
    for a in hv_addrs:
        await env.bundle(acc_addr, acc_addr, a, d)


async def majority_on_rtl(env: HdcEnv, acc_addr: int, hv_addrs: Sequence[int], rd: int,
                          d: int) -> np.ndarray:
    """CLIP(BUNDLE of every HV, N = number of HVs) computed by the RTL, read back."""
    await bundle_n(env, acc_addr, hv_addrs, d)
    await env.clip(rd, acc_addr, len(hv_addrs), d)
    return await read(env, rd, hv_bytes(d))


# --- BIND -------------------------------------------------------------------------------------

@bsc_test
async def test_bsc_bind_xor_bitexact(dut):
    """BIND = XOR of every dimension, bit-exact with hdcref (random and edge operands)."""
    env = await setup(dut)
    for rows in sorted({1, 2, 3, max(1, 4096 // env.cfg.row_bits)}):
        d = d_of(env, rows)
        sp = space(env)
        a = env.random_words(d // 32)
        cases = [(a, env.random_words(d // 32)), (a, np.zeros_like(a)),
                 (a, np.full_like(a, 0xFFFFFFFF)), (a, ~a), (a, a.copy())]
        for i, (x, y) in enumerate(cases):
            rx, ry, rd = (sp.alloc(b, hv_bytes(d)) for b in (0, 1, 2))
            await env.load_region(rx, x)
            await env.load_region(ry, y)
            await env.bind(rd, rx, ry, d)
            got = await read(env, rd, hv_bytes(d))
            same(got, np.bitwise_xor(x, y), f"D={d} case {i}: BIND vs XOR")
            same(got, ops.bind(x, y), f"D={d} case {i}: BIND vs hdcref")


@bsc_test
async def test_bsc_bind_involution(dut):
    """a ^ a = 0 and (a ^ b) ^ b = a, each XOR computed by the RTL."""
    env = await setup(dut)
    for rows in (1, 2, 5):
        d = d_of(env, rows)
        sp = space(env)
        a, b = env.random_words(d // 32), env.random_words(d // 32)
        ra, ra2, rb = sp.alloc(0, hv_bytes(d)), sp.alloc(1, hv_bytes(d)), sp.alloc(1, hv_bytes(d))
        rz, rx, ry = sp.alloc(2, hv_bytes(d)), sp.alloc(2, hv_bytes(d)), sp.alloc(3, hv_bytes(d))
        await env.load_region(ra, a)
        await env.load_region(ra2, a)
        await env.load_region(rb, b)
        await env.bind(rz, ra, ra2, d)
        same(await read(env, rz, hv_bytes(d)), np.zeros_like(a), f"D={d}: a ^ a")
        await env.bind(rx, ra, rb, d)
        await env.bind(ry, rx, rb, d)
        same(await read(env, ry, hv_bytes(d)), a, f"D={d}: (a ^ b) ^ b")


@bsc_test
async def test_bsc_bind_commutative(dut):
    """a ^ b = b ^ a (the two operands swapped between the read ports)."""
    env = await setup(dut)
    for rows in (1, 3):
        d = d_of(env, rows)
        sp = space(env)
        a, b = env.random_words(d // 32), env.random_words(d // 32)
        ra, rb, p, q = (sp.alloc(k, hv_bytes(d)) for k in (0, 1, 2, 3))
        await env.load_region(ra, a)
        await env.load_region(rb, b)
        await env.bind(p, ra, rb, d)
        await env.bind(q, rb, ra, d)
        same(await read(env, p, hv_bytes(d)), await read(env, q, hv_bytes(d)),
             f"D={d}: a ^ b vs b ^ a")


@bsc_test
async def test_bsc_bind_associative(dut):
    """(a ^ b) ^ c = a ^ (b ^ c), every XOR computed by the RTL."""
    env = await setup(dut)
    for rows in (2, 4):
        d = d_of(env, rows)
        sp = space(env)
        a, b, c = (env.random_words(d // 32) for _ in range(3))
        ra, rb, rc = sp.alloc(0, hv_bytes(d)), sp.alloc(1, hv_bytes(d)), sp.alloc(2, hv_bytes(d))
        t1, t2 = sp.alloc(3, hv_bytes(d)), sp.alloc(3, hv_bytes(d))
        u, v = sp.alloc(0, hv_bytes(d)), sp.alloc(1, hv_bytes(d))
        for r, w in ((ra, a), (rb, b), (rc, c)):
            await env.load_region(r, w)
        await env.bind(t1, ra, rb, d)
        await env.bind(u, t1, rc, d)
        await env.bind(t2, rb, rc, d)
        await env.bind(v, ra, t2, d)
        left, right = await read(env, u, hv_bytes(d)), await read(env, v, hv_bytes(d))
        same(left, right, f"D={d}: (a ^ b) ^ c vs a ^ (b ^ c)")
        same(left, a ^ b ^ c, f"D={d}: vs hdcref")


@bsc_test
async def test_bsc_bind_preserves_hamming(dut):
    """d(a ^ c, b ^ c) = d(a, b), both distances measured by the RTL SIM."""
    env = await setup(dut)
    d = d_near(env, 2048)
    for trial in range(3):
        sp = space(env)
        a, c = env.random_words(d // 32), env.random_words(d // 32)
        b = flip(env, a, 50 + 300 * trial)
        ra, rb, rc = sp.alloc(0, hv_bytes(d)), sp.alloc(1, hv_bytes(d)), sp.alloc(2, hv_bytes(d))
        rac, rbc = sp.alloc(3, hv_bytes(d)), sp.alloc(1, hv_bytes(d))
        s1, s2 = sp.alloc(2, hv_bytes(d)), sp.alloc(2, hv_bytes(d))
        for r, w in ((ra, a), (rb, b), (rc, c)):
            await env.load_region(r, w)
        await env.bind(rac, ra, rc, d)
        await env.bind(rbc, rb, rc, d)
        await env.sim(s1, ra, rb, d)
        await env.sim(s2, rac, rbc, d)
        d_ab, d_acbc = await read_word(env, s1), await read_word(env, s2)
        rule(d_ab == ops.hamming(a, b), f"SIM(a, b) = {d_ab}, hdcref {ops.hamming(a, b)}")
        rule(d_acbc == d_ab, f"d(a^c, b^c) = {d_acbc} but d(a, b) = {d_ab}")


@bsc_test
async def test_bsc_random_quasi_orthogonal(dut):
    """Random HVs are quasi-orthogonal: SIM ~ D/2 within 6 sigma (sigma = sqrt(D)/2)."""
    env = await setup(dut)
    d = d_near(env, 4096)
    sigma = math.sqrt(d) / 2
    pairs = 8
    sp = space(env)
    dists: List[int] = []
    for _ in range(pairs):
        x, y = env.random_words(d // 32), env.random_words(d // 32)
        rx, ry, rd = sp.alloc(0, hv_bytes(d)), sp.alloc(1, hv_bytes(d)), sp.alloc(2, hv_bytes(d))
        await env.load_region(rx, x)
        await env.load_region(ry, y)
        await env.sim(rd, rx, ry, d)
        dist = await read_word(env, rd)
        rule(dist == ops.hamming(x, y), f"SIM = {dist}, hdcref {ops.hamming(x, y)}")
        rule(abs(dist - d / 2) <= 6 * sigma, f"D={d}: distance {dist} not within D/2 +- 6 sigma")
        dists.append(dist)
    mean = sum(dists) / pairs
    rule(abs(mean - d / 2) <= 6 * sigma / math.sqrt(pairs), f"mean distance {mean:.1f}, D={d}")
    dut._log.info("D=%d: random distances %s (D/2 = %d, sigma %.1f)", d, dists, d // 2, sigma)


@bsc_test
async def test_bsc_sim_whole_bank_extremes(dut):
    """SIM over a whole bank: d(a, a) = 0 and d(a, ~a) = D = 8 * 2**ADDR_WIDTH, the largest
    distance the hardware can produce (P10 adds the SIM lanes on ADDR_WIDTH + 4 bits); a
    SEARCH over the same bank as one class gives the same distance in SEARCH_DIST. v2 only: the
    v1 protocol's computed wait does not cover a SIM over a whole bank."""
    env = await setup(dut)
    if not await is_v2_hardware(env):
        dut._log.info("v1 hardware: whole-bank SIM not run")
        return
    cfg = env.cfg
    d = cfg.spm_rows * cfg.row_bits
    a = env.random_words(d // 32)
    ra, rb, rd = cfg.base(0), cfg.base(1), cfg.base(2)
    await env.load_region(ra, a)
    await env.load_region(rb, ~a)
    await env.sim(rd, ra, rb, d)
    dist = await read_word(env, rd)
    rule(dist == d, f"SIM(a, ~a) over a whole bank = {dist}, expected D = {d}")
    from hdcref import regmap as rm
    await env.search(rd, ra, rb, 1, d)
    got = await read_word(env, rd)
    best = await env.read_reg(rm.SEARCH_DIST)
    rule(got == 0 and best == d, f"SEARCH(a, [~a]): index {got}, SEARCH_DIST {best}, D = {d}")
    await env.load_region(rb, a)
    await env.sim(rd, ra, rb, d)
    dist = await read_word(env, rd)
    rule(dist == 0, f"SIM(a, a) over a whole bank = {dist}, expected 0")


# --- BUNDLE and CLIP -------------------------------------------------------------------------

@bsc_test
async def test_bsc_bundle_counters_bitexact(dut):
    """BUNDLE adds every bit to its own counter in the natural layout, modulo 2**CB."""
    env = await setup(dut)
    cfg = env.cfg
    top = (1 << cfg.cb) - 1
    for rows in (1, 2):
        d = d_of(env, rows)
        sp = space(env)
        values = env.np_rng.integers(0, top + 1, size=d)
        values[: d // 4] = top                              # a quarter of them wrap on a 1
        acc = ops.counters_from_list(values.astype(np.int64), cfg.cb, SPEC)
        hv = env.random_words(d // 32)
        racc, rhv = sp.alloc(2, counter_bytes(env, d)), sp.alloc(1, hv_bytes(d))
        rd = sp.alloc(3, counter_bytes(env, d))
        await env.load_region(racc, acc)
        await env.load_region(rhv, hv)
        await env.bundle(rd, racc, rhv, d)
        got = await read(env, rd, counter_bytes(env, d))
        want = (values + ops.hv_to_bits(hv)) % (1 << cfg.cb)
        rule(np.array_equal(ops.counters_to_list(got, d, cfg.cb, SPEC), want),
             f"D={d}: counter i + bit i (natural layout), modulo 2**{cfg.cb}")
        same(got, ops.bundle(acc, hv, cfg.cb, SPEC)[0], f"D={d}: BUNDLE vs hdcref")
        await env.bundle(racc, racc, rhv, d)                # in place (RD = RS1)
        same(await read(env, racc, counter_bytes(env, d)), got, f"D={d}: in-place BUNDLE")


@bsc_test
async def test_bsc_clip_threshold_rule(dut):
    """CLIP: bit i = counter i > floor(N/2); with N even a tie (counter = N/2) gives 0."""
    env = await setup(dut)
    cfg = env.cfg
    d = d_of(env, 2)
    # the largest N < 2**CB; v1 also checks N as an address (N + HVSIZE inside bank 0, A.3)
    n_max = min((1 << cfg.cb) - 1, (1 << cfg.aw) - hv_bytes(d))
    for n in sorted({0, 1, 2, 3, 6, 7, min(12, n_max), n_max}):
        sp = space(env)
        values = env.np_rng.integers(0, min(n + 3, (1 << cfg.cb) - 1) + 1, size=d)
        values[:4] = n // 2                                 # ties and their neighbours
        values[4:8] = n // 2 + 1
        acc = ops.counters_from_list(values.astype(np.int64), cfg.cb, SPEC)
        racc, rd = sp.alloc(2, counter_bytes(env, d)), sp.alloc(3, hv_bytes(d))
        await env.load_region(racc, acc)
        await env.clip(rd, racc, n, d)
        got = await read(env, rd, hv_bytes(d))
        same(got, ops.bits_to_hv((values > n // 2).astype(np.uint8)), f"N={n}: count > N//2")
        same(got, ops.clip(acc, n, cfg.cb, SPEC), f"N={n}: CLIP vs hdcref")


@bsc_test
async def test_bsc_bundle_clip_same_group_order(dut):
    """CLIP(BUNDLE(0, x), 1) = x: BUNDLE and CLIP use the same order of bits (no pi)."""
    env = await setup(dut)
    for rows in (1, 2, 3):
        d = d_of(env, rows)
        sp = space(env)
        x = env.random_words(d // 32)
        rx, racc, rd = sp.alloc(1, hv_bytes(d)), sp.alloc(2, counter_bytes(env, d)), \
            sp.alloc(3, hv_bytes(d))
        await env.load_region(rx, x)
        got = await majority_on_rtl(env, racc, [rx], rd, d)
        same(got, x, f"D={d}: CLIP(BUNDLE(0, x), 1) vs x")


@bsc_test
async def test_bsc_bundle_majority(dut):
    """CLIP(BUNDLE of n HVs, n) is the bitwise majority (odd n) with ties to 0 (even n)."""
    env = await setup(dut)
    cfg = env.cfg
    d = d_of(env, 2)
    for n in (3, 4, 5, 7):
        if n >= 1 << cfg.cb:
            continue
        sp = space(env)
        xs = [env.random_words(d // 32) for _ in range(n)]
        addrs = []
        for x in xs:
            addrs.append(sp.alloc(1, hv_bytes(d)))
            await env.load_region(addrs[-1], x)
        racc, rd = sp.alloc(2, counter_bytes(env, d)), sp.alloc(3, hv_bytes(d))
        got = await majority_on_rtl(env, racc, addrs, rd, d)
        counters = await read(env, racc, counter_bytes(env, d))
        want = np.sum([ops.hv_to_bits(x).astype(np.int64) for x in xs], axis=0)
        rule(np.array_equal(ops.counters_to_list(counters, d, cfg.cb, SPEC), want),
             f"n={n}: the counters hold the number of ones of every dimension")
        same(got, majority(xs), f"n={n}: CLIP(BUNDLE) vs bitwise majority")


@bsc_test
async def test_bsc_bundle_similar_to_addends(dut):
    """The majority of 3 random HVs is near each of them (~D/4) and far from others (~D/2)."""
    env = await setup(dut)
    d = d_near(env, 4096)
    sp = space(env)
    xs = [env.random_words(d // 32) for _ in range(3)]
    other = env.random_words(d // 32)
    addrs = []
    for x in xs + [other]:
        addrs.append(sp.alloc(1, hv_bytes(d)))
        await env.load_region(addrs[-1], x)
    racc, rm = sp.alloc(2, counter_bytes(env, d)), sp.alloc(3, hv_bytes(d))
    m = await majority_on_rtl(env, racc, addrs[:3], rm, d)
    sigma_near, sigma_far = math.sqrt(d * 3 / 16), math.sqrt(d) / 2
    dists = []
    for a in addrs:
        rd = sp.alloc(0, hv_bytes(d))
        await env.sim(rd, rm, a, d)
        dists.append(await read_word(env, rd))
    for i, dist in enumerate(dists[:3]):
        rule(abs(dist - d / 4) <= 6 * sigma_near,
             f"d(majority, addend {i}) = {dist}, expected D/4 = {d // 4} +- 6 sigma")
    rule(abs(dists[3] - d / 2) <= 6 * sigma_far,
         f"d(majority, unrelated HV) = {dists[3]}, expected D/2 = {d // 2}")
    rule(dists == [ops.hamming(m, h) for h in xs + [other]], "SIM vs hdcref")
    dut._log.info("D=%d: d(majority, addends) = %s, d(majority, other) = %d", d, dists[:3],
                  dists[3])


@bsc_test
async def test_bsc_bind_distributes_over_bundle(dut):
    """c ^ majority(x1, x2, x3) = majority(c ^ x1, c ^ x2, c ^ x3), both sides on the RTL."""
    env = await setup(dut)
    d = d_of(env, 2)
    sp = space(env)
    c = env.random_words(d // 32)
    xs = [env.random_words(d // 32) for _ in range(3)]
    rc = sp.alloc(0, hv_bytes(d))
    await env.load_region(rc, c)
    rxs = []
    for x in xs:
        rxs.append(sp.alloc(1, hv_bytes(d)))
        await env.load_region(rxs[-1], x)
    # left: c ^ majority(x)
    racc1, rm = sp.alloc(2, counter_bytes(env, d)), sp.alloc(3, hv_bytes(d))
    await majority_on_rtl(env, racc1, rxs, rm, d)
    rleft = sp.alloc(1, hv_bytes(d))
    await env.bind(rleft, rc, rm, d)
    left = await read(env, rleft, hv_bytes(d))
    # right: majority(c ^ x)
    rcx = []
    for rx in rxs:
        rcx.append(sp.alloc(3, hv_bytes(d)))
        await env.bind(rcx[-1], rc, rx, d)
    racc2, rright = sp.alloc(2, counter_bytes(env, d)), sp.alloc(3, hv_bytes(d))
    right = await majority_on_rtl(env, racc2, rcx, rright, d)
    same(left, right, "c ^ maj(x) vs maj(c ^ x)")
    same(left, c ^ majority(xs), "vs hdcref")


# --- PERM --------------------------------------------------------------------------------------

@bsc_test
async def test_bsc_permute_rotation(dut):
    """PERM by k (0 <= k < R) rotates the D dimensions by 32 * SIMD * k (cyclic, modulo D)."""
    env = await setup(dut)
    row = env.cfg.row_bits
    for rows in (2, 3, 5):
        d = d_of(env, rows)
        sp = space(env)
        x = env.random_words(d // 32)
        rx = sp.alloc(0, hv_bytes(d))
        await env.load_region(rx, x)
        for k in range(rows):
            rd = sp.alloc(2, hv_bytes(d))
            await env.permute(rd, rx, k, d)
            got = await read(env, rd, hv_bytes(d))
            same(got, rotate(x, k * row), f"R={rows}, k={k}: rotation by {k * row} dimensions")
            same(got, ops.permute(x, k, env.cfg.simd), f"R={rows}, k={k}: vs hdcref")


@bsc_test
async def test_bsc_permute_inverse_and_isometry(dut):
    """PERM by R-k undoes PERM by k; PERM keeps distances; a rotated HV is ~D/2 from itself."""
    env = await setup(dut)
    rows = max(4, rows_of_d(env, d_near(env, 2048)))
    d = d_of(env, rows)
    sp = space(env)
    a, b = env.random_words(d // 32), env.random_words(d // 32)
    ra, rb = sp.alloc(0, hv_bytes(d)), sp.alloc(1, hv_bytes(d))
    await env.load_region(ra, a)
    await env.load_region(rb, b)
    s0 = sp.alloc(2, hv_bytes(d))
    await env.sim(s0, ra, rb, d)
    d_ab = await read_word(env, s0)
    sigma = math.sqrt(d) / 2
    for k in (1, 2, rows - 1):
        pa, pb, back = sp.alloc(2, hv_bytes(d)), sp.alloc(3, hv_bytes(d)), sp.alloc(1, hv_bytes(d))
        await env.permute(pa, ra, k, d)
        await env.permute(pb, rb, k, d)
        await env.permute(back, pa, rows - k, d)
        same(await read(env, back, hv_bytes(d)), a, f"R={rows}: PERM(PERM(a, {k}), {rows - k})")
        s1, s2 = sp.alloc(0, hv_bytes(d)), sp.alloc(0, hv_bytes(d))
        await env.sim(s1, pa, pb, d)
        await env.sim(s2, ra, pa, d)
        d_papb, d_apa = await read_word(env, s1), await read_word(env, s2)
        rule(d_papb == d_ab, f"k={k}: d(PERM a, PERM b) = {d_papb}, d(a, b) = {d_ab}")
        rule(abs(d_apa - d / 2) <= 6 * sigma, f"k={k}: d(a, PERM a) = {d_apa}, D/2 = {d // 2}")


@bsc_test
async def test_bsc_permute_mod_d(dut):
    """PERM with k >= R rotates by k modulo R rows (k * 32 * SIMD modulo D): nothing else."""
    env = await setup(dut)
    row = env.cfg.row_bits
    rows = 3
    d = d_of(env, rows)
    ks = [rows, rows + 1, 2 * rows + 2, 5 * rows + 1]
    if await is_v2_hardware(env):
        ks += [2**31 + 5, 2**32 - 1]                       # RS2 is a scalar for PERM in v2
    sp = space(env)
    x = env.random_words(d // 32)
    rx = sp.alloc(0, hv_bytes(d))
    await env.load_region(rx, x)
    for k in ks:
        # room for the rows a defective PERM would write after RD
        rd = sp.alloc(2, (6 * rows + 2) * env.cfg.row_bytes)
        canary = env.random_words((6 * rows + 2) * env.cfg.simd)
        await env.load_region(rd, canary)
        await env.permute(rd, rx, k, d)
        got = await read(env, rd, (6 * rows + 2) * env.cfg.row_bytes)
        same(got[:d // 32], rotate(x, (k % rows) * row), f"k={k}: rotation by k mod R rows")
        same(got[:d // 32], rotate(x, (k * row) % d), f"k={k}: rotation by 32*SIMD*k mod D")
        same(got[d // 32:], canary[d // 32:], f"k={k}: rows after RD untouched")


@bsc_test
async def test_bsc_permute_single_row(dut):
    """With one row (R = 1) every rotation is the identity: PERM copies the vector."""
    env = await setup(dut)
    d = d_of(env, 1)
    sp = space(env)
    x = env.random_words(d // 32)
    rx = sp.alloc(0, hv_bytes(d))
    await env.load_region(rx, x)
    for k in (0, 1, 3):
        rd = sp.alloc(2, hv_bytes(d))
        await env.load_region(rd, env.random_words(d // 32))
        await env.permute(rd, rx, k, d)
        same(await read(env, rd, hv_bytes(d)), x, f"R=1, k={k}: PERM is a copy")


# --- SEARCH ------------------------------------------------------------------------------------

async def search_case(env: HdcEnv, query: np.ndarray, classes: np.ndarray, d: int,
                      what: str, sp: Allocator) -> int:
    """SEARCH on the RTL; check it against the RTL SIM distances and against hdcref."""
    n = classes.shape[0]
    rq, rc = sp.alloc(0, hv_bytes(d)), sp.alloc(1, n * hv_bytes(d))
    rd = sp.alloc(2, hv_bytes(d))
    await env.load_region(rq, query)
    await env.load_region(rc, classes.reshape(-1))
    index, _ = await env.search(rd, rq, rc, n, d)
    got = await read_word(env, rd)
    dists = [ops.hamming(query, c) for c in classes]
    rule(got == first_argmin(dists), f"{what}: index {got}, distances {dists}")
    rule(got == index, f"{what}: index {got}, hdcref {index}")
    return got


@bsc_test
async def test_bsc_search_min_hamming(dut):
    """SEARCH = first class at minimum Hamming distance, the same one the RTL SIM finds."""
    env = await setup(dut)
    for rows, n in ((2, 2), (3, 5), (4, 3), (2, 6)):
        d = d_of(env, rows)
        sp = space(env)
        query = env.random_words(d // 32)
        best = env.rng.randrange(n)
        classes = np.stack([flip(env, query, 3 + (c != best) * (10 + 7 * c)) for c in range(n)])
        if n >= 3:                                   # two classes at the minimum: the first wins
            other = (best + 1 + env.rng.randrange(n - 1)) % n
            classes[other] = classes[best]
        got = await search_case(env, query, classes, d, f"R={rows}, {n} classes", sp)
        # the same answer from the SIM instruction, class by class
        rq, rc = sp.alloc(0, hv_bytes(d)), sp.alloc(1, n * hv_bytes(d))
        await env.load_region(rq, query)
        await env.load_region(rc, classes.reshape(-1))
        sims = []
        for c in range(n):
            rd = sp.alloc(3, hv_bytes(d))
            await env.sim(rd, rq, rc + c * hv_bytes(d), d)
            sims.append(await read_word(env, rd))
        rule(got == first_argmin(sims), f"SEARCH {got} vs first minimum of SIM {sims}")


@bsc_test
async def test_bsc_search_single_row(dut):
    """One row per class (HVSIZE = 4 * SIMD bytes): the nearest class wins, in any position."""
    env = await setup(dut)
    d = d_of(env, 1)
    n = 4
    for best in range(n):
        sp = space(env)
        query = env.random_words(d // 32)
        classes = np.stack([query.copy() if c == best else flip(env, query, 9 + 4 * c)
                            for c in range(n)])
        await search_case(env, query, classes, d, f"R=1, nearest class {best}", sp)


@bsc_test
async def test_bsc_search_class0_back_to_back(dut):
    """Class 0 is found right after another SEARCH, a BUNDLE or a CLIP (no reset in between)."""
    env = await setup(dut)
    cfg = env.cfg
    d, n = d_of(env, 2), 3
    sp = space(env)
    q1 = env.random_words(d // 32)
    c1 = np.stack([flip(env, q1, 40 + c) for c in range(n)])
    c1[2] = q1                                        # the first search answers 2 (distance 0)
    q2 = env.random_words(d // 32)
    c2 = np.stack([q2.copy()] + [flip(env, q2, 5 + c) for c in range(1, n)])  # answer: 0
    rq1, rc1, rq2, rc2 = (sp.alloc(b, n * hv_bytes(d)) for b in (0, 1, 2, 3))
    await env.load_region(rq1, q1)
    await env.load_region(rc1, c1.reshape(-1))
    await env.load_region(rq2, q2)
    await env.load_region(rc2, c2.reshape(-1))
    acc = ops.counters_from_list(env.np_rng.integers(0, 4, size=d).astype(np.int64), cfg.cb, SPEC)
    racc = sp.alloc(3, counter_bytes(env, d))
    await env.load_region(racc, acc)
    rd1, rd2 = sp.alloc(2, hv_bytes(d)), sp.alloc(0, hv_bytes(d))
    scratch = sp.alloc(1, hv_bytes(d))
    store_first = getattr(env.protocol, "store_before_search", None)
    answers = {}
    for before in ("search", "bundle", "clip"):
        if store_first is not None:
            env.protocol.store_before_search = True
        if before == "search":
            await env.search(rd1, rq1, rc1, n, d)
        elif before == "bundle":
            await env.bundle(racc, racc, rq1, d)
        else:
            await env.clip(scratch, racc, 3, d)
        if store_first is not None:
            env.protocol.store_before_search = False      # nothing between the two instructions
        await env.search(rd2, rq2, rc2, n, d)
        answers[before] = await read_word(env, rd2)
    if store_first is not None:
        env.protocol.store_before_search = store_first
    rule(answers == {"search": 0, "bundle": 0, "clip": 0},
         f"class 0 equals the query; SEARCH right after X answered {answers}")


@bsc_test
async def test_bsc_search_large_d(dut):
    """D = 16384 with every class farther than 8192: the nearest one is still found."""
    env = await setup(dut)
    d = 16384
    sp = space(env)
    query = env.random_words(d // 32)
    classes = np.stack([~flip(env, query, 600), ~flip(env, query, 1000), ~flip(env, query, 800)])
    await search_case(env, query, classes, d, "D=16384, distances > 8192", sp)



@bsc_test
async def test_bsc_search_tie_first_class(dut):
    """Ties at the minimum distance: the first class wins, whatever its position, whether the
    tied classes are equal or different vectors, at distance 0 and at distance D."""
    env = await setup(dut)
    v2 = await is_v2_hardware(env)
    for rows, dists, what in (
            (2, (9, 5, 7, 5), "tie of classes 1 and 3"),
            (2, (5, 9, 9, 5), "tie of the first and the last class"),
            (3, (6, 6, 6, 6, 6), "every class at the same distance"),
            (2, (0, 4, 0), "tie at distance 0"),
            (2, (-1, -1, -1), "every class at distance D"),
            (1, (8, 3, 3), "R = 1, tie of classes 1 and 2")):
        d = d_of(env, rows)
        sp = space(env)
        query = env.random_words(d // 32)
        classes = np.stack([~query if k < 0 else flip(env, query, k) for k in dists])
        got = await search_case(env, query, classes, d, what, sp)
        want = [i for i, k in enumerate(dists) if k == min(dists)][0]
        rule(got == want, f"{what}: index {got}, the first of the tied classes is {want}")
        if v2:                                       # v1 has no SEARCH_DIST register
            rule(await env.read_reg(rm.SEARCH_DIST) == ops.hamming(query, classes[want]),
                 f"{what}: SEARCH_DIST")


check_expected_names(globals())
