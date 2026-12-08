# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""(v2) Stress: long random instruction streams against a model of the whole scratchpad, with
the die temperature and the time.

Every batch fills the four banks with random data, then runs a long random stream of
instructions back to back under the v2 protocol: all six compute instructions with random
sizes, banks and rows, the aliases the ISA allows (BIND RD = RS1/RS2, BUNDLE in place, SIM and
SEARCH writing over a source), about one instruction in ten illegal on purpose (it must raise
exactly the hdcref.isa exception and change nothing), MEMLD of new data and MEMSTR of random
regions in between (compared with the model at that point). At the end the whole scratchpad is
read back and compared with the model, which applies hdcref to the same stream. The driver
checks every instruction (STATUS, EXC_CODE, EXC_INFO, rejected, PERF growth, overflow flag);
SEARCH_DIST/SEARCH_IDX are read after every SEARCH.

The die temperature and VCCINT/VCCAUX/VCCBRAM are read from the XADC (PS-XADC interface) at the
start and at the end of every batch. ``--scale`` multiplies the number of batches;
``--set soak.minutes=M`` keeps running batches for M minutes (a long run).
"""

from __future__ import annotations

import time
from typing import Dict, List, Optional, Tuple

import numpy as np
from hdcref import isa, ops
from hdcref import regmap as RM

from hdcjtag import xadc
from hdcjtag.suite import Context

from .common import bulk_load, bulk_store, chunks, rand_words

DRIVERS = ("accel_v2",)
OPS = ("BIND", "BUNDLE", "CLIP", "PERM", "SIM", "SEARCH")
WEIGHTS = np.array([0.22, 0.18, 0.12, 0.14, 0.17, 0.17])


class Scratchpad:
    """The scratchpad as the ISA defines it: hdcref applied to the same instruction stream."""

    def __init__(self, a) -> None:
        self.a = a
        self.cfg = a.isa_cfg
        self.m = np.zeros((a.spm_num, a.bank_bytes // 4), dtype=np.uint32)

    def rd(self, addr: int, nbytes: int) -> np.ndarray:
        b, off = addr >> self.a.aw, addr & (self.a.bank_bytes - 1)
        return self.m[b, off // 4:(off + nbytes) // 4].copy()

    def wr(self, addr: int, words: np.ndarray) -> None:
        b, off = addr >> self.a.aw, addr & (self.a.bank_bytes - 1)
        self.m[b, off // 4:off // 4 + words.size] = words

    def apply(self, op: str, regs: Dict[str, int]):
        """Returns (exception or None, overflow, (distance, index) for SEARCH)."""
        code = int(RM.Opcode[op])
        full = {k: regs.get(k, 0) for k in isa.OPERAND_REGISTERS}
        exc = isa.check(code, full, self.cfg)
        if exc is not None:
            return exc, False, None
        h, rs1, rs2, rd = full["HVSIZE"], full["RS1"], full["RS2"], full["RD"]
        cb, simd = self.cfg.cb, self.cfg.simd
        ovf, sr = False, None
        if op == "BIND":
            self.wr(rd, ops.bind(self.rd(rs1, h), self.rd(rs2, h)))
        elif op == "BUNDLE":
            acc, ovf = ops.bundle(self.rd(rs1, h * cb), self.rd(rs2, h), cb, "v2")
            self.wr(rd, acc)
        elif op == "CLIP":
            self.wr(rd, ops.clip(self.rd(rs1, h * cb), rs2, cb, "v2"))
        elif op == "PERM":
            self.wr(rd, ops.permute(self.rd(rs1, h), rs2, simd))
        elif op == "SIM":
            self.wr(rd, np.array([ops.hamming(self.rd(rs1, h), self.rd(rs2, h))], np.uint32))
        else:
            nc = full["HVCLASS"]
            idx, dist = ops.search(self.rd(rs1, h), self.rd(rs2, nc * h).reshape(nc, h // 4))
            self.wr(rd, np.array([idx], np.uint32))
            sr = (dist, idx)
        return None, bool(ovf), sr


def gen(a, rng: np.random.Generator) -> Tuple[str, Dict[str, int]]:
    """A random instruction: legal by construction about nine times in ten."""
    row, bank, nb, cb = a.row, a.bank_bytes, a.spm_num, a.cb
    op = str(rng.choice(OPS, p=WEIGHTS / WEIGHTS.sum()))
    maxrows = bank // row
    if op in ("BUNDLE", "CLIP"):
        rows = int(rng.integers(1, min(32, max(1, bank // (row * cb))) + 1))
    else:
        rows = int(rng.integers(1, min(64, maxrows) + 1))
    h = rows * row
    banks = [int(x) for x in rng.permutation(nb)]

    def place(b: int, nbytes: int) -> int:
        top = max(0, (bank - nbytes) // row)
        return (b << a.aw) + int(rng.integers(0, top + 1)) * row

    regs = {"HVSIZE": h}
    if op == "BIND":
        regs.update(RS1=place(banks[0], h), RS2=place(banks[1], h), RD=place(banks[2], h))
        u = rng.random()
        if u < 0.1:
            regs["RD"] = regs["RS1"]
        elif u < 0.2:
            regs["RD"] = regs["RS2"]
    elif op == "BUNDLE":
        regs.update(RS1=place(banks[0], h * cb), RS2=place(banks[1], h),
                    RD=place(banks[2], h * cb))
        if rng.random() < 0.4:
            regs["RD"] = regs["RS1"]
    elif op == "CLIP":
        regs.update(RS1=place(banks[0], h * cb), RD=place(banks[1], h),
                    RS2=int(rng.integers(0, 1 << min(cb, 31))))
    elif op == "PERM":
        regs.update(RS1=place(banks[0], h), RD=place(banks[1], h),
                    RS2=int(rng.integers(0, 2**32)) if rng.random() < 0.3 else
                    int(rng.integers(0, rows)))
    elif op == "SIM":
        regs.update(RS1=place(banks[0], h), RS2=place(banks[1], h), RD=place(banks[2], row))
        if rng.random() < 0.1:
            regs["RD"] = regs["RS1"]
    else:
        nc = int(rng.integers(1, max(1, min(64, bank // h)) + 1))
        regs.update(HVCLASS=nc, RS1=place(banks[0], h), RS2=place(banks[1], nc * h),
                    RD=place(banks[2], row))
        if rng.random() < 0.1:
            regs["RD"] = regs["RS2"]
    if rng.random() < 0.1:                     # illegal on purpose
        k = str(rng.choice(["HVSIZE", "RS1", "RS2", "RD", "SAME"]))
        if k == "HVSIZE":
            regs["HVSIZE"] = int(rng.choice([0, h + 4, bank + row]))
        elif k == "SAME" and op in ("BIND", "BUNDLE", "SIM", "SEARCH"):
            regs["RS2"] = (regs["RS1"] & ~(bank - 1)) + int(rng.integers(0, 4)) * row
        elif k in ("RS1", "RS2", "RD") and k in regs and not (op in ("CLIP", "PERM") and
                                                              k == "RS2"):
            regs[k] = int(rng.choice([regs[k] + 4, (nb << a.aw) + regs[k] % bank,
                                      (regs[k] & ~(bank - 1)) + bank - row]))
        elif op == "CLIP":
            regs["RS2"] = (1 << cb) + int(rng.integers(0, 8)) if cb < 32 else regs["RS2"]
        elif op == "SEARCH":
            regs["HVCLASS"] = 0
    return op, regs


def batch(ctx: Context, nins: int, rng: np.random.Generator) -> Dict:
    p, a = ctx.new()
    a.pl_reset()
    xadc.setup(p)
    t0 = xadc.sample(p)
    model = Scratchpad(a)
    xs = []
    for b in range(a.spm_num):
        d = rand_words(rng, a.bank_bytes // 4)
        xs += bulk_load(a, a.spm(b), d)
        model.m[b] = d
    checks = []       # (label, xfers, expected)
    sregs = []        # (instr index, handles, expected)
    counts = {"illegal": 0, "memld": 0, "memstr": 0}
    for i in range(nins):
        u = rng.random()
        if u < 0.04:                                      # new data somewhere
            b = int(rng.integers(0, a.spm_num))
            n = int(rng.integers(1, 65)) * a.row
            off = int(rng.integers(0, (a.bank_bytes - n) // a.row + 1)) * a.row
            d = rand_words(rng, n // 4)
            xs += bulk_load(a, a.spm(b, off), d)
            model.wr(a.spm(b, off), d)
            counts["memld"] += 1
            continue
        if u < 0.08:                                      # check a region now
            b = int(rng.integers(0, a.spm_num))
            n = int(rng.integers(1, 65)) * a.row
            off = int(rng.integers(0, (a.bank_bytes - n) // a.row + 1)) * a.row
            checks.append(("MEMSTR at #%d of bank %d +0x%X" % (i, b, off),
                           bulk_store(a, a.spm(b, off), n), model.rd(a.spm(b, off), n)))
            counts["memstr"] += 1
            continue
        op, regs = gen(a, rng)
        exc, ovf, sr = model.apply(op, regs)
        counts["illegal"] += exc is not None
        if op == "SEARCH":
            ins = a.execute(op, regs["RD"], regs["RS1"], regs["RS2"], regs["HVSIZE"],
                            classes=regs["HVCLASS"])
        else:
            ins = a.execute(op, regs["RD"], regs["RS1"], regs["RS2"], regs["HVSIZE"])
        if op == "BUNDLE" and exc is None:
            ins.overflow = ovf
        if sr is not None:
            sregs.append((len(a.log) - 1, (p.rd(a.reg("SEARCH_DIST")),
                                           p.rd(a.reg("SEARCH_IDX"))), sr))
    finals = [(b, bulk_store(a, a.spm(b), a.bank_bytes)) for b in range(a.spm_num)]
    t1 = xadc.sample(p)
    r = ctx.run(p, timeout_s=600)
    out = {"instructions": len(a.log), **counts}
    if r is None or not r.ok:
        out["error"] = ctx.last_hang if r is None else r.describe()
        return out
    bad = ["load %s" % x.describe(r) for x in xs if not x.ok(r)]
    for label, sts, exp in checks:
        got = np.concatenate([r.words(s.name) for s in sts])
        if not all(s.ok(r) for s in sts):
            bad.append("%s: transfer" % label)
        elif not np.array_equal(got, exp):
            bad.append("%s: %d words differ" % (label, int(np.sum(got != exp))))
    final_bad = 0
    for b, sts in finals:
        got = np.concatenate([r.words(s.name) for s in sts])
        nb_ = int(np.sum(got != model.m[b]))
        final_bad += nb_
        if nb_:
            i = int(np.flatnonzero(got != model.m[b])[0])
            bad.append("final bank %d: %d words differ (first at byte 0x%X)" % (b, nb_, 4 * i))
    for idx, (hd, hi), want in sregs:
        if (r.val(hd), r.val(hi)) != want:
            bad.append("SEARCH #%d: SEARCH_DIST/IDX %s, expected %s" % (idx, (r.val(hd),
                                                                             r.val(hi)), want))
    probs = a.check(r)
    out.update({"problems": bad + probs, "n_problems": len(bad) + len(probs),
                "final_words_wrong": final_bad, "run_s": r.run_s,
                "perf_checked": sum(1 for x in a.log if x.perf_prev is not None),
                "xadc_start": xadc.decode(r, t0), "xadc_end": xadc.decode(r, t1)})
    return out


def run(ctx: Context) -> None:
    ctx.tags = {}
    rng = np.random.default_rng(ctx.seed ^ 0x57E55)
    nins = int(ctx.cfg.c.get("stress", {}).get("instructions", 1500))
    minutes = float(ctx.cfg.c.get("soak", {}).get("minutes", 0) or 0)
    nb = ctx.n(4)
    t_start = time.monotonic()
    res = []
    while True:
        res.append(batch(ctx, nins, rng))
        el = time.monotonic() - t_start
        if minutes and el < 60 * minutes:
            continue
        if not minutes and len(res) < nb:
            continue
        break
    el = time.monotonic() - t_start
    errs = [x["error"] for x in res if "error" in x]
    nprob = sum(x.get("n_problems", 0) for x in res)
    ninstr = sum(x["instructions"] for x in res)
    temps = [x[k]["temp_c"] for x in res for k in ("xadc_start", "xadc_end") if k in x]
    first = next((p for x in res for p in x.get("problems", [])), None)
    ctx.record("stress_streams" if not minutes else "soak_%dmin" % int(minutes),
               "pass" if not errs and nprob == 0 else "fail",
               "%d batches, %d instructions back to back (%d illegal on purpose, %d MEMLD and "
               "%d MEMSTR in between) on random data in the four banks: %d problems (data, "
               "STATUS/EXC/PERF, SEARCH registers), %d batch errors%s; %.0f s" % (
                   len(res), ninstr, sum(x["illegal"] for x in res),
                   sum(x["memld"] for x in res), sum(x["memstr"] for x in res), nprob,
                   len(errs), "; first: %s" % (first or errs[0]) if (first or errs) else "", el),
               hypothesis="a long stream of instructions, one after the other with no reset, "
                          "leaves the scratchpad exactly as the ISA says",
               details={"batches": [{k: v for k, v in x.items() if k != "problems"}
                                    for x in res], "first_problems": [
                                        p for x in res for p in x.get("problems", [])][:20]})
    if temps:
        vs = [x[k] for x in res for k in ("xadc_start", "xadc_end") if k in x]
        ctx.record("temperature_time", "info",
                   "die temperature %.1f-%.1f C over %.0f s (%d batches, %.1f s on the board "
                   "core); VCCINT %.3f-%.3f V, VCCAUX %.3f-%.3f V, VCCBRAM %.3f-%.3f V" % (
                       min(temps), max(temps), el, len(res), sum(x.get("run_s", 0) for x in res),
                       min(v["vccint_v"] for v in vs), max(v["vccint_v"] for v in vs),
                       min(v["vccaux_v"] for v in vs), max(v["vccaux_v"] for v in vs),
                       min(v["vccbram_v"] for v in vs), max(v["vccbram_v"] for v in vs)),
                   hypothesis="XADC through the PS-XADC interface",
                   details={"xadc": vs, "elapsed_s": el})


_ = (chunks, Optional, List)
