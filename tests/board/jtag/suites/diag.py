# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""(a) Port of the V9 diagnostics a-h (``tests/board/v1_diagnostics``) to JTAG bare metal.

Same hypotheses, methods and verdicts as the Linux versions (see their README), with two
simplifications that bare metal allows: the stream FIFOs are emptied with a full PL reset
(``FPGA_RST_CTRL``) instead of the drain/resynchronise dance, and caches are off so no cache
maintenance is needed before a DMA.
"""

from __future__ import annotations

import time

import numpy as np
from hdcref import ops

from hdcjtag import program as P
from hdcjtag.suite import Context, words_diff

from .common import (A, B, C, D, bulk_load, bulk_store, flip_bits, gather, rand_counters,
                     rand_words, ref_bundle, ref_clip, xfers_ok)

BANK = 0x10000
HV = 128          # bytes, D = 1024 (lib/inc/config.hpp)


def spm(bank: int, off: int = 0) -> int:
    return bank * BANK + off


def fresh(a) -> None:
    """Full PL reset (empty FIFOs, registers at reset values), then HVSIZE = 128 like
    HDC_op::initialize_hardware."""
    a.pl_reset()
    a.set("HVSIZE", HV)


# -- a: PL clock ------------------------------------------------------------------------------
def diag_a_clock(ctx: Context) -> None:
    b = ctx.board
    fclk = b.fclk0_hz
    expected = ctx.cfg.fclk0.get("expected_hz")     # no default: a configuration must say it
    # global timer against the host clock: read the timer through the debug port 3 s apart
    from hdcjtag.board import Board  # noqa: F401  (for the type only)
    prog, a = ctx.new()
    prog.delay_us(1)
    ctx.run(prog)          # the executor enables the global timer
    samples = []
    for _ in range(2):
        h0 = time.monotonic()
        lo = b.mrd(0xF8F00200)
        hi = b.mrd(0xF8F00204)
        h1 = time.monotonic()
        samples.append(((h0 + h1) / 2, (hi << 32) | lo, h1 - h0))
        getattr(b, "host_sleep", time.sleep)(3.0)
    timer_vs_host = (samples[1][1] - samples[0][1]) / b.timer_hz / (samples[1][0] - samples[0][0])
    wall = samples[1][0] - samples[0][0]
    over = max(s[2] for s in samples)
    # MM2S + HVMEMLD of 65472 B: one 8-byte HP beat per FCLK0 cycle at best
    prog, a = ctx.new()
    fresh(a)
    data = rand_words(ctx.rng, a.max_xfer // 4)
    src = a.tx_put(data)
    a.gpio_reset()
    a.memld_issue(spm(D), a.max_xfer)
    t_a = prog.ts()
    a.mm2s_start(src, a.max_xfer)
    x = a.mm2s_wait()
    t_b = prog.ts()
    r2 = ctx.run(prog)
    mm2s_us = (r2.ts(t_b) - r2.ts(t_a)) / b.timer_hz * 1e6 if r2 else None
    bytes_per_cycle = a.max_xfer / (mm2s_us * 1e-6 * fclk) if mm2s_us else None
    ok = expected is not None and abs(fclk - expected) / expected < 0.005
    ctx.record("a_clock", "pass" if ok else "fail",
               "FCLK0 = %.3f MHz from SLCR (FPGA0_CLK_CTRL %s), expected %s MHz "
               "(lib/inc/config.hpp of v1 assumes 110 MHz: audit B.M7); global timer/host clock "
               "= %.4f; MM2S %d B in %.1f us = %.2f B per FCLK0 cycle (at most 8)"
               % (fclk / 1e6, b.info["fpga0_clk_ctrl"],
                  "%.3f" % (expected / 1e6) if expected else "? (fclk0.expected_hz not set)",
                  timer_vs_host, a.max_xfer,
                  mm2s_us or -1, bytes_per_cycle or -1),
               hypothesis="the PS programs FCLK0 as the configuration expects (fclk0.expected_hz)",
               details={"fclk0_hz": fclk, "expected_hz": expected, "timer_hz": b.timer_hz,
                        "timer_vs_host": timer_vs_host, "host_wall_s": wall, "overhead_s": over,
                        "mm2s_us": mm2s_us, "mm2s_bytes": a.max_xfer, "bytes_per_fclk_cycle": bytes_per_cycle,
                        "mm2s": x.describe(r2) if r2 else None})


# -- b: bit-group reversal pi -------------------------------------------------------------------
def diag_b_pi(ctx: Context) -> None:
    cb = ctx.cfg.generics["COUNTER_BITS"]
    d = 8 * HV
    nbits = int(np.log2(d))
    idx = np.arange(d)
    vecs = []
    for t in range(nbits):
        bits = ((idx >> t) & 1).astype(np.uint8)
        vecs.append(ops.bits_to_hv(bits))
        vecs.append(ops.bits_to_hv(1 - bits))
    rnd = rand_words(ctx.rng, HV // 4)
    vecs.append(rnd)
    prog, a = ctx.new()
    fresh(a)
    xs = bulk_load(a, spm(A), np.zeros(HV * cb // 4, dtype=np.uint32))
    xs += bulk_load(a, spm(B), np.concatenate(vecs))
    outs = []
    for i in range(len(vecs)):
        a.exec_safe("BUNDLE", spm(C), spm(A), spm(B, i * HV), HV)
        if i == 0:
            outs.append(a.store(spm(C), HV * cb))   # counters after the first bundle
        a.exec_safe("CLIP", spm(D, i * HV), spm(C), 1, HV)
    st = bulk_store(a, spm(D), len(vecs) * HV)
    r = ctx.run(prog)
    if r is None or xfers_ok(r, xs + st + outs):
        ctx.record("b_pi_bundle_clip", "inconclusive", "batch or transfer failed")
        return
    out = gather(r, st).reshape(len(vecs), HV // 4)
    obits = [ops.hv_to_bits(o) for o in out]
    mapping = np.zeros(d, dtype=np.int64)
    consistent = True
    for t in range(nbits):
        b1, b0 = obits[2 * t], obits[2 * t + 1]
        consistent &= bool(np.all(b1 ^ b0))
        mapping |= b1.astype(np.int64) << t
    pi = np.concatenate([w * 32 + ops.pi_v1_index(cb) for w in range(d // 32)])
    is_pi = consistent and np.array_equal(mapping, pi)
    is_id = consistent and np.array_equal(mapping, idx)
    rnd_ok = np.array_equal(out[-1], ops.pi_v1(rnd, cb))
    cnt_ok = np.array_equal(r.words(outs[0].name),
                            ref_bundle(np.zeros(HV * cb // 4, dtype=np.uint32), vecs[0], cb, ctx.cfg.layout))
    verdict = "bug-confirmed" if is_pi and rnd_ok else ("bug-not-reproduced" if is_id else
                                                       "inconclusive")
    ctx.record("b_pi_bundle_clip", verdict,
               "clip(bundle(0,x),1): output bit p copies input bit %s; random vector = pi(x): %s; "
               "counters after one bundle match the v1 model: %s" % (
                   "pi(p) (30-p even, 32-p odd, per word)" if is_pi else
                   ("p (identity)" if is_id else "other"), rnd_ok, cnt_ok),
               hypothesis="mappings.vhd:179-182 reverses the 2-bit groups of each word before "
                          "bundling; clipping_unit does not undo it",
               details={"mapping_first_word": mapping[:32], "consistent": consistent})


# -- c: hvsim with rd == rs1 -------------------------------------------------------------------
def diag_c_sim_rd_eq_rs1(ctx: Context) -> None:
    rng = ctx.rng
    q = rand_words(rng, HV // 4)
    cls = rand_words(rng, 2 * HV // 4).reshape(2, HV // 4)
    prog, a = ctx.new()
    fresh(a)
    xs = bulk_load(a, spm(C), q) + bulk_load(a, spm(D), cls.reshape(-1))
    a.exec_safe("SIM", spm(A), spm(C), spm(D), HV)            # control: rd elsewhere
    a.exec_safe("SIM", spm(C), spm(C), spm(D), HV)            # driver: rd == rs1
    s_ctl = a.store(spm(A), 64)
    s_q = a.store(spm(C), HV)
    a.exec_safe("SIM", spm(A, 64), spm(C), spm(D, HV), HV)    # next class, corrupted query
    s_next = a.store(spm(A, 64), 64)
    r = ctx.run(prog)
    if r is None or xfers_ok(r, xs + [s_ctl, s_q, s_next]):
        ctx.record("c_sim_rd_eq_rs1", "inconclusive", "batch or transfer failed")
        return
    d0 = ops.hamming(q, cls[0])
    qh = r.words(s_q.name)
    ctl = int(r.words(s_ctl.name)[0])
    nxt = int(r.words(s_next.name)[0])
    true_next = ops.hamming(q, cls[1])
    corrupted = q.copy()
    corrupted[0] = d0
    word0 = int(qh[0]) == d0
    rest = np.array_equal(qh[1:], q[1:])
    ctx.record("c_sim_rd_eq_rs1", "bug-confirmed" if word0 and rest and ctl == d0 else
               ("bug-not-reproduced" if np.array_equal(qh, q) else "inconclusive"),
               "control distance %d (ref %d); after hvsim(rd=rs1) query word 0 = %d, words 1..31 "
               "intact: %s; next class: %d (true %d, on corrupted query %d)" % (
                   ctl, d0, int(qh[0]), rest, nxt, true_next, ops.hamming(corrupted, cls[1])),
               hypothesis="hvsim writes the distance at RD; accl_inference uses rd == rs1 == SPM_C")


# -- d: search state ------------------------------------------------------------------------
def diag_d_search_state(ctx: Context) -> None:
    rng = ctx.rng
    n = 26
    am = rand_words(rng, n * HV // 4).reshape(n, HV // 4)
    k1, k2 = 7, 19
    # "far" query: 300 bits from class 13, about 512 from the others, so that class 0 is not
    # the answer (a wrong score of class 0 after a previous SEARCH is a separate defect, N1)
    far = flip_bits(rng, am[13], 300)
    qs = np.stack([am[k1], am[k2], far, am[k2]])
    prog, a = ctx.new()
    fresh(a)
    xs = bulk_load(a, spm(B), am.reshape(-1)) + bulk_load(a, spm(A), qs.reshape(-1))
    # controls: reset before each search
    for i in range(4):
        a.exec_safe("SEARCH", spm(C, i * 64), spm(A, i * HV), spm(B), HV, hvclass=n * HV)
    # d1: exact k1 then exact k2, no reset between
    a.exec_safe("SEARCH", spm(D, 0), spm(A, 0), spm(B), HV, hvclass=n * HV)
    a.issue("SEARCH", spm(D, 64), spm(A, HV), spm(B))
    prog.delay_us(a.settle_us("SEARCH", HV, n * HV))
    # d2: far query then exact k2, no reset between
    a.exec_safe("SEARCH", spm(D, 128), spm(A, 2 * HV), spm(B), HV, hvclass=n * HV)
    a.issue("SEARCH", spm(D, 192), spm(A, 3 * HV), spm(B))
    prog.delay_us(a.settle_us("SEARCH", HV, n * HV))
    s_c = a.store(spm(C), 256)
    s_d = a.store(spm(D), 256)
    r = ctx.run(prog)
    if r is None or xfers_ok(r, xs + [s_c, s_d]):
        ctx.record("d_search_state", "inconclusive", "batch or transfer failed")
        return
    ctl = [int(x) for x in r.words(s_c.name).reshape(4, 16)[:, 0]]
    res = [int(x) for x in r.words(s_d.name).reshape(4, 16)[:, 0]]
    exp = [ops.search(q, am)[0] for q in qs]
    ctl_ok = ctl == exp
    d1_bug = res[0] == k1 and res[1] == k1
    d2_wrong = res[3] != k2
    verdict = ("inconclusive" if not ctl_ok else
               "bug-confirmed" if d1_bug or d2_wrong else "bug-not-reproduced")
    ctx.record("d_search_state", verdict,
               "controls %s (ref %s); d1: exact %d then exact %d without reset -> %d, %d; "
               "d2: far query then exact %d -> %d, %d (far ref %d)" % (
                   ctl, exp, k1, k2, res[0], res[1], k2, res[2], res[3], exp[2]),
               hypothesis="search_unit best distance/index and exec_ctrl class_index_r are "
                          "cleared only by rst_ni")


# -- e: two HVMEMLD without reset ----------------------------------------------------------------
def diag_e_memld_prefill(ctx: Context) -> None:
    rng = ctx.rng
    out = {}
    for variant in ("e1_driver_order", "e2_second_instr_first"):
        canA = rand_words(rng, 4 * 16)
        canB = rand_words(rng, 2 * 16)
        va = rand_words(rng, 2 * 16)
        vb = rand_words(rng, 2 * 16)
        prog, a = ctx.new()
        fresh(a)
        xs = bulk_load(a, spm(A), canA) + bulk_load(a, spm(B), canB)
        a.gpio_reset()
        xs.append(a.load(spm(A), va, order="driver_noreset"))
        if variant == "e1_driver_order":
            xs.append(a.load(spm(B), vb, order="driver_noreset"))
        else:
            xs.append(a.load(spm(B), vb, order="instr_first"))
        a.gpio_reset()
        # probe: whatever is left in the PS->PL FIFO goes to SPM_D row 1000 (stops at TLAST)
        a.memld_issue(spm(D, 1000 * 64), 1023 * 64)
        prog.delay_us(200)
        a.gpio_reset()
        sa = a.store(spm(A), 4 * 64)
        sb = a.store(spm(B), 2 * 64)
        sp = a.store(spm(D, 1000 * 64), 64)
        fresh(a)
        r = ctx.run(prog)
        if r is None or xfers_ok(r, xs + [sa, sb, sp]):
            out[variant] = {"error": "batch or transfer failed"}
            continue
        ga, gb, gp = r.words(sa.name), r.words(sb.name), r.words(sp.name)
        obs = {
            "spm_a_rows01_ok": bool(np.array_equal(ga[:32], va)),
            "spm_a_row2": "B[0]" if np.array_equal(ga[32:48], vb[:16]) else
                          ("canary" if np.array_equal(ga[32:48], canA[32:48]) else "other"),
            "spm_b": "loaded" if np.array_equal(gb, vb) else
                     ("untouched" if np.array_equal(gb, canB) else "other"),
            "fifo_leftover": "B[1]" if np.array_equal(gp, vb[16:]) else
                             ("B[0]" if np.array_equal(gp, vb[:16]) else "none/other"),
        }
        out[variant] = obs
    e1, e2 = out.get("e1_driver_order", {}), out.get("e2_second_instr_first", {})
    pred1 = e1.get("spm_b") == "untouched" and e1.get("spm_a_row2") == "B[0]" and \
        e1.get("fifo_leftover") == "B[1]"
    pred2 = e2.get("spm_b") == "untouched" and e2.get("spm_a_row2") == "canary" and \
        e2.get("fifo_leftover") == "B[0]"
    ok1 = e1.get("spm_b") == "loaded"
    ok2 = e2.get("spm_b") == "loaded"
    if (pred1 or ok1) and (pred2 or ok2) and (pred1 or pred2):
        verdict = "bug-confirmed"
    elif ok1 and ok2:
        verdict = "bug-not-reproduced"
    else:
        verdict = "inconclusive"
    ctx.record("e_memld_prefill", verdict, "e1 %s; e2 %s" % (e1, e2),
               hypothesis="the HVMEMLD write counter and SPM select are not cleared at the end of "
                          "a load: a second load of the same size writes nothing (data stays in "
                          "the FIFO), and with a pre-filled FIFO its beat 0 lands in the previous "
                          "SPM at the previous end address",
               details=out)


# -- f: HVMEMSTR under back-pressure --------------------------------------------------------
def _tags(bank: int, rows: int, rng) -> np.ndarray:
    w = rand_words(rng, rows * 16).reshape(rows, 16)
    w[:, 0] = (0xA5 << 24) | (bank << 16) | np.arange(rows)
    w[:, 1] = ~w[:, 0]
    return w


def _decode(words: np.ndarray, bank: int, tags: np.ndarray, start_row: int):
    rows = words.reshape(-1, 16)
    deltas = {}
    wrong = []
    ok_sig = True
    for i, row in enumerate(rows):
        exp = start_row + i
        if exp < tags.shape[0] and np.array_equal(row, tags[exp]):
            continue
        t = int(row[0])
        good_tag = (t >> 24) == 0xA5 and ((t >> 16) & 0xFF) == bank and \
            (t & 0xFFFF) < tags.shape[0] and np.array_equal(row, tags[t & 0xFFFF])
        if exp >= tags.shape[0]:
            continue   # beyond the tagged rows
        wrong.append(i)
        if good_tag and (t & 0xFFFF) > exp:
            dlt = (t & 0xFFFF) - exp
            deltas[dlt] = deltas.get(dlt, 0) + 1
        else:
            ok_sig = False
    return wrong, deltas, ok_sig


def diag_f_memstr_backpressure(ctx: Context) -> None:
    rng = ctx.rng
    rows = 1023
    ta, tb = _tags(A, rows, rng), _tags(B, rows, rng)
    prog, a = ctx.new()
    fresh(a)
    xs = bulk_load(a, spm(A), ta.reshape(-1)) + bulk_load(a, spm(B), tb.reshape(-1))
    c1a = a.store(spm(A), rows * 64)                          # C1: S2MM first
    c2 = a.store(spm(A), 768 * 64, order="driver")            # C2: driver order, 48 KiB
    c3 = a.store(spm(B), rows * 64, order="driver")           # C3: driver order, 65472 B
    # stress: two stores queued before any S2MM, the second one under back-pressure. V9: 48 KiB
    # each into the 64-KiB FIFO, GPIO reset before each. v2 block design (the GPIO reset
    # empties the FIFOs, gpio.flushes_stream): no reset, each store 3/4 of the FIFO, the second
    # one written when the first has ended (STATUS.busy = 0; one instruction at a time)
    flush = bool(ctx.cfg.gpio.get("flushes_stream"))
    fifo_rows = ctx.cfg.generics["FIFO_BEATS"] * 4 * ctx.cfg.generics["SIMD"] // 64
    srows = min(768, fifo_rows * 3 // 4) if flush else 768
    if not flush:
        a.gpio_reset()
    a.memstr_issue(spm(A), srows * 64)
    prog.delay_us(100)
    if flush:
        prog.poll(a.reg("STATUS"), 1, 0, 2000)
    else:
        a.gpio_reset()
    a.memstr_issue(spm(B), srows * 64)
    prog.delay_us(100)
    d1, n1 = a.rx_alloc(srows * 64)
    a.s2mm_start(d1, srows * 64)
    x1 = a.s2mm_wait()
    x1.name = n1
    d2, n2 = a.rx_alloc(srows * 64)
    a.s2mm_start(d2, srows * 64)
    x2 = a.s2mm_wait()
    x2.name = n2
    a.gpio_reset()
    fresh(a)
    r = ctx.run(prog)
    if r is None or xfers_ok(r, xs + [c1a, c2, c3]):
        ctx.record("f_memstr_backpressure", "inconclusive", "batch or transfer failed")
        return
    res = {}
    for name, x, bank, tags in (("C1", c1a, A, ta), ("C2", c2, A, ta), ("C3", c3, B, tb),
                                ("stress_1", x1, A, ta), ("stress_2", x2, B, tb)):
        if not x.ok(r):
            res[name] = {"xfer": x.describe(r)}
            continue
        wrong, deltas, sig = _decode(r.words(x.name), bank, tags, 0)
        res[name] = {"wrong_beats": len(wrong), "first_wrong": wrong[0] if wrong else None,
                     "row_deltas": deltas, "signature": sig, "xfer": x.describe(r)}
    clean = all(res.get(k, {}).get("wrong_beats") == 0 for k in ("C1", "C2", "C3"))
    s2 = res.get("stress_2", {})
    if not clean:
        verdict = "inconclusive"
    elif s2.get("wrong_beats", 0) > 0 and s2.get("signature"):
        verdict = "bug-confirmed"
    elif s2.get("wrong_beats") == 0 and res.get("stress_1", {}).get("wrong_beats") == 0:
        verdict = "bug-not-reproduced"
    else:
        verdict = "inconclusive"
    ctx.record("f_memstr_backpressure", verdict,
               "C1/C2/C3 wrong beats %s/%s/%s; stress (2 x %d B queued): packet 1: %s wrong; "
               "packet 2: %s wrong, first at beat %s (FIFO estimate %s), row deltas %s" % (
                   res["C1"].get("wrong_beats"), res["C2"].get("wrong_beats"),
                   res["C3"].get("wrong_beats"), srows * 64,
                   res.get("stress_1", {}).get("wrong_beats"),
                   s2.get("wrong_beats"), s2.get("first_wrong"),
                   768 + s2["first_wrong"] if s2.get("first_wrong") is not None else None,
                   s2.get("row_deltas")),
               hypothesis="the HVMEMSTR read address runs one row ahead of TDATA; with TREADY "
                          "low TDATA changes while TVALID is high (rows lost/duplicated)",
               details=res)


# -- g: back-to-back instructions ---------------------------------------------------------------
def diag_g_back_to_back(ctx: Context) -> None:
    rng = ctx.rng
    cb = ctx.cfg.generics["COUNTER_BITS"]
    SENT = 0x77777777

    def variant(kind: str, h: int):
        w = h // 4
        cw = w * cb
        x = rand_words(rng, w)
        av, bv = rand_words(rng, w), rand_words(rng, w)
        cnt = rand_counters(rng, cw, cb, "small")
        creg = np.full(cw, SENT, dtype=np.uint32)
        creg[:w] = x
        prog, a = ctx.new()
        fresh(a)
        xs = bulk_load(a, spm(C), creg) + bulk_load(a, spm(D), cnt) + bulk_load(a, spm(A), av)
        xs += bulk_load(a, spm(B), bv) + bulk_load(a, spm(C, 0x8000), np.full(w, SENT, np.uint32))
        a.gpio_reset()
        a.set("HVSIZE", h)
        R = a.reg
        bundle = [(P.SEQ_WR, R("RD"), spm(D)), (P.SEQ_WR, R("RS1"), spm(D)),
                  (P.SEQ_WR, R("RS2"), spm(C)), (P.SEQ_WR, R("INSTR"), ctx.cfg.op("BUNDLE"))]
        bind = [(P.SEQ_WR, R("RD"), spm(C, 0x8000)), (P.SEQ_WR, R("RS1"), spm(A)),
                (P.SEQ_WR, R("RS2"), spm(B)), (P.SEQ_WR, R("INSTR"), ctx.cfg.op("BIND"))]
        # the v1 driver clears INTERRUPT after every instruction; v2 has no such register
        drv = [(P.SEQ_WR, R("INTERRUPT"), 2), (P.SEQ_WR, R("INTERRUPT"), 1)] \
            if "INTERRUPT" in ctx.cfg.accel["regs"] else []
        if kind == "control":
            prog.seq(bundle + drv)
            prog.delay_us(a.settle_us("BUNDLE", h))
            h_seq = prog.seq([(P.SEQ_TS, 0, 0)] + bind + drv + [(P.SEQ_TS, 0, 0)])
        elif kind == "driver":
            h_seq = prog.seq([(P.SEQ_TS, 0, 0)] + bundle + drv + bind + drv + [(P.SEQ_TS, 0, 0)])
        else:
            h_seq = prog.seq([(P.SEQ_TS, 0, 0)] + bundle + bind + [(P.SEQ_TS, 0, 0)])
        prog.delay_us(a.settle_us("BUNDLE", h) * 2)
        st = a.status_read()           # v2: was the BIND rejected (STATUS.rejected)?
        s_cnt = bulk_store(a, spm(D), cw * 4)
        s_bind = a.store(spm(C, 0x8000), h)
        s_c = bulk_store(a, spm(C), cw * 4)
        r = ctx.run(prog)
        if r is None or xfers_ok(r, xs + s_cnt + [s_bind] + s_c):
            return {"error": "batch or transfer failed"}
        g_cnt, g_bind, g_c = gather(r, s_cnt), r.words(s_bind.name), gather(r, s_c)
        seq = r[h_seq]
        return {"bind_ok": bool(np.array_equal(g_bind, ops.bind(av, bv))),
                "bind_untouched": bool(np.all(g_bind == SENT)),
                "rejected": bool(a.decode_status(r, st).get("rejected")) if st is not None
                else None,
                "bundle_ok": bool(np.array_equal(g_cnt, ref_bundle(cnt, x, cb, ctx.cfg.layout))),
                "spm_c_intact": bool(np.array_equal(g_c, creg)),
                "issue_ns": float((int(seq[-1]) - int(seq[0])) / ctx.board.timer_hz * 1e9)}

    def brief(v):
        if "error" in v:
            return v["error"]
        if v["bind_ok"] and v["bundle_ok"] and v["spm_c_intact"]:
            return "both correct"
        if v.get("rejected") and v["bind_untouched"] and v["bundle_ok"] and v["spm_c_intact"]:
            return "bundle ok, bind REJECTED (STATUS.rejected)"
        s = "bind ok" if v["bind_ok"] else ("bind DROPPED" if v["bind_untouched"] else "bind WRONG")
        s += ", bundle ok" if v["bundle_ok"] else ", bundle WRONG"
        if not v["spm_c_intact"]:
            s += ", SPM_C overwritten"
        return s

    def good(v):
        """Both correct; or (a build with STATUS) the BUNDLE correct and the BIND written
        while it ran rejected with STATUS.rejected and nothing written."""
        if not (v.get("bundle_ok") and v.get("spm_c_intact")):
            return False
        return v.get("bind_ok") or (v.get("rejected") is True and v.get("bind_untouched"))

    v0 = variant("control", HV)
    v1 = variant("driver", HV)
    v2 = variant("bare", HV)
    v0l = variant("control", 1024)
    v3 = variant("bare", 1024)
    if not good(v0):
        verdict = "inconclusive"
    elif not good(v1) or not good(v2) or (good(v0l) and not good(v3)):
        verdict = "bug-confirmed"
    else:
        verdict = "bug-not-reproduced"
    ctx.record("g_back_to_back", verdict,
               "control: %s; driver-style: %s (%.0f ns); bare: %s (%.0f ns); bare 256-row bundle: "
               "%s%s" % (brief(v0), brief(v1), v1.get("issue_ns", -1), brief(v2),
                         v2.get("issue_ns", -1), brief(v3),
                         "" if good(v0l) else " (1024 B control failed: not counted)"),
               hypothesis="an instruction written while one runs is lost; its RD/RS1/RS2 redirect "
                          "the running one",
               details={"control": v0, "driver": v1, "bare": v2, "control_1024": v0l,
                        "bare_1024": v3})


# -- h: baseline ----------------------------------------------------------------------------
def diag_h_baseline(ctx: Context) -> None:
    rng = ctx.rng
    prog, a = ctx.new()
    fresh(a)
    checks = []
    for bank in range(4):
        for off, n in ((0, 64), (64, 64), (BANK - 64, 64), (0x4000, 4096)):
            dat = rand_words(rng, n // 4)
            lx = a.load(spm(bank, off), dat)
            sx = a.store(spm(bank, off), n)
            checks.append(("ldst %d+0x%x/%d" % (bank, off, n), lx, sx, dat))
    x, y = rand_words(rng, 32), rand_words(rng, 32)
    am = rand_words(rng, 26 * 32).reshape(26, 32)
    q = flip_bits(rng, am[11], 100)
    lx = [a.load(spm(A), x), a.load(spm(B), y), a.load(spm(D), am.reshape(-1)),
          a.load(spm(A, 0x1000), q)]
    a.exec_safe("BIND", spm(C), spm(A), spm(B), HV)
    a.exec_safe("SIM", spm(C, 0x400), spm(A), spm(B), HV)
    a.exec_safe("SEARCH", spm(C, 0x800), spm(A, 0x1000), spm(D), HV, hvclass=26 * HV)
    sb, ss, sr = a.store(spm(C), HV), a.store(spm(C, 0x400), 64), a.store(spm(C, 0x800), 64)
    r = ctx.run(prog)
    if r is None:
        ctx.record("h_baseline", "inconclusive", "batch failed")
        return
    ld_ok = sum(1 for _, l1, s1, dd in checks
                if l1.ok(r) and s1.ok(r) and np.array_equal(r.words(s1.name), dd))
    bind_ok = np.array_equal(r.words(sb.name), ops.bind(x, y))
    sim_ok = int(r.words(ss.name)[0]) == ops.hamming(x, y)
    srch_ok = int(r.words(sr.name)[0]) == ops.search(q, am)[0]
    allok = ld_ok == len(checks) and bind_ok and sim_ok and srch_ok and not xfers_ok(r, lx)
    ctx.record("h_baseline", "pass" if allok else "fail",
               "load/store %d/%d, bind %s, sim %s, search %s" % (
                   ld_ok, len(checks), bind_ok, sim_ok, srch_ok),
               hypothesis="safe usage (reset around transfers, settle) works")


TAGS = {"b_pi_bundle_clip": "A13.pi", "c_sim_rd_eq_rs1": "A12.sim_rd_rs1",
        "d_search_state": "A2.state", "e_memld_prefill": "A4.prefill",
        "f_memstr_backpressure": "A5.backpressure", "g_back_to_back": "A1.dropped"}


TESTS = (("a_clock", diag_a_clock), ("h_baseline", diag_h_baseline),
         ("b_pi_bundle_clip", diag_b_pi), ("c_sim_rd_eq_rs1", diag_c_sim_rd_eq_rs1),
         ("d_search_state", diag_d_search_state),
         ("e_memld_prefill", diag_e_memld_prefill),
         ("f_memstr_backpressure", diag_f_memstr_backpressure),
         ("g_back_to_back", diag_g_back_to_back))


def run(ctx: Context) -> None:
    ctx.tags = TAGS
    for name, fn in TESTS:
        ctx.guarded(name, fn)
