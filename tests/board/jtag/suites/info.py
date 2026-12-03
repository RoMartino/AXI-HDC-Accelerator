# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Quick health check: identity registers, register values after a PL reset, clocks, AXI-Lite
access times, one load/store round trip in every bank."""

from __future__ import annotations

import numpy as np

from hdcjtag import program as P
from hdcjtag.suite import Context

from .common import rand_words


def run(ctx: Context) -> None:
    ctx.tags = {}
    cfg = ctx.cfg
    g = cfg.generics
    prog, a = ctx.new()
    a.pl_reset()
    base = cfg.accel["base"]
    regs = prog.rdblk(base, 32)
    a.set("TEST", 0xA5A55A5A)
    t1 = a.get("TEST")
    a.set("TEST", 0x5A5AA5A5)
    t2 = a.get("TEST")
    wr = prog.seq([(P.SEQ_TS, 0, 0)] + [(P.SEQ_WR, a.reg("TEST"), i) for i in range(64)] +
                  [(P.SEQ_TS, 0, 0)])
    rd = prog.seq([(P.SEQ_TS, 0, 0)] + [(P.SEQ_RD, a.reg("TEST"), 0) for _ in range(64)] +
                  [(P.SEQ_TS, 0, 0)])
    checks = []
    for bank in range(g["SPM_NUM"]):
        d = rand_words(ctx.rng, 256)
        lx = a.load(a.spm(bank, 0x400), d)
        sx = a.store(a.spm(bank, 0x400), 1024)
        checks.append((d, lx, sx))
    r = ctx.run(prog)
    if r is None or not r.ok:
        ctx.record("identity", "fail", "batch failed: %s" % (ctx.last_hang if r is None
                                                            else r.describe()))
        return
    rv = [int(v) for v in r[regs]]
    simd, spmn = rv[cfg.accel["regs"]["SIMD"] // 4], rv[cfg.accel["regs"]["SPM_NUM"] // 4]
    test_ok = r.val(t1) == 0xA5A55A5A and r.val(t2) == 0x5A5AA5A5
    ok = simd == g["SIMD"] and spmn == g["SPM_NUM"] and test_ok
    nonzero = {"0x%02X" % (4 * i): "0x%X" % v for i, v in enumerate(rv) if v}
    ctx.record("identity", "pass" if ok else "fail",
               "SIMD=%d SPM_NUM=%d (expected %d/%d), TEST round trip %s; non-zero registers after "
               "a PL reset: %s" % (simd, spmn, g["SIMD"], g["SPM_NUM"], test_ok, nonzero),
               hypothesis="the bitstream is the one described by the configuration",
               details={"registers_after_pl_reset": rv})
    hz = ctx.board.timer_hz
    w = r[wr]
    rr = r[rd]
    wns = (int(w[-1]) - int(w[0])) / hz * 1e9 / 64
    rns = (int(rr[-1]) - int(rr[0])) / hz * 1e9 / 64
    fclk = ctx.board.fclk0_hz
    expected = ctx.cfg.fclk0.get("expected_hz")
    ok = expected is not None and abs(fclk - expected) / expected < 0.005
    ctx.record("clocks", "pass" if ok else "fail",
               "FCLK0 %.3f MHz (FPGA0_CLK_CTRL %s), expected %s MHz; CPU global timer %.3f MHz" % (
                   fclk / 1e6, ctx.board.info["fpga0_clk_ctrl"],
                   "%.3f" % (expected / 1e6) if expected else "?", hz / 1e6),
               hypothesis="the PS programs FCLK0 as the configuration expects (fclk0.expected_hz)",
               details=ctx.board.info)
    ctx.record("axi_lite_times", "info",
               "AXI-Lite write %.0f ns (%.1f FCLK0 cycles), read %.0f ns, from the executor "
               "(Strongly-ordered accesses)" % (wns, wns * fclk / 1e9, rns))
    good = sum(1 for d, lx, sx in checks
               if lx.ok(r) and sx.ok(r) and np.array_equal(r.words(sx.name), d))
    ctx.record("load_store_all_banks", "pass" if good == len(checks) else "fail",
               "%d/%d banks: 1 KiB loaded and read back exactly" % (good, len(checks)))
