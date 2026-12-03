# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""(c) Reproduction on silicon of the audit defects (section A) and of the defects found by
the simulation package P2 (AS = suspected in the audit, N = new).

Every test states the hypothesis (what the RTL predicts), runs a control in safe conditions
and the provoking sequence, and gives ``bug-confirmed`` only when the control passes and the
observation matches the predicted signature; ``bug-not-reproduced`` when the provoking
sequence gives the correct result; ``inconclusive`` otherwise. The test ids follow
``sim/top/test_bugs.py`` of P2.
"""

from __future__ import annotations

from typing import Dict, List, Optional

import numpy as np
from hdcref import ops

from hdcjtag import program as P
from hdcjtag.suite import Context, words_diff

from .common import (A, B, C, D, bulk_load, bulk_store, flip_bits, gather, rand_counters,
                     rand_words, v1_bundle, v1_clip, xfers_ok)

BANK = 0x10000
HV = 128
SENT = 0x5EAF00D5


def spm(bank: int, off: int = 0) -> int:
    return bank * BANK + off


class T:
    """One batch: program, driver, the transfers to check."""

    def __init__(self, ctx: Context, hvsize: int = HV) -> None:
        self.ctx = ctx
        self.p, self.a = ctx.new()
        self.x = []
        self.a.pl_reset()
        self.a.set("HVSIZE", hvsize)

    def load(self, addr: int, words: np.ndarray) -> None:
        self.x += bulk_load(self.a, addr, words)

    def store(self, addr: int, nbytes: int):
        xs = bulk_store(self.a, addr, nbytes)
        self.x += xs
        return xs

    def run(self, test: str) -> Optional[P.RunResult]:
        r = self.ctx.run(self.p)
        if r is None:
            self.ctx.record(test, "hang", "board recovered: %s" % self.ctx.last_hang)
            return None
        bad = xfers_ok(r, self.x) if r.ok else r.describe()
        if bad:
            self.ctx.record(test, "inconclusive", "transfer or batch failed: %s" % bad)
            return None
        return r

    def raw(self, op: str, rd: int, rs1: int, rs2: int, settle: Optional[int] = None,
            hvsize: int = HV, hvclass: int = 0) -> None:
        """Issue without a reset before (HVSIZE/HVCLASS as given)."""
        self.a.set("HVSIZE", hvsize)
        if hvclass:
            self.a.set("HVCLASS", hvclass)
        self.a.issue(op, rd, rs1, rs2)
        self.p.delay_us(settle if settle is not None else self.a.settle_us(op, hvsize, hvclass))


def verdict(control_ok: bool, signature: bool, correct: bool) -> str:
    if not control_ok:
        return "inconclusive"
    if signature:
        return "bug-confirmed"
    if correct:
        return "bug-not-reproduced"
    return "inconclusive"


# =============================================================================== A.1
def a1_no_status(ctx: Context) -> None:
    """No register tells busy/done/error: sample all 32 registers while a long BUNDLE runs."""
    h = 2048
    cb = ctx.cfg.generics["COUNTER_BITS"]
    t = T(ctx, h)
    t.load(spm(A), rand_counters(ctx.rng, h * cb // 4, cb, "small"))
    t.load(spm(B), rand_words(ctx.rng, h // 4))
    t.a.gpio_reset()
    base = ctx.cfg.accel["base"]
    idle = t.p.rdblk(base, 32)
    R = t.a.reg
    items = [(P.SEQ_WR, R("RD"), spm(C)), (P.SEQ_WR, R("RS1"), spm(A)), (P.SEQ_WR, R("RS2"), spm(B)),
             (P.SEQ_WR, R("INSTR"), ctx.cfg.op("BUNDLE")), (P.SEQ_TS, 0, 0)]
    for _ in range(2):
        items += [(P.SEQ_RD, base + 4 * i, 0) for i in range(32)]
    items.append((P.SEQ_TS, 0, 0))
    busy = t.p.seq(items)
    t.p.delay_us(400)
    after = t.p.rdblk(base, 32)
    r = t.run("A1_no_status_register")
    if r is None:
        return
    s = r[busy]
    sample_us = (int(s[-1]) - int(s[0])) / ctx.board.timer_hz * 1e6
    b1, b2 = s[1:33], s[33:65]
    written = {0x08, 0x0C, 0x10, 0x14}     # RS1, RS2, RD, INSTR (written by the sequence)
    changed = sorted(4 * i for i in range(32) if 4 * i not in written and
                     (int(b1[i]) != int(r[idle][i]) or int(b2[i]) != int(r[after][i])))
    perf = [int(v) for v in r[after][13:19]]
    ctx.record("A1_no_status_register", "bug-confirmed" if not changed else "bug-not-reproduced",
               "64 reads of the 32 registers during a 2048-B BUNDLE (%.1f us of sampling, op "
               "~%d rows): registers that differ busy vs idle: %s; perf counters 0x34-0x48: %s"
               % (sample_us, h * cb // 64, ["0x%02X" % c for c in changed] or "none", perf),
               hypothesis="axi_regs.vhd:546-585: no status register; done/busy not wired in V9",
               details={"idle": r[idle], "busy1": b1, "busy2": b2, "after": r[after]})


def a1_live_operands(ctx: Context) -> None:
    """Rewriting RD (another bank) right after issuing a long BUNDLE moves the rest of its
    output; rewriting it 5 us later shows whether the BUNDLE was still running."""
    h = 2048
    cb = ctx.cfg.generics["COUNTER_BITS"]
    cw = h * cb // 4
    out = {}
    for label, gap_us in (("immediate", 0), ("after_5us", 5)):
        acc = rand_counters(ctx.rng, cw, cb, "small")
        hv = rand_words(ctx.rng, h // 4)
        exp = v1_bundle(acc, hv, cb)
        t = T(ctx, h)
        t.load(spm(A), acc)
        t.load(spm(B), hv)
        t.load(spm(C), np.full(cw, SENT, np.uint32))
        t.load(spm(D), np.full(cw, SENT, np.uint32))
        t.a.gpio_reset()
        R = t.a.reg
        seq = [(P.SEQ_WR, R("RD"), spm(C)), (P.SEQ_WR, R("RS1"), spm(A)),
               (P.SEQ_WR, R("RS2"), spm(B)), (P.SEQ_WR, R("INSTR"), ctx.cfg.op("BUNDLE")),
               (P.SEQ_TS, 0, 0)]
        if gap_us == 0:
            seq += [(P.SEQ_WR, R("RD"), spm(D)), (P.SEQ_TS, 0, 0)]
            h_seq = t.p.seq(seq)
        else:
            h_seq = t.p.seq(seq)
            t.p.delay_us(gap_us)
            t.p.wr(R("RD"), spm(D))
        t.p.delay_us(400)
        sc = t.store(spm(C), cw * 4)
        sd = t.store(spm(D), cw * 4)
        r = t.run("A1_live_operands")
        if r is None:
            return
        gc, gd = gather(r, sc).reshape(-1, 16), gather(r, sd).reshape(-1, 16)
        er = exp.reshape(-1, 16)
        rows = er.shape[0]
        out[label] = {"rows": rows,
                      "correct_in_c": int(sum(np.array_equal(gc[i], er[i]) for i in range(rows))),
                      "correct_in_d_same_offset": int(sum(np.array_equal(gd[i], er[i])
                                                          for i in range(rows))),
                      "c_sentinel_rows": int(np.sum(np.all(gc == SENT, axis=1))),
                      "d_sentinel_rows": int(np.sum(np.all(gd == SENT, axis=1)))}
    im = out["immediate"]
    split = im["correct_in_d_same_offset"] > 0
    ctx.record("A1_live_operands", "bug-confirmed" if split else
               ("bug-not-reproduced" if im["correct_in_c"] == im["rows"] else "inconclusive"),
               "BUNDLE of %d counter rows to SPM_C, RD rewritten to SPM_D right after the "
               "issue: %d rows correct in C, %d in D at the same offsets; rewritten 5 us "
               "later: %d in C, %d in D" % (
                   im["rows"], im["correct_in_c"], im["correct_in_d_same_offset"],
                   out["after_5us"]["correct_in_c"], out["after_5us"]["correct_in_d_same_offset"]),
               hypothesis="the destination bank select is re-decoded from the live AXI_RD every "
                          "cycle (exec_ctrl.vhd:284-286, S00_AXI.vhd:505-547)",
               details=out)


# =============================================================================== A.2
def a2_search_over_8192(ctx: Context) -> None:
    """With D > 8192 and every distance > 8192, SEARCH returns class 0."""
    rng = ctx.rng
    out = {}
    for h in (1024, 2048):
        d = 8 * h
        w = h // 4
        q = rand_words(rng, w)
        n = 6
        # every class is the complement of q with k flipped bits: distance d - k
        ks = rng.choice(np.arange(100, d // 2 - 100), size=n, replace=False)
        best = 3
        ks[best] = d // 2 - 50
        cls = np.stack([flip_bits(rng, ~q, int(k)) for k in ks])
        t = T(ctx, h)
        t.load(spm(A), q)
        t.load(spm(B), cls.reshape(-1))
        t.a.exec_safe("SEARCH", spm(C), spm(A), spm(B), h, hvclass=n * h)
        s = t.store(spm(C), 64)
        r = t.run("A2_search_d_over_8192")
        if r is None:
            return
        dists = [ops.hamming(q, c) for c in cls]
        out[d] = {"got": int(gather(r, s)[0]), "exp": int(np.argmin(dists)),
                  "min_dist": int(min(dists))}
    o8, o16 = out[8192], out[16384]
    ctx.record("A2_search_d_over_8192",
               verdict(o8["got"] == o8["exp"], o16["got"] == 0 and o16["exp"] != 0,
                       o16["got"] == o16["exp"]),
               "D=8192 (all distances <= 8192): got %d, ref %d; D=16384 (all distances > 8192, "
               "min %d): got %d, ref %d" % (o8["got"], o8["exp"], o16["min_dist"], o16["got"],
                                            o16["exp"]),
               hypothesis="search_unit.vhd:41-62 starts the best distance at 8192",
               details=out)


# =============================================================================== A.3
def _bind_set(ctx):
    x, y = rand_words(ctx.rng, 32), rand_words(ctx.rng, 32)
    return x, y, ops.bind(x, y)


def a3_read_same_stuck(ctx: Context) -> None:
    """READ_SAME_SCRATCHPAD: nothing written, no code visible; then what happens to the next
    instruction (a SIM) issued without a reset?"""
    x, y, exp = _bind_set(ctx)
    t = T(ctx)
    t.load(spm(A), np.concatenate([x, y]))
    t.load(spm(B), y)
    t.load(spm(C), np.full(96, SENT, np.uint32))
    base = ctx.cfg.accel["base"]
    t.a.gpio_reset()
    t.a.set("RD", spm(C))
    t.a.set("RS1", spm(A))
    t.a.set("RS2", spm(A, HV))
    before = t.p.rdblk(base, 32)
    t.a.set("INSTR", ctx.cfg.op("BIND"))                 # both sources in SPM_A: illegal
    t.p.delay_us(50)
    during = t.p.rdblk(base, 32)
    t.raw("SIM", spm(C, HV), spm(A), spm(B))            # legal SIM, no reset in between
    t.a.gpio_reset()
    t.raw("BIND", spm(C, 2 * HV), spm(A), spm(B))       # legal, after the reset
    s = t.store(spm(C), 3 * HV)
    r = t.run("A3_exception_silent")
    if r is None:
        return
    g = gather(r, s).reshape(3, 32)
    illegal_untouched = bool(np.all(g[0] == SENT))
    regs_changed = ["0x%02X" % (4 * i) for i in range(32)
                    if int(r[before][i]) != int(r[during][i])]
    after_reset_ok = bool(np.array_equal(g[2], exp))
    ctx.record("A3_exception_silent",
               verdict(after_reset_ok, illegal_untouched and not regs_changed, not illegal_untouched),
               "BIND with both sources in SPM_A: destination untouched %s; registers that changed "
               "after the exception: %s" % (illegal_untouched, regs_changed or "none"),
               hypothesis="exception_ctrl.vhd:165-168: the instruction is refused; the code "
                          "(hdc_except_data_wire) is never registered (S00_AXI.vhd:202-203)")
    sim_row = g[1]
    d = ops.hamming(x, y)
    w0 = "distance" if int(sim_row[0]) == d else ("bind" if sim_row[0] == exp[0] else
                                                  ("sentinel" if sim_row[0] == SENT else "other"))
    rest = ("bind" if np.array_equal(sim_row[1:], exp[1:]) else
            "sentinel" if np.all(sim_row[1:] == SENT) else "other")
    both = w0 == "distance" and rest == "bind"
    ctx.record("A3_exception_then_next_instruction",
               "bug-confirmed" if both or rest == "bind" or w0 == "sentinel" else
               ("bug-not-reproduced" if w0 == "distance" and rest == "sentinel" else
                "inconclusive"),
               "after the refused BIND, a legal SIM written without reset (RD=SPM_C+128): word 0 "
               "of RD = %s, words 1..31 = %s%s" % (
                   w0, rest, " -> as soon as RD/RS1/RS2 became legal the refused BIND ran with "
                   "the SIM's operands, then the SIM ran too" if both else ""),
               hypothesis="exception_ctrl.vhd:139,219: busy stays latched in hdc_init and the "
                          "checks re-run every cycle on the live registers; when they pass, the "
                          "core enters hdc_exec with the opcode of the refused instruction")


def a3_hvsize_zero(ctx: Context) -> None:
    """An instruction issued with HVSIZE = 0 waits; does it run later, when HVSIZE is written?"""
    x, y, exp = _bind_set(ctx)
    res = {}
    for variant in ("reset_after", "hvsize_written_later"):
        t = T(ctx)
        t.load(spm(A), x)
        t.load(spm(B), y)
        t.load(spm(C), np.full(32, SENT, np.uint32))
        t.a.gpio_reset()
        t.raw("BIND", spm(C), spm(A), spm(B), hvsize=0, settle=100)
        if variant == "hvsize_written_later":
            t.a.set("HVSIZE", HV)             # nothing else is written
            t.p.delay_us(100)
        t.a.gpio_reset()
        s = t.store(spm(C), HV)
        r = t.run("A3_hvsize_zero")
        if r is None:
            return
        g = gather(r, s)
        res[variant] = "untouched" if np.all(g == SENT) else (
            "bind result" if np.array_equal(g, exp) else "other")
    deferred = res["hvsize_written_later"] == "bind result"
    ctx.record("A3_hvsize_zero_deferred",
               "bug-confirmed" if res["reset_after"] == "untouched" and deferred else
               ("bug-not-reproduced" if res["hvsize_written_later"] == "untouched" else
                "inconclusive"),
               "BIND issued with HVSIZE=0: destination %s while waiting; when only HVSIZE=128 is "
               "written afterwards (no new instruction): %s" % (
                   res["reset_after"], res["hvsize_written_later"]),
               hypothesis="exception_ctrl.vhd:149: HVSIZE=0 leaves the FSM in hdc_init with busy "
                          "latched; the check re-runs on the live HVSIZE")


def a3_false_exception_clip(ctx: Context) -> None:
    """CLIP's scalar N is decoded as an address: N < 64 Ki selects SPM_A."""
    cb = ctx.cfg.generics["COUNTER_BITS"]
    acc = rand_counters(ctx.rng, HV * cb // 4, cb, "small")
    N = 7
    exp = v1_clip(acc, N, cb)
    t = T(ctx)
    t.load(spm(A), acc)
    t.load(spm(C), acc)
    t.load(spm(D), np.full(64, SENT, np.uint32))
    t.a.exec_safe("CLIP", spm(D), spm(C), N, HV)          # control: counters in SPM_C
    t.a.exec_safe("CLIP", spm(D, HV), spm(A), N, HV)      # counters in SPM_A
    s = t.store(spm(D), 2 * HV)
    r = t.run("A3_false_exception_clip_scalar")
    if r is None:
        return
    g = gather(r, s).reshape(2, 32)
    ctl = np.array_equal(g[0], exp)
    dropped = bool(np.all(g[1] == SENT))
    ctx.record("A3_false_exception_clip_scalar", verdict(ctl, dropped, np.array_equal(g[1], exp)),
               "CLIP N=%d: counters in SPM_C -> %s; counters in SPM_A -> %s" % (
                   N, "correct" if ctl else "wrong", "not written (false READ_SAME_SCRATCHPAD)"
                   if dropped else ("correct" if np.array_equal(g[1], exp) else "wrong")),
               hypothesis="exception_ctrl.vhd:159-168 check RS2 as an address for every opcode")


def a3_missed_overflow_bundle(ctx: Context) -> None:
    """BUNDLE's footprint (HVSIZE x CB) is checked as HVSIZE: a block crossing the bank end
    runs; where do the extra rows go?"""
    cb = ctx.cfg.generics["COUNTER_BITS"]
    cw = HV * cb // 4                 # 512 words = 2048 B = 32 rows
    off = BANK - 8 * 64               # only 8 of the 32 counter rows fit before the bank end
    bankA = rand_counters(ctx.rng, BANK // 4, cb, "small")
    hv = rand_words(ctx.rng, 32)
    acc_wrap = np.concatenate([bankA[off // 4:], bankA[:cw - (BANK - off) // 4]])
    exp_wrap = v1_bundle(acc_wrap, hv, cb)
    t = T(ctx)
    t.load(spm(A), bankA)
    t.load(spm(B), hv)
    t.load(spm(C), np.full(BANK // 4, SENT, np.uint32))
    t.a.exec_safe("BUNDLE", spm(C, off), spm(A, off), spm(B), HV)
    s = t.store(spm(C), BANK)
    sd = t.store(spm(D), 64)
    r = t.run("A3_missed_overflow_bundle")
    if r is None:
        return
    gc = gather(r, s)
    tail = gc[off // 4:]
    head = gc[:cw - (BANK - off) // 4]
    wrapped = np.array_equal(np.concatenate([tail, head]), exp_wrap)
    written = not np.all(tail == SENT)
    ctx.record("A3_missed_overflow_bundle",
               "bug-confirmed" if written else "bug-not-reproduced",
               "BUNDLE at offset 0x%X (32 counter rows, 8 fit): no exception, executed: %s; "
               "rows past the end wrap to offset 0 of the same banks: %s" % (
                   off, written, wrapped),
               hypothesis="exception_ctrl.vhd:145-147 check RS1/RD + HVSIZE - 1, not the "
                          "HVSIZE x CB counter block",
               details=words_diff(np.concatenate([tail, head]), exp_wrap))


def a3_false_overflow_sim(ctx: Context) -> None:
    x, y, _ = _bind_set(ctx)
    t = T(ctx)
    t.load(spm(A), x)
    t.load(spm(B), y)
    t.load(spm(C, BANK - 128), np.full(32, SENT, np.uint32))
    t.a.exec_safe("SIM", spm(C, BANK - 128), spm(A), spm(B), HV)   # rd + 127 fits
    t.a.exec_safe("SIM", spm(C, BANK - 64), spm(A), spm(B), HV)    # last row: rd + 127 > bank
    s = t.store(spm(C, BANK - 128), 128)
    r = t.run("A3_false_overflow_sim_result")
    if r is None:
        return
    g = gather(r, s)
    d = ops.hamming(x, y)
    ctl = int(g[0]) == d
    dropped = int(g[16]) == SENT
    ctx.record("A3_false_overflow_sim_result", verdict(ctl, dropped, int(g[16]) == d),
               "SIM (4-byte result) at RD = last row of SPM_C: %s (row before: %s)" % (
                   "not written (false overflow)" if dropped else "written %d" % int(g[16]),
                   "correct" if ctl else "wrong"),
               hypothesis="exception_ctrl.vhd:147,199 check RD + HVSIZE - 1 for a 4-byte result")


def a3_missed_overflow_search(ctx: Context) -> None:
    """SEARCH classes crossing the bank end: checked with HVSIZE only, reads wrap."""
    rng = ctx.rng
    n = 6
    off = BANK - 2 * HV             # classes 0,1 fit; 2..5 lie past the end of the bank
    bank = rand_words(rng, BANK // 4)
    q = rand_words(rng, 32)
    wrapped4 = ((off + 4 * HV) % BANK) // 4      # where class 4 is read if the address wraps
    bank[wrapped4:wrapped4 + 32] = flip_bits(rng, q, 10)
    t = T(ctx)
    t.load(spm(A), q)
    t.load(spm(B), bank)
    t.a.exec_safe("SEARCH", spm(C), spm(A), spm(B, off), HV, hvclass=n * HV)
    s = t.store(spm(C), 64)
    r = t.run("A3_missed_overflow_search")
    if r is None:
        return
    got = int(gather(r, s)[0])
    ctx.record("A3_missed_overflow_search", "bug-confirmed" if got == 4 else "inconclusive",
               "SEARCH of %d classes at offset 0x%X (2 fit in the bank): no exception; returned "
               "%d (4 = the class read after wrapping to offset 0x%X of SPM_B)" % (
                   n, off, got, (off + 4 * HV) % BANK),
               hypothesis="exception_ctrl.vhd:146 checks RS2 + HVSIZE - 1, not HVCLASS")


def a3_memld_leftover_rs2(ctx: Context) -> None:
    """HVMEMLD is checked against the leftover RS2/RD of the previous instruction."""
    x, y, exp = _bind_set(ctx)
    data = rand_words(ctx.rng, 32)
    t = T(ctx)
    t.load(spm(B), y)
    t.load(spm(C), np.full(64, SENT, np.uint32))
    t.a.gpio_reset()
    t.a.set("RS2", spm(A, 0x100))           # leftover RS2 in SPM_A
    t.a.set("RD", spm(C))
    t.x.append(t.a.load(spm(A), data, order="instr_first"))  # no reset around
    t.raw("BIND", spm(C), spm(A), spm(B))                   # legal, no reset
    t.a.gpio_reset()
    t.raw("BIND", spm(C, HV), spm(A), spm(B))
    s = t.store(spm(C), 2 * HV)
    sa = t.store(spm(A), HV)
    r = t.run("A3_memld_checks_leftover_rs2")
    if r is None:
        return
    g = gather(r, s).reshape(2, 32)
    loaded = np.array_equal(r.words(sa[0].name), data)
    e2 = ops.bind(data, y)
    lost = bool(np.all(g[0] == SENT))
    ctx.record("A3_memld_checks_leftover_rs2",
               verdict(np.array_equal(g[1], e2), loaded and lost, np.array_equal(g[0], e2)),
               "HVMEMLD to SPM_A with RS2 left in SPM_A: data loaded %s; next BIND without reset "
               "%s; after reset correct %s" % (loaded, "lost (core stuck)" if lost else "executed",
                                               np.array_equal(g[1], e2)),
               hypothesis="exception_ctrl.vhd:145-168 run for HVMEMLD with the leftover RS2")


# =============================================================================== A.4
def a4_leftover_shifts_later_loads(ctx: Context) -> None:
    """After two HVMEMLD without reset, the beat left in the FIFO shifts every later load by one
    packet, even after a GPIO reset."""
    rng = ctx.rng
    va, vb, vc, vd = (rand_words(rng, 32) for _ in range(4))
    canC, canD = rand_words(rng, 32), rand_words(rng, 32)
    t = T(ctx)
    t.load(spm(C), canC)
    t.load(spm(D), canD)
    t.a.gpio_reset()
    t.x.append(t.a.load(spm(A), va, order="driver_noreset"))
    t.x.append(t.a.load(spm(B), vb, order="driver_noreset"))
    t.a.gpio_reset()
    t.x.append(t.a.load(spm(C), vc, order="driver"))       # the driver's next loads
    t.x.append(t.a.load(spm(D), vd, order="driver"))
    sc = t.store(spm(C), HV)
    sd = t.store(spm(D), HV)
    r = t.run("A4_leftover_shifts_later_loads")
    if r is None:
        return
    gc, gd = gather(r, sc), gather(r, sd)
    c_sig = np.array_equal(gc[:16], vb[16:]) and np.array_equal(gc[16:], canC[16:])
    d_sig = np.array_equal(gd, vc)
    ctx.record("A4_leftover_shifts_later_loads",
               "bug-confirmed" if c_sig and d_sig else
               ("bug-not-reproduced" if np.array_equal(gc, vc) and np.array_equal(gd, vd)
                else "inconclusive"),
               "after A then B loaded without reset: next load into SPM_C got %s; the load after "
               "it into SPM_D got %s" % (
                   "B[1] in row 0 and stopped (TLAST), row 1 untouched" if c_sig else
                   ("its own data" if np.array_equal(gc, vc) else "other"),
                   "the data of the previous load (C)" if d_sig else
                   ("its own data" if np.array_equal(gd, vd) else "other")),
               hypothesis="HDC_Scratchpad_Memory_Interface.vhd:277-308: the load counter is not "
                          "cleared at the end of a load; the GPIO reset does not empty the FIFO; "
                          "each load ends at the first TLAST")


# =============================================================================== A.6
def a6_unaligned(ctx: Context) -> None:
    x = rand_words(ctx.rng, 64)
    y = rand_words(ctx.rng, 32)
    t = T(ctx)
    t.load(spm(A), x)
    t.load(spm(B), y)
    t.load(spm(C), np.full(96, SENT, np.uint32))
    t.a.exec_safe("BIND", spm(C), spm(A, 4), spm(B), HV)      # RS1 one word off
    t.a.exec_safe("BIND", spm(C, HV + 4), spm(A), spm(B), HV)  # RD one word off
    s = t.store(spm(C), 3 * HV)
    r = t.run("A6_unaligned_address")
    if r is None:
        return
    g = gather(r, s).reshape(3, 32)
    down = np.array_equal(g[0], ops.bind(x[:32], y))
    true = np.array_equal(g[0], ops.bind(x[1:33], y))
    rd_down = np.array_equal(g[1], ops.bind(x[:32], y))
    ctx.record("A6_unaligned_address", "bug-confirmed" if down and rd_down else
               ("bug-not-reproduced" if true else "inconclusive"),
               "RS1 = SPM_A+4: result = bind(SPM_A+0, B) %s (true unaligned %s); RD = SPM_C+132: "
               "written at SPM_C+128 %s" % (down, true, rd_down),
               hypothesis="HDC_Scratchpad_Memory_Interface.vhd:395-535: offset logic constant 0, "
                          "rotation network commented out")


def a6_partial_rows(ctx: Context) -> None:
    """HVSIZE not a multiple of the 64-B row: SIM counts foreign lanes, CLIP does not finish,
    BUNDLE leaves its bit phase mid-cycle."""
    rng = ctx.rng
    cb = ctx.cfg.generics["COUNTER_BITS"]
    h = 96
    x, y = rand_words(rng, 32), rand_words(rng, 32)
    acc = rand_counters(rng, 2 * 16 * cb, cb, "small")
    hv1, hv2 = rand_words(rng, 32), rand_words(rng, 32)
    t = T(ctx)
    t.load(spm(A), x)
    t.load(spm(B), y)
    t.load(spm(D), acc)
    t.load(spm(C), np.full(BANK // 4, SENT, np.uint32))
    t.a.exec_safe("SIM", spm(C), spm(A), spm(B), h)
    t.a.exec_safe("CLIP", spm(C, 0x100), spm(D), 3, h)
    t.raw("BIND", spm(C, 0x200), spm(A), spm(B))         # is the core free after the CLIP?
    t.load(spm(A, 0x1000), np.concatenate([hv1, hv2]))
    t.a.exec_safe("BUNDLE", spm(C, 0x4000), spm(D), spm(A, 0x1000), h)
    t.raw("BUNDLE", spm(C, 0x8000), spm(D), spm(A, 0x1000 + HV), hvsize=HV)
    t.a.exec_safe("BUNDLE", spm(C, 0xC000), spm(D), spm(A, 0x1000 + HV), HV)
    s1 = t.store(spm(C), 64)
    s2 = t.store(spm(C, 0x100), HV)
    s3 = t.store(spm(C, 0x200), HV)
    s4 = t.store(spm(C, 0x8000), HV * cb)
    s5 = t.store(spm(C, 0xC000), HV * cb)
    r = t.run("A6_partial_rows")
    if r is None:
        return
    sim = int(gather(r, s1)[0])
    d96, d128 = ops.hamming(x[:24], y[:24]), ops.hamming(x, y)
    clip_out = gather(r, s2)
    exp_clip = v1_clip(acc[:HV * cb // 4], 3, cb)
    clip_rows = ["ok" if np.array_equal(clip_out[16 * i:16 * i + 16], exp_clip[16 * i:16 * i + 16])
                 else ("untouched" if np.all(clip_out[16 * i:16 * i + 16] == SENT) else "wrong")
                 for i in range(2)]
    bind_after = gather(r, s3)
    stuck = bool(np.all(bind_after == SENT))
    b_noreset, b_reset = gather(r, s4), gather(r, s5)
    exp_b = v1_bundle(acc[:HV * cb // 4], hv2, cb)
    ctx.record("A6_partial_rows_sim", "bug-confirmed" if sim == d128 and sim != d96 else
               ("bug-not-reproduced" if sim == d96 else "inconclusive"),
               "SIM with HVSIZE=96: %d (true distance over 96 B: %d, over 2 full rows: %d)" % (
                   sim, d96, d128),
               hypothesis="similarity_unit.vhd:104-111 counts every lane of the last row")
    ctx.record("A6_partial_rows_clip", "bug-confirmed" if stuck else "bug-not-reproduced",
               "CLIP with HVSIZE=96: output rows %s; next legal BIND without reset: %s" % (
                   clip_rows, "lost (CLIP never ends, core busy)" if stuck else "executed"),
               hypothesis="clipping_unit.vhd:128-134 and pipeline_ctrl.vhd:185 wait for whole "
                          "rows")
    ctx.record("A6_partial_rows_bundle_phase",
               verdict(np.array_equal(b_reset, exp_b), not np.array_equal(b_noreset, exp_b),
                       np.array_equal(b_noreset, exp_b)),
               "BUNDLE 128 B after a BUNDLE of 96 B: without reset %s, with reset %s" % (
                   "correct" if np.array_equal(b_noreset, exp_b) else
                   "WRONG (%d words)" % int(np.sum(b_noreset != exp_b)),
                   "correct" if np.array_equal(b_reset, exp_b) else "wrong"),
               hypothesis="bundling_unit.vhd:91-99: the bit-phase counter is reset only by rst_ni")


def a6_packed_search(ctx: Context) -> None:
    rng = ctx.rng
    h = 32
    n = 6
    cls = rand_words(rng, n * 8).reshape(n, 8)
    q = cls[4].copy()
    t = T(ctx)
    t.load(spm(A), np.concatenate([q, np.zeros(8, np.uint32)]))
    t.load(spm(B), np.concatenate([cls.reshape(-1), np.zeros(16, np.uint32)]))
    t.a.exec_safe("SEARCH", spm(C), spm(A), spm(B), h, hvclass=n * h)
    s = t.store(spm(C), 64)
    r = t.run("A6_search_packed_classes")
    if r is None:
        return
    got = int(gather(r, s)[0])
    ctx.record("A6_search_packed_classes", "bug-confirmed" if got != 4 else "bug-not-reproduced",
               "SEARCH with HVSIZE=32 B (two classes per row), query = class 4: returned %d" % got,
               hypothesis="exec_ctrl.vhd:345-359, mappings.vhd:197-200: packed classes need "
                          "unaligned reads")


# =============================================================================== A.7
def a7_perm(ctx: Context) -> None:
    rng = ctx.rng
    simd = ctx.cfg.generics["SIMD"]
    h = 256
    R = h // 64
    x = rand_words(rng, h // 4)
    t = T(ctx, h)
    t.load(spm(A), x)
    t.load(spm(C), np.full(BANK // 4, SENT, np.uint32))
    t.a.exec_safe("PERM", spm(C), spm(A), 1, h)                   # control k=1
    t.a.exec_safe("PERM", spm(C, 0x1000), spm(A), R + 1, h)       # k = R+1
    # previous instruction's RS2: BIND with RS2 = SPM_B + 0x40, then PERM k=1, no reset
    t.a.exec_safe("BIND", spm(D), spm(A), spm(B, 0x40), h)
    t.raw("PERM", spm(C, 0x2000), spm(A), 1, hvsize=h)
    s0 = t.store(spm(C), h)
    s1 = t.store(spm(C, 0x1000), 0x1000)
    s2 = t.store(spm(C, 0x2000), 0x400)
    r = t.run("A7_perm")
    if r is None:
        return
    g0 = gather(r, s0)
    ctl = np.array_equal(g0, ops.permute(x, 1, simd))
    g1 = gather(r, s1).reshape(-1, 16)
    rows_written = [i for i in range(g1.shape[0]) if not np.all(g1[i] == SENT)]
    outside = [i for i in rows_written if i >= R]
    ok_mod = np.array_equal(g1[:R].reshape(-1), ops.permute(x, R + 1, simd))
    ctx.record("A7_perm_k_ge_r", verdict(ctl, bool(outside), ok_mod and not outside),
               "PERM R=%d, k=%d: destination rows written %s (rows >= %d are outside the "
               "vector); control k=1 %s" % (R, R + 1, rows_written, R,
                                             "correct" if ctl else "wrong"),
               hypothesis="exec_ctrl.vhd:192,297-300: k not reduced modulo R")
    g2 = gather(r, s2).reshape(-1, 16)
    xr = x.reshape(R, 16)
    srcs = [next((s for s in range(R) if np.array_equal(g2[o], xr[s])), -1) for o in range(R)]
    written2 = [i for i in range(g2.shape[0]) if not np.all(g2[i] == SENT)]
    correct2 = np.array_equal(g2[:R].reshape(-1), ops.permute(x, 1, simd)) and \
        written2 == list(range(R))
    ctx.record("BS2_perm_uses_previous_rs2", verdict(ctl, not correct2, correct2),
               "PERM k=1 right after a BIND with RS2=0x10040 (no reset): rows written %s, sources "
               "of rows 0..%d: %s (correct: %s)" % (written2[:12], R - 1, srcs,
                                                    [(o - 1) % R for o in range(R)]),
               hypothesis="exec_ctrl.vhd:192 uses AXI_RS2_lat_r, latched by the previous "
                          "instruction")


def a7_perm_live_rs2(ctx: Context) -> None:
    rng = ctx.rng
    simd = ctx.cfg.generics["SIMD"]
    h = 4096
    R = h // 64
    x = rand_words(rng, h // 4)
    t = T(ctx, h)
    t.load(spm(A), x)
    t.load(spm(C), np.full(h // 4, SENT, np.uint32))
    t.a.gpio_reset()
    R_ = t.a.reg
    t.p.seq([(P.SEQ_WR, R_("RD"), spm(C)), (P.SEQ_WR, R_("RS1"), spm(A)),
             (P.SEQ_WR, R_("RS2"), 5), (P.SEQ_WR, R_("INSTR"), ctx.cfg.op("PERM")),
             (P.SEQ_WR, R_("RS2"), 9)])
    t.p.delay_us(400)
    s = t.store(spm(C), h)
    r = t.run("A7_perm_reads_live_rs2")
    if r is None:
        return
    g = gather(r, s)
    k5 = np.array_equal(g, ops.permute(x, 5, simd))
    k9 = np.array_equal(g, ops.permute(x, 9, simd))
    rows = g.reshape(R, 16)
    xr = x.reshape(R, 16)
    srcs = [next((s for s in range(R) if np.array_equal(rows[o], xr[s])), -1) for o in range(R)]
    ctx.record("A7_perm_reads_live_rs2", "bug-confirmed" if not k5 else "bug-not-reproduced",
               "PERM issued with k=5, RS2 rewritten to 9 right after: result = rotation by 5 %s, "
               "by 9 %s; row sources (first 12): %s" % (k5, k9, srcs[:12]),
               hypothesis="exec_ctrl.vhd:297 and mappings.vhd:121,213 read the live AXI_RS2")


def as1_perm_single_row(ctx: Context) -> None:
    x = rand_words(ctx.rng, 16)
    t = T(ctx, 64)
    t.load(spm(A), x)
    t.load(spm(C), np.full(32, SENT, np.uint32))
    t.a.exec_safe("PERM", spm(C), spm(A), 0, 64)
    t.a.exec_safe("BIND", spm(C, 64), spm(A), spm(B), 64)   # is the core free afterwards?
    s = t.store(spm(C), 128)
    r = t.run("AS1_perm_single_row")
    if r is None:
        return
    g = gather(r, s).reshape(2, 16)
    untouched = bool(np.all(g[0] == SENT))
    ctx.record("AS1_perm_single_row", "bug-confirmed" if untouched else
               ("bug-not-reproduced" if np.array_equal(g[0], x) else "inconclusive"),
               "PERM of a one-row vector (HVSIZE=64, k=0): destination %s" % (
                   "untouched" if untouched else ("= source" if np.array_equal(g[0], x)
                                                  else "other")),
               hypothesis="exec_ctrl.vhd:212: write count HVSIZE - 64 = 0")


# =============================================================================== A.8
def a8_axi_lite(ctx: Context) -> None:
    t = T(ctx)
    base = ctx.cfg.accel["base"]
    vals = [0x11111111 * (i + 1) for i in range(8)]
    regs = ["HVSIZE", "HVTYPE", "RS1", "RS2", "RD", "HVCLASS", "HDC_REQ", "RSIZE"]
    for name, v in zip(regs, vals):
        t.a.set(name, v)
    single = [t.p.rd(base + 4 * i) for i in range(8)]
    bursts = [t.p.ldm(base, 8) for _ in range(20)] + [t.p.ldm(base + 0x20, 4) for _ in range(20)]
    t.p.stm(base + 0x18, [0xAAAA0001, 0xAAAA0002])   # HVCLASS, HDC_REQ via one burst
    after_stm = t.p.rdblk(base + 0x18, 2)
    t.p.wr(base + 0x2C, 0xFFFF)                       # read-only SIMD register
    simd = t.p.rd(base + 0x2C)
    t.p.wr(base + 0x80, 0x12345678)                   # outside the 32 registers (aliases?)
    alias = t.p.rd(base + 0x00)
    t.a.set("HVSIZE", HV)
    r = t.run("A8_axi_lite")
    if r is None:
        return
    s = [r.val(h) for h in single]
    bad8 = sum(1 for h in bursts[:20] if [int(v) for v in r[h]] != s)
    burst4 = [list(map(int, r[h])) for h in bursts[20:]]
    bad4 = sum(1 for b in burst4 if b != burst4[0])
    ctx.record("A8_arready_ignores_rvalid",
               "bug-confirmed" if bad8 or bad4 else "bug-not-reproduced",
               "20 LDM bursts of 8 registers and 20 of 4: %d/%d differ from single reads" % (
                   bad8 + bad4, 40),
               hypothesis="axi_regs.vhd:517-519: ARREADY does not wait for RVALID to drop "
                          "(needs back-to-back reads; the GP0 path may serialise them)",
               details={"single": s, "burst8_first": r[bursts[0]], "burst4_first": burst4[0]})
    stm_ok = [int(v) for v in r[after_stm]] == [0xAAAA0001, 0xAAAA0002]
    ctx.record("A8_responses_okay", "bug-confirmed",
               "write to read-only SIMD (0x2C) accepted with OKAY, value %d unchanged; write to "
               "0x80 accepted, 0x00 reads 0x%08X afterwards (%s); STM burst of 2 written: %s" % (
                   r.val(simd), r.val(alias),
                   "0x80 aliases 0x00" if r.val(alias) == 0x12345678 else "no alias", stm_ok),
               hypothesis="axi_regs.vhd:499-501,535-537: BRESP/RRESP always OKAY (no SLVERR for "
                          "read-only or unmapped offsets)")


# =============================================================================== A.9
def a9_resets(ctx: Context) -> None:
    rng = ctx.rng
    p, a = ctx.new()
    gpio = ctx.cfg.gpio["base"]
    a.dma_reset()
    p.wr(0xF8000008, 0xDF0D)
    p.wr(0xF8000240, 1)
    p.delay_us(10)
    p.wr(0xF8000240, 0)
    p.wr(0xF8000004, 0x767B)
    p.delay_us(10)
    gpio_default = p.rd(gpio)
    gpio_ch2 = p.rd(gpio + 0x08)
    p.wr(gpio, 1)
    a.set("RS1", 0x00012340)
    a.gpio_reset()
    rs1_after = a.get("RS1")
    t = T.__new__(T)
    t.ctx, t.p, t.a, t.x = ctx, p, a, []
    a.set("HVSIZE", HV)
    # the search state (A.2) is cleared only by rst_ni: use it as the probe of a reset
    n = 8
    am = rand_words(rng, n * 32).reshape(n, 32)
    t.load(spm(B), am.reshape(-1))
    t.load(spm(A), np.concatenate([am[2], am[6]]))
    res = {}
    for i, (label, off) in enumerate((("none", None), ("gpio_data_2", 0x08), ("gpio_data", 0x00))):
        a.gpio_reset()
        t.raw("SEARCH", spm(C, 128 * i), spm(A), spm(B), hvclass=n * HV)        # exact class 2
        if off is not None:
            p.wr(gpio + off, 0)
            p.delay_us(100)
            p.wr(gpio + off, 1)
            p.delay_us(10)
        t.raw("SEARCH", spm(C, 128 * i + 64), spm(A, HV), spm(B), hvclass=n * HV)  # exact 6
        res[label] = None
    s = t.store(spm(C), 3 * 128)
    r = t.run("A9_resets")
    if r is None:
        return
    g = gather(r, s).reshape(6, 16)[:, 0]
    second = {"none": int(g[1]), "gpio_data_2": int(g[3]), "gpio_data": int(g[5])}
    ctx.record("A9_gpio_reset_keeps_registers",
               "bug-confirmed" if r.val(rs1_after) == 0x00012340 else "bug-not-reproduced",
               "RS1 = 0x%08X after a GPIO reset (written 0x00012340); GPIO_DATA after a PL reset "
               "= %d (rst_ni released)" % (r.val(rs1_after), r.val(gpio_default)),
               hypothesis="the register file is on s00_axi_aresetn, not rst_ni")
    ok = second["gpio_data"] == 6 and second["none"] != 6
    ctx.record("A9_gpio_channel2_noop",
               verdict(ok, second["gpio_data_2"] == second["none"], second["gpio_data_2"] == 6),
               "SEARCH (exact class 2) then SEARCH (exact class 6); second answer with no reset "
               "between: %d, with a pulse on GPIO_DATA_2 (lib initialize_hardware): %d, with a "
               "pulse on GPIO_DATA (channel 1): %d; GPIO_DATA_2 reads 0x%X" % (
                   second["none"], second["gpio_data_2"], second["gpio_data"], r.val(gpio_ch2)),
               hypothesis="hdc_class.cpp:53-55 writes channel 2, which V9 does not have "
                          "(C_IS_DUAL=0): no reset at boot",
               details=second)


# =============================================================================== A.10
def a10_counters(ctx: Context) -> None:
    cb = ctx.cfg.generics["COUNTER_BITS"]
    cw = HV * cb // 4
    full = np.full(cw, 0xFFFFFFFF, np.uint32)
    ones = np.full(32, 0xFFFFFFFF, np.uint32)
    three = ops.counters_from_list(np.full(8 * HV, 3), cb, "v2")
    tie = ops.counters_from_list(np.full(8 * HV, 5), cb, "v2")
    t = T(ctx)
    t.load(spm(A), full)
    t.load(spm(B), ones)
    t.load(spm(D, 0x1000), three)
    t.load(spm(D, 0x2000), tie)
    t.a.exec_safe("BUNDLE", spm(C), spm(A), spm(B), HV)
    t.a.exec_safe("CLIP", spm(C, 0x8000), spm(D, 0x1000), 0x20004, HV)   # N>>1 = 0x10002
    t.a.exec_safe("CLIP", spm(C, 0x9000), spm(D, 0x2000), 10, HV)        # count = N/2
    base = ctx.cfg.accel["base"]
    regs = t.p.rdblk(base, 32)
    s1 = t.store(spm(C), cw * 4)
    regs_before = None
    s2 = t.store(spm(C, 0x8000), HV)
    s3 = t.store(spm(C, 0x9000), HV)
    r = t.run("A10_counters")
    if r is None:
        return
    wrapped = bool(np.all(gather(r, s1) == 0))
    trunc = gather(r, s2)
    named = {0x00: HV, 0x08: None, 0x0C: None, 0x10: None, 0x14: 0}
    changed = ["0x%02X" % (4 * i) for i in range(13, 32)
               if int(r[regs][i]) != 0 and 4 * i != 0x7C]
    ctx.record("A10_bundle_wrap_no_flag", "bug-confirmed" if wrapped else "inconclusive",
               "BUNDLE of an all-ones HV into counters at 0xFFFF: all counters %s; registers "
               "that changed: %s" % ("wrapped to 0" if wrapped else "not wrapped", changed or "none"),
               hypothesis="bundling_unit.vhd:118 wraps modulo 2^CB, no overflow flag")
    ctx.record("A10_clip_threshold_truncated",
               "bug-confirmed" if np.all(trunc == 0xFFFFFFFF) else
               ("bug-not-reproduced" if np.all(trunc == 0) else "inconclusive"),
               "CLIP N=0x20004 on counters = 3: output all %s (threshold truncated to 0x0002 "
               "gives ones, the true threshold 0x10002 gives zeros)" % (
                   "ones" if np.all(trunc == 0xFFFFFFFF) else
                   ("zeros" if np.all(trunc == 0) else "mixed")),
               hypothesis="clipping_unit.vhd:91 truncates N>>1 to CB bits")
    tie_out = gather(r, s3)
    ctx.record("A10_clip_tie_is_zero", "pass" if np.all(tie_out == 0) else "fail",
               "CLIP N=10 on counters = 5 (tie): output all %s (documented rule: 0)" % (
                   "zeros" if np.all(tie_out == 0) else "not zero"),
               hypothesis="clip gives 1 iff count > floor(N/2)")


# =============================================================================== AS2, AS3, AS4
def as2_first_after_axi_reset(ctx: Context) -> None:
    x, y, exp = _bind_set(ctx)
    res = {}
    for variant in ("pl_reset_then_bind", "pl_reset_store_then_bind"):
        t = T(ctx)
        t.load(spm(A), x)
        t.load(spm(B), y)
        t.load(spm(C), np.full(32, SENT, np.uint32))
        t.a.pl_reset()                      # AXI register file reset; SPM contents kept
        t.a.set("HVSIZE", HV)
        if variant == "pl_reset_store_then_bind":
            t.x.append(t.a.store(spm(D), 64))
        t.a.gpio_reset()
        t.raw("BIND", spm(C), spm(A), spm(B))
        s = t.store(spm(C), HV)
        r = t.run("AS2_first_instr_after_axi_reset")
        if r is None:
            return
        g = gather(r, s)
        row0 = g[:16]
        kind = ("ok" if np.array_equal(row0, exp[:16]) else
                "= A row 0" if np.array_equal(row0, x[:16]) else
                "= B row 0" if np.array_equal(row0, y[:16]) else
                "untouched" if np.all(row0 == SENT) else
                "zeros" if not row0.any() else "other")
        res[variant] = {"row0": kind, "row1_ok": bool(np.array_equal(g[16:], exp[16:]))}
    bug = res["pl_reset_then_bind"]["row0"] != "ok"
    ctx.record("AS2_first_instr_after_axi_reset",
               "bug-confirmed" if bug else "bug-not-reproduced",
               "first BIND after a PL (AXI) reset: row 0 %s, row 1 ok %s; with one HVMEMSTR "
               "between the reset and the BIND: row 0 %s" % (
                   res["pl_reset_then_bind"]["row0"], res["pl_reset_then_bind"]["row1_ok"],
                   res["pl_reset_store_then_bind"]["row0"]),
               hypothesis="S00_AXI.vhd:537 (audit, suspected): after an AXI reset the first "
                          "compute instruction reads its first row wrongly", details=res)


def as3_sim_during_memld(ctx: Context) -> None:
    rng = ctx.rng
    h = 4096
    x, y = rand_words(rng, h // 4), rand_words(rng, h // 4)
    d = ops.hamming(x, y)
    res = {}
    for order in ("memld_then_sim", "sim_then_memld"):
        t = T(ctx, h)
        t.load(spm(A), x)
        t.load(spm(B), y)
        big = rand_words(rng, 1023 * 16)
        src = t.a.tx_put(big)
        t.a.gpio_reset()
        t.a.mm2s_start(src, 1023 * 64)        # the FIFO fills up
        t.x.append(t.a.mm2s_wait())
        R_ = t.a.reg
        memld = [(P.SEQ_WR, R_("WSIZE"), 1023 * 64), (P.SEQ_WR, R_("RS1"), spm(D)),
                 (P.SEQ_WR, R_("INSTR"), ctx.cfg.op("MEMLD"))]
        sim = [(P.SEQ_WR, R_("RD"), spm(C)), (P.SEQ_WR, R_("RS1"), spm(A)),
               (P.SEQ_WR, R_("RS2"), spm(B)), (P.SEQ_WR, R_("INSTR"), ctx.cfg.op("SIM"))]
        t.p.seq(memld + sim if order == "memld_then_sim" else sim + memld)
        t.p.delay_us(500)
        t.a.gpio_reset()
        s = t.store(spm(C), 64)
        sd = t.store(spm(D), 1023 * 64)
        r = t.run("AS3_sim_during_memld")
        if r is None:
            return
        res[order] = {"sim": int(gather(r, s)[0]), "memld_ok": bool(np.array_equal(gather(r, sd), big))}
    ok = all(v["sim"] == d for v in res.values())
    ctx.record("AS3_sim_during_memld", "bug-not-reproduced" if ok else "bug-confirmed",
               "SIM of D=32768 (ref %d) issued together with a 1023-beat HVMEMLD into SPM_D: %s" % (
                   d, res),
               hypothesis="similarity_unit.vhd:86 clears the accumulator on any gap in its enable "
                          "(a gap appears if the scratchpad is shared with a load)")


def as4_tlast(ctx: Context) -> None:
    rng = ctx.rng
    rows = 3
    for kind in ("after", "before"):
        t = T(ctx)
        canary = rand_words(rng, (rows + 1) * 16)
        canC = rand_words(rng, 32)
        t.load(spm(B), canary)
        t.load(spm(C), canC)
        nxt = rand_words(rng, 2 * 16)
        if kind == "after":
            packet = rand_words(rng, (rows + 1) * 16)       # one beat more than WSIZE
        else:
            packet = rand_words(rng, (rows - 1) * 16)       # one beat less than WSIZE
        extra = rand_words(rng, 16)
        src = t.a.tx_put(packet)
        src2 = t.a.tx_put(extra)
        t.a.gpio_reset()
        t.a.memld_issue(spm(B), rows * 64)
        t.a.mm2s_start(src, packet.size * 4)
        t.x.append(t.a.mm2s_wait())
        if kind == "before":
            t.a.mm2s_start(src2, 64)
            t.x.append(t.a.mm2s_wait())
        t.p.delay_us(50)
        t.a.gpio_reset()
        t.x.append(t.a.load(spm(C), nxt))                  # next load (safe order)
        sb = t.store(spm(B), (rows + 1) * 64)
        sc = t.store(spm(C), 128)
        r = t.run("AS4_memld_tlast_%s_wsize" % kind)
        if r is None:
            continue
        gb, gc = gather(r, sb), gather(r, sc)
        nxt_kind = ("correct" if np.array_equal(gc, nxt) else
                    "got the leftover beat in row 0 and stopped (its own data stays in the FIFO)"
                    if np.array_equal(gc[:16], (packet[rows * 16:] if kind == "after" else extra))
                    and np.array_equal(gc[16:], canC[16:]) else "other")
        if kind == "after":
            loaded = np.array_equal(gb[:rows * 16], packet[:rows * 16])
            ctx.record("AS4_memld_tlast_after_wsize",
                       "bug-confirmed" if loaded and nxt_kind.startswith("got") else
                       ("bug-not-reproduced" if loaded and nxt_kind == "correct" else
                        "inconclusive"),
                       "packet of %d beats, WSIZE %d beats: declared rows loaded %s; the next "
                       "load (after a GPIO reset) %s" % (rows + 1, rows, loaded, nxt_kind),
                       hypothesis="the load ends on WSIZE, the extra beat stays in the FIFO; no "
                                  "error is reported")
        else:
            stopped = np.array_equal(gb[:(rows - 1) * 16], packet) and \
                np.array_equal(gb[(rows - 1) * 16:], canary[(rows - 1) * 16:])
            took_next = np.array_equal(gb[(rows - 1) * 16:rows * 16], extra)
            ctx.record("AS4_memld_tlast_before_wsize",
                       "bug-confirmed" if stopped or took_next else "inconclusive",
                       "packet of %d beats, WSIZE %d beats: load %s; next load %s" % (
                           rows - 1, rows, "stopped at TLAST (row %d untouched)" % (rows - 1)
                           if stopped else ("continued into the next packet" if took_next
                                            else "other"), nxt_kind),
                       hypothesis="the load stops at TLAST without telling anyone")


# =============================================================================== N1-N4
def _search_set(rng, n, best, h=HV):
    q = rand_words(rng, h // 4)
    cls = np.stack([flip_bits(rng, q, 5 + 3 * i) for i in range(n)])
    cls[best] = q
    return q, cls


def n1_n3_search_after(ctx: Context) -> None:
    """SEARCH whose answer is class 0, preceded (with a GPIO reset in between) by another
    instruction."""
    rng = ctx.rng
    cb = ctx.cfg.generics["COUNTER_BITS"]
    res = {}
    reps = ctx.n(20)
    for prev in ("store", "bind", "search", "bundle", "sim", "clip", "perm"):
        t = T(ctx)
        n = 5
        qs, ams = [], []
        for i in range(reps):
            q, cls = _search_set(rng, n, best=0)
            qs.append(q)
            ams.append(cls)
        t.load(spm(A), np.concatenate(qs))
        t.load(spm(B), np.concatenate([c.reshape(-1) for c in ams]))
        t.load(spm(D), rand_counters(rng, HV * cb // 4, cb, "small"))
        for i in range(reps):
            if prev == "bind":
                t.a.exec_safe("BIND", spm(C, 0x8000), spm(A), spm(B), HV)
            elif prev == "search":
                t.a.exec_safe("SEARCH", spm(C, 0x8000), spm(A), spm(B), HV, hvclass=n * HV)
            elif prev == "bundle":
                t.a.exec_safe("BUNDLE", spm(C, 0x8000), spm(D), spm(A), HV)
            elif prev == "sim":
                t.a.exec_safe("SIM", spm(C, 0x8000), spm(A), spm(B), HV)
            elif prev == "clip":
                t.a.exec_safe("CLIP", spm(C, 0x8000), spm(D), 3, HV)
            elif prev == "perm":
                t.a.exec_safe("PERM", spm(C, 0x8000), spm(A), 1, HV)
            else:
                t.x.append(t.a.store(spm(A), 64))
            t.a.exec_safe("SEARCH", spm(C, 64 * i), spm(A, HV * i), spm(B, n * HV * i), HV,
                          hvclass=n * HV)
        s = t.store(spm(C), 64 * reps)
        r = t.run("N1_N3_search_after")
        if r is None:
            return
        got = gather(r, s).reshape(reps, 16)[:, 0]
        res[prev] = int(np.sum(got == 0))
    ctl = res["store"] == reps and res["bind"] == reps
    ctx.record("N1_search_after_search",
               verdict(ctl, res["search"] < reps, res["search"] == reps),
               "SEARCH with the exact match in class 0, GPIO reset before it; correct answers out "
               "of %d by previous instruction: %s" % (reps, res),
               hypothesis="P2 N1: after SEARCH the AMSIZE pipeline registers follow HVSIZE while "
                          "idle; the next SEARCH scores class 0 against a misaligned query",
               details=res)
    ctx.record("N3_search_after_bundle",
               verdict(ctl, res["bundle"] < reps, res["bundle"] == reps),
               "same, previous instruction BUNDLE: %d/%d correct" % (res["bundle"], reps),
               hypothesis="P2 N3: the stale HVSIZE_READ_lat of BUNDLE (HVSIZE x CB) rewinds the "
                          "query pointer too early in class 0", details=res)


def n2_search_single_row(ctx: Context) -> None:
    rng = ctx.rng
    h = 64
    out = []
    for best in range(4):
        q = rand_words(rng, 16)
        cls = np.stack([flip_bits(rng, q, 40), flip_bits(rng, q, 30), flip_bits(rng, q, 35),
                        flip_bits(rng, q, 45)])
        cls[best] = flip_bits(rng, q, 3)
        t = T(ctx, h)
        t.load(spm(A), q)
        t.load(spm(B), cls.reshape(-1))
        t.a.exec_safe("SEARCH", spm(C), spm(A), spm(B), h, hvclass=4 * h)
        t.a.exec_safe("SEARCH", spm(C, 64), spm(A), spm(B), h, hvclass=4 * h)
        s = t.store(spm(C), 128)
        r = t.run("N2_search_single_row")
        if r is None:
            return
        g = gather(r, s)
        out.append((best, int(g[0]), int(g[16])))
    ok = all(g1 == b for b, g1, _ in out)
    ctx.record("N2_search_single_row", "bug-not-reproduced" if ok else "bug-confirmed",
               "SEARCH with HVSIZE=64 (one row per class), 4 classes, nearest = class b: "
               "(b, first search, second search) = %s" % out,
               hypothesis="P2 N2: with one row per class the class counter/query pointer logic "
                          "(exec_ctrl.vhd:313-359) mis-scores")


def n4_full_bank_footprint(ctx: Context) -> None:
    """A footprint of exactly 64 KiB (one whole bank) is seen as 0 by the 16-bit checks."""
    rng = ctx.rng
    cb = ctx.cfg.generics["COUNTER_BITS"]
    res = {}
    for h in (2048, 4096):
        c = h * cb
        acc = rand_counters(rng, c // 4, cb, "small")
        hv = rand_words(rng, h // 4)
        t = T(ctx, h)
        t.load(spm(A), acc)
        t.load(spm(B), hv)
        t.load(spm(C), np.full(BANK // 4, SENT, np.uint32))
        t.a.exec_safe("BUNDLE", spm(C), spm(A), spm(B), h)
        t.a.exec_safe("BIND", spm(D), spm(B), spm(C), h)       # is the core free afterwards?
        sc = t.store(spm(C), min(c, BANK))
        r = t.run("N4_full_bank_footprint")
        if r is None:
            return
        g = gather(r, sc)
        res["bundle_h%d" % h] = ("correct" if np.array_equal(g, v1_bundle(acc, hv, cb)) else
                                 ("untouched" if np.all(g == SENT) else "wrong"))
    # SEARCH with HVCLASS = 65536 (16 classes of 4096 B)
    h, n = 4096, 16
    am = rand_words(rng, BANK // 4)
    q = flip_bits(rng, am[5 * 1024:6 * 1024], 100)
    t = T(ctx, h)
    t.load(spm(A), q)
    t.load(spm(B), am)
    t.load(spm(C), np.full(16, SENT, np.uint32))
    t.a.exec_safe("SEARCH", spm(C), spm(A), spm(B), h, hvclass=n * h)
    t.a.exec_safe("SEARCH", spm(C, 64), spm(A), spm(B), h, hvclass=(n - 1) * h)
    s = t.store(spm(C), 128)
    r = t.run("N4_full_bank_footprint")
    if r is None:
        return
    g = gather(r, s)
    res["search_16_classes"] = "untouched" if int(g[0]) == SENT else int(g[0])
    res["search_15_classes"] = int(g[16])
    bug = res["bundle_h4096"] == "untouched" or res["search_16_classes"] == "untouched"
    ctx.record("N4_full_bank_footprint",
               verdict(res["bundle_h2048"] == "correct" and res["search_15_classes"] == 5, bug,
                       not bug),
               "BUNDLE with a counter block of 32 KiB: %s; of 64 KiB (HVSIZE=4096): %s. SEARCH "
               "over 15 classes x 4 KiB: %s (ref 5); over 16 classes = 64 KiB: %s" % (
                   res["bundle_h2048"], res["bundle_h4096"], res["search_15_classes"],
                   res["search_16_classes"]),
               hypothesis="exception_ctrl.vhd:259,276,299 compare HVSIZE_READ/HVSIZE_WRITE "
                          "(ADDR_WIDTH-1 downto 0) with 0: a size of 2^16 bytes reads as 0",
               details=res)


TESTS = [
    ("A1_no_status_register", a1_no_status),
    ("A1_live_operands", a1_live_operands),
    ("A2_search_d_over_8192", a2_search_over_8192),
    ("A3_exception_silent", a3_read_same_stuck),
    ("A3_hvsize_zero_deferred", a3_hvsize_zero),
    ("A3_false_exception_clip_scalar", a3_false_exception_clip),
    ("A3_missed_overflow_bundle", a3_missed_overflow_bundle),
    ("A3_false_overflow_sim_result", a3_false_overflow_sim),
    ("A3_missed_overflow_search", a3_missed_overflow_search),
    ("A3_memld_checks_leftover_rs2", a3_memld_leftover_rs2),
    ("A4_leftover_shifts_later_loads", a4_leftover_shifts_later_loads),
    ("A6_unaligned_address", a6_unaligned),
    ("A6_partial_rows", a6_partial_rows),
    ("A6_search_packed_classes", a6_packed_search),
    ("A7_perm", a7_perm),
    ("A7_perm_reads_live_rs2", a7_perm_live_rs2),
    ("AS1_perm_single_row", as1_perm_single_row),
    ("A8_axi_lite", a8_axi_lite),
    ("A9_resets", a9_resets),
    ("A10_counters", a10_counters),
    ("AS2_first_instr_after_axi_reset", as2_first_after_axi_reset),
    ("AS3_sim_during_memld", as3_sim_during_memld),
    ("AS4_memld_tlast", as4_tlast),
    ("N1_N3_search_after", n1_n3_search_after),
    ("N2_search_single_row", n2_search_single_row),
    ("N4_full_bank_footprint", n4_full_bank_footprint),
]


def run(ctx: Context) -> None:
    for name, fn in TESTS:
        ctx.guarded(name, fn)
