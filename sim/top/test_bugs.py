# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Reproductions of the RTL defects of the 25/11 audit (P2.4), section A of
``docs/piani/2026-11-25-axi-hdc-audit.md``, plus the defects P2 found (N1-N3).

Each test asserts the behaviour v2 specifies; on v1 it is a strict expected failure
(:mod:`hdc_tb.bugs`). A test reports "reproduced" only when the observed v1 behaviour matches
the documented signature of the defect; anything else is a test-bench error (red run). The
names are ``test_bug_<audit id>_<short description>``.

Facts of the deployed V9 system the reproductions rely on (board-lab package, 25/11): both
AXI-Stream FIFOs are 1024 beats deep; IRQ_F2P carries the DMA interrupts, so the accelerator's
busy and done are not visible to software; the GPIO reset (``rst_ni``) clears neither the
FIFOs, nor the AXI register file, nor the scratchpads.
"""

from __future__ import annotations

from typing import List, Optional, Tuple

import cocotb
import numpy as np
from cocotb.triggers import ReadOnly, RisingEdge
from hdc_tb import HdcEnv, is_v2_hardware, regs
from hdc_tb.bugs import bug_test, check_expected_names, control, verdict
from hdcref import ops
from hdcref import regmap as rm

# --- helpers ------------------------------------------------------------------------------------


async def setup(dut, **kwargs) -> HdcEnv:
    env = HdcEnv(dut, **kwargs)
    await env.start()
    return env


def d_std(env: HdcEnv, rows: int = 2) -> int:
    """A vector size of ``rows`` whole rows and at least 1024 bits."""
    return max(1024, rows * env.cfg.row_bits) // env.cfg.row_bits * env.cfg.row_bits


def addr(env: HdcEnv, bank: int, row: int = 0) -> int:
    return env.cfg.base(bank) + row * env.cfg.row_bytes


def flip(env: HdcEnv, hv: np.ndarray, bits: int) -> np.ndarray:
    """Copy of ``hv`` with ``bits`` distinct random dimensions inverted."""
    out = hv.copy()
    for i in env.rng.sample(range(32 * hv.size), bits):
        out[i // 32] ^= np.uint32(1 << (i % 32))
    return out


async def read(env: HdcEnv, address: int, nbytes: int) -> np.ndarray:
    """Read a region back with the protocol (MEMSTR, then the reset of the v1 driver)."""
    return await env.store_region(address, nbytes)


async def raw_memld(env: HdcEnv, address: int, words: np.ndarray, *, packet=None,
                    prefill: bool = True, wsize: Optional[int] = None) -> bool:
    """MEMLD exactly as the driver issues it, but with no reset afterwards.

    ``packet`` (default ``words``) is what the PS->PL FIFO holds; ``wsize`` (default the size
    of ``words``) is written to WSIZE. Returns True if the FIFO is empty afterwards.
    """
    packet = words if packet is None else packet
    if prefill:
        env.stream.push(packet)
        await env.clocks(2)
    await env.write_reg(regs.WSIZE, 4 * words.size if wsize is None else wsize)
    await env.write_reg(regs.RS1, address)
    await env.write_reg(regs.INSTR, regs.OP_MEMLD)
    if not prefill:
        await env.clocks(4)
        env.stream.push(packet)
    beats = max(packet.size, words.size) // env.cfg.simd
    return await env.stream.wait_input_idle(env.cycles_to_ns(2 * beats + 64))


async def settled_status(env: HdcEnv, op: str, d: int, classes: int = 0):
    """Let an instruction issued by hand finish (protocol wait), then read the status."""
    await env.protocol.settle(env, op, d, classes)
    return await env.status()


def stuck(env: HdcEnv) -> bool:
    """Test-bench observation of the busy port (not visible to V9 software)."""
    return env.busy_now()


def status_text(st) -> str:
    return "no status register" if st is None else repr(st)


def reported_error(st) -> bool:
    """The status (if there is one) shows an error. Signatures use ``not reported_error(st)``:
    they describe the defect itself, so they hold with or without a STATUS register."""
    return st is not None and bool(st.error)


# --- A.1: no busy/done/exception visible, live operand registers, dropped instructions ----------

@bug_test
async def test_bug_A1_no_status_register(dut):
    """A.1: software can read busy, done, error and the exception code (STATUS register)."""
    env = await setup(dut)
    st = await env.status()
    verdict(dut._log, "A.1 status register", correct=st is not None, signature=st is None,
            observed=status_text(st) + "; busy_hdc_o and done_hdc_o are not readable in V9")


def long_bundle_d(env: HdcEnv, counter_rows: int = 256) -> int:
    """D of a BUNDLE that reads at least ``counter_rows`` counter rows (several hundred cycles),
    so that a few AXI-Lite writes surely land while it runs."""
    rows = max(2, -(-counter_rows // env.cfg.cb))
    return rows * env.cfg.row_bits


def rows_equal(a: np.ndarray, b: np.ndarray, simd: int) -> np.ndarray:
    """Per row (SIMD words), True where ``a`` and ``b`` are equal."""
    return (a.reshape(-1, simd) == b.reshape(-1, simd)).all(axis=1)


@bug_test
async def test_bug_A1_live_operands(dut):
    """A.1: rewriting RD/RS1/RS2 while BUNDLE runs must not affect it (operands latched).

    v1 signature: the bank selects follow the live registers, so the first m counter rows reach
    RD and the rest are written into the bank of the new RD (where the next instruction's RD
    lies): RD holds a correct prefix of rows followed by its old contents.
    """
    env = await setup(dut)
    cfg = env.cfg
    d = long_bundle_d(env)
    acc = env.random_words(d * cfg.cb // 32)
    hv = env.random_words(d // 32)
    rd1, rs1, rs2 = addr(env, 3, 64), addr(env, 0), addr(env, 1)
    rd2, x, y = addr(env, 2, 64), addr(env, 2), addr(env, 3)
    canary1 = env.random_words(d * cfg.cb // 32)
    canary2 = env.random_words(d // 32)
    for a, w in ((rs1, acc), (rs2, hv), (x, env.random_words(d // 32)),
                 (y, env.random_words(d // 32)), (rd1, canary1), (rd2, canary2)):
        await env.load_region(a, w)
    await env.issue_raw("bundle", rd1, rs1, rs2, d=d)
    # The next instruction's operands, written while the bundle runs (as the driver does).
    await env.write_operands(rd2, x, y)
    control(stuck(env), "the BUNDLE is still running after the operands were rewritten")
    await env.protocol.settle(env, "bundle", d)
    control(not stuck(env), "the bundle finished")
    got1 = await read(env, rd1, d * cfg.cb // 8)
    got2 = await read(env, rd2, d // 8)
    expected, _ = ops.bundle(acc, hv, cfg.cb, env.layout)
    correct = np.array_equal(got1, expected) and np.array_equal(got2, canary2)
    good, old = rows_equal(got1, expected, cfg.simd), rows_equal(got1, canary1, cfg.simd)
    m = int(np.argmin(good)) if not good.all() else good.size      # length of the good prefix
    # m depends on when the RD write lands (m = 0: before the first row was written)
    prefix_then_old = m < good.size and good[:m].all() and old[m:].all()
    rd2_written = not np.array_equal(got2, canary2)
    verdict(dut._log, "A.1 live operands", correct, signature=prefix_then_old and rd2_written,
            observed=f"RD: first {m} of {good.size} counter rows correct, "
                     f"{'the rest untouched' if old[m:].all() else 'the rest mixed'}; next "
                     f"instruction's RD {'overwritten' if rd2_written else 'untouched'}")


@bug_test
async def test_bug_A1_back_to_back_dropped(dut):
    """A.1: an instruction written while busy is rejected and flagged, never lost silently.

    v1 signature (as on the V9 silicon): the BIND written while the BUNDLE runs is not executed
    and nothing tells software. Whether the BIND's RD is also overwritten by the rest of the
    BUNDLE (whose operands follow the registers the BIND rewrote, test_bug_A1_live_operands)
    depends on when the RD write lands, so the signature does not require it; the log says.
    """
    env = await setup(dut)
    cfg = env.cfg
    d = long_bundle_d(env)
    acc, hv = env.random_words(d * cfg.cb // 32), env.random_words(d // 32)
    a, b = env.random_words(d // 32), env.random_words(d // 32)
    rd1, rs1, rs2 = addr(env, 3, 64), addr(env, 0), addr(env, 1)
    rd2, x, y = addr(env, 2, 64), addr(env, 2), addr(env, 3)
    canary2 = env.random_words(d // 32)
    for ad, w in ((rs1, acc), (rs2, hv), (x, a), (y, b), (rd2, canary2)):
        await env.load_region(ad, w)
    await env.issue_raw("bundle", rd1, rs1, rs2, d=d)
    await env.protocol.clear_done(env)                                # hvbundle() ends here
    await env.issue_raw("bind", rd2, x, y)                            # hvbind(), no wait
    control(stuck(env), "the BUNDLE is still running when the BIND opcode is written")
    st = await settled_status(env, "bundle", d)
    await env.protocol.settle(env, "bind", d)
    got2 = await read(env, rd2, d // 8)
    executed = np.array_equal(got2, ops.bind(a, b))
    untouched = np.array_equal(got2, canary2)
    flagged = st is not None and st.rejected
    correct = flagged and untouched
    verdict(dut._log, "A.1 back-to-back", correct,
            signature=not executed and not flagged,
            observed=f"{status_text(st)}; second instruction "
                     f"{'executed' if executed else 'not executed'}"
                     f"{'' if untouched or executed else ', its RD corrupted'}, "
                     f"{'flagged' if flagged else 'nothing flagged'}")


# --- A.2: search state never reset, initial distance 8192 ---------------------------------------

def search_set(env: HdcEnv, d: int, n: int, best: int, margin: int = 5):
    """Classes and a query that equals class ``best``; every other class is ``margin`` away."""
    query = env.random_words(d // 32)
    classes = np.stack([flip(env, query, margin) if c != best else query.copy()
                        for c in range(n)])
    return classes, query


@bug_test
async def test_bug_A2_search_state_kept(dut):
    """A.2: a second SEARCH (no reset in between) starts from a fresh minimum and index."""
    env = await setup(dut)
    d, n = d_std(env), 6
    c1, q1 = search_set(env, d, n, best=4)
    c2, q2 = search_set(env, d, n, best=1)
    await env.load_region(addr(env, 0), q1)
    await env.load_region(addr(env, 1), c1.reshape(-1))
    await env.load_region(addr(env, 2), q2)
    await env.load_region(addr(env, 3), c2.reshape(-1))
    first, _ = await env.search(addr(env, 2, 100), addr(env, 0), addr(env, 1), n, d)
    control(first == 4, f"first search (after a reset) returns 4, got {first}")
    # Second search right after the first one, no transfer and no reset in between.
    await env.issue_raw("search", addr(env, 0, 100), addr(env, 2), addr(env, 3), d=d, classes=n)
    await env.protocol.settle(env, "search", d, n)
    got = int((await read(env, addr(env, 0, 100), env.cfg.row_bytes))[0])
    verdict(dut._log, "A.2 search state", got == 1, signature=got == 4,
            observed=f"second search returned {got} (expected 1; 4 = the first search's best "
                     f"index, whose distance 0 cannot be beaten)")


@bug_test
async def test_bug_A2_search_index_not_restarted(dut):
    """A.2: the class counter restarts at 0 for every SEARCH (no reset in between)."""
    env = await setup(dut)
    d, n = d_std(env), 5
    far_q = env.random_words(d // 32)
    c1 = np.stack([~flip(env, far_q, 3) for _ in range(n)])      # every class ~d away
    c2, q2 = search_set(env, d, n, best=2)
    await env.load_region(addr(env, 0), far_q)
    await env.load_region(addr(env, 1), c1.reshape(-1))
    await env.load_region(addr(env, 2), q2)
    await env.load_region(addr(env, 3), c2.reshape(-1))
    await env.search(addr(env, 2, 100), addr(env, 0), addr(env, 1), n, d)
    await env.issue_raw("search", addr(env, 0, 100), addr(env, 2), addr(env, 3), d=d, classes=n)
    await env.protocol.settle(env, "search", d, n)
    got = int((await read(env, addr(env, 0, 100), env.cfg.row_bytes))[0])
    verdict(dut._log, "A.2 search index", got == 2, signature=got == 2 + (n - 1),
            observed=f"second search returned {got} (expected 2; {2 + n - 1} = 2 + {n - 1}: the "
                     f"class counter went on from the last index of the first search)")


@bug_test
async def test_bug_A2_search_d_over_8192(dut):
    """A.2: SEARCH works for D > 8192 (v1 starts from a hard-coded best distance of 8192)."""
    env = await setup(dut)
    d = 16384
    query = env.random_words(d // 32)
    classes = np.stack([~flip(env, query, 600), ~flip(env, query, 1000)])
    exp, dist = ops.search(query, classes)
    control(exp == 1 and dist > 8192, "both distances exceed 8192, class 1 is nearest")
    await env.load_region(addr(env, 0), query)
    await env.load_region(addr(env, 1), classes.reshape(-1))
    await env.execute("search", addr(env, 2), addr(env, 0), addr(env, 1), d, classes=2)
    got = int((await read(env, addr(env, 2), env.cfg.row_bytes))[0])
    verdict(dut._log, "A.2 D > 8192", got == 1, signature=got == 0,
            observed=f"D=16384, distances {[ops.hamming(query, c) for c in classes]}: "
                     f"returned {got}")


# --- A.3: exceptions never reported, core stuck, wrong checks ------------------------------------

async def bind_operands(env: HdcEnv, d: int) -> Tuple[np.ndarray, np.ndarray]:
    a, b = env.random_words(d // 32), env.random_words(d // 32)
    await env.load_region(addr(env, 0), a)
    await env.load_region(addr(env, 1), b)
    await env.load_region(addr(env, 2), env.random_words(d // 32))
    return a, b


async def recovers(env: HdcEnv, d: int, a: np.ndarray, b: np.ndarray) -> bool:
    """A legal BIND right after (no reset) executes exactly."""
    await env.issue_raw("bind", addr(env, 2), addr(env, 0), addr(env, 1), d=d)
    await env.protocol.settle(env, "bind", d)
    ok = not stuck(env)
    got = await read(env, addr(env, 2), d // 8)
    return ok and np.array_equal(got, ops.bind(a, b))


@bug_test
async def test_bug_A3_exception_not_reported(dut):
    """A.3: an illegal address raises ILLEGAL_ADDRESS, the core returns idle and recovers."""
    env = await setup(dut)
    d = d_std(env)
    a, b = await bind_operands(env, d)
    bad = env.cfg.spm_num << env.cfg.aw                     # first byte after the last bank
    await env.issue_raw("bind", addr(env, 2), bad, addr(env, 1), d=d)
    st = await settled_status(env, "bind", d)
    hung = stuck(env)
    reported = (st is not None and not st.busy and st.error
                and st.exception_code == regs.EXC_ILLEGAL_ADDRESS)
    correct = reported and await recovers(env, d, a, b)
    verdict(dut._log, "A.3 exception", correct, signature=hung and not reported_error(st),
            observed=f"{status_text(st)}; busy {'stuck high' if hung else 'low'} after the wait")


@bug_test
async def test_bug_A3_hvsize_zero_hangs(dut):
    """A.3: HVSIZE = 0 raises ILLEGAL_VECTOR_SIZE and leaves the core idle."""
    env = await setup(dut)
    d = d_std(env)
    a, b = await bind_operands(env, d)
    await env.write_reg(regs.HVSIZE, 0)
    await env.issue_raw("bind", addr(env, 2), addr(env, 0), addr(env, 1))
    st = await settled_status(env, "bind", d)
    hung = stuck(env)
    correct = (st is not None and not st.busy and st.error
               and st.exception_code == regs.EXC_ILLEGAL_VECTOR_SIZE
               and await recovers(env, d, a, b))
    verdict(dut._log, "A.3 HVSIZE = 0", correct, signature=hung and not reported_error(st),
            observed=f"{status_text(st)}; busy {'stuck high' if hung else 'low'}")


@bug_test
async def test_bug_A3_false_exception_clip_scalar(dut):
    """A.3: CLIP with its counters in bank 0 executes (v1 checks the scalar N as an address)."""
    env = await setup(dut)
    cfg = env.cfg
    d, n = d_std(env), 5
    acc = ops.counters_from_list(env.np_rng.integers(0, n + 1, size=d).astype(np.int64),
                                 cfg.cb, "v2")
    await env.load_region(addr(env, 0), acc)
    canary = env.random_words(d // 32)
    await env.load_region(addr(env, 2), canary)
    await env.issue_raw("clip", addr(env, 2), addr(env, 0), n, d=d)
    await env.protocol.settle(env, "clip", d)
    hung = stuck(env)
    await env.reset()           # a stuck v1 core would disturb the store that reads RD
    got = await read(env, addr(env, 2), d // 8)
    correct = not hung and np.array_equal(got, ops.clip(acc, n, cfg.cb, env.layout))
    verdict(dut._log, "A.3 false exception", correct,
            signature=hung and np.array_equal(got, canary),
            observed=f"counters in bank 0, N={n} (N >> ADDR_WIDTH = bank 0): busy "
                     f"{'stuck high' if hung else 'low'}, RD "
                     f"{'untouched' if np.array_equal(got, canary) else 'written'}")


@bug_test
async def test_bug_A3_missed_overflow_bundle(dut):
    """A.3: a counter block that crosses the end of its bank raises SCRATCHPAD_OVERFLOW.

    v1 signature (as on the V9 silicon): no exception, and the counter rows past the end of the
    bank are read from the start of the same bank.
    """
    env = await setup(dut)
    cfg = env.cfg
    d = d_std(env)
    counters = d * cfg.cb // 8
    rs1 = cfg.base(0) + cfg.spm_bytes - d // 8              # HVSIZE fits, HVSIZE x CB does not
    tail = env.random_words(d // 32)                        # the part inside the bank
    head = env.random_words((counters - d // 8) // 4)       # what wraps: start of bank 0
    hv = env.random_words(d // 32)
    await env.load_region(rs1, tail)
    await env.load_region(cfg.base(0), head)
    await env.load_region(addr(env, 1), hv)
    canary = env.random_words(counters // 4)
    await env.load_region(addr(env, 2), canary)
    await env.issue_raw("bundle", addr(env, 2), rs1, addr(env, 1), d=d)
    st = await settled_status(env, "bundle", d)
    hung = stuck(env)
    got = await read(env, addr(env, 2), counters)
    wrapped, _ = ops.bundle(np.concatenate([tail, head]), hv, cfg.cb, env.layout)
    correct = (st is not None and st.error
               and st.exception_code == regs.EXC_SCRATCHPAD_OVERFLOW
               and np.array_equal(got, canary))
    signature = not hung and not reported_error(st) and np.array_equal(got, wrapped)
    rd_text = ("= BUNDLE of the counters wrapped to the start of bank 0"
               if np.array_equal(got, wrapped) else "other")
    verdict(dut._log, "A.3 missed overflow", correct, signature=signature,
            observed=f"counters at {rs1:#x} ({counters} B, bank ends at "
                     f"{cfg.base(0) + cfg.spm_bytes:#x}): {status_text(st)}, the bundle "
                     f"{'hung' if hung else 'ran'}, RD "
                     f"{rd_text}")


@bug_test
async def test_bug_A3_memld_checks_leftover_rs2(dut):
    """A.3: MEMLD is not checked against RS2 left over by a previous instruction."""
    env = await setup(dut)
    d = d_std(env)
    a, b = await bind_operands(env, d)
    await env.write_reg(regs.RS2, addr(env, 3))     # left by a previous instruction
    drained = await raw_memld(env, addr(env, 3), env.random_words(d // 32))   # no reset
    control(drained, "the load consumed its packet")
    hung_after_load = stuck(env)
    st = await env.status()
    ok = await recovers(env, d, a, b)
    correct = st is not None and not st.busy and not st.error and ok
    verdict(dut._log, "A.3 MEMLD vs leftover RS2", correct,
            signature=hung_after_load and not reported_error(st),
            observed=f"load into the bank of the leftover RS2: {status_text(st)}, busy "
                     f"{'stuck high (false READ_SAME_SCRATCHPAD)' if hung_after_load else 'low'} "
                     f"after the load; the next BIND {'executed' if ok else 'failed'} "
                     f"(the v1 driver hides this with the reset after every load)")


@bug_test
async def test_bug_A3_false_overflow_sim_result(dut):
    """A.3: SIM with RD in the last row of a bank executes (it writes only 4 bytes).

    v1 checks ``RD + HVSIZE - 1`` for every opcode, so a SIM or SEARCH result placed near the
    end of a bank raises a false SCRATCHPAD_OVERFLOW and the core stays busy.
    """
    env = await setup(dut)
    cfg = env.cfg
    d = d_std(env)
    a, b = env.random_words(d // 32), env.random_words(d // 32)
    await env.load_region(addr(env, 0), a)
    await env.load_region(addr(env, 1), b)
    rd = cfg.base(2) + cfg.spm_bytes - cfg.row_bytes          # last row of bank 2
    control(rd % cfg.spm_bytes + d // 8 > cfg.spm_bytes, "RD + HVSIZE crosses the bank end")
    canary = env.random_words(cfg.simd)
    await env.load_region(rd, canary)
    await env.issue_raw("sim", rd, addr(env, 0), addr(env, 1), d=d)
    await env.protocol.settle(env, "sim", d)
    hung = stuck(env)
    await env.reset()           # a stuck v1 core would disturb the store that reads RD
    got = await read(env, rd, cfg.row_bytes)
    expected = canary.copy()
    expected[0] = ops.hamming(a, b)
    correct = not hung and np.array_equal(got, expected)
    verdict(dut._log, "A.3 false overflow (SIM result)", correct,
            signature=hung and np.array_equal(got, canary),
            observed=f"RD = last row of bank 2, HVSIZE = {d // 8} B: busy "
                     f"{'stuck high' if hung else 'low'}, RD "
                     f"{'untouched' if np.array_equal(got, canary) else 'written'}")


@bug_test
async def test_bug_A3_missed_overflow_search_classes(dut):
    """A.3: SEARCH whose classes cross the end of their bank raises SCRATCHPAD_OVERFLOW.

    v1 checks only ``RS2 + HVSIZE - 1``: the associative memory (HVCLASS bytes) is not checked.
    v1 signature (as on the V9 silicon): no exception, and the classes past the end of the bank
    are read from the start of the same bank. The query equals the second class that wraps
    (class 3), all the others are random, so the wrapped search answers 3.
    """
    env = await setup(dut)
    cfg = env.cfg
    d, n = d_std(env), 4
    rs2 = cfg.base(1) + cfg.spm_bytes - 2 * (d // 8)          # room for 2 of the 4 classes
    inside = env.random_words(2 * d // 32)
    wrapped_classes = env.random_words(2 * d // 32)          # start of bank 1
    query = wrapped_classes[d // 32:].copy()                 # = class 3 after the wrap
    await env.load_region(addr(env, 0), query)
    await env.load_region(rs2, inside)
    await env.load_region(cfg.base(1), wrapped_classes)
    rd = addr(env, 2, 8)
    canary = env.random_words(cfg.simd)
    await env.load_region(rd, canary)
    await env.store_region(addr(env, 0), d // 8)    # the driver's store before a search
    await env.issue_raw("search", rd, addr(env, 0), rs2, d=d, classes=n)
    st = await settled_status(env, "search", d, n)
    hung = stuck(env)
    await env.reset()
    got = await read(env, rd, cfg.row_bytes)
    written = not np.array_equal(got, canary)
    correct = (st is not None and st.error and st.exception_code == regs.EXC_SCRATCHPAD_OVERFLOW
               and not written)
    signature = not hung and not reported_error(st) and int(got[0]) == 3
    verdict(dut._log, "A.3 missed overflow (SEARCH classes)", correct, signature=signature,
            observed=f"{n} classes of {d // 8} B from {rs2:#x}, bank ends at "
                     f"{cfg.base(1) + cfg.spm_bytes:#x}: {status_text(st)}, busy "
                     f"{'stuck high' if hung else 'low'}, RD "
                     f"{'written (index ' + str(int(got[0])) + ')' if written else 'untouched'}"
                     f"; 3 = the query is the class read from the start of the bank")


# --- A.4: HVMEMLD after a load without reset ----------------------------------------------------

async def two_loads(env: HdcEnv, prefill_second: bool):
    """Load X into bank A, then Y into bank B without a reset (driver order unless told)."""
    cfg = env.cfg
    rows = 2
    x, y = env.random_words(rows * cfg.simd), env.random_words(rows * cfg.simd)
    canary_a = env.random_words(4 * cfg.simd)
    canary_b = env.random_words(rows * cfg.simd)
    await env.memld(addr(env, 0), canary_a)       # protocol loads: each ends with a reset
    await env.memld(addr(env, 1), canary_b)
    control(await raw_memld(env, addr(env, 0), x), "first load consumed")
    second_drained = await raw_memld(env, addr(env, 1), y, prefill=prefill_second)
    await env.reset()
    got_a = await read(env, addr(env, 0), 4 * cfg.row_bytes)
    got_b = await read(env, addr(env, 1), rows * cfg.row_bytes)
    return x, y, canary_a, canary_b, got_a, got_b, second_drained


def rows_of(words: np.ndarray, simd: int) -> np.ndarray:
    return words.reshape(-1, simd)


@bug_test
async def test_bug_A4_second_load_dropped(dut):
    """A.4: two MEMLD without a reset in between, FIFO pre-filled (driver order).

    Board-lab prediction for v1: the write counter is not cleared when a load ends on TLAST,
    so the second load writes its first beat into the previous bank at the previous end
    address (bank A row 2), then ends at once: bank B is untouched and the rest of the packet
    stays in the PS->PL FIFO.
    """
    env = await setup(dut)
    simd = env.cfg.simd
    x, y, ca, cb_, ga, gb, drained = await two_loads(env, prefill_second=True)
    correct = (np.array_equal(gb, y) and np.array_equal(ga[:2 * simd], x)
               and np.array_equal(ga[2 * simd:], ca[2 * simd:]) and drained)
    ra = rows_of(ga, simd)
    signature = (np.array_equal(gb, cb_) and np.array_equal(ra[2], rows_of(y, simd)[0])
                 and not drained and env.stream.source.count() == 0)
    left = "beats left in the FIFO" if not drained else "FIFO empty"
    row2 = "= Y row 0" if np.array_equal(ra[2], rows_of(y, simd)[0]) else "unchanged"
    verdict(dut._log, "A.4 second load", correct, signature,
            observed=f"bank B {'untouched' if np.array_equal(gb, cb_) else 'written'}; bank A "
                     f"row 2 {row2}; {left}")
    env.stream.flush_input()


@bug_test
async def test_bug_A4_second_load_dropped_fifo_empty(dut):
    """A.4: same, but the second MEMLD is issued before its data reaches the FIFO.

    Board-lab prediction (separates the two mechanisms): bank B untouched, bank A row 2
    untouched, both beats of Y left in the FIFO.
    """
    env = await setup(dut)
    simd = env.cfg.simd
    x, y, ca, cb_, ga, gb, drained = await two_loads(env, prefill_second=False)
    correct = (np.array_equal(gb, y) and np.array_equal(ga[:2 * simd], x)
               and np.array_equal(ga[2 * simd:], ca[2 * simd:]) and drained)
    signature = (np.array_equal(gb, cb_) and np.array_equal(ga[2 * simd:], ca[2 * simd:])
                 and not drained)
    a_tail = "untouched" if np.array_equal(ga[2 * simd:], ca[2 * simd:]) else "written"
    verdict(dut._log, "A.4 second load, FIFO empty at issue", correct, signature,
            observed=f"bank B {'untouched' if np.array_equal(gb, cb_) else 'written'}; bank A "
                     f"rows 2-3 {a_tail}; {'FIFO empty' if drained else 'beats left in the FIFO'}")
    env.stream.flush_input()


@bug_test
async def test_bug_A4_leftover_beats_shift_later_loads(dut):
    """A.4: after the scenario above and a GPIO reset, the next load gets its own data.

    v1: the reset does not empty the FIFO, so the next load (Z, driver order) first meets the
    leftover beat Y row 1, which carries TLAST: it writes that beat into row 0 and ends, and
    the whole packet Z stays in the FIFO for the load after it.
    """
    env = await setup(dut)
    simd = env.cfg.simd
    canary_c = env.random_words(2 * simd)
    await env.memld(addr(env, 2), canary_c)
    x, y, *_ = await two_loads(env, prefill_second=True)
    z = env.random_words(2 * simd)
    drained = await raw_memld(env, addr(env, 2), z)   # the driver's next load ...
    await env.reset()                                 # ... and the reset after it
    gc = await read(env, addr(env, 2), 2 * env.cfg.row_bytes)
    rc, ry = rows_of(gc, simd), rows_of(y, simd)
    correct = np.array_equal(gc, z) and drained
    signature = (np.array_equal(rc[0], ry[1]) and np.array_equal(rc[1], rows_of(canary_c, simd)[1])
                 and not drained)
    row0 = "= Y row 1 (the leftover beat, with TLAST)" if np.array_equal(rc[0], ry[1]) else "other"
    row1 = "untouched" if np.array_equal(rc[1], rows_of(canary_c, simd)[1]) else "written"
    fifo = "FIFO empty" if drained else "packet Z left in the FIFO for the next load"
    verdict(dut._log, "A.4 leftover beats", correct, signature,
            observed=f"bank C row 0 {row0}, row 1 {row1}, {fifo}")
    env.stream.flush_input()


# --- A.5: HVMEMSTR under backpressure ------------------------------------------------------------

@bug_test
async def test_bug_A5_memstr_backpressure(dut):
    """A.5: MEMSTR delivers every row exactly once when the sink stalls (TREADY low).

    V9 needs two queued large stores to stall (one store fits the 64 KiB FIFO); here TREADY
    is driven low at random (probability 0.3) to force the same condition.
    """
    env = await setup(dut)
    cfg = env.cfg
    rows = 64
    data = env.random_words(rows * cfg.simd)
    await env.load_region(addr(env, 1), data)
    env.stream.set_backpressure(0.3)
    try:
        got = await env.memstr(addr(env, 1), rows * cfg.row_bytes)
    finally:
        env.stream.set_backpressure(0.0)
    g, e = rows_of(got, cfg.simd), rows_of(data, cfg.simd)
    wrong = [r for r in range(rows) if not np.array_equal(g[r], e[r])]
    shifted = all(r + 1 < rows and np.array_equal(g[r], e[r + 1]) for r in wrong[:1])
    verdict(dut._log, "A.5 backpressure", not wrong, signature=bool(wrong) and shifted,
            observed=f"{len(wrong)} of {rows} rows wrong; first wrong row "
                     f"{wrong[0] if wrong else '-'} holds the next row"
                     f" ({'yes' if shifted else 'no'})")


# --- A.6: alignment and size rules -------------------------------------------------------------

@bug_test
async def test_bug_A6_unaligned_address(dut):
    """A.6: an address not aligned to the row raises ILLEGAL_ADDRESS (v1 aligns it down)."""
    env = await setup(dut)
    d = d_std(env)
    a, b = await bind_operands(env, d)
    canary = await read(env, addr(env, 2), d // 8)
    await env.issue_raw("bind", addr(env, 2), addr(env, 0) + 4, addr(env, 1), d=d)
    st = await settled_status(env, "bind", d)
    got = await read(env, addr(env, 2), d // 8)
    correct = (st is not None and st.error and st.exception_code == regs.EXC_ILLEGAL_ADDRESS
               and np.array_equal(got, canary))
    aligned = np.array_equal(got, ops.bind(a, b))
    verdict(dut._log, "A.6 unaligned address", correct,
            signature=aligned and not reported_error(st),
            observed=f"RS1 = row + 4 bytes: {status_text(st)}, result "
                     f"{'= BIND of the row-aligned address' if aligned else 'other'}")


@bug_test
async def test_bug_A6_hvsize_not_whole_rows(dut):
    """A.6: HVSIZE that is not a whole number of rows raises ILLEGAL_VECTOR_SIZE (SIM)."""
    env = await setup(dut)
    cfg = env.cfg
    if cfg.simd < 2:
        return
    rows = 2
    a, b = env.random_words(rows * cfg.simd), env.random_words(rows * cfg.simd)
    await env.load_region(addr(env, 0), a)
    await env.load_region(addr(env, 1), b)
    await env.load_region(addr(env, 2), env.random_words(cfg.simd))
    nbytes = (rows - 1) * cfg.row_bytes + cfg.row_bytes // 2    # 1.5 rows
    await env.write_reg(regs.HVSIZE, nbytes)
    await env.issue_raw("sim", addr(env, 2), addr(env, 0), addr(env, 1))
    st = await settled_status(env, "sim", rows * cfg.row_bits)
    hung = stuck(env)
    got = int((await read(env, addr(env, 2), cfg.row_bytes))[0])
    exact = ops.hamming(a[:nbytes // 4], b[:nbytes // 4])
    whole = ops.hamming(a, b)
    correct = st is not None and st.error and st.exception_code == regs.EXC_ILLEGAL_VECTOR_SIZE
    verdict(dut._log, "A.6 HVSIZE not whole rows", correct,
            signature=not hung and not reported_error(st) and got == whole,
            observed=f"HVSIZE = {nbytes} B: {status_text(st)}, SIM wrote {got} (distance of the "
                     f"declared bytes {exact}, of the whole rows {whole})")


@bug_test
async def test_bug_A6_clip_partial_rows_hangs(dut):
    """A.6: CLIP with HVSIZE not a whole number of rows raises an exception (v1 hangs)."""
    env = await setup(dut)
    cfg = env.cfg
    if cfg.simd < 2:
        return
    d = 2 * cfg.row_bits
    await env.load_region(addr(env, 1), env.random_words(d * cfg.cb // 32))
    nbytes = cfg.row_bytes + cfg.row_bytes // 2
    await env.write_reg(regs.HVSIZE, nbytes)
    await env.issue_raw("clip", addr(env, 2), addr(env, 1), 3)
    st = await settled_status(env, "clip", d)
    hung = stuck(env)
    correct = (st is not None and not st.busy and st.error
               and st.exception_code == regs.EXC_ILLEGAL_VECTOR_SIZE)
    verdict(dut._log, "A.6 CLIP partial rows", correct,
            signature=hung and not reported_error(st),
            observed=f"HVSIZE = {nbytes} B: {status_text(st)}, busy "
                     f"{'stuck high' if hung else 'low'}")


def bundle_with_phase(acc: np.ndarray, hv_ext: np.ndarray, d: int, cb: int, layout: str,
                      p0: int, simd: int) -> np.ndarray:
    """v1 BUNDLE whose phase counter starts at ``p0`` instead of 0.

    The v1 bundling unit adds, for counter row j, the slice of phase j mod CB of the HV row the
    pointer is on, S = 32 * SIMD / CB bits wide (of the row as the unit sees it, after pi); the
    pointer moves to the next HV row at the first phase wrap after the phase passed CB - 3
    (exec_ctrl.vhd:342). Starting at p0 <= CB - 3, counter row j gets slice j + p0 of the slice
    stream: the HV seen by the unit is shifted by p0 * S bits, the last slices coming from the
    row after the vector (``hv_ext`` holds it). With p0 > CB - 3 the first wrap comes before
    the pointer is told to move, so HV row 0 is used once more: the stream is row 0, then the
    whole vector.
    """
    s_bits = 32 * simd // cb
    seen = ops.pi_v1(hv_ext, cb) if layout == "v1" else hv_ext
    if p0 > cb - 3:
        seen = np.concatenate([seen[:simd], seen])
    stream = 0
    for i, w in enumerate(seen):
        stream |= int(w) << (32 * i)
    shifted = (stream >> (p0 * s_bits)) & ((1 << d) - 1)
    words = np.array([(shifted >> (32 * i)) & 0xFFFFFFFF for i in range(d // 32)],
                     dtype=np.uint32)
    feed = ops.pi_v1(words, cb) if layout == "v1" else words       # pi is an involution
    return ops.bundle(acc, feed, cb, layout)[0]


@bug_test
async def test_bug_A6_bundle_phase_left_mid_cycle(dut):
    """A.6: a BUNDLE with partial rows must not corrupt the next, correct BUNDLE.

    v1 signature: the bundling unit's phase counter (cleared only by reset) is left in the
    middle of a cycle: after 1.5 rows (1.5 x CB counter rows) the next BUNDLE equals a BUNDLE
    whose phase starts at p0 = CB / 2 (:func:`bundle_with_phase`).
    """
    env = await setup(dut)
    cfg = env.cfg
    if cfg.simd < 2:
        return
    d = d_std(env)
    acc, hv = env.random_words(d * cfg.cb // 32), env.random_words(d // 32)
    hv_ext = np.concatenate([hv, env.random_words(cfg.simd)])    # a known row after the HV
    await env.load_region(addr(env, 0), acc)
    await env.load_region(addr(env, 1), hv_ext)
    await env.write_reg(regs.HVSIZE, cfg.row_bytes + cfg.row_bytes // 2)
    env._hvsize = None
    await env.issue_raw("bundle", addr(env, 3), addr(env, 0), addr(env, 1))
    st1 = await settled_status(env, "bundle", d)
    control(not stuck(env), "the partial bundle finished")
    await env.execute("bundle", addr(env, 2), addr(env, 0), addr(env, 1), d)   # no reset
    got = await read(env, addr(env, 2), d * cfg.cb // 8)
    expected, _ = ops.bundle(acc, hv, cfg.cb, env.layout)
    exact = np.array_equal(got, expected)
    phases = [p for p in range(1, cfg.cb)
              if np.array_equal(got, bundle_with_phase(acc, hv_ext, d, cfg.cb, env.layout, p,
                                                       cfg.simd))]
    correct = exact and st1 is not None and st1.error
    model = f"; it equals a bundle whose phase starts at {phases or 'no p0'}" if not exact else ""
    verdict(dut._log, "A.6 bundle phase", correct,
            signature=not exact and not reported_error(st1) and phases == [cfg.cb // 2],
            observed=f"after a 1.5-row bundle: {status_text(st1)}, the next whole-row bundle "
                     f"is {'exact' if exact else 'wrong'}"
                     f"{model}")


@bug_test
async def test_bug_A6_search_packed_classes(dut):
    """A.6: SEARCH with classes shorter than a row raises ILLEGAL_VECTOR_SIZE.

    With HVSIZE < 4 * SIMD bytes, v1 packs several classes in one row and would need unaligned
    reads; the audit expects it to re-read class 0. Here class 2 equals the query and class 0
    is the farthest, so re-reading class 0 for every class returns index 0.
    """
    env = await setup(dut)
    cfg = env.cfg
    if cfg.simd < 2:
        return
    d, n = cfg.row_bits // 2, 4                       # half a row per class
    query = env.random_words(d // 32)
    classes = np.stack([flip(env, query, 30), flip(env, query, 20), query.copy(),
                        flip(env, query, 10)])
    await env.load_region(addr(env, 0), np.concatenate([query, env.random_words(d // 32)]))
    await env.load_region(addr(env, 1), classes.reshape(-1))
    rd = addr(env, 2, 8)
    canary = env.random_words(cfg.simd)
    await env.load_region(rd, canary)
    await env.store_region(addr(env, 0), cfg.row_bytes)   # the driver's store before a search
    await env.write_reg(regs.HVSIZE, d // 8)        # HVCLASS below = n x HVSIZE
    await env.issue_raw("search", rd, addr(env, 0), addr(env, 1), classes=n)
    st = await settled_status(env, "search", cfg.row_bits, n)
    hung = stuck(env)
    await env.reset()
    got = int((await read(env, rd, cfg.row_bytes))[0])
    correct = (st is not None and st.error
               and st.exception_code == regs.EXC_ILLEGAL_VECTOR_SIZE)
    verdict(dut._log, "A.6 packed-class SEARCH", correct,
            signature=not hung and not reported_error(st) and got != 2,
            observed=f"HVSIZE = {d // 8} B (half a row), 4 classes, distances "
                     f"{[ops.hamming(query, c) for c in classes]}: {status_text(st)}, busy "
                     f"{'stuck high' if hung else 'low'}, returned {got}")


# --- A.7: permutation -------------------------------------------------------------------------

@bug_test
async def test_bug_A7_perm_k_ge_r(dut):
    """A.7: PERM with k >= R rotates by k mod R and writes nothing outside RD.

    v1 signature: k is not reduced, so source row r lands on row k + r after RD (outside the
    vector), and RD itself keeps its old contents.
    """
    env = await setup(dut)
    cfg = env.cfg
    d = d_std(env)
    rows = d // cfg.row_bits
    k = rows + 1
    src = env.random_words(d // 32)
    await env.load_region(addr(env, 0), src)
    span = 4 * rows                                    # RD and the rows after it
    canary = env.random_words(span * cfg.simd)
    await env.load_region(addr(env, 2), canary)
    await env.execute("permute", addr(env, 2), addr(env, 0), k, d)
    got = await read(env, addr(env, 2), span * cfg.row_bytes)
    exp = canary.copy()
    exp[:d // 32] = ops.permute(src, k, cfg.simd)
    shifted = canary.copy()                            # the v1 signature
    shifted[k * cfg.simd:(k + rows) * cfg.simd] = src
    outside = int(np.count_nonzero((got[d // 32:] != canary[d // 32:]).reshape(
        -1, cfg.simd).any(axis=1)))
    correct = np.array_equal(got, exp)
    layout = ("source rows at RD + k .. RD + k + R - 1, RD untouched"
              if np.array_equal(got, shifted) else "other layout")
    verdict(dut._log, "A.7 k >= R", correct, signature=np.array_equal(got, shifted),
            observed=f"R={rows}, k={k}: {outside} rows written after RD, RD "
                     f"{'exact' if np.array_equal(got[:d // 32], exp[:d // 32]) else 'wrong'}; "
                     f"{layout}")


@bug_test
async def test_bug_A7_perm_reads_live_rs2(dut):
    """A.7: rewriting RS2 while PERM runs does not change its shift (operand latched).

    PERM with k = 1 on 128 rows; RS2 is rewritten to 0 while it runs (checked on the busy
    port). v1 signature: the wrap of the destination is decided on the live RS2, so the last
    source row is not wrapped to RD row 0: RD row 0 keeps its old contents and that source row
    lands on the row right after RD. The wrap is decided at the last row, so the outcome does
    not depend on when, during the PERM, the RS2 write lands.
    """
    env = await setup(dut)
    cfg = env.cfg
    rows, k = 128, 1
    d = rows * cfg.row_bits
    src = env.random_words(d // 32)
    canary = env.random_words((rows + 2) * cfg.simd)
    await env.load_region(addr(env, 0), src)
    await env.load_region(addr(env, 2), canary)
    await env.issue_raw("permute", addr(env, 2), addr(env, 0), k, d=d)
    await env.write_reg(regs.RS2, 0)               # the next instruction's operand
    control(stuck(env), "the PERM is still running after RS2 was rewritten")
    await env.protocol.settle(env, "permute", d)
    got = await read(env, addr(env, 2), (rows + 2) * cfg.row_bytes)
    exp = canary.copy()
    exp[:d // 32] = ops.permute(src, k, cfg.simd)
    unwrapped = canary.copy()                      # rows 1..R-1 right, row 0 old, row R = last
    unwrapped[cfg.simd:(rows + 1) * cfg.simd] = src
    g = got.reshape(-1, cfg.simd)
    e = exp.reshape(-1, cfg.simd)
    wrong = [r for r in range(rows + 2) if not np.array_equal(g[r], e[r])]
    layout = ("RD row 0 untouched, last source row written after RD"
              if np.array_equal(got, unwrapped) else "other layout")
    verdict(dut._log, "A.7 live RS2", np.array_equal(got, exp),
            signature=np.array_equal(got, unwrapped),
            observed=f"R={rows}, k={k}, RS2 rewritten to 0 during the permutation: rows wrong "
                     f"{wrong[:6]}; "
                     f"{layout}")


@bug_test
async def test_bug_BS2_perm_uses_previous_rs2(dut):
    """B.S2 (suspected, audit B): PERM right after another instruction uses its own k.

    The audit suspected that HVPERM computes its first destination row from the RS2 latched by
    the previous instruction (exec_ctrl.vhd:192). For every k in 1..R-1 two direct checks, each
    PERM result read back before anything else writes there:
    (a) BIND with a large RS2 (an address in bank 1), then at once PERM by k into dst_a;
    (b) PERM by another k into dst_b, then at once PERM by k into dst_a; both are checked.
    """
    env = await setup(dut)
    cfg = env.cfg
    d = d_std(env, rows=4)
    rows = d // cfg.row_bits
    src = env.random_words(d // 32)
    a, b = env.random_words(d // 32), env.random_words(d // 32)
    await env.load_region(addr(env, 0), src)
    await env.load_region(addr(env, 1), b)
    await env.load_region(addr(env, 2), a)
    dst_a, dst_b = addr(env, 3, 16), addr(env, 3, 32)
    wrong = []
    for k in range(1, rows):
        other = (k + 1) % rows
        # (a) right after a BIND whose RS2 is a bank-1 address
        await env.load_region(dst_a, env.random_words(d // 32))
        await env.bind(addr(env, 3, 64), addr(env, 2), addr(env, 1), d)
        await env.permute(dst_a, addr(env, 0), k, d)
        if not np.array_equal(await read(env, dst_a, d // 8), ops.permute(src, k, cfg.simd)):
            wrong.append(f"k={k} after BIND")
        # (b) right after a PERM with another k
        await env.load_region(dst_a, env.random_words(d // 32))
        await env.load_region(dst_b, env.random_words(d // 32))
        await env.permute(dst_b, addr(env, 0), other, d)
        await env.permute(dst_a, addr(env, 0), k, d)
        if not np.array_equal(await read(env, dst_a, d // 8), ops.permute(src, k, cfg.simd)):
            wrong.append(f"k={k} after PERM k={other}")
        if not np.array_equal(await read(env, dst_b, d // 8),
                              ops.permute(src, other, cfg.simd)):
            wrong.append(f"first PERM k={other}")
    verdict(dut._log, "B.S2 PERM after another RS2", not wrong, signature=bool(wrong),
            observed=f"R = {rows}: {2 * (rows - 1)} PERMs right after a BIND or a PERM with "
                     f"another k, each read back at once: wrong {wrong or 'none'}")


# --- A.8: AXI4-Lite read channel, interrupt enable --------------------------------------------

@bug_test
async def test_bug_A8_arready_ignores_rvalid(dut):
    """A.8: a second read address is not accepted while the first read response is pending."""
    env = await setup(dut)
    r_sink = env.axil.read_if.r_channel
    r_sink.pause = True                                 # hold RREADY low
    first = env.axil.init_read(regs.SIMD, 4)
    second = env.axil.init_read(regs.SPM_NUM, 4)
    accepted_while_pending = 0
    handshakes = 0
    for _ in range(24):
        await RisingEdge(env.axi_clk or env.clk)
        await ReadOnly()
        if int(dut.s00_axi_arvalid.value) and int(dut.s00_axi_arready.value):
            handshakes += 1
            if int(dut.s00_axi_rvalid.value):
                accepted_while_pending += 1
    await RisingEdge(env.axi_clk or env.clk)
    r_sink.pause = False
    values = []
    for event in (first, second):
        for _ in range(64):
            if event.is_set():
                break
            await RisingEdge(env.axi_clk or env.clk)
        values.append(int.from_bytes(bytes(event.data.data), "little") if event.is_set()
                      else None)
    correct = accepted_while_pending == 0 and values == [env.cfg.simd, env.cfg.spm_num]
    verdict(dut._log, "A.8 ARREADY", correct, signature=accepted_while_pending > 0,
            observed=f"{handshakes} AR handshakes with RREADY low, {accepted_while_pending} "
                     f"while RVALID was high; responses {values}")


@bug_test
async def test_bug_A8_interrupt_enable_ignored(dut):
    """A.8: with the interrupt enable bit clear, completion does not raise the interrupt."""
    env = await setup(dut)
    control(env.done is not None, "the top level has an interrupt (done) output")
    d = d_std(env)
    await bind_operands(env, d)

    v2 = await is_v2_hardware(env)

    async def run_bind(enable: int) -> bool:
        if v2:      # v2: clear STATUS.done (W1C), interrupt enable in CONTROL
            await env.write_reg(rm.STATUS, rm.STATUS_DONE.mask())
            await env.write_reg(rm.CONTROL, rm.CONTROL_IRQ_EN_DONE.put(enable))
        else:
            await env.write_reg(regs.INTERRUPT, regs.INTERRUPT_CLEAR_DONE)
            await env.write_reg(regs.INTERRUPT, enable)
        await env.issue_raw("bind", addr(env, 2), addr(env, 0), addr(env, 1), d=d)
        await env.protocol.settle(env, "bind", d)
        await ReadOnly()
        level = bool(env.done.value)
        await RisingEdge(env.clk)
        return level

    control(await run_bind(regs.INTERRUPT_ENABLE), "with the enable bit set the line rises")
    raised = await run_bind(0)
    verdict(dut._log, "A.8 interrupt enable", not raised, signature=raised,
            observed=f"interrupt enable clear: done/interrupt line "
                     f"{'high' if raised else 'low'} after the instruction")


# --- A.9: two unsynchronised clocks ------------------------------------------------------------

@bug_test
async def test_bug_A9_unsynchronised_clocks(dut):
    """A.9: with the AXI-Lite clock faster than the core clock no instruction is lost.

    v2 has a single clock: on such a top level the test runs with one clock and must pass.
    """
    env = await setup(dut)
    d = d_std(env)
    a, b = await bind_operands(env, d)
    attempts, executed = 8, 0
    two_clocks = env.axi_clk is not None
    for i in range(attempts):
        canary = env.random_words(d // 32)
        await env.memld(addr(env, 2), canary)
        if two_clocks:   # AXI clock about 3x faster than the core clock, drifting phase
            await env.set_axi_clock(env.period_ns / 3 + 0.06 * i)
            await env.write_reg(regs.TEST, 0x5A00 + i)
            control(await env.read_reg(regs.TEST) == 0x5A00 + i,
                    "AXI-Lite works at the faster clock")
        await env.issue_raw("bind", addr(env, 2), addr(env, 0), addr(env, 1), d=d)
        await env.protocol.settle(env, "bind", d)
        if two_clocks:
            await env.set_axi_clock(env.period_ns)
        await env.reset()
        got = await read(env, addr(env, 2), d // 8)
        if np.array_equal(got, ops.bind(a, b)):
            executed += 1
        else:
            control(np.array_equal(got, canary), "a lost BIND leaves RD untouched")
    verdict(dut._log, "A.9 clocks", executed == attempts, signature=executed < attempts,
            observed=f"{executed} of {attempts} BINDs executed with the AXI clock period at "
                     f"~1/3 of the core period (the one-AXI-cycle opcode pulse is missed)")


# --- A.10: counter overflow flag, clip threshold ------------------------------------------------

@bug_test
async def test_bug_A10_bundle_overflow_not_flagged(dut):
    """A.10: a counter that wraps sets the sticky OVERFLOW flag (the wrap itself is kept)."""
    env = await setup(dut)
    cfg = env.cfg
    d = d_std(env)
    full = ops.counters_from_list(np.full(d, (1 << cfg.cb) - 1, dtype=np.int64), cfg.cb)
    ones = np.full(d // 32, 0xFFFFFFFF, dtype=np.uint32)
    await env.load_region(addr(env, 0), full)
    await env.load_region(addr(env, 1), ones)
    _, overflow = await env.bundle(addr(env, 2), addr(env, 0), addr(env, 1), d)
    st = await env.status()        # before the store: the v2 driver clears the flags first
    await env.check(addr(env, 2), d * cfg.cb // 8, "the counters wrap to 0")
    control(overflow, "hdcref reports an overflow")
    verdict(dut._log, "A.10 overflow flag", st is not None and st.overflow,
            signature=not (st is not None and st.overflow),
            observed=f"every counter wrapped to 0: {status_text(st)}")


@bug_test
async def test_bug_A10_clip_threshold_truncated(dut):
    """A.10: CLIP with N >= 2**CB raises an exception (v1 truncates the threshold).

    At COUNTER_BITS = 32 no 32-bit N reaches 2**CB: there is nothing to truncate (P4.3).
    """
    env = await setup(dut)
    cfg = env.cfg
    if cfg.cb >= 32:
        dut._log.info("COUNTER_BITS = %d: every 32-bit N fits a counter, no N >= 2**CB", cfg.cb)
        return
    d = d_std(env)
    n = (1 << (cfg.cb + 1)) + 4                     # (N >> 1) mod 2**CB = 2
    n_bank = n >> cfg.aw
    bank = next(b for b in range(1, cfg.spm_num) if b != n_bank)
    values = env.np_rng.integers(0, 6, size=d).astype(np.int64)
    acc = ops.counters_from_list(values, cfg.cb)
    await env.load_region(addr(env, bank), acc)
    canary = env.random_words(d // 32)
    rd_bank = next(b for b in range(cfg.spm_num) if b not in (bank,))
    await env.load_region(addr(env, rd_bank, 50), canary)
    await env.issue_raw("clip", addr(env, rd_bank, 50), addr(env, bank), n, d=d)
    st = await settled_status(env, "clip", d)
    got = await read(env, addr(env, rd_bank, 50), d // 8)
    truncated = np.array_equal(got, ops.clip(acc, n, cfg.cb, "v1"))
    correct = st is not None and st.error and np.array_equal(got, canary)
    verdict(dut._log, "A.10 clip threshold", correct,
            signature=truncated and not reported_error(st),
            observed=f"N = {n}: {status_text(st)}, result "
                     f"{'= clip with threshold (N >> 1) mod 2**CB = 2' if truncated else 'other'}")


# --- A.12: SIM with rd == rs1 (driver accl_inference) -----------------------------------------

@cocotb.test()
async def test_bug_A12_sim_rd_aliases_rs1(dut):
    """A.12: SIM with RD = RS1 is exact and overwrites only word 0 of the query.

    This is the specified behaviour of v1 and v2 (design section 4, aliasing); the defect is
    the driver's reliance on an intact query afterwards, fixed in the software (P6). The
    test therefore passes on v1 and documents the overwrite.
    """
    env = await setup(dut)
    d = d_std(env)
    q, c0, c1 = (env.random_words(d // 32) for _ in range(3))
    await env.load_region(addr(env, 2), q)
    await env.load_region(addr(env, 3), np.concatenate([c0, c1]))
    dist0 = await env.sim(addr(env, 2), addr(env, 2), addr(env, 3), d)
    await env.check(addr(env, 2), d // 8, "query after SIM rd = rs1")
    control(dist0 == ops.hamming(q, c0), "exact distance")
    corrupted = q.copy()
    corrupted[0] = dist0
    dist1 = await env.sim(addr(env, 2), addr(env, 2), addr(env, 3) + d // 8, d)
    await env.check(addr(env, 2), d // 8, "query after the second SIM")
    control(dist1 == ops.hamming(corrupted, c1), "second SIM sees the overwritten word 0")
    dut._log.info("A.12: SIM rd = rs1 exact (%d); word 0 of the query becomes the distance, "
                  "the next SIM compares the modified query (%d instead of %d)", dist0, dist1,
                  ops.hamming(q, c1))


# --- A.13: bit-group reversal (pi) ------------------------------------------------------------

@bug_test
async def test_bug_A13_pi_counter_layout(dut):
    """A.13: CLIP(BUNDLE(0, x), 1) == x and the counters use the natural layout."""
    env = await setup(dut)
    cfg = env.cfg
    d = d_std(env)
    x = env.random_words(d // 32)
    await env.load_region(addr(env, 0), ops.zero_counters(d, cfg.cb))
    await env.load_region(addr(env, 1), x)
    await env.execute("bundle", addr(env, 2), addr(env, 0), addr(env, 1), d)
    counters = await read(env, addr(env, 2), d * cfg.cb // 8)
    await env.load_region(addr(env, 1, 64), counters)
    await env.execute("clip", addr(env, 3), addr(env, 1, 64), 1, d)
    got = await read(env, addr(env, 3), d // 8)
    natural = np.array_equal(ops.counters_to_list(counters, d, cfg.cb, "v2"), ops.hv_to_bits(x))
    pi = np.array_equal(got, ops.pi_v1(x, cfg.cb))
    verdict(dut._log, "A.13 pi", np.array_equal(got, x) and natural, signature=pi,
            observed=f"CLIP(BUNDLE(0, x), 1) {'= pi(x)' if pi else 'other'}; counters "
                     f"{'natural' if natural else 'in the v1 (pi) layout'}")


# --- suspected items ---------------------------------------------------------------------------

@bug_test
async def test_bug_AS1_perm_single_row(dut):
    """AS1 (suspected, audit A): PERM of a one-row vector (R = 1) copies it.

    Audit suspicion: the write counter starts at 0 (exec_ctrl.vhd:212), so v1 writes nothing.
    """
    env = await setup(dut)
    cfg = env.cfg
    d = cfg.row_bits
    src = env.random_words(d // 32)
    await env.load_region(addr(env, 0), src)
    canary = env.random_words(d // 32)
    await env.load_region(addr(env, 2), canary)
    await env.execute("permute", addr(env, 2), addr(env, 0), 0, d)
    got = await read(env, addr(env, 2), d // 8)
    verdict(dut._log, "AS1 PERM R = 1", np.array_equal(got, src),
            signature=np.array_equal(got, canary),
            observed=f"D = {d} (one row), k = 0: RD "
                     f"{'untouched' if np.array_equal(got, canary) else 'written'}")


@bug_test
async def test_bug_AS2_first_instr_after_axi_reset(dut):
    """AS2 (suspected, audit A): the first instruction after an AXI reset reads its operands.

    Audit suspicion: the SPM selects re-decoded from the cleared registers make the first row
    read as zeros (S00_AXI:537). v1 signature (as on the V9 silicon): row 0 of the BIND is all
    zeros, the other rows are right. On a top level with a single reset (v2) the test resets
    everything and must pass.
    """
    env = await setup(dut)
    cfg = env.cfg
    d = d_std(env)
    a, b = await bind_operands(env, d)
    if env.axi_rst_n is not None:
        await env.axi_reset()
    await env.reset()
    await env.issue_raw("bind", addr(env, 2), addr(env, 0), addr(env, 1), d=d)
    await env.protocol.settle(env, "bind", d)
    got = await read(env, addr(env, 2), d // 8)
    exp = ops.bind(a, b)
    g, e = rows_of(got, cfg.simd), rows_of(exp, cfg.simd)
    wrong = [r for r in range(d // cfg.row_bits) if not np.array_equal(g[r], e[r])]
    ra, rb = rows_of(a, cfg.simd)[0], rows_of(b, cfg.simd)[0]
    row0 = ("RS1 row 0 alone (RS2 read as zeros)" if np.array_equal(g[0], ra)
            else "RS2 row 0 alone (RS1 read as zeros)" if np.array_equal(g[0], rb)
            else "all zeros" if not g[0].any() else "other")
    verdict(dut._log, "AS2 first instruction after AXI reset", not wrong,
            signature=wrong == [0] and row0 == "all zeros",
            observed=f"rows wrong: {wrong}; row 0 = {row0}")


@bug_test
async def test_bug_AS4_memld_tlast_after_wsize(dut):
    """AS4a (suspected, audit A): a packet longer than WSIZE is flagged.

    Audit suspicion: v1 stops at WSIZE and leaves the extra beats in the FIFO.
    """
    env = await setup(dut)
    cfg = env.cfg
    rows = 3
    packet = env.random_words((rows + 1) * cfg.simd)
    await env.load_region(addr(env, 1), env.random_words((rows + 1) * cfg.simd))
    drained = await raw_memld(env, addr(env, 1), packet[:rows * cfg.simd], packet=packet)
    st = await env.status()
    await env.reset()
    got = await read(env, addr(env, 1), rows * cfg.row_bytes)
    loaded = np.array_equal(got, packet[:rows * cfg.simd])
    correct = st is not None and st.error and loaded
    verdict(dut._log, "AS4 TLAST after WSIZE", correct,
            signature=loaded and not drained and not reported_error(st),
            observed=f"{status_text(st)}; declared rows loaded: {loaded}; "
                     f"{'FIFO empty' if drained else '1 beat left in the FIFO for the next load'}")
    env.stream.flush_input()


@bug_test
async def test_bug_AS4_memld_tlast_before_wsize(dut):
    """AS4b (suspected, audit A): a packet shorter than WSIZE is flagged.

    Audit suspicion: v1 stops at TLAST without telling anyone.
    """
    env = await setup(dut)
    cfg = env.cfg
    rows = 3
    short = env.random_words((rows - 1) * cfg.simd)
    extra = env.random_words(cfg.simd)
    canary = env.random_words(rows * cfg.simd)
    await env.load_region(addr(env, 1), canary)
    env.stream.push(short)
    env.stream.push(extra)
    await env.clocks(2)
    await env.write_reg(regs.WSIZE, rows * cfg.row_bytes)
    await env.write_reg(regs.RS1, addr(env, 1))
    await env.write_reg(regs.INSTR, regs.OP_MEMLD)
    drained = await env.stream.wait_input_idle(env.cycles_to_ns(4 * rows + 64))
    st = await env.status()
    await env.reset()
    got = await read(env, addr(env, 1), rows * cfg.row_bytes)
    stopped = (np.array_equal(got[:(rows - 1) * cfg.simd], short)
               and np.array_equal(got[(rows - 1) * cfg.simd:], canary[(rows - 1) * cfg.simd:]))
    verdict(dut._log, "AS4 TLAST before WSIZE", st is not None and st.error,
            signature=stopped and not drained and not reported_error(st),
            observed=f"{status_text(st)}; load stopped at TLAST after {rows - 1} of {rows} rows: "
                     f"{stopped}; {'FIFO empty' if drained else 'next packet left in the FIFO'}")
    env.stream.flush_input()


# --- defects found by P2 -----------------------------------------------------------------------

@bug_test
async def test_bug_N1_search_after_search(dut):
    """N1: SEARCH, GPIO reset, SEARCH (no transfer in between) scores the first class right.

    v1: while idle after the reset the last opcode is still SEARCH, so the AMSIZE pipeline
    registers follow HVSIZE; the next search starts with a stale AMSIZE_READ_lat and compares
    the first class against a misaligned query. It shows only with two rows per class (R = 2,
    the "two rows left" case of exec_ctrl.vhd:326); R = 3, 4, 5, 8 score correctly.
    v1 signature: class 0 equals the query, class 1 is 5 bits away, and the answer is 1.
    """
    env = await setup(dut)
    d, n = 2 * env.cfg.row_bits, 4
    c1, q1 = search_set(env, d, n, best=3)
    c2, q2 = search_set(env, d, n, best=0)
    for bank, w in ((0, q1), (1, c1.reshape(-1)), (2, q2), (3, c2.reshape(-1))):
        await env.load_region(addr(env, bank), w)
    first, _ = await env.search(addr(env, 2, 100), addr(env, 0), addr(env, 1), n, d)
    control(first == 3, f"first search returns 3, got {first}")
    await env.reset()
    await env.issue_raw("search", addr(env, 0, 100), addr(env, 2), addr(env, 3), d=d, classes=n)
    await env.protocol.settle(env, "search", d, n)
    got = int((await read(env, addr(env, 0, 100), env.cfg.row_bytes))[0])
    verdict(dut._log, "N1 search after search", got == 0, signature=got == 1,
            observed=f"class 0 equals the query (distance 0), the others are 5 away: "
                     f"returned {got}")


@bug_test
async def test_bug_N2_search_single_row(dut):
    """N2: SEARCH with one row per class (HVSIZE = 4 * SIMD bytes) returns the nearest class.

    v1 signature (as on the V9 silicon): the answer is always 0. The nearest class is put in
    position 1, 2 and 3 in turn.
    """
    env = await setup(dut)
    d, n = env.cfg.row_bits, 4
    answers = []
    for best in (1, 2, 3):
        query = env.random_words(d // 32)
        classes = np.stack([query.copy() if c == best else flip(env, query, 20 + 10 * c)
                            for c in range(n)])
        await env.load_region(addr(env, 0), query)
        await env.load_region(addr(env, 1), classes.reshape(-1))
        await env.execute("search", addr(env, 2), addr(env, 0), addr(env, 1), d, classes=n)
        answers.append(int((await read(env, addr(env, 2), env.cfg.row_bytes))[0]))
    verdict(dut._log, "N2 search R = 1", answers == [1, 2, 3], signature=answers == [0, 0, 0],
            observed=f"D = {d} (one row), nearest class 1, 2, 3 (distance 0): returned {answers}")


async def search_after(env: HdcEnv, op: str) -> int:
    """SEARCH with 2 rows per class right after ``op`` (no transfer in between); class 0 wins."""
    cfg = env.cfg
    d, n = 2 * cfg.row_bits, 3
    classes, query = search_set(env, d, n, best=0)
    await env.load_region(addr(env, 0), query)
    await env.load_region(addr(env, 1), classes.reshape(-1))
    await env.load_region(addr(env, 2), env.random_words(d // 32))
    small = ops.counters_from_list(env.np_rng.integers(0, 4, size=d).astype(np.int64), cfg.cb)
    await env.load_region(addr(env, 3), small)
    await env.store_region(addr(env, 0), d // 8)          # clean start (reset)
    if op == "bundle":
        await env.execute("bundle", addr(env, 3, 200), addr(env, 3), addr(env, 2), d)
    else:
        await env.execute("clip", addr(env, 2, 200), addr(env, 3), 3, d)
    await env.issue_raw("search", addr(env, 2, 100), addr(env, 0), addr(env, 1), d=d, classes=n)
    await env.protocol.settle(env, "search", d, n)
    return int((await read(env, addr(env, 2, 100), cfg.row_bytes))[0])


@bug_test
async def test_bug_N3_search_after_bundle(dut):
    """N3: SEARCH right after BUNDLE (no transfer in between) scores the first class right.

    v1: the stale HVSIZE_READ_lat left by the bundle (HVSIZE x CB) rewinds the query pointer
    too early in the first class. Like N1 it shows only with two rows per class (R = 2).
    v1 signature: class 0 equals the query, class 1 is 5 bits away, and the answer is 1.
    """
    env = await setup(dut)
    got = await search_after(env, "bundle")
    verdict(dut._log, "N3 search after bundle", got == 0, signature=got == 1,
            observed=f"class 0 equals the query, the others are 5 away: returned {got}")


@bug_test
async def test_bug_N3_search_after_clip(dut):
    """N3 (found on the V9 silicon by P8): SEARCH right after CLIP, as after BUNDLE.

    CLIP leaves the same stale HVSIZE_READ_lat (HVSIZE x CB) as BUNDLE.
    v1 signature: class 0 equals the query, class 1 is 5 bits away, and the answer is 1.
    """
    env = await setup(dut)
    got = await search_after(env, "clip")
    verdict(dut._log, "N3 search after clip", got == 0, signature=got == 1,
            observed=f"class 0 equals the query, the others are 5 away: returned {got}")


# --- defects found on the V9 silicon by P8 (P8-jtag-report.md) ---------------------------------

async def bank_ends(env: HdcEnv, base: int, words: int, rows: int):
    """Load random data on the first and last ``rows`` rows of a block of ``words`` words."""
    simd = env.cfg.simd
    head = env.random_words(rows * simd)
    tail = env.random_words(rows * simd)
    await env.load_region(base, head)
    await env.load_region(base + 4 * (words - rows * simd), tail)
    return head, tail


async def read_ends(env: HdcEnv, base: int, words: int, rows: int):
    simd = env.cfg.simd
    head = await read(env, base, rows * env.cfg.row_bytes)
    tail = await read(env, base + 4 * (words - rows * simd), rows * env.cfg.row_bytes)
    return head, tail


@bug_test
async def test_bug_N4_bundle_64k(dut):
    """N4: a BUNDLE whose counter block fills a whole bank (2**AW bytes) executes.

    The v1 state machines compare only the low ADDR_WIDTH bits of the byte counts with zero.
    v1 signature (as on the V9 silicon at 64 KiB): RD is never written and the core is free
    afterwards. Only the first and last CB counter rows (one HV row each) are loaded and checked.
    """
    env = await setup(dut)
    cfg = env.cfg
    hvsize = cfg.spm_bytes // cfg.cb                  # counters = HVSIZE x CB = the whole bank
    d, words = 8 * hvsize, cfg.spm_bytes // 4
    acc_head, acc_tail = await bank_ends(env, cfg.base(1), words, cfg.cb)
    hv_head, hv_tail = await bank_ends(env, cfg.base(0), d // 32, 1)
    old_head, old_tail = await bank_ends(env, cfg.base(2), words, cfg.cb)
    await env.issue_raw("bundle", cfg.base(2), cfg.base(1), cfg.base(0), d=d)
    st = await settled_status(env, "bundle", d)
    hung = stuck(env)
    await env.reset()
    got_head, got_tail = await read_ends(env, cfg.base(2), words, cfg.cb)
    exp_head, _ = ops.bundle(acc_head, hv_head, cfg.cb, env.layout)
    exp_tail, _ = ops.bundle(acc_tail, hv_tail, cfg.cb, env.layout)
    executed = np.array_equal(got_head, exp_head) and np.array_equal(got_tail, exp_tail)
    untouched = np.array_equal(got_head, old_head) and np.array_equal(got_tail, old_tail)
    verdict(dut._log, "N4 BUNDLE of a whole bank", executed and not hung,
            signature=untouched and not hung and not reported_error(st),
            observed=f"HVSIZE = {hvsize} B, counters = {cfg.spm_bytes} B: RD "
                     f"{'untouched' if untouched else 'written' if executed else 'other'}, "
                     f"core {'busy' if hung else 'free'} afterwards")


@bug_test
async def test_bug_N4_clip_64k(dut):
    """N4: a CLIP whose counter block fills a whole bank (2**AW bytes) executes.

    v1 signature (as on the V9 silicon at 64 KiB): RD is never written and the core stays busy
    until a reset. Only the first and last output rows are checked.
    """
    env = await setup(dut)
    cfg = env.cfg
    hvsize = cfg.spm_bytes // cfg.cb
    d, words, n = 8 * hvsize, cfg.spm_bytes // 4, 3
    acc_head, acc_tail = await bank_ends(env, cfg.base(1), words, cfg.cb)
    old_head, old_tail = await bank_ends(env, cfg.base(2), d // 32, 1)
    await env.issue_raw("clip", cfg.base(2), cfg.base(1), n, d=d)
    st = await settled_status(env, "clip", d)
    hung = stuck(env)
    await env.reset()
    got_head, got_tail = await read_ends(env, cfg.base(2), d // 32, 1)
    executed = (np.array_equal(got_head, ops.clip(acc_head, n, cfg.cb, env.layout))
                and np.array_equal(got_tail, ops.clip(acc_tail, n, cfg.cb, env.layout)))
    untouched = np.array_equal(got_head, old_head) and np.array_equal(got_tail, old_tail)
    verdict(dut._log, "N4 CLIP of a whole bank", executed and not hung,
            signature=untouched and hung and not reported_error(st),
            observed=f"HVSIZE = {hvsize} B, counters = {cfg.spm_bytes} B: RD "
                     f"{'untouched' if untouched else 'written' if executed else 'other'}, "
                     f"core {'stuck busy' if hung else 'free'} afterwards")


@bug_test
async def test_bug_N4_search_64k(dut):
    """N4: a SEARCH whose classes fill a whole bank (16 classes of 2**AW / 16 bytes) executes.

    v1 signature (as on the V9 silicon at 64 KiB): RD is never written and the core stays busy
    until a reset. The query equals class 5.
    """
    env = await setup(dut)
    cfg = env.cfg
    n = 16
    hvsize = cfg.spm_bytes // n
    d = 8 * hvsize
    classes = env.random_words(n * d // 32)
    query = classes[5 * d // 32:6 * d // 32].copy()
    await env.load_region(cfg.base(0), query)
    await env.load_region(cfg.base(1), classes)
    rd = addr(env, 2, 8)
    canary = env.random_words(cfg.simd)
    await env.load_region(rd, canary)
    await env.store_region(cfg.base(0), cfg.row_bytes)   # the driver's store before a search
    await env.issue_raw("search", rd, cfg.base(0), cfg.base(1), d=d, classes=n)
    st = await settled_status(env, "search", d, n)
    hung = stuck(env)
    await env.reset()
    got = await read(env, rd, cfg.row_bytes)
    untouched = np.array_equal(got, canary)
    verdict(dut._log, "N4 SEARCH over a whole bank", int(got[0]) == 5 and not hung,
            signature=untouched and hung and not reported_error(st),
            observed=f"{n} classes of {hvsize} B = {cfg.spm_bytes} B: RD "
                     f"{'untouched' if untouched else 'written (' + str(int(got[0])) + ')'}, "
                     f"core {'stuck busy' if hung else 'free'} afterwards")


@bug_test
async def test_bug_N5_rejected_instruction_runs_later(dut):
    """N5: an instruction rejected by an exception never runs later.

    v1 (as on the V9 silicon): after the exception the core keeps re-checking the live
    registers, and the rejected BIND (both sources in bank 0) runs as soon as the operands of
    the next instruction, a SIM, make it legal: RD receives BIND(A, B) of the SIM's operands,
    then the SIM writes its distance in word 0 (or is lost, A.1, if the BIND still runs).
    """
    env = await setup(dut)
    cfg = env.cfg
    d = 2 * cfg.row_bits
    first_a, first_b = env.random_words(d // 32), env.random_words(d // 32)
    a, b = env.random_words(d // 32), env.random_words(d // 32)
    await env.load_region(addr(env, 0), first_a)
    await env.load_region(addr(env, 0, 16), first_b)
    await env.load_region(addr(env, 0, 32), a)
    await env.load_region(addr(env, 1), b)
    rd = addr(env, 2, 2)
    canary = env.random_words(d // 32)
    await env.load_region(rd, canary)
    await env.issue_raw("bind", addr(env, 3), addr(env, 0), addr(env, 0, 16), d=d)  # READ_SAME
    st = await settled_status(env, "bind", d)
    await env.issue_raw("sim", rd, addr(env, 0, 32), addr(env, 1), d=d)            # no reset
    await env.protocol.settle(env, "sim", d)
    await env.protocol.settle(env, "bind", d)
    got = await read(env, rd, d // 8)
    distance = ops.hamming(a, b)
    bound = ops.bind(a, b)
    expected = canary.copy()
    expected[0] = distance
    sim_ran = np.array_equal(got[1:], bound[1:]) and int(got[0]) == distance
    sim_lost = np.array_equal(got, bound)
    correct = reported_error(st) and np.array_equal(got, expected)
    rest = "= BIND of the SIM operands" if np.array_equal(got[1:], bound[1:]) else "other"
    word0 = ("the SIM distance" if int(got[0]) == distance
             else "the BIND word" if sim_lost else "other")
    verdict(dut._log, "N5 rejected BIND runs later", correct,
            signature=(sim_ran or sim_lost) and not reported_error(st),
            observed=f"{status_text(st)}; RD words 1.. "
                     f"{rest}, word 0 = {word0}")


@bug_test
async def test_bug_N5_hvsize_zero_deferred(dut):
    """N5: a BIND rejected for HVSIZE = 0 does not run when HVSIZE is written later.

    v1 signature (as on the V9 silicon): writing only HVSIZE makes the rejected BIND run, and
    RD receives its result.
    """
    env = await setup(dut)
    d = d_std(env)
    a, b = await bind_operands(env, d)
    canary = await read(env, addr(env, 2), d // 8)
    await env.write_reg(regs.HVSIZE, 0)
    await env.issue_raw("bind", addr(env, 2), addr(env, 0), addr(env, 1))
    st = await settled_status(env, "bind", d)
    await env.write_reg(regs.HVSIZE, d // 8)             # no opcode written
    await env.protocol.settle(env, "bind", d)
    got = await read(env, addr(env, 2), d // 8)
    ran = np.array_equal(got, ops.bind(a, b))
    correct = reported_error(st) and np.array_equal(got, canary)
    rd_text = ("= BIND(A, B), the rejected instruction ran" if ran
               else "untouched" if np.array_equal(got, canary) else "other")
    verdict(dut._log, "N5 HVSIZE = 0 deferred", correct, signature=ran and not reported_error(st),
            observed=f"{status_text(st)}; after writing only HVSIZE = {d // 8}: RD "
                     f"{rd_text}")


__all__: List[str] = []

# A name in EXPECTED_FAILURES or SIMULATION_FATAL with no test is an error (a stale name would
# silently stop expecting a failure): the import of this module fails and the run turns red.
check_expected_names(globals())
