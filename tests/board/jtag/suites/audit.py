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
                     rand_words, ref_bundle, ref_clip, xfers_ok)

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

    def plain(self, op: str, rd: int, rs1: int, rs2: int, hvsize: int = HV, hvclass: int = 0,
              settle: Optional[int] = None) -> None:
        """GPIO reset, then the instruction, without the guards of the protocol."""
        self.a.gpio_reset()
        self.raw(op, rd, rs1, rs2, settle=settle, hvsize=hvsize, hvclass=hvclass)

    def raw(self, op: str, rd: int, rs1: int, rs2: int, settle: Optional[int] = None,
            hvsize: int = HV, hvclass: int = 0) -> None:
        """Issue without a reset before (HVSIZE/HVCLASS as given)."""
        self.a.set("HVSIZE", hvsize)
        if hvclass:
            # hvclass is the class block in bytes (v1); the v2 driver turns it into a count
            self.a.set("HVCLASS", self.a.hvclass_value(hvsize, hvclass))
        self.a.issue(op, rd, rs1, rs2)
        self.p.delay_us(settle if settle is not None else self.a.settle_us(op, hvsize, hvclass))


def verdict(control_ok: bool, signature: bool, correct: bool) -> str:
    """inconclusive only when the control fails; the defect's signature gives bug-confirmed,
    the reference result gives bug-not-reproduced, anything else is a failure."""
    if not control_ok:
        return "inconclusive"
    if signature:
        return "bug-confirmed"
    if correct:
        return "bug-not-reproduced"
    return "fail"


# =============================================================================== A.1
def a1_no_status(ctx: Context) -> None:
    """No register tells busy/done/error. A long BUNDLE (512 counter rows, 5.3-6.7 us) is
    started, 8 registers are read back to back (about 2.4 us), then a probe BIND is written:
    if the probe is lost, the BUNDLE was still running during all 8 reads. Four trials cover
    the 32 registers."""
    h = 2048
    cb = ctx.cfg.generics["COUNTER_BITS"]
    base = ctx.cfg.accel["base"]
    t = T(ctx, h)
    t.load(spm(A), rand_counters(ctx.rng, h * cb // 4, cb, "small"))
    t.load(spm(B), rand_words(ctx.rng, h // 4))
    px, py = rand_words(ctx.rng, 16), rand_words(ctx.rng, 16)
    t.load(spm(C, 0xF000), px)
    t.load(spm(B, 0xF000), py)
    t.load(spm(D, 0x8000), np.full(4 * 16, SENT, np.uint32))
    R = t.a.reg
    groups = [list(range(i, min(i + 8, 32))) for i in range(0, 32, 8)]
    soff = t.a.status_offset()
    if soff is not None and soff // 4 < 32:          # read STATUS in every group too
        groups = [g + [soff // 4] if soff // 4 not in g else g for g in groups]
    trials = []
    for j, regs in enumerate(groups):
        t.a.gpio_reset()
        t.a.set("HVSIZE", h)
        seq = [(P.SEQ_WR, R("RD"), spm(C)), (P.SEQ_WR, R("RS1"), spm(A)),
               (P.SEQ_WR, R("RS2"), spm(B)), (P.SEQ_WR, R("INSTR"), ctx.cfg.op("BUNDLE")),
               (P.SEQ_TS, 0, 0)]
        seq += [(P.SEQ_RD, base + 4 * i, 0) for i in regs]
        seq += [(P.SEQ_TS, 0, 0), (P.SEQ_WR, R("RD"), spm(D, 0x8000 + 64 * j)),
                (P.SEQ_WR, R("RS1"), spm(C, 0xF000)), (P.SEQ_WR, R("RS2"), spm(B, 0xF000)),
                (P.SEQ_WR, R("HVSIZE"), 64), (P.SEQ_WR, R("INSTR"), ctx.cfg.op("BIND"))]
        hs = t.p.seq(seq)
        t.p.delay_us(400)
        idle = t.p.rdblk(base, 32)
        trials.append((regs, hs, idle))
    probes = t.store(spm(D, 0x8000), 4 * 64)
    r = t.run("A1_no_status_register")
    if r is None:
        return
    hz = ctx.board.timer_hz
    written = {0x00, 0x08, 0x0C, 0x10, 0x14}     # HVSIZE, RS1, RS2, RD, INSTR
    changed, lost, window = [], [], []
    pr = gather(r, probes).reshape(4, 16)
    for j, (regs, hs, idle) in enumerate(trials):
        v = r[hs]
        busy_vals = v[1:1 + len(regs)]
        window.append((int(v[1 + len(regs)]) - int(v[0])) / hz * 1e6)
        lost.append(bool(np.all(pr[j] == SENT)))
        for k, i in enumerate(regs):
            if 4 * i in written:
                continue
            if int(busy_vals[k]) != int(r[idle][i]):
                changed.append("0x%02X" % (4 * i))
    during = all(lost)
    perf = [int(v) for v in r[trials[-1][2]][13:19]]
    if soff is not None and soff // 4 < 32:
        # a build with STATUS: busy in every read during the instruction, never at rest
        i = soff // 4
        busy_now = [bool(t.a.decode_status_value(int(r[hs][1 + regs.index(i)])).get("busy"))
                    for regs, hs, _ in trials]
        busy_idle = [bool(t.a.decode_status_value(int(r[idle][i])).get("busy"))
                     for _, _, idle in trials]
        good = all(busy_now) and not any(busy_idle)
        how = "STATUS busy during the BUNDLE %s, at rest %s" % (busy_now, busy_idle)
    else:
        good = bool(changed)
        how = "registers whose value differs from the idle value: %s" % (changed or "none")
    if not during:
        verdict = "inconclusive"
    elif not changed:
        verdict = "bug-confirmed"
    elif good:
        verdict = "bug-not-reproduced"
    else:
        verdict = "fail"            # something changes, but not a coherent busy indication
    ctx.record("A1_no_status_register", verdict,
               "the 32 registers read in 4 groups of 8 within %.1f-%.1f us of a BUNDLE of 512 "
               "counter rows; probe BIND after each group lost: %s (%s); %s; performance "
               "counters 0x34-0x48: %s" % (
                   min(window), max(window), lost,
                   "every read happened while the BUNDLE ran" if during else
                   "some reads came after the BUNDLE: no conclusion", how, perf),
               hypothesis="axi_regs.vhd:546-585: no status register; done/busy not wired in V9")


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
        exp = ref_bundle(acc, hv, cb, ctx.cfg.layout)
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
    ctx.record("A1_live_operands",
               verdict(True, split, im["correct_in_c"] == im["rows"] and
                       im["d_sentinel_rows"] == im["rows"]),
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
    st = t.a.status_read()                               # v2: STATUS.error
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
    if st is not None:
        visible = bool(t.a.decode_status(r, st).get("error"))
        how = "STATUS.error = %d" % visible
    else:
        visible = bool(regs_changed)
        how = "registers that changed after the exception: %s" % (regs_changed or "none")
    # signature: refused and invisible; correct: refused and the error is visible
    ctx.record("A3_exception_silent",
               verdict(after_reset_ok, illegal_untouched and not visible,
                       illegal_untouched and visible),
               "BIND with both sources in SPM_A: destination untouched %s; %s" % (
                   illegal_untouched, how),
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
               verdict(after_reset_ok, both, w0 == "distance" and rest == "sentinel"),
               "after the refused BIND, a legal SIM written without reset (RD=SPM_C+128): word 0 "
               "of RD = %s, words 1..31 = %s%s" % (
                   w0, rest, " -> as soon as RD/RS1/RS2 became legal the refused BIND ran with "
                   "the SIM's operands, then the SIM ran too" if both else ""),
               hypothesis="exception_ctrl.vhd:139,219: busy stays latched in hdc_init and the "
                          "checks re-run every cycle on the live registers; the FU enable armed "
                          "by the refused pulse is cleared only when busy drops "
                          "(pipeline_ctrl.vhd:245-252), so when the checks pass the core "
                          "enters hdc_exec and runs the refused instruction")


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
               verdict(True, res["reset_after"] == "untouched" and deferred,
                       res["reset_after"] == "untouched" and
                       res["hvsize_written_later"] == "untouched"),
               "BIND issued with HVSIZE=0: destination %s while waiting; when only HVSIZE=128 is "
               "written afterwards (no new instruction): %s" % (
                   res["reset_after"], res["hvsize_written_later"]),
               hypothesis="exception_ctrl.vhd:149: HVSIZE=0 leaves the FSM in hdc_init with busy "
                          "latched; the check re-runs on the live HVSIZE and the armed FU "
                          "enable stays (pipeline_ctrl.vhd:245-252)")


def a3_false_exception_clip(ctx: Context) -> None:
    """CLIP's scalar N is decoded as an address: N < 64 Ki selects SPM_A."""
    cb = ctx.cfg.generics["COUNTER_BITS"]
    acc = rand_counters(ctx.rng, HV * cb // 4, cb, "small")
    N = 7
    exp = ref_clip(acc, N, cb, ctx.cfg.layout)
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
    exp_wrap = ref_bundle(acc_wrap, hv, cb, ctx.cfg.layout)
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
               "bug-confirmed" if written and wrapped else
               ("bug-not-reproduced" if not written else "fail"),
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
    t.load(spm(C), np.full(16, SENT, np.uint32))
    t.a.exec_safe("SEARCH", spm(C), spm(A), spm(B, off), HV, hvclass=n * HV)
    s = t.store(spm(C), 64)
    r = t.run("A3_missed_overflow_search")
    if r is None:
        return
    row = gather(r, s)
    got = int(row[0])
    refused = bool(np.all(row == SENT))
    ctx.record("A3_missed_overflow_search",
               # a correct build refuses the instruction (SCRATCHPAD_OVERFLOW): RD untouched
               verdict(True, got == 4 and bool(np.all(row[1:] == SENT)), refused),
               "SEARCH of %d classes at offset 0x%X (2 fit in the bank): %s" % (
                   n, off, "refused, RD untouched" if refused else
                   "executed, returned %d (4 = the class read after wrapping to offset 0x%X of "
                   "SPM_B)" % (got, (off + 4 * HV) % BANK)),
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
               verdict(True, c_sig and d_sig,
                       np.array_equal(gc, vc) and np.array_equal(gd, vd)),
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
    flat = gather(r, s)
    g = flat.reshape(3, 32)
    down = np.array_equal(g[0], ops.bind(x[:32], y))
    true = np.array_equal(g[0], ops.bind(x[1:33], y))
    rd_down = np.array_equal(g[1], ops.bind(x[:32], y))
    refused = bool(np.all(flat == SENT))
    # an exact unaligned write at SPM_C + 132: word 32 still the sentinel, words 33..64 the
    # result, words 65..95 still the sentinel
    shifted = np.full(64, SENT, np.uint32)
    shifted[1:33] = ops.bind(x[:32], y)
    rd_exact = bool(np.array_equal(flat[32:], shifted))
    ctx.record("A6_unaligned_address",
               # a correct build refuses the unaligned addresses, or honours them exactly
               verdict(True, down and rd_down, refused or (true and rd_exact)),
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
    exp_clip = ref_clip(acc[:HV * cb // 4], 3, cb, ctx.cfg.layout)
    clip_rows = ["ok" if np.array_equal(clip_out[16 * i:16 * i + 16], exp_clip[16 * i:16 * i + 16])
                 else ("untouched" if np.all(clip_out[16 * i:16 * i + 16] == SENT) else "wrong")
                 for i in range(2)]
    bind_after = gather(r, s3)
    stuck = bool(np.all(bind_after == SENT))
    b_noreset, b_reset = gather(r, s4), gather(r, s5)
    exp_b = ref_bundle(acc[:HV * cb // 4], hv2, cb, ctx.cfg.layout)
    inc = (ops.counters_to_list(b_noreset, 8 * HV, cb, "v2") -
           ops.counters_to_list(acc[:HV * cb // 4], 8 * HV, cb, "v2"))
    plus01 = bool(np.all((inc == 0) | (inc == 1)))    # each counter incremented at most once
    ctx.record("A6_partial_rows_sim",
               verdict(True, sim == d128 and sim != d96, sim == d96 or sim == SENT),
               "SIM with HVSIZE=96: %d (true distance over 96 B: %d, over 2 full rows: %d)" % (
                   sim, d96, d128),
               hypothesis="similarity_unit.vhd:104-111 counts every lane of the last row")
    exp96 = exp_clip[:24]
    clip_refused = clip_rows == ["untouched", "untouched"]
    clip_exact = bool(np.array_equal(clip_out[:24], exp96) and np.all(clip_out[24:] == SENT))
    ctx.record("A6_partial_rows_clip",
               verdict(True, clip_rows == ["ok", "untouched"] and stuck,
                       (clip_refused or clip_exact) and not stuck),
               "CLIP with HVSIZE=96: output rows %s; next legal BIND without reset: %s" % (
                   clip_rows, "lost (CLIP never ends, core busy)" if stuck else "executed"),
               hypothesis="clipping_unit.vhd:128-134 and pipeline_ctrl.vhd:185 wait for whole "
                          "rows")
    ctx.record("A6_partial_rows_bundle_phase",
               verdict(np.array_equal(b_reset, exp_b),
                       plus01 and not np.array_equal(b_noreset, exp_b),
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
    t.load(spm(C), np.full(16, SENT, np.uint32))
    t.a.exec_safe("SEARCH", spm(C), spm(A), spm(B), h, hvclass=n * h)
    s = t.store(spm(C), 64)
    r = t.run("A6_search_packed_classes")
    if r is None:
        return
    row = gather(r, s)
    got = int(row[0])
    rest_ok = bool(np.all(row[1:] == SENT))
    refused = bool(np.all(row == SENT))
    ctx.record("A6_search_packed_classes",
               # a correct build refuses HVSIZE < one row (ILLEGAL_VECTOR_SIZE) or answers 4;
               # the v1 signature is a wrong class index (0..5) written in word 0
               verdict(True, rest_ok and 0 <= got < n and got != 4,
                       refused or (got == 4 and rest_ok)),
               "SEARCH with HVSIZE=32 B (two classes per row), query = class 4: %s" % (
                   "refused, RD untouched" if refused else "returned %d" % got),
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
    s2 = t.store(spm(C, 0x2000), 0x4000)          # wide: a wrong start puts rows elsewhere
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
    rows_src = [next((s_ for s_ in range(R) if np.array_equal(g2[o], xr[s_])), -1)
                for o in written2]
    # signature: R or more rows written, all of them source rows, not at the right place
    sig2 = (not correct2 and len(written2) >= R and -1 not in rows_src)
    ctx.record("BS2_perm_uses_previous_rs2", verdict(ctl, sig2, correct2),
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
    t.a.set("HVSIZE", h)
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
    # source row of each output row; -2 = still the sentinel (never written), -1 = other data
    srcs = [next((s for s in range(R) if np.array_equal(rows[o], xr[s])),
                 -2 if np.all(rows[o] == SENT) else -1) for o in range(R)]
    # signature (seen on V9: 4 rows of 64 never written): not a whole rotation (by 5 or by 9),
    # every row a source row or never written, at most 1/8 of the rows never written
    written = [x_ for x_ in srcs if x_ >= 0]
    sig = (not k5 and not k9 and -1 not in srcs and srcs.count(-2) <= R // 8 and
           len(written) >= R - R // 8)
    ctx.record("A7_perm_reads_live_rs2", verdict(True, sig, k5),
               "PERM issued with k=5, RS2 rewritten to 9 right after: result = rotation by 5 %s, "
               "by 9 %s; source row of each output row (first 12; -2 never written): %s; "
               "rows never written: %d of %d" % (k5, k9, srcs[:12], srcs.count(-2), R),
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
    ctx.record("AS1_perm_single_row", verdict(True, untouched, np.array_equal(g[0], x)),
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
    regmap = ctx.cfg.accel["regs"]
    for name, v in zip(regs, vals):
        if name in regmap:          # v2: HVTYPE and HDC_REQ are reserved (a write is SLVERR)
            t.a.set(name, v)
    single = [t.p.rd(base + 4 * i) for i in range(8)]
    bursts = [t.p.ldm(base, 8) for _ in range(20)] + [t.p.ldm(base + 0x20, 4) for _ in range(20)]
    pair = 0x18 if "HDC_REQ" in regmap else 0x20     # two writable words in a row
    t.p.stm(base + pair, [0xAAAA0001, 0xAAAA0002])   # v1 HVCLASS, HDC_REQ; v2 RSIZE, WSIZE
    after_stm = t.p.rdblk(base + pair, 2)
    t.a.set("HVSIZE", HV)
    r = t.run("A8_axi_lite")
    if r is None:
        return
    s = [r.val(h) for h in single]
    bad8 = sum(1 for h in bursts[:20] if [int(v) for v in r[h]] != s)
    burst4 = [list(map(int, r[h])) for h in bursts[20:]]
    bad4 = sum(1 for b in burst4 if b != burst4[0])
    known = set(s) | {int(v) for v in r[after_stm]}
    vals = {int(v) for h in bursts for v in r[h]}
    ctx.record("A8_arready_ignores_rvalid",
               # signature: bursts differ from single reads only by repeating/shifting register
               # values; any other value is a broken read channel (fail)
               verdict(True, bool(bad8 or bad4) and vals <= known | set(burst4[0]),
                       not (bad8 or bad4)),
               "20 LDM bursts of 8 registers and 20 of 4: %d/%d differ from single reads" % (
                   bad8 + bad4, 40),
               hypothesis="axi_regs.vhd:517-519: ARREADY does not wait for RVALID to drop "
                          "(needs back-to-back reads; the GP0 path may serialise them)",
               details={"single": s, "burst8_first": r[bursts[0]], "burst4_first": burst4[0]})
    stm_ok = [int(v) for v in r[after_stm]] == [0xAAAA0001, 0xAAAA0002]

    def one(kind: str, addr: int):
        """One access alone in a batch, then a read of 0x00 and of the address (if no abort).
        Returns (answer, values read): "abort" only for an external data abort at that address."""
        p, a_ = ctx.new()
        if kind == "w":
            p.wr(addr, 0x12345678)
        else:
            p.rd(addr)
        p.delay_us(20)                    # an asynchronous abort is taken during the delay
        h0 = p.rd(base + 0x00)
        h1 = p.rd(addr) if kind == "w" and addr < base + 0x80 else None
        r2 = ctx.run(p)
        if r2 is None:
            return "hang", {}
        if r2.status == 4:
            exc = r2.mbox[P.MB["EXC_TYPE"]]
            dfar = r2.mbox[P.MB["EXC_DFAR"]]
            dfsr = r2.mbox[P.MB["EXC_DFSR"]] & 0x40F
            external = dfsr in (0x008, 0x406)          # synchronous / asynchronous external
            if exc == 4 and external and (dfar == addr or dfsr == 0x406):
                return "abort", {}
            return "other exception (type %d, DFSR 0x%X)" % (exc, dfsr), {}
        vals = {"0x00": r2.val(h0)}
        if h1 is not None:
            vals["after"] = r2.val(h1)
        return "OKAY", vals

    # control: an address without any slave must give a data abort (checks the error path)
    control, _ = one("r", 0x43C00000)
    accesses = ctx.cfg.accel.get("invalid_accesses",
                                 [["w", "0x2C"], ["w", "0x80"], ["r", "0x80"]])
    answers = []
    for kind, off in accesses:
        off = int(off, 0) if isinstance(off, str) else int(off)
        ans, vals = one(kind, base + off)
        answers.append((kind, off, ans, vals))
    p, a = ctx.new()
    a.set("HVSIZE", HV)                   # 0x80 may alias 0x00: restore a sane HVSIZE
    ctx.run(p)
    okay = [x for x in answers if x[2] == "OKAY"]
    errors = [x for x in answers if x[2] == "abort"]
    ctx.record("A8_responses_okay",
               verdict(control == "abort", len(okay) == len(answers),
                       len(errors) == len(answers)),
               "control (no slave at 0x43C00000): %s; invalid accesses: %s; STM burst of 2 "
               "written: %s" % (
                   control, "; ".join("%s 0x%02X -> %s%s" % (k, o, ans, " %s" % v if v else "")
                                      for k, o, ans, v in answers), stm_ok),
               hypothesis="axi_regs.vhd:499-501,535-537: BRESP/RRESP always OKAY, also for a "
                          "write to a read-only register or an offset outside the map; a "
                          "correct build answers with an error (offsets from "
                          "accel.invalid_accesses), which the executor sees as a data abort",
               details={"control": control, "answers": answers})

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
    ctx.record("A9_gpio_reset_keeps_registers", "info",
               "RS1 = 0x%08X after a GPIO reset (written 0x00012340); GPIO_DATA after a PL reset "
               "= %d (rst_ni released)" % (r.val(rs1_after), r.val(gpio_default)),
               hypothesis="the register file is on s00_axi_aresetn, not rst_ni")
    # info: the GPIO of the block design has one channel, so a write to channel 2 (what the v1
    # library does at boot) can never reset anything, on any build: a library defect (B.C4)
    ctx.record("A9_gpio_channel2_noop", "info",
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
    base = ctx.cfg.accel["base"]
    before = t.p.rdblk(base, 32)
    t.a.exec_safe("BUNDLE", spm(C), spm(A), spm(B), HV)
    after = t.p.rdblk(base, 32)
    st = t.a.status_read()                # v2: STATUS with the sticky OVERFLOW flag
    t.load(spm(C, 0x8000), np.full(32, SENT, np.uint32))
    t.load(spm(C, 0x9000), np.full(32, SENT, np.uint32))
    t.a.exec_safe("CLIP", spm(C, 0x8000), spm(D, 0x1000), 0x20004, HV)   # N>>1 = 0x10002
    t.a.exec_safe("CLIP", spm(C, 0x9000), spm(D, 0x2000), 10, HV)        # count = N/2
    s1 = t.store(spm(C), cw * 4)
    s2 = t.store(spm(C, 0x8000), HV)
    s3 = t.store(spm(C, 0x9000), HV)
    r = t.run("A10_counters")
    if r is None:
        return
    wrapped = bool(np.all(gather(r, s1) == 0))
    trunc = gather(r, s2)
    written = {0x00, 0x08, 0x0C, 0x10, 0x14}       # HVSIZE, RS1, RS2, RD, INSTR
    changed = ["0x%02X" % (4 * i) for i in range(32) if 4 * i not in written and
               int(r[before][i]) != int(r[after][i])]
    if st is not None:                    # a build with STATUS: the flag must be set
        flag = bool(t.a.decode_status(r, st).get("overflow"))
        how = "STATUS.overflow = %d" % flag
        sig, good = wrapped and not flag, wrapped and flag
    else:                                 # v1: no status register; look at every register
        how = "no status register; registers changed by the BUNDLE: %s" % (changed or "none")
        sig, good = wrapped and not changed, False
    ctx.record("A10_bundle_wrap_no_flag", verdict(True, sig, good),
               "BUNDLE of an all-ones HV into counters at 0xFFFF: all counters %s; %s" % (
                   "wrapped to 0" if wrapped else "NOT wrapped", how),
               hypothesis="bundling_unit.vhd:118 wraps modulo 2^CB (that is the spec) but no "
                          "flag tells it; a correct build sets the sticky OVERFLOW bit of STATUS "
                          "(driver hook status_read/decode_status)")
    ctx.record("A10_clip_threshold_truncated",
               verdict(True, bool(np.all(trunc == 0xFFFFFFFF)),
                       bool(np.all(trunc == 0) or np.all(trunc == SENT))),
               "CLIP N=0x20004 on counters = 3: output %s (threshold truncated to 0x0002 "
               "gives all ones, the true threshold 0x10002 all zeros; v2 refuses N >= 2^CB)" % (
                   "all ones" if np.all(trunc == 0xFFFFFFFF) else
                   ("all zeros" if np.all(trunc == 0) else
                    ("refused (sentinel)" if np.all(trunc == SENT) else "mixed"))),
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
    first = res["pl_reset_then_bind"]
    sig = first["row0"] == "zeros" and first["row1_ok"]
    ctl = res["pl_reset_store_then_bind"]["row0"] == "ok"
    ctx.record("AS2_first_instr_after_axi_reset",
               "inconclusive" if not ctl else ("bug-confirmed" if sig else
                                               ("bug-not-reproduced" if first["row0"] == "ok"
                                                and first["row1_ok"] else "fail")),
               "first BIND after a PL (AXI) reset: row 0 %s, row 1 ok %s; with one HVMEMSTR "
               "between the reset and the BIND: row 0 %s" % (
                   res["pl_reset_then_bind"]["row0"], res["pl_reset_then_bind"]["row1_ok"],
                   res["pl_reset_store_then_bind"]["row0"]),
               hypothesis="after an AXI reset r_AXI_HDC_INSTR_replicate = 0 forces the bank "
                          "selects rs1/rs2/rd_to_sc to 0 (S00_AXI.vhd:510,537-545); they are "
                          "registered, so in the first cycle of the first instruction they are "
                          "still 0 and row 0 is read from no bank", details=res)


def as3_sim_during_memld(ctx: Context) -> None:
    """A SIM and an HVMEMLD that share a bank but not its rows (the load goes into SPM_A +
    0x8000, the bank of the SIM's RS1, so the bank select does not move). Controls: the same
    register writes with an empty FIFO (nothing is written in the scratchpad), and each of the
    three writes of the load alone. Five trials, new data each time."""
    rng = ctx.rng
    h = 32768                     # 512 rows: about 5.6 us, certainly longer than the issue
    trials = max(2, ctx.n(5))
    status_build = ctx.new()[1].status_offset() is not None
    variants = ("sim_alone", "sim_then_memld_same_bank", "memld_then_sim_same_bank",
                "no_data_all_writes", "no_data_wsize_only", "no_data_rs1_only",
                "no_data_instr_only", "sim_then_memld_other_bank")
    res = {k: [] for k in variants}
    for _ in range(trials):
        x, y = rand_words(rng, h // 4), rand_words(rng, h // 4)
        d = ops.hamming(x, y)
        for variant in variants:
            t = T(ctx, h)
            t.load(spm(A), x)                     # SIM rs1 = SPM_A + 0 .. 0x7FFF
            t.load(spm(B), y)
            t.load(spm(A, 0x8000), np.full(64 * 16, SENT, np.uint32))
            t.load(spm(D), np.full(64 * 16, SENT, np.uint32))
            t.load(spm(C), np.full(16, SENT, np.uint32))
            pkt = rand_words(rng, 64 * 16)
            R = t.a.reg
            sim = [(P.SEQ_WR, R("RD"), spm(C)), (P.SEQ_WR, R("RS1"), spm(A)),
                   (P.SEQ_WR, R("RS2"), spm(B)), (P.SEQ_WR, R("INSTR"), ctx.cfg.op("SIM"))]
            target = spm(D) if variant.endswith("other_bank") else spm(A, 0x8000)
            w_wsize = (P.SEQ_WR, R("WSIZE"), 64 * 64)
            w_rs1 = (P.SEQ_WR, R("RS1"), target)
            w_instr = (P.SEQ_WR, R("INSTR"), ctx.cfg.op("MEMLD"))
            t.a.gpio_reset()
            t.a.set("HVSIZE", h)
            t.a.set("WSIZE", 0)
            with_data = variant in ("sim_then_memld_same_bank", "memld_then_sim_same_bank",
                                    "sim_then_memld_other_bank")
            if with_data:
                src = t.a.tx_put(pkt)
                t.a.mm2s_start(src, 64 * 64)          # the packet waits in the FIFO
                t.x.append(t.a.mm2s_wait())
            extra = {"sim_alone": [], "no_data_wsize_only": [w_wsize],
                     "no_data_rs1_only": [w_rs1], "no_data_instr_only": [w_instr]}.get(
                         variant, [w_wsize, w_rs1, w_instr])
            if variant == "memld_then_sim_same_bank":
                if status_build:     # one instruction at a time: let the MEMLD end first
                    t.p.seq(extra)
                    t.p.poll(ctx.cfg.accel["base"] + t.a.status_offset(), 1, 0, 1000)
                    t.p.seq(sim)
                else:
                    t.p.seq(extra + sim)
            else:
                t.p.seq(sim + extra)
            t.p.delay_us(300)
            t.a.gpio_reset()
            sc = t.store(spm(C), 64)
            sl = t.store(target, 64 * 64)
            r = t.run("AS3_sim_during_memld")
            if r is None:
                return
            got_load = gather(r, sl)
            loaded = bool(np.array_equal(got_load, pkt))
            untouched = bool(np.all(got_load == SENT))
            # a build with STATUS rejects the MEMLD written while the SIM runs (one instruction
            # at a time): its target stays untouched, which is correct too
            refused_ok = status_build and variant.startswith("sim_then_memld") and untouched
            res[variant].append((int(gather(r, sc)[0]) - d,
                                 (loaded or refused_ok) if with_data else untouched))
    err = {k: [e for e, _ in v] for k, v in res.items()}
    ctl = all(e == 0 for e in err["sim_alone"]) and all(e == 0 for e in
                                                        err["memld_then_sim_same_bank"])
    loads_ok = all(ok for v in res.values() for _, ok in v)
    disturbed = [e != 0 for e in err["sim_then_memld_same_bank"]]
    same_without_write = sum(1 for a_, b_ in zip(err["sim_then_memld_same_bank"],
                                                 err["no_data_all_writes"]) if a_ == b_)
    # contention is shown only if the load disturbs the SIM while the same register writes
    # without any scratchpad write do not; if both disturb it, the register writes explain it
    contention = any(disturbed) and all(e == 0 for e in err["no_data_all_writes"])
    masked = any(e != 0 for e in err["no_data_all_writes"])
    if not ctl:
        as3 = "inconclusive"
    elif not loads_ok:
        as3 = "fail"                # the concurrent load itself went wrong
    elif masked:
        as3 = "inconclusive"        # the register writes alone (A.1) disturb the SIM
    elif contention:
        as3 = "bug-confirmed"
    else:
        as3 = "bug-not-reproduced"
    ctx.record("AS3_sim_during_memld", as3,
               "SIM of 32 KiB, %d trials, error of the distance (SIM minus reference): alone %s; "
               "followed by a 64-row HVMEMLD into the same bank (rows it does not read) %s; "
               "followed by the same register writes with an empty FIFO, i.e. no scratchpad "
               "write, %s (equal in %d of %d trials). %s" % (
                   trials, err["sim_alone"], err["sim_then_memld_same_bank"],
                   err["no_data_all_writes"], same_without_write, trials,
                   "Only the load disturbs the SIM: effect of the shared scratchpad"
                   if contention else
                   "The SIM is not disturbed" if not any(disturbed) else
                   "The register writes alone disturb the SIM too (A.1), so an effect of the "
                   "shared scratchpad cannot be shown either way"),
               hypothesis="a load that writes the scratchpad while a SIM reads it disturbs the "
                          "SIM (similarity_unit.vhd:84-87 clears the accumulator on a gap in "
                          "its enable)", details=err)
    all_zero = all(e == 0 for k in ("sim_then_memld_other_bank", "no_data_all_writes",
                                    "no_data_wsize_only", "no_data_rs1_only",
                                    "no_data_instr_only") for e in err[k])
    sig_a1 = (all(e != 0 for e in err["sim_then_memld_other_bank"]) and
              all(e == 0 for e in err["no_data_wsize_only"]) and
              all(e == 0 for e in err["no_data_rs1_only"]))
    ctx.record("A1_live_rs1_by_memld", verdict(ctl and loads_ok, sig_a1, all_zero),
               "register writes of an HVMEMLD during a SIM, error of the distance per trial: "
               "RS1 into another bank %s; WSIZE + RS1 (same bank) + INSTR %s; only WSIZE %s; "
               "only RS1 in the same bank %s; only INSTR=MEMLD %s" % (
                   err["sim_then_memld_other_bank"], err["no_data_all_writes"],
                   err["no_data_wsize_only"], err["no_data_rs1_only"],
                   err["no_data_instr_only"]),
               hypothesis="a running SIM re-decodes its bank selects every cycle from the live "
                          "registers (S00_AXI.vhd:505-547, exec_ctrl.vhd:284-286); a MEMLD "
                          "pulse blanks the RS2/RD selects for one cycle (S00_AXI.vhd:516)",
               details=err)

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
                       verdict(True, loaded and nxt_kind.startswith("got"),
                               loaded and nxt_kind == "correct"),
                       "packet of %d beats, WSIZE %d beats: declared rows loaded %s; the next "
                       "load (after a GPIO reset) %s" % (rows + 1, rows, loaded, nxt_kind),
                       hypothesis="the load ends on WSIZE, the extra beat stays in the FIFO; no "
                                  "error is reported")
        else:
            stopped = np.array_equal(gb[:(rows - 1) * 16], packet) and \
                np.array_equal(gb[(rows - 1) * 16:], canary[(rows - 1) * 16:])
            took_next = np.array_equal(gb[(rows - 1) * 16:rows * 16], extra)
            ctx.record("AS4_memld_tlast_before_wsize",
                       verdict(True, stopped and nxt_kind.startswith("got"),
                               nxt_kind == "correct"),
                       "packet of %d beats, WSIZE %d beats: load %s; next load %s" % (
                           rows - 1, rows, "stopped at TLAST (row %d untouched)" % (rows - 1)
                           if stopped else ("continued into the next packet" if took_next
                                            else "other"), nxt_kind),
                       hypothesis="the load stops at TLAST without telling anyone")


# =============================================================================== N1-N4
def n1_n3_search_after(ctx: Context) -> None:
    """How wrong is the class-0 distance of a SEARCH preceded, with a GPIO reset in between, by
    another instruction (no protocol guard)?

    Method: class 0 = c0 and class 1 = c0 with s bits flipped (s = D/2); the other classes are
    random (far). The query is c0 with t of those s bits flipped, so the true distances are t
    (class 0) and s - t (class 1): the right answer is 0 for t <= s/2 and 1 above. If the
    hardware adds e to the class-0 distance, the answer turns to 1 as soon as t + e > s - t.
    With t0 the largest t answered 0 and t1 the next t of the grid (answered 1):
    s - 2 t1 < e <= s - 2 t0. Sizes 128-1024 B, 2-26 classes, previous instruction BIND
    (control), SEARCH, BUNDLE, CLIP."""
    rng = ctx.rng
    cb = ctx.cfg.generics["COUNTER_BITS"]
    prevs = ("BIND", "SEARCH", "BUNDLE", "CLIP")
    errors = {}       # (h, n, prev) -> (e_low, e_high) or "unbounded"
    sizes = (128, 192, 256, 512, 1024)
    for h in sizes:
        d = 8 * h
        s = d // 2
        c0 = rand_words(rng, h // 4)
        S = rng.choice(d, size=s, replace=False)
        c1 = c0.copy()
        for i in S:
            c1[i // 32] ^= np.uint32(1 << (int(i) % 32))
        ts = sorted(set(list(range(0, s + 1, max(1, s // 32))) +
                        list(range(s // 2 - 8, s // 2 + 9, 2))))
        queries = []
        for tt in ts:
            q = c0.copy()
            for i in S[:tt]:
                q[i // 32] ^= np.uint32(1 << (int(i) % 32))
            queries.append(q)
        t = T(ctx, h)
        t.load(spm(A), np.concatenate(queries))
        ams, aoff = {}, 0
        for n in (2, 5, 13, 26):
            am = np.concatenate([c0, c1, rand_words(rng, (n - 2) * h // 4)])
            ams[n] = aoff
            t.load(spm(B, aoff), am)
            aoff += n * h
        t.load(spm(D), rand_counters(rng, h * cb // 4, cb, "small"))
        slots, slot = [], 0
        for n in (2, 5, 13, 26):
            for prev in prevs:
                for j, tt in enumerate(ts):
                    q = spm(A, j * h)
                    # the previous instruction writes in SPM_D, the results go to SPM_C
                    if prev == "BIND":
                        t.plain("BIND", spm(D, 0xC000), q, spm(B, ams[n]), hvsize=h)
                    elif prev == "SEARCH":
                        t.plain("SEARCH", spm(D, 0xF000), q, spm(B, ams[n]), hvsize=h,
                                hvclass=n * h)
                    elif prev == "BUNDLE":
                        t.plain("BUNDLE", spm(D, 0x8000), spm(D), q, hvsize=h)
                    else:
                        t.plain("CLIP", spm(D, 0xC000), spm(D), 3, hvsize=h)
                    t.plain("SEARCH", spm(C, 64 * slot), q, spm(B, ams[n]), hvsize=h,
                            hvclass=n * h)
                    slots.append((n, prev, tt, slot))
                    slot += 1
        st = t.store(spm(C), 64 * slot)
        r = t.run("N1_N3_search_after")
        if r is None:
            return
        g = gather(r, st).reshape(slot, 16)[:, 0]
        for n in (2, 5, 13, 26):
            for prev in prevs:
                seq = [(tt, int(g[sl])) for nn, pp, tt, sl in slots if nn == n and pp == prev]
                bad = [(tt, a) for tt, a in seq if a not in (0, 1)]
                answers = [a for _, a in seq]
                if not bad and answers != sorted(answers):
                    bad = [("not monotone", answers)]
                zeros = [tt for tt, a in seq if a == 0]
                if bad:
                    errors[(h, n, prev)] = "answers outside {0,1}: %s" % bad[:3]
                elif not zeros:
                    errors[(h, n, prev)] = ">= %d" % s            # always class 1
                else:
                    t0 = max(zeros)
                    later = [tt for tt in ts if tt > t0]
                    lo = s - 2 * later[0] if later else -10 ** 9
                    errors[(h, n, prev)] = (lo, s - 2 * t0)     # lo < e <= hi

    def ok(e):
        return isinstance(e, tuple) and e[0] < 0 <= e[1]

    ctl_bad = {k: v for k, v in errors.items() if k[2] == "BIND" and not ok(v)}
    rows = {"%d/%d/%s" % k: (v if not isinstance(v, tuple) else
                             ("0" if ok(v) else "%d..%d" % (v[0] + 1, v[1])))
            for k, v in errors.items()}

    def summary(prev):
        parts = []
        for h in sizes:
            vals = [rows["%d/%d/%s" % (h, n, prev)] for n in (2, 5, 13, 26)]
            parts.append("%d B: %s" % (h, "/".join(vals)))
        return "; ".join(parts)

    for test, sel in (("N1_search_after_search", ("SEARCH",)),
                      ("N3_search_after_bundle_clip", ("BUNDLE", "CLIP"))):
        invalid = [k for k, v in errors.items() if k[2] in sel and not isinstance(v, tuple)]
        wrong = [k for k, v in errors.items() if k[2] in sel and isinstance(v, tuple)
                 and not ok(v)]
        if ctl_bad:
            nv = "inconclusive"
        elif invalid:
            nv = "fail"             # answers that no shift of the class-0 distance explains
        else:
            nv = "bug-confirmed" if wrong else "bug-not-reproduced"
        ctx.record(test, nv,
                   "excess of the class-0 distance in bits (2/5/13/26 classes; 0 = exact), HVSIZE "
                   "128-1024 B, after %s: "
                   "%s. Control after BIND: %s" % (
                       "/".join(sel), " | ".join("%s: %s" % (p, summary(p)) for p in sel),
                       "always 0" if not ctl_bad else ctl_bad),
                   hypothesis="r_AXI_HDC_INSTR_replicate (axi_regs.vhd:334) survives rst_ni; "
                              "while idle exec_ctrl.vhd:171-178,269-278 keep setting "
                              "HVSIZE_READ from the last opcode (HVSIZE x CB or HVCLASS); "
                              ":168 copies it to HVSIZE_READ_lat, and with two rows per class "
                              "(AMSIZE_READ_lat = 2 x 64 B) :326-329 rewind the query pointer "
                              "too early in class 0",
                   details={"error_bits": rows}, defect="N1.search_after")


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
        t.load(spm(C), np.full(32, SENT, np.uint32))
        t.a.exec_safe("SEARCH", spm(C), spm(A), spm(B), h, hvclass=4 * h)
        t.a.exec_safe("SEARCH", spm(C, 64), spm(A), spm(B), h, hvclass=4 * h)
        s = t.store(spm(C), 128)
        r = t.run("N2_search_single_row")
        if r is None:
            return
        g = gather(r, s)
        out.append((best, int(g[0]), int(g[16])))
    correct = all(g1 == b and g2 == b for b, g1, g2 in out)
    signature = all(g1 == 0 and g2 == 0 for b, g1, g2 in out)
    ctx.record("N2_search_single_row",
               "bug-not-reproduced" if correct else ("bug-confirmed" if signature else "fail"),
               "SEARCH with HVSIZE=64 (one row per class), 4 classes, nearest = class b: "
               "(b, first search, second search) = %s%s" % (
                   out, "; always 0 (the class index never advances)" if signature else ""),
               hypothesis="with HVSIZE = 64, exec_ctrl.vhd:370-373 reload AMSIZE_READ with "
                          "HVSIZE - 64 = 0, so :315-316 never increment class_index_r")


def n4_full_bank_footprint(ctx: Context) -> None:
    """A footprint of exactly 64 KiB: the 16-bit checks see 0. For each instruction the
    destination is compared with the reference and a BIND without reset shows whether the
    core is free. The v1 signature is complete: destination untouched, and core free after
    BUNDLE but busy after CLIP and SEARCH."""
    rng = ctx.rng
    cb = ctx.cfg.generics["COUNTER_BITS"]
    h = 4096
    x, y = rand_words(rng, 32), rand_words(rng, 32)
    exp_bind = ops.bind(x, y)
    signature = {"BUNDLE": "executed", "CLIP": "lost", "SEARCH": "lost"}   # next instruction
    out = {}
    for op in ("BUNDLE", "CLIP", "SEARCH"):
        t = T(ctx, h)
        if op == "BUNDLE":
            acc = rand_counters(rng, BANK // 4, cb, "small")
            hv = rand_words(rng, h // 4)
            t.load(spm(A), acc)
            t.load(spm(B), hv)
            args, hc = (spm(C), spm(A), spm(B)), 0
            ref = ref_bundle(acc, hv, cb, ctx.cfg.layout)
            nout = BANK
        elif op == "CLIP":
            acc = rand_counters(rng, BANK // 4, cb, "small")
            t.load(spm(B), acc)
            args, hc = (spm(C), spm(B), 3), 0
            ref = ref_clip(acc, 3, cb, ctx.cfg.layout)
            nout = h
        else:
            am = rand_words(rng, BANK // 4)
            q = flip_bits(rng, am[5 * 1024:6 * 1024], 100)
            t.load(spm(B), am)
            t.load(spm(A), q)
            args, hc = (spm(C), spm(A), spm(B)), BANK
            ref = np.full(16, SENT, np.uint32)
            ref[0] = ops.search(q, am.reshape(16, 1024))[0]
            nout = 64
        t.load(spm(C), np.full(BANK // 4, SENT, np.uint32))
        t.load(spm(D), np.full(64, SENT, np.uint32))
        # probe BIND operands in banks the instruction does not use (SPM_A is full for BUNDLE)
        xa = spm(B, 0xF000) if op == "BUNDLE" else spm(A, 0xF000)
        ya = spm(D, 0xC000)
        t.load(xa, x)
        t.load(ya, y)
        t.plain(op, *args, hvsize=h, hvclass=hc)
        t.raw("BIND", spm(D), xa, ya, settle=50)            # no reset: is the core free?
        t.a.gpio_reset()
        t.raw("BIND", spm(D, HV), xa, ya, settle=50)        # after the reset
        sc = t.store(spm(C), nout)
        sd = t.store(spm(D), 2 * HV)
        r = t.run("N4_%s_64k" % op.lower())
        if r is None:
            return
        gc, gd = gather(r, sc), gather(r, sd).reshape(2, 32)
        out[op] = {"destination": "untouched" if np.all(gc == SENT) else
                   ("= reference" if np.array_equal(gc, ref) else "wrong"),
                   "next_without_reset": "executed" if np.array_equal(gd[0], exp_bind) else
                   ("lost" if np.all(gd[0] == SENT) else "other"),
                   "after_reset": "executed" if np.array_equal(gd[1], exp_bind) else "lost"}
    for op, tag in (("BUNDLE", "N4.bundle_64k"), ("CLIP", "N4.clip_64k"),
                    ("SEARCH", "N4.search_64k")):
        o = out[op]
        sig = o["destination"] == "untouched" and o["next_without_reset"] == signature[op]
        good = o["destination"] == "= reference" and o["next_without_reset"] == "executed"
        ctx.record("N4_%s_64k" % op.lower(),
                   verdict(o["after_reset"] == "executed", sig, good),
                   "%s with a footprint of exactly 64 KiB: destination %s; a BIND right after, "
                   "without reset: %s; after a GPIO reset: %s" % (
                       op, o["destination"], o["next_without_reset"], o["after_reset"]),
                   hypothesis={"BUNDLE": "exception_ctrl.vhd:259,276: HVSIZE_READ/HVSIZE_WRITE "
                                         "(15 downto 0) = 0 -> back to hdc_init, nothing done, "
                                         "core free",
                               "CLIP": "exception_ctrl.vhd:299 no read, :313 HVSIZE_WRITE = "
                                       "HVSIZE (exec_ctrl.vhd:214) > 0 keeps hdc_exec: busy "
                                       "until rst_ni",
                               "SEARCH": "exception_ctrl.vhd:455 no read, :477 HVSIZE_WRITE = 4 "
                                         "(exec_ctrl.vhd:207) keeps hdc_exec: busy until "
                                         "rst_ni"}[op],
                   details=o, defect=tag)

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

# test name -> defect id (the configuration says which ids are present on the build)
TAGS = {
    "A1_no_status_register": "A1.status", "A1_live_operands": "A1.live",
    "A1_live_rs1_by_memld": "A1.live", "A2_search_d_over_8192": "A2.d8192",
    "A3_exception_silent": "A3.silent", "A3_exception_then_next_instruction": "N5.deferred_refused",
    "A3_hvsize_zero_deferred": "N5.hvsize_zero", "A3_false_exception_clip_scalar": "A3.clip_scalar",
    "A3_missed_overflow_bundle": "A3.overflow_bundle",
    "A3_false_overflow_sim_result": "A3.overflow_sim",
    "A3_missed_overflow_search": "A3.overflow_search",
    "A3_memld_checks_leftover_rs2": "A3.memld_rs2", "A4_leftover_shifts_later_loads": "A4.shift",
    "A6_unaligned_address": "A6.unaligned", "A6_partial_rows_sim": "A6.sim_partial",
    "A6_partial_rows_clip": "A6.clip_partial", "A6_partial_rows_bundle_phase": "A6.bundle_phase",
    "A6_search_packed_classes": "A6.packed_search", "A7_perm_k_ge_r": "A7.k_ge_r",
    "BS2_perm_uses_previous_rs2": "BS2.prev_rs2", "A7_perm_reads_live_rs2": "A7.live_rs2",
    "AS1_perm_single_row": "AS1.perm_r1", "A8_arready_ignores_rvalid": "A8.arready",
    "A8_responses_okay": "A8.okay", "A10_bundle_wrap_no_flag": "A10.wrap",
    "A10_clip_threshold_truncated": "A10.threshold",
    "AS2_first_instr_after_axi_reset": "AS2.first_after_reset",
    "AS3_sim_during_memld": "AS3.sim_memld_contention",
    "AS4_memld_tlast_after_wsize": "AS4.tlast_after",
    "AS4_memld_tlast_before_wsize": "AS4.tlast_before",
    "N2_search_single_row": "N2.search_one_row",
}


def run(ctx: Context) -> None:
    ctx.tags = TAGS
    for name, fn in TESTS:
        ctx.guarded(name, fn)
