# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""(b) Random regression of every operation in the safe conditions, against hdcref (layout v1).

Safe conditions (``hdcjtag.accel_v1``): GPIO reset around every transfer and before every
instruction, HVMEMLD before MM2S, S2MM armed before HVMEMSTR, settle after each instruction,
row-aligned addresses, HVSIZE a whole number of rows, the two sources in different banks,
footprints inside their bank and smaller than 64 KiB, and (found on the board, N1/N3) a
SEARCH never directly after a SEARCH, BUNDLE or CLIP: a dummy BIND goes in between.
Single-row vectors (HVSIZE = 64 B), D > 8192 for SEARCH and 64-KiB footprints are known-risk
regions (audit AS1, N2, A.2, N4): they are run and reported in their own rows, with the
failures classified by signature.

Operands are loaded in bulk (one bank per operand), the instructions run one after the other
with a reset in between, and the destination bank is stored in bulk at the end of the batch.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Dict, List

import numpy as np
from hdcref import ops

from hdcjtag.suite import Context, words_diff

from .common import (bulk_load, bulk_store, flip_bits, gather, rand_counters, rand_words,
                     v1_bundle, v1_clip, xfers_ok)

BANK = 0x10000


class Tally:
    def __init__(self) -> None:
        self.cases = defaultdict(int)     # (op, hvsize) -> cases
        self.fails = defaultdict(list)    # (op, hvsize) -> [case descriptions]
        self.batches = 0
        self.transfer_errors = []         # type: List[str]

    def add(self, op: str, h: int, ok: bool, desc: Dict) -> None:
        self.cases[(op, h)] += 1
        if not ok:
            self.fails[(op, h)].append(desc)


def _banks(rng: np.random.Generator, forbid_src1_bank0: bool = False):
    """(src1, src2, dst) distinct banks."""
    while True:
        b = [int(x) for x in rng.permutation(4)[:3]]
        if not (forbid_src1_bank0 and b[0] == 0):
            return b


def batch_bind_sim(ctx: Context, op: str, h: int, n: int, t: Tally) -> None:
    rng = ctx.rng
    prog, a = ctx.new()
    s1, s2, dst = _banks(rng)
    slots = min(n, BANK // h)
    w = h // 4
    X = rand_words(rng, slots * w).reshape(slots, w)
    Y = rand_words(rng, slots * w).reshape(slots, w)
    # occasional equal / complementary operands
    for i in range(slots):
        u = rng.random()
        if u < 0.03:
            Y[i] = X[i]
        elif u < 0.06:
            Y[i] = ~X[i]
    p1 = rng.permutation(slots)
    p2 = rng.permutation(slots)
    xs = bulk_load(a, s1 * BANK, X.reshape(-1)) + bulk_load(a, s2 * BANK, Y.reshape(-1))
    out_row = h if op == "BIND" else 64
    if op == "SIM":
        pattern = rand_words(rng, slots * 16)
        xs += bulk_load(a, dst * BANK, pattern)
    for i in range(slots):
        rd = dst * BANK + i * out_row
        a.exec_safe(op, rd, s1 * BANK + int(p1[i]) * h, s2 * BANK + int(p2[i]) * h, h)
    st = bulk_store(a, dst * BANK, slots * out_row)
    r = ctx.run(prog)
    t.batches += 1
    if r is None or not r.ok:
        t.transfer_errors.append("%s h=%d: %s" % (op, h, ctx.last_hang if r is None else r.describe()))
        return
    bad = xfers_ok(r, xs + st)
    if bad:
        t.transfer_errors.append("%s h=%d: transfer %s" % (op, h, bad))
        return
    got = gather(r, st)
    for i in range(slots):
        x, y = X[p1[i]], Y[p2[i]]
        if op == "BIND":
            g = got[i * w:(i + 1) * w]
            e = ops.bind(x, y)
            ok = np.array_equal(g, e)
            desc = {"i": i, **words_diff(g, e)}
        else:
            g = got[i * 16:(i + 1) * 16]
            e = pattern[i * 16:(i + 1) * 16].copy()
            e[0] = ops.hamming(x, y)
            ok = np.array_equal(g, e)
            desc = {"i": i, "got0": int(g[0]), "exp0": int(e[0]),
                    "rest_intact": bool(np.array_equal(g[1:], e[1:]))}
        t.add(op, h, ok, desc)


def batch_bundle(ctx: Context, h: int, n: int, t: Tally) -> None:
    rng = ctx.rng
    cb = ctx.cfg.generics["COUNTER_BITS"]
    prog, a = ctx.new()
    s1, s2, dst = _banks(rng)
    c = h * cb                              # counter block bytes (8h dims x cb bits / 8)
    slots = min(n, BANK // c)
    cw, w = c // 4, h // 4
    ACC = np.stack([rand_counters(rng, cw, cb) for _ in range(slots)])
    HV = rand_words(rng, slots * w).reshape(slots, w)
    p2 = rng.permutation(slots)
    xs = bulk_load(a, s1 * BANK, ACC.reshape(-1)) + bulk_load(a, s2 * BANK, HV.reshape(-1))
    for i in range(slots):
        a.exec_safe("BUNDLE", dst * BANK + i * c, s1 * BANK + i * c, s2 * BANK + int(p2[i]) * h, h)
    st = bulk_store(a, dst * BANK, slots * c)
    r = ctx.run(prog)
    t.batches += 1
    if r is None or not r.ok:
        t.transfer_errors.append("BUNDLE h=%d: %s" % (h, ctx.last_hang if r is None else r.describe()))
        return
    bad = xfers_ok(r, xs + st)
    if bad:
        t.transfer_errors.append("BUNDLE h=%d: transfer %s" % (h, bad))
        return
    got = gather(r, st)
    for i in range(slots):
        g = got[i * cw:(i + 1) * cw]
        e = v1_bundle(ACC[i], HV[p2[i]], cb)
        t.add("BUNDLE", h, np.array_equal(g, e), {"i": i, **words_diff(g, e)})


def batch_clip(ctx: Context, h: int, n: int, t: Tally) -> None:
    rng = ctx.rng
    cb = ctx.cfg.generics["COUNTER_BITS"]
    prog, a = ctx.new()
    s1, s2, dst = _banks(rng, forbid_src1_bank0=True)   # N < 64 Ki decodes as bank 0 (A.3)
    c = h * cb
    slots = min(n, BANK // c)
    cw, w = c // 4, h // 4
    Ns = []
    ACC = []
    for _ in range(slots):
        kind = rng.choice(["small", "random", "tie"])
        if kind == "small":
            N = int(rng.integers(1, 40))
            vals = rng.integers(0, N + 1, 8 * h)
        elif kind == "random":
            N = int(rng.integers(1, BANK - h))
            vals = rng.integers(0, 1 << cb, 8 * h)
        else:
            N = 2 * int(rng.integers(1, 2000))
            vals = rng.integers(N // 2 - 1, N // 2 + 2, 8 * h)
        Ns.append(N)
        ACC.append(ops.counters_from_list(vals, cb, "v2"))   # raw natural slots
    ACC = np.stack(ACC)
    xs = bulk_load(a, s1 * BANK, ACC.reshape(-1))
    for i in range(slots):
        a.exec_safe("CLIP", dst * BANK + i * h, s1 * BANK + i * c, Ns[i], h)
    st = bulk_store(a, dst * BANK, slots * h)
    r = ctx.run(prog)
    t.batches += 1
    if r is None or not r.ok:
        t.transfer_errors.append("CLIP h=%d: %s" % (h, ctx.last_hang if r is None else r.describe()))
        return
    bad = xfers_ok(r, xs + st)
    if bad:
        t.transfer_errors.append("CLIP h=%d: transfer %s" % (h, bad))
        return
    got = gather(r, st)
    for i in range(slots):
        g = got[i * w:(i + 1) * w]
        e = v1_clip(ACC[i], Ns[i], cb)
        t.add("CLIP", h, np.array_equal(g, e), {"i": i, "N": Ns[i], **words_diff(g, e)})


def batch_perm(ctx: Context, h: int, n: int, t: Tally) -> None:
    rng = ctx.rng
    simd = ctx.cfg.generics["SIMD"]
    prog, a = ctx.new()
    s1, s2, dst = _banks(rng)
    slots = min(n, BANK // h)
    w = h // 4
    R = h // 64
    X = rand_words(rng, slots * w).reshape(slots, w)
    ks = [int(rng.integers(0, R)) for _ in range(slots)]
    xs = bulk_load(a, s1 * BANK, X.reshape(-1))
    for i in range(slots):
        a.exec_safe("PERM", dst * BANK + i * h, s1 * BANK + i * h, ks[i], h)
    st = bulk_store(a, dst * BANK, slots * h)
    r = ctx.run(prog)
    t.batches += 1
    if r is None or not r.ok:
        t.transfer_errors.append("PERM h=%d: %s" % (h, ctx.last_hang if r is None else r.describe()))
        return
    bad = xfers_ok(r, xs + st)
    if bad:
        t.transfer_errors.append("PERM h=%d: transfer %s" % (h, bad))
        return
    got = gather(r, st)
    for i in range(slots):
        g = got[i * w:(i + 1) * w]
        e = ops.permute(X[i], ks[i], simd)
        rows_g = g.reshape(R, simd)
        rows_x = X[i].reshape(R, simd)
        # where did each output row come from? (-1: not a source row)
        src = [next((s for s in range(R) if np.array_equal(rows_g[o], rows_x[s])), -1)
               for o in range(R)]
        t.add("PERM", h, np.array_equal(g, e), {"i": i, "k": ks[i], "R": R, "row_sources": src})


def batch_search(ctx: Context, h: int, n: int, t: Tally) -> None:
    rng = ctx.rng
    prog, a = ctx.new()
    s1, s2, dst = _banks(rng)
    w = h // 4
    d = 8 * h
    max_classes = min(26, BANK // h - 1)       # HVCLASS < 64 KiB (N4)
    slots = min(n, BANK // h, 1024)
    AMB = rand_words(rng, BANK // 4)            # the whole class bank
    cases = []
    Q = []
    for _ in range(slots):
        nc = int(rng.integers(1, max_classes + 1))
        base = int(rng.integers(0, BANK // h - nc + 1)) * h
        classes = AMB[base // 4:base // 4 + nc * w].reshape(nc, w)
        u = rng.random()
        if u < 0.5:
            tgt = int(rng.integers(0, nc))
            q = flip_bits(rng, classes[tgt], int(rng.integers(0, d // 3)))
        elif u < 0.6 and nc > 1:   # exact tie between two classes: query in the middle
            q = classes[0].copy()
        else:
            q = rand_words(rng, w)
        cases.append((nc, base))
        Q.append(q)
    Q = np.stack(Q)
    xs = bulk_load(a, s1 * BANK, Q.reshape(-1)) + bulk_load(a, s2 * BANK, AMB)
    spare = 6 - s1 - s2 - dst                   # the fourth bank: scratch for the guard
    for i, (nc, base) in enumerate(cases):
        # guard (N1/N3): the instruction before a SEARCH must not be SEARCH/BUNDLE/CLIP
        a.exec_safe("BIND", spare * BANK, s1 * BANK, s2 * BANK, h)
        a.exec_safe("SEARCH", dst * BANK + i * 64, s1 * BANK + i * h, s2 * BANK + base, h,
                    hvclass=nc * h)
    st = bulk_store(a, dst * BANK, slots * 64)
    r = ctx.run(prog)
    t.batches += 1
    if r is None or not r.ok:
        t.transfer_errors.append("SEARCH h=%d: %s" % (h, ctx.last_hang if r is None else r.describe()))
        return
    bad = xfers_ok(r, xs + st)
    if bad:
        t.transfer_errors.append("SEARCH h=%d: transfer %s" % (h, bad))
        return
    got = gather(r, st)
    for i, (nc, base) in enumerate(cases):
        classes = AMB[base // 4:base // 4 + nc * w].reshape(nc, w)
        e, dist = ops.search(Q[i], classes)
        g = int(got[i * 16])
        dists = [ops.hamming(Q[i], cl) for cl in classes]
        t.add("SEARCH", h, g == e, {"i": i, "classes": nc, "got": g, "exp": e,
                                    "min_dist": dist, "ties": dists.count(dist),
                                    "got_dist": dists[g] if 0 <= g < nc else None})


def batch_memld_memstr(ctx: Context, n: int, t: Tally) -> None:
    rng = ctx.rng
    prog, a = ctx.new()
    cases = []
    for _ in range(n):
        bank = int(rng.integers(0, 4))
        size = int(rng.integers(1, a.max_xfer // 64 + 1)) * 64
        if rng.random() < 0.5:
            size = int(rng.integers(1, 33)) * 64
        off = int(rng.integers(0, (BANK - size) // 64 + 1)) * 64
        data = rand_words(rng, size // 4)
        lx = a.load(bank * BANK + off, data)
        order = "safe" if rng.random() < 0.7 else "driver"
        sx = a.store(bank * BANK + off, size, order=order)
        cases.append((bank, off, size, order, data, lx, sx))
        if a.tx_ptr > a.buf_bytes - 0x20000 or a.rx_ptr > a.buf_bytes - 0x20000:
            break
    r = ctx.run(prog)
    t.batches += 1
    if r is None or not r.ok:
        t.transfer_errors.append("MEMLD/MEMSTR: %s" % (ctx.last_hang if r is None else r.describe()))
        return
    for bank, off, size, order, data, lx, sx in cases:
        key = 64 if size == 64 else (1024 if size <= 1024 else 65472)
        okx = lx.ok(r) and sx.ok(r)
        g = r.words(sx.name)
        t.add("MEMLD+MEMSTR", key, okx and np.array_equal(g, data),
              {"bank": bank, "off": off, "size": size, "store_order": order,
               "xfer": lx.describe(r) + " / " + sx.describe(r), **words_diff(g, data)})


SIZES_HV = [64, 128, 192, 256, 384, 512, 1024, 2048, 4096]
SIZES_CNT = [64, 128, 256, 512, 1024, 2048, 4096]
RISK = {("PERM", 64): "AS1 (R = 1)", ("SEARCH", 64): "N2 (one row per class)",
        ("SEARCH", 2048): "A.2 (D > 8192)", ("SEARCH", 4096): "A.2 (D > 8192)",
        ("BUNDLE", 4096): "N4 (64-KiB counter block)", ("CLIP", 4096): "N4 (64-KiB counter block)"}


def signature(op: str, h: int, fails: List[Dict]) -> str:
    """How many failures carry the signature of the known defect of that region."""
    if not fails:
        return ""
    if op == "SEARCH" and h > 1024:
        n = sum(1 for f in fails if f.get("min_dist", 0) > 8192 and f.get("got") == 0)
        return "; %d/%d failures have the A.2 signature (all distances > 8192, answer 0)" % (
            n, len(fails))
    if op == "SEARCH" and h == 64:
        n = sum(1 for f in fails if f.get("got") == 0)
        return "; %d/%d failures answer 0 (N2)" % (n, len(fails))
    if op == "PERM" and h == 64:
        n = sum(1 for f in fails if f.get("row_sources") == [-1])
        return "; %d/%d failures leave the destination unwritten (AS1)" % (n, len(fails))
    if op in ("BUNDLE", "CLIP") and h == 4096:
        return "; destination not written (N4)"
    return ""


def run(ctx: Context) -> None:
    ctx.suite = "regress"
    t = Tally()
    per_op = ctx.n(2000)
    plan = []
    for op in ("BIND", "SIM", "PERM", "SEARCH"):
        for h in SIZES_HV:
            plan.append((op, h, max(8, per_op // len(SIZES_HV))))
    for op in ("BUNDLE", "CLIP"):
        for h in SIZES_CNT:
            plan.append((op, h, max(4, per_op // len(SIZES_CNT))))
    for op, h, total in plan:
        done = 0
        while done < total:
            before = t.cases[(op, h)]
            if op in ("BIND", "SIM"):
                batch_bind_sim(ctx, op, h, total - done, t)
            elif op == "BUNDLE":
                batch_bundle(ctx, h, total - done, t)
            elif op == "CLIP":
                batch_clip(ctx, h, total - done, t)
            elif op == "PERM":
                batch_perm(ctx, h, total - done, t)
            else:
                batch_search(ctx, h, total - done, t)
            got = t.cases[(op, h)] - before
            if got == 0:
                break
            done += got
        nfail = len(t.fails[(op, h)])
        risk = RISK.get((op, h))
        verdict = "pass" if nfail == 0 and t.cases[(op, h)] else "fail"
        if risk and nfail:
            verdict = "bug-confirmed"
        ctx.record("%s_h%d" % (op.lower(), h), verdict,
                   "%d/%d cases exact (D=%d%s)%s" % (t.cases[(op, h)] - nfail, t.cases[(op, h)],
                                                     8 * h, ", known risk: " + risk if risk else "",
                                                     signature(op, h, t.fails[(op, h)])),
                   hypothesis="%s matches hdcref layout v1 in safe conditions" % op,
                   details={"op": op, "hvsize": h, "cases": t.cases[(op, h)], "failures": nfail,
                            "first_failures": t.fails[(op, h)][:5], "risk": risk})
    for _ in range(max(1, ctx.n(4))):
        batch_memld_memstr(ctx, 120, t)
    for key in sorted(k for k in t.cases if k[0] == "MEMLD+MEMSTR"):
        nfail = len(t.fails[key])
        ctx.record("memld_memstr_le%d" % key[1], "pass" if nfail == 0 else "fail",
                   "%d/%d round trips exact (size bucket <= %d B)" % (
                       t.cases[key] - nfail, t.cases[key], key[1]),
                   hypothesis="HVMEMLD then HVMEMSTR returns the data (safe orders)",
                   details={"first_failures": t.fails[key][:5]})
    total = sum(t.cases.values())
    fails = sum(len(v) for v in t.fails.values())
    outside = sum(len(v) for k, v in t.fails.items() if k not in RISK)
    risk_cases = sum(n for k, n in t.cases.items() if k in RISK)
    ctx.record("regression_total", "pass" if outside == 0 and not t.transfer_errors else "fail",
               "%d cases in %d batches: %d mismatches outside the known-risk regions (%d cases); "
               "%d mismatches inside them (%d cases), each row checked against its defect "
               "signature above; %d batch/transfer errors" % (
                   total, t.batches, outside, total - risk_cases, fails - outside, risk_cases,
                   len(t.transfer_errors)),
               details={"transfer_errors": t.transfer_errors[:10]})
