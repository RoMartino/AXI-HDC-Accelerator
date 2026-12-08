# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""(b) Random regression of every operation under the protocol of the build, against hdcref.

The protocol (configuration ``protocol``, for V9 ``v1_safe``, see ``hdcjtag.accel_v1``) decides
resets, waits and guards; this suite decides only the operands: row-aligned addresses, HVSIZE a
whole number of rows, the two sources in different banks, footprints inside their bank. The
counter layout of the reference comes from ``accel.layout``.

Each batch writes a sentinel over the whole destination bank, runs the instructions one after
the other, then stores the destination plus one row: a slot left at the sentinel was never
written, and the row after the last slot must still hold the sentinel (no stray writes).

Risk regions come from the configuration (``risk_regions``, only those whose defect the build
lists): there every failure must carry the signature of that defect, and with ``always`` every
case must fail. A region whose defect is not listed is an ordinary region.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Callable, Dict, List, Optional, Tuple

import numpy as np
from hdcref import ops

from hdcjtag.suite import Context, words_diff

from .common import (SENT, bulk_load, bulk_store, fill_sentinel, flip_bits, gather,
                     rand_counters, rand_words, ref_bundle, ref_clip, xfers_ok)

BANK = 0x10000

# signature of each defect that can show in a regression region: f(case description) -> bool
SIGNATURES = {
    "AS1.perm_r1": lambda d: d.get("unwritten", False),
    "N2.search_one_row": lambda d: (d.get("got") == 0 and d.get("exp") != 0 and
                                    d.get("rest_intact", False)),
    "A2.d8192": lambda d: (d.get("min_dist", 0) > 8192 and d.get("got") == 0 and
                           d.get("rest_intact", False)),
    "N4.bundle_64k": lambda d: d.get("unwritten", False),
    "N4.clip_64k": lambda d: d.get("unwritten", False),
    "N4.search_64k": lambda d: d.get("unwritten", False),
}


def region_for(ctx: Context, op: str, h: int) -> Optional[Dict]:
    for reg in ctx.cfg.risk_regions:
        if reg["op"] != op:
            continue
        if "hvsize" in reg and h in reg["hvsize"]:
            return reg
        if "min_hvsize" in reg and h >= reg["min_hvsize"]:
            return reg
    return None


class Tally:
    def __init__(self) -> None:
        self.cases = defaultdict(int)     # (op, hvsize) -> cases
        self.fails = defaultdict(list)    # (op, hvsize) -> [case descriptions]
        self.batches = 0
        self.errors = []                  # type: List[str]
        self.stray = []                   # type: List[str]
        # builds with STATUS (v2): instructions whose outcome (done, EXC_*, rejected, PERF
        # growth, overflow) differs from the prediction, per (op, hvsize)
        self.instr = defaultdict(list)    # (op, hvsize) -> [problems]
        self.instr_checked = 0
        self.perf_checked = 0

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


def run_batch(ctx: Context, t: Tally, op: str, h: int, a, prog, xs: List, dst: int,
              used: int, check: Callable[[np.ndarray], None]) -> None:
    """Store ``used`` bytes of the destination bank plus one row, run, check the tail row,
    then call ``check(destination words)``."""
    span = min(BANK, used + 64)
    st = bulk_store(a, dst * BANK, span)
    r = ctx.run(prog)
    t.batches += 1
    if r is None or not r.ok:
        t.errors.append("%s h=%d: %s" % (op, h, ctx.last_hang if r is None else r.describe()))
        return
    bad = xfers_ok(r, xs + st)
    if bad:
        t.errors.append("%s h=%d: transfer %s" % (op, h, bad))
        return
    check_instructions(t, a, r, op, h)
    got = gather(r, st)
    if span > used and not np.all(got[used // 4:] == SENT):
        t.stray.append("%s h=%d: row after the last slot overwritten" % (op, h))
    check(got[:used // 4])


def check_instructions(t: Tally, a, r, op: str, h: int) -> None:
    """v2 driver: every instruction of the batch ended as hdcref.isa predicts (done, no
    rejected), with the PERF_* growth of the cycle formula and the expected overflow flag."""
    if not hasattr(a, "problems"):
        return
    for ins in a.log:
        t.instr_checked += 1
        t.perf_checked += ins.perf_prev is not None
        for pr in a.problems(r, ins):
            key = (ins.op, h) if ins.op in ("BIND", "BUNDLE", "CLIP", "PERM", "SIM",
                                            "SEARCH") else (op, h)
            t.instr[key].append("%s: %s" % (ins.label(), pr))


def row_bytes(ctx: Context) -> int:
    return 4 * ctx.cfg.generics["SIMD"]


def batch_bind_sim(ctx: Context, op: str, h: int, n: int, t: Tally) -> None:
    rng = ctx.rng
    prog, a = ctx.new()
    s1, s2, dst = _banks(rng)
    out_row = h if op == "BIND" else 64
    slots = min(n, (BANK - 64) // out_row, BANK // h)
    w = h // 4
    X = rand_words(rng, slots * w).reshape(slots, w)
    Y = rand_words(rng, slots * w).reshape(slots, w)
    for i in range(slots):                       # occasional equal / complementary operands
        u = rng.random()
        if u < 0.03:
            Y[i] = X[i]
        elif u < 0.06:
            Y[i] = ~X[i]
    p1, p2 = rng.permutation(slots), rng.permutation(slots)
    xs = bulk_load(a, s1 * BANK, X.reshape(-1)) + bulk_load(a, s2 * BANK, Y.reshape(-1))
    xs += fill_sentinel(a, dst * BANK, BANK)
    for i in range(slots):
        a.execute(op, dst * BANK + i * out_row, s1 * BANK + int(p1[i]) * h,
                  s2 * BANK + int(p2[i]) * h, h)

    def check(got):
        for i in range(slots):
            x, y = X[p1[i]], Y[p2[i]]
            if op == "BIND":
                g = got[i * w:(i + 1) * w]
                e = ops.bind(x, y)
                desc = {"i": i, "unwritten": bool(np.all(g == SENT)), **words_diff(g, e)}
            else:
                g = got[i * 16:(i + 1) * 16]
                e = np.full(16, SENT, np.uint32)
                e[0] = ops.hamming(x, y)
                desc = {"i": i, "got0": int(g[0]), "exp0": int(e[0]),
                        "unwritten": bool(np.all(g == SENT)),
                        "rest_intact": bool(np.all(g[1:] == SENT))}
            t.add(op, h, np.array_equal(g, e), desc)

    run_batch(ctx, t, op, h, a, prog, xs, dst, slots * out_row, check)


def batch_bundle(ctx: Context, h: int, n: int, t: Tally) -> None:
    rng = ctx.rng
    cb = ctx.cfg.generics["COUNTER_BITS"]
    prog, a = ctx.new()
    s1, s2, dst = _banks(rng)
    c = h * cb                              # counter block bytes (8h dims x cb bits / 8)
    slots = max(1, min(n, (BANK - 64) // c))
    cw, w = c // 4, h // 4
    ACC = np.stack([rand_counters(rng, cw, cb) for _ in range(slots)])
    HV = rand_words(rng, slots * w).reshape(slots, w)
    p2 = rng.permutation(slots)
    xs = bulk_load(a, s1 * BANK, ACC.reshape(-1)) + bulk_load(a, s2 * BANK, HV.reshape(-1))
    xs += fill_sentinel(a, dst * BANK, BANK)
    for i in range(slots):
        ins = a.execute("BUNDLE", dst * BANK + i * c, s1 * BANK + i * c,
                        s2 * BANK + int(p2[i]) * h, h)
        if ins is not None:                  # v2: STATUS.overflow must say whether one wraps
            ins.overflow = bool(ops.bundle(ACC[i], HV[p2[i]], cb, ctx.cfg.layout)[1])

    def check(got):
        for i in range(slots):
            g = got[i * cw:(i + 1) * cw]
            e = ref_bundle(ACC[i], HV[p2[i]], cb, ctx.cfg.layout)
            t.add("BUNDLE", h, np.array_equal(g, e),
                  {"i": i, "unwritten": bool(np.all(g == SENT)), **words_diff(g, e)})

    run_batch(ctx, t, "BUNDLE", h, a, prog, xs, dst, min(BANK, slots * c), check)


def batch_clip(ctx: Context, h: int, n: int, t: Tally) -> None:
    rng = ctx.rng
    cb = ctx.cfg.generics["COUNTER_BITS"]
    prog, a = ctx.new()
    s1, s2, dst = _banks(rng, forbid_src1_bank0=True)   # N < 64 Ki decodes as bank 0 (A.3)
    c = h * cb
    slots = max(1, min(n, BANK // c, (BANK - 64) // h))
    cw, w = c // 4, h // 4
    Ns, ACC = [], []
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
    xs += fill_sentinel(a, dst * BANK, BANK)
    for i in range(slots):
        a.execute("CLIP", dst * BANK + i * h, s1 * BANK + i * c, Ns[i], h)

    def check(got):
        for i in range(slots):
            g = got[i * w:(i + 1) * w]
            e = ref_clip(ACC[i], Ns[i], cb, ctx.cfg.layout)
            t.add("CLIP", h, np.array_equal(g, e),
                  {"i": i, "N": Ns[i], "unwritten": bool(np.all(g == SENT)), **words_diff(g, e)})

    run_batch(ctx, t, "CLIP", h, a, prog, xs, dst, slots * h, check)


def batch_perm(ctx: Context, h: int, n: int, t: Tally) -> None:
    rng = ctx.rng
    simd = ctx.cfg.generics["SIMD"]
    prog, a = ctx.new()
    s1, s2, dst = _banks(rng)
    slots = min(n, (BANK - 64) // h)
    w = h // 4
    R = h // row_bytes(ctx)
    X = rand_words(rng, slots * w).reshape(slots, w)
    # k >= R is legal (k mod R) unless the build declares the v1 defect A.7
    wide = "A7.k_ge_r" not in ctx.cfg.defects
    ks = [int(rng.integers(0, R)) if not wide or rng.random() < 0.6 else
          int(rng.integers(0, 2**32)) for _ in range(slots)]
    xs = bulk_load(a, s1 * BANK, X.reshape(-1))
    xs += fill_sentinel(a, dst * BANK, BANK)
    for i in range(slots):
        a.execute("PERM", dst * BANK + i * h, s1 * BANK + i * h, ks[i], h)

    def check(got):
        for i in range(slots):
            g = got[i * w:(i + 1) * w]
            e = ops.permute(X[i], ks[i], simd)
            rows_g, rows_x = g.reshape(R, simd), X[i].reshape(R, simd)
            src = [next((s for s in range(R) if np.array_equal(rows_g[o], rows_x[s])), -1)
                   for o in range(R)]
            t.add("PERM", h, np.array_equal(g, e),
                  {"i": i, "k": ks[i], "R": R, "row_sources": src,
                   "unwritten": bool(np.all(g == SENT))})

    run_batch(ctx, t, "PERM", h, a, prog, xs, dst, slots * h, check)


def batch_search(ctx: Context, h: int, n: int, t: Tally) -> None:
    rng = ctx.rng
    prog, a = ctx.new()
    s1, s2, dst = _banks(rng)
    w = h // 4
    d = 8 * h
    full = "N4.search_64k" in ctx.cfg.defects        # a 64-KiB class set is a known defect
    max_classes = min(26, BANK // h - (1 if full else 0))
    slots = min(n, BANK // h, (BANK - 64) // 64)
    AMB = rand_words(rng, BANK // 4)            # the whole class bank
    cases, Q = [], []
    for _ in range(slots):
        nc = int(rng.integers(1, max_classes + 1))
        base = int(rng.integers(0, BANK // h - nc + 1)) * h
        classes = AMB[base // 4:base // 4 + nc * w].reshape(nc, w)
        u = rng.random()
        if u < 0.5:
            tgt = int(rng.integers(0, nc))
            q = flip_bits(rng, classes[tgt], int(rng.integers(0, d // 3)))
        elif u < 0.6 and nc > 1:   # equal to class 0
            q = classes[0].copy()
        else:
            q = rand_words(rng, w)
        cases.append((nc, base))
        Q.append(q)
    Q = np.stack(Q)
    xs = bulk_load(a, s1 * BANK, Q.reshape(-1)) + bulk_load(a, s2 * BANK, AMB)
    xs += fill_sentinel(a, dst * BANK, BANK)
    for i, (nc, base) in enumerate(cases):
        a.execute("SEARCH", dst * BANK + i * 64, s1 * BANK + i * h, s2 * BANK + base, h,
                  hvclass=nc * h)

    def check(got):
        for i, (nc, base) in enumerate(cases):
            classes = AMB[base // 4:base // 4 + nc * w].reshape(nc, w)
            e, dist = ops.search(Q[i], classes)
            row = got[i * 16:(i + 1) * 16]
            g = int(row[0])
            dists = [ops.hamming(Q[i], cl) for cl in classes]
            ok = g == e and np.all(row[1:] == SENT)
            t.add("SEARCH", h, bool(ok),
                  {"i": i, "classes": nc, "got": g, "exp": e, "min_dist": dist,
                   "ties": dists.count(dist), "unwritten": bool(np.all(row == SENT)),
                   "rest_intact": bool(np.all(row[1:] == SENT)),
                   "got_dist": dists[g] if 0 <= g < nc else None})

    run_batch(ctx, t, "SEARCH", h, a, prog, xs, dst, slots * 64, check)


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
        t.errors.append("MEMLD/MEMSTR: %s" % (ctx.last_hang if r is None else r.describe()))
        return
    check_instructions(t, a, r, "MEMLD+MEMSTR", 0)
    for bank, off, size, order, data, lx, sx in cases:
        key = 64 if size == 64 else (1024 if size <= 1024 else 65472)
        okx = lx.ok(r) and sx.ok(r)
        g = r.words(sx.name)
        t.add("MEMLD+MEMSTR", key, okx and np.array_equal(g, data),
              {"bank": bank, "off": off, "size": size, "store_order": order,
               "xfer": lx.describe(r) + " / " + sx.describe(r), **words_diff(g, data)})


SIZES_HV = [64, 128, 192, 256, 384, 512, 1024, 2048, 4096]
SIZES_CNT = [64, 128, 256, 512, 1024, 2048, 4096]


def sizes(ctx: Context, base: List[int]) -> List[int]:
    """The sizes of the plan plus 1, 2 and 3 rows of the build (SIMD < 16: rows below 64 B)."""
    row = row_bytes(ctx)
    return sorted({h for h in base + [row, 2 * row, 3 * row] if h % row == 0})


def record_row(ctx: Context, t: Tally, op: str, h: int) -> Tuple[int, bool]:
    """One verdict per (operation, HVSIZE); returns (failures, in a declared region)."""
    cases, fails = t.cases[(op, h)], t.fails[(op, h)]
    reg = region_for(ctx, op, h)
    head = "%d/%d cases exact (D=%d)" % (cases - len(fails), cases, 8 * h)
    ibad = t.instr.get((op, h), [])
    if ibad:
        head += "; %d instructions not as predicted (STATUS/EXC/PERF): %s" % (len(ibad), ibad[0])
    if reg is None:
        ctx.record("%s_h%d" % (op.lower(), h), "pass" if cases and not fails and not ibad
                   else "fail", head,
                   hypothesis="%s matches hdcref (layout %s)" % (op, ctx.cfg.layout),
                   details={"op": op, "hvsize": h, "cases": cases, "failures": len(fails),
                            "first_failures": fails[:5], "instruction_problems": ibad[:5]})
        return len(fails) + len(ibad), False
    sig = SIGNATURES[reg["defect"]]
    with_sig = sum(1 for f in fails if sig(f))
    if with_sig < len(fails):
        verdict = "fail"            # a failure the declared defect does not explain
    elif fails:
        verdict = "bug-confirmed"
    else:
        verdict = "pass"
    expected = {"bug-confirmed"} if reg.get("always") else {"bug-confirmed", "pass"}
    if reg.get("always") and len(fails) < cases:
        verdict = "fail"            # the defect must show on every case of this region
    ctx.record("%s_h%d" % (op.lower(), h), verdict,
               "%s; declared region of %s: %d/%d failures carry its signature" % (
                   head, reg["defect"], with_sig, len(fails)),
               hypothesis="%s matches hdcref except where %s applies" % (op, reg["defect"]),
               details={"op": op, "hvsize": h, "cases": cases, "failures": len(fails),
                        "with_signature": with_sig, "region": reg, "first_failures": fails[:5]},
               defect=reg["defect"], expected=expected)
    return len(fails), True


def run(ctx: Context) -> None:
    ctx.tags = {}
    t = Tally()
    per_op = ctx.n(2000)
    plan = []
    for op in ("BIND", "SIM", "PERM", "SEARCH"):
        for h in sizes(ctx, SIZES_HV):
            plan.append((op, h, max(8, per_op // len(SIZES_HV))))
    for op in ("BUNDLE", "CLIP"):
        for h in sizes(ctx, SIZES_CNT):
            plan.append((op, h, max(4, per_op // len(SIZES_CNT))))
    outside = inside = cases_in = 0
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
        nf, in_region = record_row(ctx, t, op, h)
        if in_region:
            inside += nf
            cases_in += t.cases[(op, h)]
        else:
            outside += nf
    for _ in range(max(1, ctx.n(4))):
        batch_memld_memstr(ctx, 120, t)
    for key in sorted(k for k in t.cases if k[0] == "MEMLD+MEMSTR"):
        nfail = len(t.fails[key])
        outside += nfail
        ctx.record("memld_memstr_le%d" % key[1], "pass" if nfail == 0 else "fail",
                   "%d/%d round trips exact (size bucket <= %d B)" % (
                       t.cases[key] - nfail, t.cases[key], key[1]),
                   hypothesis="HVMEMLD then HVMEMSTR returns the data",
                   details={"first_failures": t.fails[key][:5]})
    total = sum(t.cases.values())
    ninstr = sum(len(v) for v in t.instr.values())
    ok = outside == 0 and not t.errors and not t.stray and ninstr == 0
    ctx.record("regression_total", "pass" if ok else "fail",
               "%d cases in %d batches: %d mismatches outside the declared regions (%d cases); "
               "%d inside them (%d cases); %d batch/transfer errors; %d stray writes%s" % (
                   total, t.batches, outside, total - cases_in, inside, cases_in,
                   len(t.errors), len(t.stray),
                   "; %d instructions checked against STATUS/EXC_CODE/EXC_INFO (%d PERF growths "
                   "against the cycle formula): %d not as predicted" % (
                       t.instr_checked, t.perf_checked, ninstr) if t.instr_checked else ""),
               details={"errors": t.errors[:10], "stray": t.stray[:10],
                        "instruction_problems": [x for v in t.instr.values() for x in v][:10]})
