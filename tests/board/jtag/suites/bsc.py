# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""(v2) The rules of Binary Spatter Codes on silicon (ruling of 07/12: the acceptance criterion
with priority).

Every result is computed by the accelerator under the v2 protocol and compared bit for bit with
an expectation computed directly from the rule (numpy on the bit vectors), and with hdcref:

* BIND = XOR: a xor b, commutative, a xor a = 0, involution (a xor b) xor b = a, associative,
  in place (RD = RS1, RD = RS2); bind preserves the Hamming distance;
* BUNDLE + CLIP = bitwise majority: the counters are the per-dimension sums in the natural
  layout (no pi: CLIP(BUNDLE(0, x), 1) = x), CLIP(N) gives count > floor(N/2) (ties of an even
  N give 0), N = 0 gives the OR; the bundle is closer to its addends than D/2; a counter that
  wraps sets STATUS.overflow, one that does not wrap does not;
* PERM = cyclic rotation of whole rows mod D: dimension i goes to (i + 32 SIMD k) mod D for any
  32-bit k (k mod R), the inverse rotation restores the vector, two rotations compose;
* SEARCH = first class at minimum Hamming distance, SEARCH_DIST = that distance = SIM of the
  pair: with one row per class (N2), with the answer in class 0, repeated back to back (A.2),
  right after BUNDLE/CLIP/SEARCH with two rows per class (N1/N3), on ties, with D > 8192 (A.2),
  with the classes filling a whole bank (N4);
* random vectors are quasi-orthogonal (distance about D/2).

Footprints of a whole bank (BUNDLE and CLIP of 2^ADDR_WIDTH bytes of counters, SEARCH over
2^ADDR_WIDTH bytes of classes: N4) are in ``full_bank_footprints``.
"""

from __future__ import annotations

from typing import Dict, List, Optional

import numpy as np
from hdcref import ops

from hdcjtag import program as P
from hdcjtag.suite import Context

from .common import flip_bits, rand_counters, rand_words

DRIVERS = ("accel_v2",)
SENT = 0x5EAF00D5


def new(ctx: Context):
    p, a = ctx.new()
    a.pl_reset()
    return p, a


def go(ctx: Context, p: P.Program, test: str) -> Optional[P.RunResult]:
    r = ctx.run(p, timeout_s=300)
    if r is None:
        ctx.record(test, "hang", "board recovered: %s" % ctx.last_hang)
        return None
    if not r.ok:
        ctx.record(test, "fail", "batch failed: %s" % r.describe())
        return None
    return r


def bits(hv: np.ndarray) -> np.ndarray:
    return ops.hv_to_bits(hv).astype(np.int64)


def sizes(a, kind: str = "hv") -> List[int]:
    """HVSIZE values: 1, 2 and 3 rows, D = 1024, 8192, 16384, 32768 bits (whole rows)."""
    row = a.row
    out = [row, 2 * row, 3 * row, 128, 1024, 2048, 4096]
    if kind == "cnt":
        out = [h for h in out if h * a.cb <= a.bank_bytes // 2]
    return sorted({h for h in out if h % row == 0 and h <= a.bank_bytes // 4})


class Batch:
    """Instructions whose result is read back and compared with an expectation."""

    def __init__(self, ctx: Context, a) -> None:
        self.ctx, self.a = ctx, a
        self.checks = []   # (label, store xfer(s), expected words)
        self.loads = []
        self.regs = []     # (label, (SEARCH_DIST handle, SEARCH_IDX handle), expected)
        self.pre_bad = []  # disagreements found on the host before the run

    def load(self, addr: int, words: np.ndarray) -> None:
        from .common import bulk_load
        self.loads += bulk_load(self.a, addr, words)

    def expect(self, label: str, addr: int, exp: np.ndarray) -> None:
        from .common import bulk_store
        xs = bulk_store(self.a, addr, 4 * exp.size)
        self.checks.append((label, xs, np.asarray(exp, dtype=np.uint32)))

    def verify(self, r: P.RunResult) -> List[str]:
        bad = list(self.pre_bad)
        for label, xs, exp in self.checks:
            if not all(x.ok(r) for x in xs):
                bad.append("%s: transfer %s" % (label, "; ".join(x.describe(r) for x in xs
                                                                 if not x.ok(r))))
                continue
            got = np.concatenate([r.words(x.name) for x in xs])
            if not np.array_equal(got, exp):
                i = int(np.flatnonzero(got != exp)[0])
                bad.append("%s: %d words differ (first word %d: 0x%08X, expected 0x%08X)" % (
                    label, int(np.sum(got != exp)), i, int(got[i]), int(exp[i])))
        bad += ["load %s" % x.describe(r) for x in self.loads if not x.ok(r)]
        bad += self.a.check(r)
        for label, (hd, hi), want in self.regs:
            got = (r.val(hd), r.val(hi))
            if got != want:
                bad.append("%s: SEARCH_DIST/IDX %s, expected %s" % (label, got, want))
        return bad


def record(ctx: Context, test: str, bad: List[str], text: str, hypothesis: str,
           details: Optional[Dict] = None) -> None:
    ctx.record(test, "pass" if not bad else "fail",
               text + ("" if not bad else " - %d problems: %s" % (len(bad), "; ".join(bad[:6]))),
               hypothesis=hypothesis, details=dict(details or {}, problems=bad[:30]))


# -- BIND ----------------------------------------------------------------------------------------
def t_bind(ctx: Context) -> None:
    bad, n = [], 0
    for h in sizes(ctx.new()[1]):
        p, a = new(ctx)
        b = Batch(ctx, a)
        w = h // 4
        x, y, z = (rand_words(ctx.rng, w) for _ in range(3))
        A, B, C, D = (a.spm(i) for i in range(4))
        b.load(A, x)
        b.load(B, y)
        b.load(C, z)
        b.load(B + h, x)                       # a copy of x in another bank
        b.load(A + h, y)                       # a copy of y
        b.load(C + h, x)                       # in-place targets
        b.load(C + 2 * h, y)
        xy = x ^ y
        a.execute("BIND", D, A, B, h)
        b.expect("x^y", D, xy)
        a.execute("BIND", D + h, B, A, h)
        b.expect("commutative y^x", D + h, xy)
        a.execute("BIND", D + 2 * h, A, B + h, h)
        b.expect("x^x = 0", D + 2 * h, np.zeros(w, np.uint32))
        a.execute("BIND", D + 3 * h, D, B, h)
        b.expect("(x^y)^y = x", D + 3 * h, x)
        a.execute("BIND", A + 2 * h, D, C, h)          # (x^y)^z
        a.execute("BIND", D + 4 * h, B, C, h)          # y^z
        a.execute("BIND", B + 2 * h, A, D + 4 * h, h)  # x^(y^z)
        b.expect("(x^y)^z", A + 2 * h, xy ^ z)
        b.expect("x^(y^z) = (x^y)^z", B + 2 * h, xy ^ z)
        a.execute("BIND", C + h, C + h, B, h)          # RD = RS1
        b.expect("in place RD=RS1", C + h, xy)
        a.execute("BIND", C + 2 * h, A, C + 2 * h, h)  # RD = RS2
        b.expect("in place RD=RS2", C + 2 * h, xy)
        # distance preservation: d(x^z, y^z) = d(x, y)
        sim1 = np.full(a.row // 4, SENT, np.uint32)
        b.load(C + 3 * h, sim1)
        b.load(D + 6 * h, sim1)
        a.execute("BIND", D + 5 * h, A, C, h)          # x^z in D
        a.execute("BIND", A + 3 * h, B, C, h)          # y^z in A
        a.execute("SIM", C + 3 * h, D + 5 * h, A + 3 * h, h)
        a.execute("SIM", D + 6 * h, A, B, h)
        dxy = int(bits(x ^ y).sum())
        e1 = sim1.copy()
        e1[0] = dxy
        b.expect("SIM(x^z, y^z)", C + 3 * h, e1)
        b.expect("SIM(x, y)", D + 6 * h, e1)
        # hdcref agrees with the rule
        assert np.array_equal(ops.bind(x, y), xy)
        r = go(ctx, p, "bsc_bind_xor")
        if r is None:
            return
        bad += ["D=%d %s" % (8 * h, s) for s in b.verify(r)]
        n += len(a.log)
    record(ctx, "bsc_bind_xor", bad,
           "BIND = XOR, commutative, x^x = 0, (x^y)^y = x, associative, in place (RD = RS1 and "
           "RD = RS2), d(x^z, y^z) = d(x, y) by SIM, at D = %s bits (%d instructions)" % (
               ", ".join(str(8 * h) for h in sizes(ctx.new()[1])), n),
           hypothesis="BIND is the bitwise XOR of BSC")


# -- BUNDLE and CLIP ------------------------------------------------------------------------------
def t_bundle_majority(ctx: Context) -> None:
    bad, info = [], []
    for h in sizes(ctx.new()[1], "cnt"):
        p, a = new(ctx)
        b = Batch(ctx, a)
        cb, w, cw = a.cb, h // 4, h * a.cb // 4
        A, B, C, D = (a.spm(i) for i in range(4))
        zero = np.zeros(cw, np.uint32)
        offs = 0
        for n in (1, 2, 3, 5, 8):
            xs = [rand_words(ctx.rng, w) for _ in range(n)]
            for i, x in enumerate(xs):
                b.load(B + i * h, x)
            cnt = C + offs
            b.load(cnt, zero)
            for i in range(n):
                a.execute("BUNDLE", cnt, cnt, B + i * h, h)
            sums = np.sum([bits(x) for x in xs], axis=0)
            exp_cnt = ops.counters_from_list(sums.astype(np.uint64), cb, "v2")
            b.expect("n=%d counters (natural layout)" % n, cnt, exp_cnt)
            ref = zero
            for x in xs:
                ref = ops.bundle(ref, x, cb, "v2")[0]
            if not np.array_equal(ref, exp_cnt):
                bad.append("hdcref bundle differs from the per-dimension sums (n=%d)" % n)
            maj = ops.bits_to_hv((sums > n // 2).astype(np.uint8))
            a.execute("CLIP", D + offs // cb, cnt, n, h)
            b.expect("n=%d CLIP(N=n) = majority%s" % (n, " (ties -> 0)" if n % 2 == 0 else ""),
                     D + offs // cb, maj)
            a.execute("CLIP", A + offs // cb, cnt, 0, h)
            b.expect("n=%d CLIP(N=0) = OR" % n, A + offs // cb,
                     ops.bits_to_hv((sums > 0).astype(np.uint8)))
            if n == 1:
                if not np.array_equal(maj, xs[0]):
                    bad.append("rule: CLIP(BUNDLE(0, x), 1) != x in numpy")
            if n % 2 == 1 and n > 1:
                dmax = max(int(bits(maj ^ x).sum()) for x in xs)
                info.append("n=%d D=%d: max d(majority, addend) = %d (D/2 = %d)" % (
                    n, 8 * h, dmax, 4 * h))
                if 8 * h >= 1024 and dmax >= 4 * h:
                    bad.append("n=%d: the bundle is not closer than D/2 to its addends" % n)
            offs += h * cb
            if offs + h * cb > a.bank_bytes:
                break
        r = go(ctx, p, "bsc_bundle_majority")
        if r is None:
            return
        bad += ["D=%d %s" % (8 * h, s) for s in b.verify(r)]
    record(ctx, "bsc_bundle_majority", bad,
           "BUNDLE in place n = 1, 2, 3, 5, 8 times from zero: counters = per-dimension sums in "
           "the natural layout; CLIP(N = n) = bitwise majority (ties of even n -> 0), "
           "CLIP(BUNDLE(0, x), 1) = x (no pi), CLIP(N = 0) = OR, at D = %s; %s" % (
               ", ".join(str(8 * h) for h in sizes(ctx.new()[1], "cnt")), "; ".join(info[-3:])),
           hypothesis="BUNDLE + CLIP is the bitwise majority of BSC with the bit order kept "
                      "(A.13 fixed)")


def t_bundle_overflow(ctx: Context) -> None:
    p, a = new(ctx)
    b = Batch(ctx, a)
    cb = a.cb
    h = 2 * a.row
    top = (1 << cb) - 1
    A, B, C = a.spm(0), a.spm(1), a.spm(2)
    ones = np.full(h // 4, 0xFFFFFFFF, np.uint32)
    x = rand_words(ctx.rng, h // 4)
    below = ops.counters_from_list(np.full(8 * h, top - 1, np.uint64), cb, "v2")
    b.load(A, below)
    b.load(B, ones)
    b.load(B + h, x)
    i1 = a.execute("BUNDLE", A, A, B, h)           # top-1 + 1 = top: no wrap
    i1.overflow = False
    b.expect("top-1 + 1 = top", A, ops.counters_from_list(np.full(8 * h, top, np.uint64), cb,
                                                          "v2"))
    a.execute("BUNDLE", C, A, B + h, h).overflow = True        # top + x: wraps where x = 1
    b.expect("top + x wraps to 0 where x = 1", C, ops.counters_from_list(
        np.where(bits(x) == 1, 0, top).astype(np.uint64), cb, "v2"))
    r = go(ctx, p, "bsc_bundle_overflow")
    if r is None:
        return
    bad = b.verify(r)
    record(ctx, "bsc_bundle_overflow", bad,
           "counters at 2^%d - 2 plus an all-ones vector: no wrap, STATUS.overflow = 0; counters "
           "at 2^%d - 1 plus a random vector: wrap to 0 where the bit is 1, STATUS.overflow = 1"
           % (cb, cb),
           hypothesis="BUNDLE adds modulo 2^COUNTER_BITS and a wrap sets STATUS.overflow (A.10 "
                      "fixed)")


def t_clip_threshold(ctx: Context) -> None:
    p, a = new(ctx)
    b = Batch(ctx, a)
    cb = a.cb
    h = 2 * a.row
    A, D = a.spm(0), a.spm(3)
    top = (1 << cb) - 1
    Ns = sorted({1, 2, 3, 4, 7, 64, top // 2, top - 1, top,
                 int(ctx.rng.integers(1, top))})
    for i, N in enumerate(Ns):
        vals = ctx.rng.integers(max(0, N // 2 - 2), min(top, N // 2 + 3) + 1, 8 * h)
        vals[:8] = [0, 1, N // 2, N // 2 + 1, top, max(0, N // 2 - 1), N, min(top, N + 1)]
        acc = ops.counters_from_list(vals.astype(np.uint64), cb, "v2")
        b.load(A + i * h * cb, acc)
        a.execute("CLIP", D + i * h, A + i * h * cb, N, h)
        b.expect("N=%d" % N, D + i * h, ops.bits_to_hv((vals > N // 2).astype(np.uint8)))
        if not np.array_equal(ops.clip(acc, N, cb, "v2"),
                              ops.bits_to_hv((vals > N // 2).astype(np.uint8))):
            b.pre_bad.append("hdcref clip differs from the rule (N=%d)" % N)
        if (i + 2) * h * cb > a.bank_bytes:
            break
    a.execute("CLIP", D + 60 * h % a.bank_bytes, A, 1 << cb, h)   # ILLEGAL_OPERAND (checked)
    r = go(ctx, p, "bsc_clip_threshold")
    if r is None:
        return
    bad = b.verify(r)
    record(ctx, "bsc_clip_threshold", bad,
           "CLIP with N = %s on counters around floor(N/2): bit = counter > floor(N/2); "
           "N = 2^%d raises ILLEGAL_OPERAND" % (Ns, cb),
           hypothesis="CLIP compares every counter with floor(N/2) on all its bits; N must be "
                      "below 2^COUNTER_BITS (A.10 fixed)")


# -- PERM ---------------------------------------------------------------------------------------
def t_permute(ctx: Context) -> None:
    bad, n = [], 0
    for h in sizes(ctx.new()[1]):
        p, a = new(ctx)
        b = Batch(ctx, a)
        R = h // a.row
        rb = 32 * a.simd
        w = h // 4
        A, B, C, D = (a.spm(i) for i in range(4))
        x = rand_words(ctx.rng, w)
        b.load(A, x)
        ks = sorted({0, 1, R - 1, R, R + 1, 2 * R + 3, 0xFFFFFFFF, int(ctx.rng.integers(0, 1 << 32))})
        slot = 0
        for k in ks:
            kr = k % R
            rot = ops.bits_to_hv(np.roll(bits(x), rb * kr).astype(np.uint8))
            if not np.array_equal(rot, ops.permute(x, k, a.simd)):
                bad.append("hdcref permute differs from the rotation (k=%d)" % k)
            a.execute("PERM", B + slot * h, A, k, h)
            b.expect("k=%d: rotation by %d bits" % (k, rb * kr), B + slot * h, rot)
            inv = (R - kr) % R
            a.execute("PERM", C + slot * h, B + slot * h, inv, h)
            b.expect("k=%d then %d: identity" % (k, inv), C + slot * h, x)
            slot += 1
        # composition: PERM(PERM(x, k1), k2) = PERM(x, k1 + k2)
        k1, k2 = 1, max(1, R // 2 + 1)
        a.execute("PERM", D, A, k1, h)
        a.execute("PERM", C + slot * h, D, k2, h)
        b.expect("compose %d+%d" % (k1, k2), C + slot * h, ops.permute(x, k1 + k2, a.simd))
        a.execute("PERM", A, A, 1, h)        # in place: WRITE_SAME_SCRATCHPAD (driver check)
        r = go(ctx, p, "bsc_permute")
        if r is None:
            return
        bad += ["D=%d %s" % (8 * h, s) for s in b.verify(r)]
        n += len(a.log)
    record(ctx, "bsc_permute", bad,
           "PERM = rotation of dimension i to (i + 32*SIMD*k) mod D for k in {0, 1, R-1, R, R+1, "
           "2R+3, 2^32-1, random} (k mod R), inverse rotation = identity, composition, PERM in "
           "place raises WRITE_SAME_SCRATCHPAD, at D = %s (%d instructions)" % (
               ", ".join(str(8 * h) for h in sizes(ctx.new()[1])), n),
           hypothesis="PERM is a cyclic rotation of whole rows mod D (A.7, AS1 fixed)")


# -- SEARCH ---------------------------------------------------------------------------------------
def _search(a, b, q_addr: int, cls_addr: int, h: int, nc: int, out: int, q: np.ndarray,
            cls: np.ndarray, label: str):
    """SEARCH into ``out`` (a row already holding the sentinel): word 0 = index, the rest of
    the row untouched; SEARCH_DIST/SEARCH_IDX read right after."""
    idx, dist = ops.search(q, cls)
    row = np.full(a.row // 4, SENT, np.uint32)
    ins = a.execute("SEARCH", out, q_addr, cls_addr, h, classes=nc)
    regs = (a.p.rd(a.reg("SEARCH_DIST")), a.p.rd(a.reg("SEARCH_IDX")))
    e = row.copy()
    e[0] = idx
    b.expect("%s: index %d" % (label, idx), out, e)
    b.regs.append((label, regs, (dist, idx)))
    return ins, idx, dist


def t_search(ctx: Context) -> None:
    bad, n, notes = [], 0, []
    hs = sorted({ctx.new()[1].row, 2 * ctx.new()[1].row, 128 if 128 % ctx.new()[1].row == 0
                 else 2 * ctx.new()[1].row, 1024, 2048, 4096})
    for h in hs:
        p, a = new(ctx)
        b = Batch(ctx, a)
        w, d = h // 4, 8 * h
        A, B, C, D = (a.spm(i) for i in range(4))
        nc = max(2, min(26, a.bank_bytes // 2 // h))
        cls = rand_words(ctx.rng, nc * w).reshape(nc, w)
        b.load(B, cls.reshape(-1))
        out = 0
        qs = []
        # nearest class at every index (N2 with one row per class)
        for k in range(nc):
            qs.append(("nearest class %d" % k, flip_bits(ctx.rng, cls[k], d // 8)))
        qs.append(("query = class 0", cls[0].copy()))
        qs.append(("random query (D=%d, distances ~D/2)" % d, rand_words(ctx.rng, w)))
        # ties: class 1 copied to class nc-1 is the first minimum
        tie = cls.copy()
        for i, (label, q) in enumerate(qs):
            b.load(A + i * h, q)
        b.load(C, np.full(64 * a.row // 4, SENT, np.uint32))     # result rows
        tie[nc - 1] = tie[1]
        b.load(B + nc * h, tie.reshape(-1))
        if h * a.cb <= a.bank_bytes // 2:
            b.load(D, np.zeros(h * a.cb // 4, np.uint32))
        for i, (label, q) in enumerate(qs):
            _search(a, b, A + i * h, B, h, nc, C + out, q, cls, label)
            out += a.row
        # back to back with different answers (A.2): k1, k2, far, k2
        k1, k2 = 1 % nc, nc - 1
        for label, i in (("again nearest %d" % k1, k1), ("again nearest %d" % k2, k2),
                         ("again nearest %d" % k1, k1), ("again query = class 0", nc)):
            _search(a, b, A + i * h, B, h, nc, C + out, qs[i][1], cls, label)
            out += a.row
        # N1/N3: two rows per class... any h: SEARCH right after BUNDLE, CLIP, SEARCH with the
        # answer in class 0
        if h * a.cb <= a.bank_bytes // 2:
            for prev in ("BUNDLE", "CLIP", "SEARCH"):
                if prev == "BUNDLE":
                    a.execute("BUNDLE", D, D, B, h)
                elif prev == "CLIP":
                    a.execute("CLIP", A + (nc + 3) * h, D, 1, h)
                else:
                    a.execute("SEARCH", C + out, A + h, B, h, classes=nc)
                    e = np.full(a.row // 4, SENT, np.uint32)
                    e[0] = ops.search(qs[1][1], cls)[0]
                    b.expect("SEARCH before", C + out, e)
                    out += a.row
                _search(a, b, A + nc * h, B, h, nc, C + out, qs[nc][1], cls,
                        "after %s, answer class 0" % prev)
                out += a.row
        # ties: two copies of the nearest class, the first one wins
        _search(a, b, A + 1 * h, B + nc * h, h, nc, C + out, qs[1][1], tie, "tie 1 / %d" % (
            nc - 1))
        out += a.row
        r = go(ctx, p, "bsc_search")
        if r is None:
            return
        bad += ["D=%d %s" % (d, s) for s in b.verify(r)]
        n += len(a.log)
        notes.append("D=%d: %d classes" % (d, nc))
    record(ctx, "bsc_search", bad,
           "SEARCH = first class at minimum Hamming distance, SEARCH_DIST/IDX = (distance, index): "
           "nearest class at every index, query = class 0, random queries (D > 8192 included: "
           "distances above 8192), repeated back to back, right after BUNDLE/CLIP/SEARCH, ties; "
           "%s (%d instructions)" % ("; ".join(notes), n),
           hypothesis="SEARCH has no state between instructions and no distance cap (A.2, N1, "
                      "N2, N3 fixed)")


def t_quasi_orthogonal(ctx: Context) -> None:
    p, a = new(ctx)
    b = Batch(ctx, a)
    h = 1024 if 1024 % a.row == 0 else a.row * 16
    w, d = h // 4, 8 * h
    m = 48
    X = rand_words(ctx.rng, m * w).reshape(m, w)
    Y = rand_words(ctx.rng, m * w).reshape(m, w)
    b.load(a.spm(0), X.reshape(-1))
    b.load(a.spm(1), Y.reshape(-1))
    b.load(a.spm(2), np.full(m * a.row // 4, SENT, np.uint32))
    for i in range(m):
        a.execute("SIM", a.spm(2, i * a.row), a.spm(0, i * h), a.spm(1, i * h), h)
    st = []
    from .common import bulk_store
    st = bulk_store(a, a.spm(2), m * a.row)
    r = go(ctx, p, "bsc_quasi_orthogonal")
    if r is None:
        return
    bad = a.check(r)
    got = np.concatenate([r.words(x.name) for x in st]).reshape(m, a.row // 4)[:, 0]
    exp = np.array([ops.hamming(X[i], Y[i]) for i in range(m)])
    if not np.array_equal(got, exp):
        bad.append("SIM differs from hdcref in %d/%d pairs" % (int(np.sum(got != exp)), m))
    sigma = np.sqrt(d) / 2
    z = (got.astype(np.float64) - d / 2) / sigma
    if np.any(np.abs(z) > 6):
        bad.append("a distance beyond 6 sigma of D/2")
    record(ctx, "bsc_quasi_orthogonal", bad,
           "%d random pairs at D = %d: SIM = hdcref, mean distance %.1f (D/2 = %d), sd %.1f "
           "(sqrt(D)/2 = %.1f), max |z| %.2f" % (m, d, float(np.mean(got)), d // 2,
                                                 float(np.std(got)), sigma,
                                                 float(np.max(np.abs(z)))),
           hypothesis="random hypervectors are quasi-orthogonal: distance about D/2")


def t_full_bank(ctx: Context) -> None:
    """N4: footprints of exactly a whole bank (counters of BUNDLE and CLIP, classes of SEARCH),
    then an instruction that must find the core free."""
    p, a = new(ctx)
    b = Batch(ctx, a)
    cb, bank = a.cb, a.bank_bytes
    h = bank // cb                     # counter block = the whole bank
    w = h // 4
    A, B, C, D = (a.spm(i) for i in range(4))
    acc = rand_counters(ctx.rng, bank // 4, cb, "small")
    x = rand_words(ctx.rng, w)
    b.load(A, acc)
    b.load(B, x)
    a.execute("BUNDLE", A, A, B, h)                       # in place, 2^AW bytes of counters
    exp = ops.bundle(acc, x, cb, "v2")[0]
    b.expect("BUNDLE over the whole bank", A, exp)
    a.execute("CLIP", C, A, 1, h)
    b.expect("CLIP over the whole bank", C, ops.clip(exp, 1, cb, "v2"))
    hc = max(a.row, bank // 16)
    nc = bank // hc                                       # classes = the whole bank
    cls = rand_words(ctx.rng, bank // 4).reshape(nc, hc // 4)
    b.load(D, cls.reshape(-1))
    q = flip_bits(ctx.rng, cls[nc - 1], hc)               # answer in the last class
    b.load(B + h, q)
    out = np.full(a.row // 4, SENT, np.uint32)
    b.load(C + h, out)
    idx, dist = ops.search(q, cls)
    a.execute("SEARCH", C + h, B + h, D, hc, classes=nc)
    e = out.copy()
    e[0] = idx
    b.expect("SEARCH over %d classes = the whole bank" % nc, C + h, e)
    y = rand_words(ctx.rng, a.row // 4)
    b.load(B + h + hc, y)
    a.execute("BIND", C + h + a.row, B + h + hc, D, a.row)
    b.expect("BIND right after (core free)", C + h + a.row, y ^ cls.reshape(-1)[:a.row // 4])
    r = go(ctx, p, "bsc_full_bank_footprints")
    if r is None:
        return
    bad = b.verify(r)
    record(ctx, "bsc_full_bank_footprints", bad,
           "BUNDLE and CLIP with %d B of counters (HVSIZE %d) and SEARCH over %d classes of %d B "
           "(%d B), each exactly a bank: exact, core free afterwards" % (bank, h, nc, hc, bank),
           hypothesis="a footprint ending exactly at the end of its bank is legal and runs "
                      "(N4 fixed)")


TESTS = (("bsc_bind_xor", t_bind), ("bsc_bundle_majority", t_bundle_majority),
         ("bsc_bundle_overflow", t_bundle_overflow), ("bsc_clip_threshold", t_clip_threshold),
         ("bsc_permute", t_permute), ("bsc_search", t_search),
         ("bsc_quasi_orthogonal", t_quasi_orthogonal), ("bsc_full_bank_footprints", t_full_bank))


def run(ctx: Context) -> None:
    ctx.tags = {}
    for name, fn in TESTS:
        ctx.guarded(name, fn)
