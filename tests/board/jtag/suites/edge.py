# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""(e) Edge explorations: instruction pairs, latencies, large transfers, errors and recovery."""

from __future__ import annotations

import itertools
from typing import Dict, List, Tuple

import numpy as np
from hdcref import ops

from hdcjtag import program as P
from hdcjtag.suite import Context, words_diff

from .common import (A, B, C, D, bulk_load, bulk_store, flip_bits, gather, rand_counters,
                     rand_words, ref_bundle, ref_clip, xfers_ok)

BANK = 0x10000
HV = 128
OPS = ("BIND", "BUNDLE", "CLIP", "PERM", "SIM", "SEARCH")


# =============================================================================== instruction pairs
class Operands:
    """Operand layout shared by the pair tests (HVSIZE = 128 B)."""

    def __init__(self, ctx: Context, reps: int) -> None:
        rng = ctx.rng
        cb = ctx.cfg.generics["COUNTER_BITS"]
        self.cb = cb
        self.simd = ctx.cfg.generics["SIMD"]
        self.layout = ctx.cfg.layout
        self.cw = HV * cb // 4
        self.x = rand_words(rng, reps * 32).reshape(reps, 32)        # SPM_A + 128 i
        self.y = rand_words(rng, reps * 32).reshape(reps, 32)        # SPM_B + 128 i
        self.acc = np.stack([rand_counters(rng, self.cw, cb, "small")
                             for _ in range(reps)])                  # SPM_A + 0x8000 + 2 KiB i
        self.cacc = np.stack([rand_counters(rng, self.cw, cb, "small")
                              for _ in range(reps)])                 # SPM_B + 0x4000 + 2 KiB i
        self.n = 5
        am = []
        for i in range(reps):                                        # SPM_B + 0xC000 + 640 i
            cls = np.stack([flip_bits(rng, self.x[i], 8 + 4 * j) for j in range(self.n)])
            best = 0 if i % 2 == 0 else int(rng.integers(1, self.n))
            cls[best] = self.x[i]
            am.append(cls)
        self.am = np.stack(am)
        self.N = [int(rng.integers(1, 60)) for _ in range(reps)]
        self.k = [1 if i % 2 else 0 for i in range(reps)]

    def load(self, a) -> List:
        xs = bulk_load(a, A * BANK, self.x.reshape(-1))
        xs += bulk_load(a, B * BANK, self.y.reshape(-1))
        xs += bulk_load(a, A * BANK + 0x8000, self.acc.reshape(-1))
        xs += bulk_load(a, B * BANK + 0x4000, self.cacc.reshape(-1))
        xs += bulk_load(a, B * BANK + 0xC000, self.am.reshape(-1))
        return xs

    def issue_args(self, op: str, i: int, rd: int) -> Tuple[int, int, int, int]:
        """(rd, rs1, rs2, hvclass) of instruction ``op`` on case ``i``."""
        if op == "BIND":
            return rd, A * BANK + i * HV, B * BANK + i * HV, 0
        if op == "BUNDLE":
            return rd, A * BANK + 0x8000 + i * 2048, B * BANK + i * HV, 0
        if op == "CLIP":
            return rd, B * BANK + 0x4000 + i * 2048, self.N[i], 0
        if op == "PERM":
            return rd, A * BANK + i * HV, self.k[i], 0
        if op == "SIM":
            return rd, A * BANK + i * HV, B * BANK + i * HV, 0
        return rd, A * BANK + i * HV, B * BANK + 0xC000 + i * self.n * HV, self.n * HV

    def out_bytes(self, op: str) -> int:
        return {"BUNDLE": 2048}.get(op, HV)

    def expected(self, op: str, i: int) -> np.ndarray:
        if op == "BIND":
            return ops.bind(self.x[i], self.y[i])
        if op == "BUNDLE":
            return ref_bundle(self.acc[i], self.y[i], self.cb, self.layout)
        if op == "CLIP":
            return ref_clip(self.cacc[i], self.N[i], self.cb, self.layout)
        if op == "PERM":
            return ops.permute(self.x[i], self.k[i], self.simd)
        if op == "SIM":
            return np.array([ops.hamming(self.x[i], self.y[i])], dtype=np.uint32)
        return np.array([ops.search(self.x[i], self.am[i])[0]], dtype=np.uint32)


def edge_pairs(ctx: Context) -> None:
    """Every ordered pair (op1, op2): op1, then op2 with a GPIO reset in between (the safe
    rule) or with only the settle delay. op2's result is checked."""
    reps = max(2, min(5, ctx.n(5)))     # 6 x reps rows of 2 KiB fit in one bank
    results = {}   # (mode, op1, op2) -> (ok, total)
    for mode in ("reset", "no_reset"):
        for op1 in OPS:
            o = Operands(ctx, reps)
            prog, a = ctx.new()
            a.pl_reset()
            a.set("HVSIZE", HV)
            xs = o.load(a)
            slots = []
            row = 0
            for op2 in OPS:
                for i in range(reps):
                    a.gpio_reset()
                    rd1, rs1, rs2, hc = o.issue_args(op1, (i + 1) % reps, D * BANK + 0x8000)
                    if hc:
                        a.set("HVCLASS", a.hvclass_value(HV, hc))
                    a.issue(op1, rd1, rs1, rs2)
                    prog.delay_us(a.settle_us(op1, HV, hc))
                    if mode == "reset":
                        a.gpio_reset()
                    rd2 = C * BANK + row * 2048
                    rd2, rs1, rs2, hc = o.issue_args(op2, i, rd2)
                    if hc:
                        a.set("HVCLASS", a.hvclass_value(HV, hc))
                    a.issue(op2, rd2, rs1, rs2)
                    prog.delay_us(a.settle_us(op2, HV, hc))
                    slots.append((op2, i, row))
                    row += 1
            st = bulk_store(a, C * BANK, row * 2048)
            r = ctx.run(prog)
            if r is None or not r.ok or xfers_ok(r, xs + st):
                ctx.record("pairs_%s_%s" % (mode, op1), "inconclusive", "batch failed")
                continue
            g = gather(r, st).reshape(row, 512)
            for op2, i, rw in slots:
                e = o.expected(op2, i)
                got = g[rw][:e.size]
                ok = np.array_equal(got, e)
                key = (mode, op1, op2)
                okc, tot = results.get(key, (0, 0))
                results[key] = (okc + int(ok), tot + 1)
    for mode in ("reset", "no_reset"):
        bad = {"%s->%s" % (k[1], k[2]): "%d/%d" % v for k, v in results.items()
               if k[0] == mode and v[0] < v[1]}
        total = sum(v[1] for k, v in results.items() if k[0] == mode)
        good = sum(v[0] for k, v in results.items() if k[0] == mode)
        matrix = {"%s->%s" % (k[1], k[2]): "%d/%d" % v for k, v in results.items()
                  if k[0] == mode}
        known = {"BUNDLE->SEARCH", "CLIP->SEARCH", "SEARCH->SEARCH"}   # N1/N3 (+ A.2)
        if not bad:
            verdict = "bug-not-reproduced"
        elif set(bad) <= known:
            verdict = "bug-confirmed"
        else:
            verdict = "fail"            # a pair the known defects do not explain
        ctx.record("pairs_%s" % mode, verdict,
                   "%d/%d second instructions correct after %s; failing pairs (correct/total): %s"
                   % (good, total, "a GPIO reset" if mode == "reset" else "the settle delay only",
                      bad or "none"),
                   hypothesis="the result of an instruction does not depend on the instruction "
                              "before it" + (" when a GPIO reset separates them" if mode == "reset"
                                             else ""),
                   details={"matrix": matrix}, defect="N1.search_after")


# =============================================================================== latency
def edge_latency(ctx: Context) -> None:
    """Busy time of each instruction, measured with a probe: a BIND issued a time t after the
    instruction is dropped while the instruction is still running."""
    cb = ctx.cfg.generics["COUNTER_BITS"]
    hz = ctx.board.timer_hz
    fclk = ctx.board.fclk0_hz
    rng = ctx.rng
    cases = [("BIND", 128), ("BIND", 2048), ("SIM", 128), ("SIM", 2048), ("PERM", 128),
             ("PERM", 2048), ("BUNDLE", 128), ("BUNDLE", 1024), ("BUNDLE", 2048), ("CLIP", 128),
             ("CLIP", 1024), ("SEARCH", 128), ("SEARCH", 1024)]
    out = {}
    for op, h in cases:
        nclass = 8 if op == "SEARCH" else 0
        x = rand_words(rng, h // 4)
        y = rand_words(rng, h // 4)
        acc = rand_counters(rng, h * cb // 4, cb, "small")
        px, py = rand_words(rng, 16), rand_words(rng, 16)
        expect_probe = ops.bind(px, py)
        prog, a = ctx.new()
        a.pl_reset()
        xs = []
        xs += bulk_load(a, A * BANK, x)
        xs += bulk_load(a, B * BANK, np.tile(y, max(1, nclass)))
        xs += bulk_load(a, B * BANK + 0x8000, acc) if op in ("BUNDLE", "CLIP") else []
        xs += bulk_load(a, C * BANK + 0xF000, px)
        xs += bulk_load(a, D * BANK + 0xF000, py)
        est_us = a.settle_us(op, h, nclass * h)
        kmax = min(240, int(est_us / 0.3) + 5)
        steps = sorted(set(int(round(k)) for k in np.linspace(0, kmax, 48)))
        R = a.reg
        if op == "BUNDLE":
            args = (C * BANK, B * BANK + 0x8000, A * BANK)
        elif op == "CLIP":
            args = (C * BANK, B * BANK + 0x8000, 3)
        elif op == "PERM":
            args = (C * BANK, A * BANK, 1)
        else:
            args = (C * BANK, A * BANK, B * BANK)
        trials = []
        for j, k in enumerate(steps):
            a.gpio_reset()
            a.set("HVSIZE", h)
            if op == "SEARCH":
                a.set("HVCLASS", a.hvclass_value(h, nclass * h))
            # one back-to-back sequence: the instruction, k filler reads, the probe BIND.
            # The probe writes at SPM_D + 0x8000 + 0x100 j, out of reach of the instruction,
            # whose output may be redirected to SPM_D by the probe's RD write (A.1).
            seq = [(P.SEQ_WR, R("RD"), args[0]), (P.SEQ_WR, R("RS1"), args[1]),
                   (P.SEQ_WR, R("RS2"), args[2]), (P.SEQ_WR, R("INSTR"), ctx.cfg.op(op)),
                   (P.SEQ_TS, 0, 0)]
            seq += [(P.SEQ_RD, R("TEST"), 0)] * k
            seq += [(P.SEQ_WR, R("RD"), D * BANK + 0x8000 + 0x100 * j),
                    (P.SEQ_WR, R("RS1"), C * BANK + 0xF000),
                    (P.SEQ_WR, R("RS2"), D * BANK + 0xF000), (P.SEQ_TS, 0, 0),
                    (P.SEQ_WR, R("INSTR"), ctx.cfg.op("BIND"))]
            hs = prog.seq(seq)
            prog.delay_us(est_us + 20)
            trials.append((k, hs, j))
        st = a.store(D * BANK + 0x8000, len(steps) * 0x100)
        r = ctx.run(prog)
        if r is None or not r.ok or xfers_ok(r, xs + [st]):
            out["%s_%d" % (op, h)] = "batch failed"
            continue
        g = r.words(st.name).reshape(len(steps), 64)
        series = []
        for k, hs, j in trials:
            v = r[hs]
            # INSTR of the instruction -> INSTR of the probe: the two timestamps plus one
            # AXI-Lite write (the probe's INSTR comes right after the second timestamp)
            gap = (int(v[-1]) - int(v[0])) / hz * 1e6 + 0.32
            ok = bool(np.array_equal(g[j][:16], expect_probe))
            series.append((round(gap, 3), ok))
        first_ok = min([s0 for s0, ok in series if ok], default=None)
        last_drop = max([s0 for s0, ok in series if not ok], default=None)
        out["%s_%d" % (op, h)] = {
            "last_dropped_us": last_drop, "first_accepted_us": first_ok,
            "busy_cycles": [int(last_drop * fclk / 1e6) if last_drop else 0,
                            int(round(first_ok * fclk / 1e6)) if first_ok else None],
            "monotonic": all(series[i][1] <= series[i + 1][1] for i in range(len(series) - 1)),
            "series": series}
    lines = []
    for k, v in out.items():
        if isinstance(v, dict) and v["first_accepted_us"] is not None:
            lines.append("%s: %.2f-%.2f us (%s-%s cycles)" % (
                k, v["last_dropped_us"] or 0.0, v["first_accepted_us"], v["busy_cycles"][0],
                v["busy_cycles"][1]))
        else:
            lines.append("%s: %s" % (k, v if not isinstance(v, dict) else "never accepted"))
    ctx.record("latency", "info", "; ".join(lines),
               hypothesis="busy time per instruction, from INSTR to INSTR of a probe BIND that is "
                          "dropped while the instruction runs (resolution one AXI-Lite read, "
                          "about 0.3 us)",
               details=out)


# =============================================================================== transfers
def edge_transfers(ctx: Context) -> None:
    rng = ctx.rng
    # (1) two packets queued in the PS->PL FIFO before their loads, GPIO reset between loads.
    # In the v2 block design the GPIO reset empties the FIFOs (gpio.flushes_stream): there the
    # two loads follow each other with no reset, waiting for STATUS.busy = 0 in between.
    flush = bool(ctx.cfg.gpio.get("flushes_stream"))
    fifo_bytes = ctx.cfg.generics["FIFO_BEATS"] * 4 * ctx.cfg.generics["SIMD"]
    n1, n2 = (fifo_bytes // 2 // 64, fifo_bytes * 2 // 5 // 64) if flush else (512, 400)
    p1, p2 = rand_words(rng, n1 * 16), rand_words(rng, n2 * 16)
    prog, a = ctx.new()
    a.pl_reset()
    s1, s2 = a.tx_put(p1), a.tx_put(p2)
    a.gpio_reset()
    a.mm2s_start(s1, p1.size * 4)
    x1 = a.mm2s_wait()
    a.mm2s_start(s2, p2.size * 4)
    x2 = a.mm2s_wait()
    a.memld_issue(A * BANK, p1.size * 4)
    prog.delay_us(100)
    if flush:
        prog.poll(a.reg("STATUS"), 1, 0, 1000)
    else:
        a.gpio_reset()
    a.memld_issue(B * BANK, p2.size * 4)
    prog.delay_us(100)
    if flush:
        prog.poll(a.reg("STATUS"), 1, 0, 1000)
    else:
        a.gpio_reset()
    sa = bulk_store(a, A * BANK, p1.size * 4)
    sb = bulk_store(a, B * BANK, p2.size * 4)
    r = ctx.run(prog)
    if r is None or not r.ok or xfers_ok(r, [x1, x2] + sa + sb):
        ctx.record("prefilled_fifo_two_loads", "inconclusive", "batch failed")
    else:
        ga, gb = gather(r, sa), gather(r, sb)
        ok = np.array_equal(ga, p1) and np.array_equal(gb, p2)
        ctx.record("prefilled_fifo_two_loads", "pass" if ok else "fail",
                   "two packets (%d B + %d B) queued in the %d-B FIFO, then two HVMEMLD %s: %s"
                   % (p1.size * 4, p2.size * 4, fifo_bytes,
                      "one after the other (STATUS.busy = 0 in between, no reset)" if flush else
                      "with a GPIO reset between", "both exact" if ok else
                                                      "%s / %s" % (words_diff(ga, p1),
                                                                   words_diff(gb, p2))),
                   hypothesis="the first load after a reset is clean even with a pre-filled FIFO")
    # (2) DMA LENGTH beyond 16 bits; (3) S2MM shorter than the packet
    prog, a = ctx.new()
    a.pl_reset()
    big = rand_words(rng, 16)
    src = a.tx_put(big)
    a.mm2s_start(src, 0x10040)                     # 16-bit length register: 0x0040?
    xlen = a.mm2s_wait(20000)
    len_rb = prog.rd(a.dma + 0x28)
    a.dma_reset()
    a.pl_reset()                                    # the 64-B packet it sent stays in the FIFO
    data = rand_words(rng, 4 * 16)
    lx = a.load(C * BANK, data)
    dst, name = a.rx_alloc(4 * 64)
    a.gpio_reset()
    a.s2mm_start(dst, 2 * 64)                       # buffer shorter than the packet
    a.memstr_issue(C * BANK, 4 * 64)
    xs2 = a.s2mm_wait(20000)
    xs2.name = name
    sr_after = prog.rd(a.dma + 0x34)
    a.dma_reset()
    a.pl_reset()
    l2 = a.load(D * BANK, data)
    s3 = a.store(D * BANK, 4 * 64)
    r = ctx.run(prog)
    if r is None or not r.ok:
        ctx.record("dma_errors", "inconclusive", "batch failed")
        return
    recov = lx.ok(r) and l2.ok(r) and s3.ok(r) and np.array_equal(r.words(s3.name), data)
    ctx.record("dma_length_16_bits", "info",
               "MM2S with LENGTH=0x10040: %s, LENGTH reads back 0x%X (the register is %d bits "
               "wide; with 16 bits a transfer of 64 KiB + 64 B moves 64 B)" % (
                   xlen.describe(r), r.val(len_rb), ctx.cfg.dma["length_bits"]),
               hypothesis="the AXI DMA length register is c_sg_length_width bits wide (V9: "
                          "16; v2 block design: 23)")
    ctx.record("dma_s2mm_short_buffer", "pass" if recov else "fail",
               "S2MM buffer of 2 beats for a 4-beat HVMEMSTR: %s (DMASR 0x%X); after DMA + PL "
               "reset a load/store round trip is %s" % (
                   xs2.describe(r), r.val(sr_after), "exact" if recov else "WRONG"),
               hypothesis="a DMA error is reported in DMASR and a DMA + PL reset recovers")


# =============================================================================== recovery
def edge_recovery(ctx: Context) -> None:
    # (1) DECERR from an unmapped PL address: data abort recorded by the executor
    prog, a = ctx.new()
    prog.mark(1)
    prog.rd(0x43C00000)
    prog.mark(2)
    r = ctx.run(prog, timeout_s=20)
    exc = r is not None and r.status == 4
    prog, a = ctx.new()
    idh = a.get("SIMD")
    r2 = ctx.run(prog, timeout_s=20)
    after = r2 is not None and r2.ok and r2.val(idh) == ctx.cfg.generics["SIMD"]
    ctx.record("recovery_data_abort", "pass" if exc and after else "fail",
               "read of 0x43C00000 (no slave): %s; next batch without any reset: %s" % (
                   r.describe() if r else "hang", "healthy" if after else "NOT healthy"),
               hypothesis="an AXI error answer becomes a data abort that the executor records")
    # (2) AXI hang: read the accelerator while the PL is held in reset
    prog, a = ctx.new()
    prog.wr(0xF8000008, 0xDF0D)
    prog.wr(0xF8000240, 0x1)
    prog.rd(ctx.cfg.accel["base"] + 0x2C)
    prog.wr(0xF8000240, 0x0)
    rec0 = ctx.board.recoveries
    r = ctx.run(prog, timeout_s=10)
    hung = r is None
    info = getattr(ctx, "last_hang", {}) if hung else {}
    prog, a = ctx.new()
    a.pl_reset()
    idh = a.get("SIMD")
    x = rand_words(ctx.rng, 32)
    l1 = a.load(A * BANK, x)
    s1 = a.store(A * BANK, HV)
    r2 = ctx.run(prog, timeout_s=20)
    healthy = r2 is not None and r2.ok and r2.val(idh) == ctx.cfg.generics["SIMD"] and \
        np.array_equal(r2.words(s1.name), x)
    ctx.record("recovery_axi_hang", "pass" if hung and healthy else
               ("inconclusive" if not hung else "fail"),
               "read of the accelerator with FCLK_RESET0_N asserted: %s; recovery (%s) took %s s; "
               "afterwards identity + load/store %s" % (
                   "the core hung (no answer)" if hung else "answered: %s" % r.describe(),
                   "rst -system, bitstream, ps7_init, executor" if hung else "none",
                   info.get("recovery_s"), "healthy" if healthy else "NOT healthy"),
               hypothesis="a hung AXI transaction is detected by the host timeout and recovered "
                          "without a power cycle",
               details={"hang": {k: str(v) for k, v in info.items()},
                        "recoveries": ctx.board.recoveries - rec0})


# =============================================================================== GIC poll
def edge_gic_poll(ctx: Context) -> None:
    """Interrupt lines read by polling the GIC (the way the v2 driver can wait for the
    accelerator interrupt on IRQ_F2P[2]), validated on V9 with the AXI DMA interrupts:
    IRQ_F2P[0] = mm2s_introut (ID 61), IRQ_F2P[1] = s2mm_introut (ID 62)."""
    from hdcjtag import gic
    from hdcjtag.accel_v1 import DMACR_RS, MM2S_DMACR, MM2S_DMASR, S2MM_DMACR, S2MM_DMASR
    ids = [gic.irq_f2p_id(0), gic.irq_f2p_id(1)]
    prog, a = ctx.new()
    a.pl_reset()
    gic.setup(prog, ids)
    data = rand_words(ctx.rng, 32)
    h_idle = [gic.pending(prog, i) for i in ids]
    # MM2S with the IOC interrupt enabled (DMACR bit 12): line up when done
    src = a.tx_put(data)
    a.memld_issue(A * BANK, HV)
    prog.wr(a.dma + MM2S_DMACR, DMACR_RS | (1 << 12))
    prog.wr(a.dma + 0x18, src)
    prog.wr(a.dma + 0x28, HV)
    x1 = a.mm2s_wait()
    h_mm2s = [gic.pending(prog, i) for i in ids]
    prog.wr(a.dma + MM2S_DMASR, 1 << 12)           # clear IOC: the line drops
    prog.delay_us(5)
    h_mm2s_clr = [gic.pending(prog, i) for i in ids]
    # S2MM likewise
    a.gpio_reset()
    dst, name = a.rx_alloc(HV)
    prog.wr(a.dma + S2MM_DMACR, DMACR_RS | (1 << 12))
    prog.wr(a.dma + 0x48, dst)
    prog.wr(a.dma + 0x58, HV)
    a.memstr_issue(A * BANK, HV)
    x2 = a.s2mm_wait()
    x2.name = name
    h_s2mm = [gic.pending(prog, i) for i in ids]
    prog.wr(a.dma + S2MM_DMASR, 1 << 12)
    prog.delay_us(5)
    h_s2mm_clr = [gic.pending(prog, i) for i in ids]
    gic.teardown(prog, ids)
    a.pl_reset()
    r = ctx.run(prog)
    if r is None or not r.ok or not (x1.ok(r) and x2.ok(r)):
        ctx.record("gic_poll_dma_irq", "inconclusive", "batch failed")
        return

    def st(hs):
        return [gic.is_pending(r, h, i) for h, i in zip(hs, ids)]
    seen = {"idle": st(h_idle), "mm2s_done": st(h_mm2s), "mm2s_cleared": st(h_mm2s_clr),
            "s2mm_done": st(h_s2mm), "s2mm_cleared": st(h_s2mm_clr)}
    ok = (seen["idle"] == [False, False] and seen["mm2s_done"] == [True, False]
          and seen["mm2s_cleared"] == [False, False] and seen["s2mm_done"] == [False, True]
          and seen["s2mm_cleared"] == [False, False]
          and np.array_equal(r.words(name), data))
    ctx.record("gic_poll_dma_irq", "pass" if ok else "fail",
               "pending bits of IDs 61/62 (IRQ_F2P[0]/[1]) in ICDISPR: idle %s, after MM2S %s, "
               "after clearing IOC %s, after S2MM %s, after clearing IOC %s" % (
                   seen["idle"], seen["mm2s_done"], seen["mm2s_cleared"], seen["s2mm_done"],
                   seen["s2mm_cleared"]),
               hypothesis="a PL interrupt line can be observed by polling the GIC distributor "
                          "with interrupts masked in the core (level-sensitive SPI)",
               details=seen)


TESTS = (("pairs", edge_pairs), ("latency", edge_latency),
         ("transfers", edge_transfers), ("recovery", edge_recovery),
         ("gic_poll", edge_gic_poll))


def run(ctx: Context) -> None:
    ctx.tags = {}
    for name, fn in TESTS:
        ctx.guarded(name, fn)
