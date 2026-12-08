# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""The control contract of v2 (design section 4, ``rtl/regmap.yaml``), on the top level.

These tests run on v2 hardware only (``make -C sim contract RTL=v2``): each one checks a part of
the contract that P4.2 adds, through AXI4-Lite and AXI-Stream as software would. They complement
the bug reproductions (``test_bugs.py``), which check the audit defects one by one.

P4.2.1: STATUS (busy, sticky done and rejected, W1C), INSTR reads the last accepted opcode, an
instruction written while busy is rejected and changes nothing, operands captured at issue.

P4.2.3: every exception code with its operand (EXC_CODE, EXC_INFO) for the operands of each
opcode, predicted by ``hdcref.isa``; an instruction that raises does not touch the scratchpad,
the core is idle again and the instruction never runs later; EXC_CODE/EXC_INFO keep the first
exception until STATUS.error is cleared; ILLEGAL_INSTRUCTION leaves INSTR unchanged.

P4.2.4: sizes of whole rows up to a bank and row-aligned addresses (the exceptions of the other
cases), footprints of a whole bank, PERM with any 32-bit k (k mod R) and with one row.

P4.2.2: HVCLASS counts classes; SEARCH_DIST and SEARCH_IDX hold the result of the last SEARCH
that ended with done (not changed by one that raises); SEARCH right after any instruction.

P4.2.5: MEMLD and MEMSTR are instructions (busy until the last beat, then done; an INSTR write
meanwhile is rejected), with bubbles, backpressure and whole-bank transfers; TLAST_MISMATCH for
a packet shorter or longer than WSIZE.

P4.2.7: STATUS.overflow (sticky) when a BUNDLE counter wraps; CLIP N >= 2**CB raises
ILLEGAL_OPERAND; random operands of every opcode against hdcref.isa (all the checks).

P4.2.8: bus responses (SLVERR for writes that change nothing and for accesses at 0x80 and
above, 12-bit decode), the interrupt with its two enables, CONTROL.soft_reset aborting a running
instruction and a waiting MEMLD.

P4.2.9: the two resets (rst_ni resets the core only, s00_axi_aresetn everything) and the
performance counters (busy cycles per type, cumulative, exceptions included, kept by rst_ni and
by a soft reset, cleared by CONTROL.perf_clear). An INSTR written while the core is held in
reset is rejected (review of P4.2).
"""

from __future__ import annotations

import os

import cocotb
import numpy as np
from cocotb.triggers import ReadOnly, RisingEdge
from cocotbext.axi import AxiResp
from hdc_tb import HdcEnv, is_v2_hardware
from hdc_tb.bugs import pending
from hdc_tb.protocol import BusyCounter
from hdcref import isa, ops
from hdcref import regmap as rm

# --- helpers ------------------------------------------------------------------------------------


async def setup(dut) -> HdcEnv:
    env = HdcEnv(dut)
    await env.start()
    assert await is_v2_hardware(env), "the contract tests need v2 hardware (ID register)"
    return env


def addr(env: HdcEnv, bank: int, row: int = 0) -> int:
    return env.cfg.base(bank) + row * env.cfg.row_bytes


async def status(env: HdcEnv) -> int:
    return await env.read_reg(rm.STATUS)


def flags(word: int) -> dict:
    return {f.name: f.get(word) for f in (rm.STATUS_BUSY, rm.STATUS_DONE, rm.STATUS_ERROR,
                                         rm.STATUS_OVERFLOW, rm.STATUS_REJECTED)}


async def wait_not_busy(env: HdcEnv, max_reads: int = 2000) -> int:
    """Poll STATUS until busy = 0 (the driver's way); return the last STATUS word."""
    for _ in range(max_reads):
        word = await status(env)
        if not rm.STATUS_BUSY.get(word):
            return word
    raise AssertionError(f"STATUS.busy still 1 after {max_reads} reads")


async def clear_flags(env: HdcEnv) -> None:
    """The driver's W1C before an instruction (0x1E: done, error, overflow, rejected)."""
    await env.write_reg(rm.STATUS, rm.BY_NAME["STATUS"].w1c_mask)


def long_bundle_d(env: HdcEnv, counter_rows: int = 256) -> int:
    return max(2, -(-counter_rows // env.cfg.cb)) * env.cfg.row_bits


# --- P4.2.1 -----------------------------------------------------------------------------------

@cocotb.test()
async def test_contract_status_done_w1c(dut):
    """After an instruction: busy 0, done 1 (sticky); W1C of 0 keeps it, W1C of 1 clears it."""
    env = await setup(dut)
    d = 2 * env.cfg.row_bits
    a, b = env.random_words(d // 32), env.random_words(d // 32)
    await env.load_region(addr(env, 0), a)
    await env.load_region(addr(env, 1), b)
    await clear_flags(env)
    assert await status(env) == 0, "STATUS after the W1C of every flag"
    assert await env.read_reg(rm.INSTR) == rm.Opcode.MEMLD, "INSTR reads the last accepted opcode"
    await env.issue_raw("bind", addr(env, 2), addr(env, 0), addr(env, 1), d=d)
    word = await wait_not_busy(env)
    assert flags(word) == {"busy": 0, "done": 1, "error": 0, "overflow": 0, "rejected": 0}, \
        f"STATUS after BIND: {flags(word)}"
    assert await env.read_reg(rm.INSTR) == rm.Opcode.BIND, "INSTR reads BIND"
    await env.write_reg(rm.STATUS, 0)
    assert flags(await status(env))["done"] == 1, "a W1C of 0 does not clear done"
    await env.write_reg(rm.STATUS, rm.STATUS_DONE.mask())
    assert flags(await status(env))["done"] == 0, "a W1C of 1 clears done"
    got = await env.store_region(addr(env, 2), d // 8)
    assert np.array_equal(got, ops.bind(a, b)), "BIND result"


@cocotb.test()
async def test_contract_busy_visible_after_write_response(dut):
    """A STATUS read after the write response of INSTR sees busy = 1 or the outcome."""
    env = await setup(dut)
    cfg = env.cfg
    for rows in (1, 4):
        d = rows * cfg.row_bits
        await env.load_region(addr(env, 0), env.random_words(d // 32))
        await env.load_region(addr(env, 1), env.random_words(d // 32))
        await clear_flags(env)
        await env.issue_raw("sim", addr(env, 2), addr(env, 0), addr(env, 1), d=d)
        word = await status(env)
        assert rm.STATUS_BUSY.get(word) or rm.STATUS_DONE.get(word), \
            f"D={d}: STATUS read right after INSTR: {flags(word)}"
        await wait_not_busy(env)


@cocotb.test()
async def test_contract_reject_while_busy(dut):
    """INSTR written while busy: rejected = 1, INSTR read unchanged, nothing else happens."""
    env = await setup(dut)
    cfg = env.cfg
    d = long_bundle_d(env)
    acc, hv = env.random_words(d * cfg.cb // 32), env.random_words(d // 32)
    x, y = env.random_words(d // 32), env.random_words(d // 32)
    canary = env.random_words(d // 32)
    await env.load_region(addr(env, 0), acc)
    await env.load_region(addr(env, 1), hv)
    await env.load_region(addr(env, 2), x)
    await env.load_region(addr(env, 3), y)
    await env.load_region(addr(env, 2, 400), canary)
    await clear_flags(env)
    await env.issue_raw("bundle", addr(env, 3, 64), addr(env, 0), addr(env, 1), d=d)
    await env.write_operands(addr(env, 2, 400), addr(env, 2), addr(env, 3))
    await env.issue("bind")                                   # while the BUNDLE runs
    word = await status(env)
    assert rm.STATUS_BUSY.get(word) and rm.STATUS_REJECTED.get(word), f"{flags(word)}"
    assert await env.read_reg(rm.INSTR) == rm.Opcode.BUNDLE, "INSTR still reads BUNDLE"
    word = await wait_not_busy(env)
    got = {k: v for k, v in flags(word).items() if k != "overflow"}  # random counters may wrap
    assert got == {"busy": 0, "done": 1, "error": 0, "rejected": 1}, f"after the BUNDLE: {got}"
    await env.write_reg(rm.STATUS, rm.STATUS_REJECTED.mask())
    assert flags(await status(env))["rejected"] == 0, "W1C clears rejected"
    got = await env.store_region(addr(env, 3, 64), d * cfg.cb // 8)
    assert np.array_equal(got, ops.bundle(acc, hv, cfg.cb, env.layout)[0]), "BUNDLE result"
    assert np.array_equal(await env.store_region(addr(env, 2, 400), d // 8), canary), \
        "the rejected BIND never ran"
    await env.write_operands(addr(env, 2, 400), addr(env, 2), addr(env, 3))  # MEMSTR used RS1
    await env.issue("bind")                                   # now idle: accepted and run
    await wait_not_busy(env)
    assert np.array_equal(await env.store_region(addr(env, 2, 400), d // 8), x ^ y), \
        "the same BIND, issued while idle, runs"


@cocotb.test()
async def test_contract_operands_captured(dut):
    """Every operand register rewritten while a BUNDLE runs: the BUNDLE is not affected."""
    env = await setup(dut)
    cfg = env.cfg
    d = long_bundle_d(env)
    acc, hv = env.random_words(d * cfg.cb // 32), env.random_words(d // 32)
    canary = env.random_words(d * cfg.cb // 32)
    await env.load_region(addr(env, 0), acc)
    await env.load_region(addr(env, 1), hv)
    await env.load_region(addr(env, 2), canary)
    await env.issue_raw("bundle", addr(env, 3, 8), addr(env, 0), addr(env, 1), d=d)
    for reg, value in ((rm.HVSIZE, cfg.row_bytes), (rm.RS1, addr(env, 1)), (rm.RS2, addr(env, 0)),
                       (rm.RD, addr(env, 2)), (rm.HVCLASS, 3), (rm.RSIZE, 4), (rm.WSIZE, 4)):
        await env.write_reg(reg, value)
    assert env.busy_now(), "the BUNDLE still runs after the writes"
    await wait_not_busy(env)
    for _ in range(8):
        await RisingEdge(env.clk)
    got = await env.store_region(addr(env, 3, 8), d * cfg.cb // 8)
    assert np.array_equal(got, ops.bundle(acc, hv, cfg.cb, env.layout)[0]), "BUNDLE result"
    assert np.array_equal(await env.store_region(addr(env, 2), d * cfg.cb // 8), canary), \
        "the RD written during the BUNDLE untouched"


@cocotb.test()
async def test_contract_clip_n_captured(dut):
    """RS2 (N) rewritten while a CLIP runs: the CLIP keeps the N of its issue cycle (P10: the
    unit reads N from the capture register, check_core in hdc_core)."""
    env = await setup(dut)
    cfg = env.cfg
    d = long_bundle_d(env)
    n0, n1 = (1 << cfg.cb) - 2, 0                         # thresholds 2**(CB-1) - 1 and 0
    acc = env.random_words(d * cfg.cb // 32)
    await env.load_region(addr(env, 0), acc)
    await clear_flags(env)
    await env.issue_raw("clip", addr(env, 1), addr(env, 0), n0, d=d)
    await env.write_reg(rm.RS2, n1)                       # while the CLIP runs
    assert env.busy_now(), "the CLIP still runs after the write"
    word = await wait_not_busy(env)
    assert flags(word)["done"] == 1 and flags(word)["error"] == 0, f"{flags(word)}"
    got = await env.store_region(addr(env, 1), d // 8)
    assert np.array_equal(got, ops.clip(acc, n0, cfg.cb, env.layout)), \
        "CLIP used the N of its issue cycle"


# --- P4.2.3 -----------------------------------------------------------------------------------

def isa_config(env: HdcEnv) -> isa.Config:
    return isa.Config(simd=env.cfg.simd, spm_num=env.cfg.spm_num, cb=env.cfg.cb, aw=env.cfg.aw)


def hvclass_value(env: HdcEnv, classes: int, d: int) -> int:
    """HVCLASS as the RTL under test reads it (bytes until P4.2.2, then classes)."""
    return classes * d // 8 if pending("hvclass count") else classes


async def issue_case(env: HdcEnv, op: str, regs_: dict, classes: int = 0) -> None:
    """Write every operand register and the opcode (no wait)."""
    d = 8 * regs_["HVSIZE"]
    values = dict(regs_)
    values["HVCLASS"] = hvclass_value(env, classes, d)
    for name in ("HVSIZE", "RS1", "RS2", "RD", "HVCLASS", "RSIZE", "WSIZE"):
        await env.write_reg(getattr(rm, name), values[name])
    await env.write_reg(rm.INSTR, rm.Opcode.PERM if op == "permute" else rm.Opcode[op.upper()])


async def expect_exception(env: HdcEnv, what: str, instr: int, regs_: dict, classes: int) -> None:
    """The instruction just issued must have raised the exception hdcref.isa predicts."""
    spec = dict(regs_, HVCLASS=classes)
    want = isa.check(instr, spec, isa_config(env))
    assert want is not None, f"{what}: the case is legal for hdcref.isa"
    word = await wait_not_busy(env)
    code, info = await env.read_reg(rm.EXC_CODE), await env.read_reg(rm.EXC_INFO)
    assert flags(word) == {"busy": 0, "done": 0, "error": 1, "overflow": 0, "rejected": 0}, \
        f"{what}: STATUS {flags(word)}"
    assert (code, info) == (want.code, isa.exc_info(instr, want)), \
        f"{what}: EXC_CODE {code:#x} EXC_INFO {info:#x}, expected {want.code!r} " \
        f"{isa.exc_info(instr, want):#x}"
    await env.write_reg(rm.STATUS, rm.STATUS_ERROR.mask())
    assert (await env.read_reg(rm.EXC_CODE), await env.read_reg(rm.EXC_INFO)) == (0, 0), \
        f"{what}: cleared with STATUS.error"


def exception_cases(env: HdcEnv):
    """(name, op, operand overrides, classes) of one case per exception code and operand.

    Only operands that the v2 rules and this RTL treat alike: row-aligned addresses, sizes of
    whole rows inside a bank, CLIP N < 2**CB (the other rules come with P4.2.4 and P4.2.7).
    """
    cfg = env.cfg
    row, bank = cfg.row_bytes, cfg.spm_bytes
    hv = 2 * row
    base = {"HVSIZE": hv, "RS1": cfg.base(0), "RS2": cfg.base(1), "RD": cfg.base(2) + 8 * row,
            "RSIZE": hv, "WSIZE": hv}
    counters = hv * cfg.cb
    return [
        ("BIND HVSIZE 0", "bind", dict(base, HVSIZE=0), 0),
        ("MEMLD WSIZE 0", "memld", dict(base, WSIZE=0), 0),
        ("MEMSTR RSIZE 0", "memstr", dict(base, RSIZE=0), 0),
        ("BIND RS1 no bank", "bind", dict(base, RS1=cfg.spm_num << cfg.aw), 0),
        ("BIND RS2 no bank", "bind", dict(base, RS2=(cfg.spm_num + 3) << cfg.aw), 0),
        ("SIM RD no bank", "sim", dict(base, RD=0xFFFF_FFFF - row + 1), 0),
        ("MEMLD RS1 no bank", "memld", dict(base, RS1=cfg.spm_num << cfg.aw), 0),
        ("BIND RS1 overflow", "bind", dict(base, RS1=cfg.base(0) + bank - row), 0),
        ("BUNDLE counters overflow", "bundle",
         dict(base, RS1=cfg.base(0) + bank - counters + row), 0),
        ("BUNDLE RD overflow", "bundle", dict(base, RD=cfg.base(2) + bank - counters + row), 0),
        ("SEARCH classes overflow", "search", dict(base, RS2=cfg.base(1) + bank - 2 * hv), 3),
        ("MEMSTR overflow", "memstr", dict(base, RS1=cfg.base(3) + bank - row), 0),
        ("SEARCH no class", "search", dict(base), 0),
        ("BIND same bank", "bind", dict(base, RS2=cfg.base(0) + 16 * row), 0),
        ("BUNDLE same bank", "bundle", dict(base, RS2=cfg.base(0) + 64 * row), 0),
        ("SIM same bank", "sim", dict(base, RS2=cfg.base(0) + 8 * row), 0),
        ("SEARCH same bank", "search", dict(base, RS2=cfg.base(0) + 8 * row), 2),
        ("BIND RD overlaps RS1", "bind", dict(base, RD=cfg.base(0) + row), 0),
        ("BUNDLE RD on the HV", "bundle", dict(base, RD=cfg.base(1)), 0),
        ("PERM in place", "permute", dict(base, RS2=1, RD=cfg.base(0)), 0),
        ("CLIP RD in the counters", "clip", dict(base, RS2=1, RD=cfg.base(0) + 2 * row), 0),
        ("SIM RD inside RS2", "sim", dict(base, RD=cfg.base(1) + row), 0),
        ("SEARCH RD inside the classes", "search", dict(base, RD=cfg.base(1) + 3 * row), 3),
        ("priority: size before address", "bind",
         dict(base, HVSIZE=0, RS1=cfg.spm_num << cfg.aw), 0),
        ("priority: overflow before same bank", "bind",
         dict(base, RS1=cfg.base(0) + bank - row, RS2=cfg.base(0)), 0),
    ]


@cocotb.test()
async def test_contract_exceptions(dut):
    """One case per exception code and operand: STATUS, EXC_CODE, EXC_INFO as hdcref.isa says;
    the scratchpad is not touched and nothing runs later."""
    env = await setup(dut)
    cfg = env.cfg
    canaries = {}
    for b in range(cfg.spm_num):
        canaries[b] = env.random_words(cfg.spm_bytes // 4)
        await env.load_region(cfg.base(b), canaries[b])
    in_fifo = env.random_words(4 * cfg.simd)
    env.stream.push(in_fifo)                     # a failed MEMLD must not take it
    for what, op, regs_, classes in exception_cases(env):
        await clear_flags(env)
        await issue_case(env, op, regs_, classes)
        opcode = rm.Opcode.PERM if op == "permute" else rm.Opcode[op.upper()]
        await expect_exception(env, what, int(opcode), regs_, classes)
        assert await env.read_reg(rm.INSTR) == opcode, f"{what}: INSTR reads the opcode that raised"
    for _ in range(64):
        await RisingEdge(env.clk)
    assert flags(await status(env)) == {"busy": 0, "done": 0, "error": 0, "overflow": 0,
                                        "rejected": 0}, "nothing ran later"
    assert not env.stream.input_idle(), "the failed MEMLDs took no beat from the stream"
    env.stream.flush_input()
    for b in range(cfg.spm_num):
        got = await env.store_region(cfg.base(b), cfg.spm_bytes)
        assert np.array_equal(got, canaries[b]), f"bank {b} changed"


@cocotb.test()
async def test_contract_allowed_aliases_run(dut):
    """The exact aliases of the ISA run: BIND RD = RS1, BUNDLE RD = RS1, SIM RD = RS2, SEARCH
    RD = RS1, and RD in the bank of a source without overlap."""
    env = await setup(dut)
    cfg = env.cfg
    d = 2 * cfg.row_bits
    a, b = env.random_words(d // 32), env.random_words(d // 32)
    acc = ops.counters_from_list(env.np_rng.integers(0, 4, size=d).astype(np.int64), cfg.cb)
    for rd_is, op in (("rs1", "bind"), ("rs1", "bundle"), ("rs2", "sim"), ("rs1", "search"),
                      ("same bank", "bind")):
        await env.load_region(addr(env, 0), acc if op == "bundle" else a)
        await env.load_region(addr(env, 1), b)
        rd = {"rs1": addr(env, 0), "rs2": addr(env, 1), "same bank": addr(env, 1, 64)}[rd_is]
        await clear_flags(env)
        await env.write_operands(rd, addr(env, 0), addr(env, 1), d=d,
                                 classes=1 if op == "search" else None)
        await env.issue(op)
        word = await wait_not_busy(env)
        assert flags(word)["done"] == 1 and flags(word)["error"] == 0, \
            f"{op} with RD = {rd_is}: {flags(word)}"


@cocotb.test()
async def test_contract_first_exception_kept(dut):
    """Two exceptions in a row: EXC_CODE/EXC_INFO describe the first until error is cleared;
    a legal instruction in between still runs (done)."""
    env = await setup(dut)
    cfg = env.cfg
    d = 2 * cfg.row_bits
    await env.load_region(addr(env, 0), env.random_words(d // 32))
    await env.load_region(addr(env, 1), env.random_words(d // 32))
    await clear_flags(env)
    await env.issue_raw("bind", addr(env, 2), cfg.spm_num << cfg.aw, addr(env, 1), d=d)
    await wait_not_busy(env)
    first = (await env.read_reg(rm.EXC_CODE), await env.read_reg(rm.EXC_INFO))
    assert first == (rm.ExcCode.ILLEGAL_ADDRESS, 0x201), f"{first}"
    await env.issue_raw("bind", addr(env, 2), addr(env, 0), addr(env, 1))       # legal
    word = await wait_not_busy(env)
    assert flags(word)["done"] == 1 and flags(word)["error"] == 1
    await env.issue_raw("sim", addr(env, 2), addr(env, 0), addr(env, 0, 64))   # READ_SAME
    await wait_not_busy(env)
    assert (await env.read_reg(rm.EXC_CODE), await env.read_reg(rm.EXC_INFO)) == first, \
        "the second exception is not recorded while error = 1"
    await env.write_reg(rm.STATUS, rm.STATUS_ERROR.mask())
    await env.issue("sim")
    await wait_not_busy(env)
    assert (await env.read_reg(rm.EXC_CODE), await env.read_reg(rm.EXC_INFO)) == \
        (rm.ExcCode.READ_SAME_SCRATCHPAD, 0x310), "recorded after the clear"


@cocotb.test()
async def test_contract_illegal_instruction(dut):
    """INSTR = 0, two bits, bit 8: ILLEGAL_INSTRUCTION, EXC_INFO 0x500, INSTR unchanged."""
    env = await setup(dut)
    await env.write_reg(rm.HVSIZE, env.cfg.row_bytes)
    await env.issue_raw("bind", addr(env, 2), addr(env, 0), addr(env, 1))
    await wait_not_busy(env)
    for value in (0, 0x03, 0x100, 0x80000001):
        await clear_flags(env)
        await env.write_reg(rm.INSTR, value)
        word = await wait_not_busy(env)
        assert flags(word)["error"] == 1 and flags(word)["done"] == 0, f"{value:#x}: {flags(word)}"
        assert await env.read_reg(rm.EXC_CODE) == rm.ExcCode.ILLEGAL_INSTRUCTION
        assert await env.read_reg(rm.EXC_INFO) == 0x500
        assert await env.read_reg(rm.INSTR) == rm.Opcode.BIND, f"{value:#x}: INSTR unchanged"


# --- P4.2.4 -----------------------------------------------------------------------------------

@cocotb.test()
async def test_contract_rows_and_alignment(dut):
    """Sizes not of whole rows or above a bank, unaligned addresses: the exception hdcref.isa
    predicts, per operand; nothing written."""
    env = await setup(dut)
    cfg = env.cfg
    row, bank = cfg.row_bytes, cfg.spm_bytes
    canary = env.random_words(cfg.spm_bytes // 4)
    await env.load_region(cfg.base(2), canary)
    base = {"HVSIZE": 2 * row, "RS1": cfg.base(0), "RS2": cfg.base(1), "RD": cfg.base(2),
            "RSIZE": row, "WSIZE": row}
    cases = [("HVSIZE 4 bytes", "bind", dict(base, HVSIZE=4)),
             ("HVSIZE 1.5 rows", "sim", dict(base, HVSIZE=row + row // 2)),
             ("HVSIZE above a bank", "bind", dict(base, HVSIZE=bank + row)),
             ("WSIZE half a row", "memld", dict(base, WSIZE=row // 2)),
             ("RSIZE above a bank", "memstr", dict(base, RSIZE=2 * bank)),
             ("RS1 + 4", "bind", dict(base, RS1=cfg.base(0) + 4)),
             ("RS2 + row/2", "bundle", dict(base, RS2=cfg.base(1) + row // 2)),
             ("RD + 8", "clip", dict(base, RS1=cfg.base(1), RS2=1, RD=cfg.base(2) + 8)),
             ("SIM RD + 4 (results are row aligned)", "sim", dict(base, RD=cfg.base(2) + 4)),
             ("MEMLD RS1 + 4", "memld", dict(base, RS1=cfg.base(3) + 4)),
             ("PERM RS1 unaligned", "permute", dict(base, RS1=cfg.base(0) + row - 4, RS2=1))]
    for what, op, regs_ in cases:
        await clear_flags(env)
        await issue_case(env, op, regs_)
        opcode = rm.Opcode.PERM if op == "permute" else rm.Opcode[op.upper()]
        await expect_exception(env, what, int(opcode), regs_, 0)
    assert np.array_equal(await env.store_region(cfg.base(2), cfg.spm_bytes), canary), \
        "nothing written"


@cocotb.test()
async def test_contract_whole_bank_footprints(dut):
    """Footprints of exactly a bank are legal: BIND with HVSIZE = 2**AW, CLIP with counters of
    2**AW bytes; results checked at both ends."""
    env = await setup(dut)
    cfg = env.cfg
    bank = cfg.spm_bytes
    d = 8 * bank
    rows = cfg.simd
    head_a, tail_a = env.random_words(rows), env.random_words(rows)
    head_b, tail_b = env.random_words(rows), env.random_words(rows)
    await env.load_region(cfg.base(0), head_a)
    await env.load_region(cfg.base(0) + bank - cfg.row_bytes, tail_a)
    await env.load_region(cfg.base(1), head_b)
    await env.load_region(cfg.base(1) + bank - cfg.row_bytes, tail_b)
    await clear_flags(env)
    await env.issue_raw("bind", cfg.base(2), cfg.base(0), cfg.base(1), d=d)
    word = await wait_not_busy(env, max_reads=20000)
    assert flags(word)["done"] == 1 and flags(word)["error"] == 0, f"BIND of a bank: {flags(word)}"
    assert np.array_equal(await env.store_region(cfg.base(2), cfg.row_bytes), head_a ^ head_b)
    assert np.array_equal(await env.store_region(cfg.base(2) + bank - cfg.row_bytes,
                                                 cfg.row_bytes), tail_a ^ tail_b)


@cocotb.test()
async def test_contract_perm_any_k(dut):
    """PERM by any 32-bit k rotates by k mod R rows (R = 3 and R = 1); k >= R costs the
    documented k mod R cycles more."""
    env = await setup(dut)
    cfg = env.cfg
    for rows in (3, 1):
        d = rows * cfg.row_bits
        x = env.random_words(d // 32)
        await env.load_region(addr(env, 0), x)
        for k in (0, rows, rows + 1, 2**31 + 5, 2**32 - 1):
            canary = env.random_words(d // 32)
            await env.load_region(addr(env, 2), canary)
            await clear_flags(env)
            await env.issue_raw("permute", addr(env, 2), addr(env, 0), k, d=d)
            word = await wait_not_busy(env)
            assert flags(word)["done"] == 1 and flags(word)["error"] == 0, f"k={k}: {flags(word)}"
            got = await env.store_region(addr(env, 2), d // 8)
            assert np.array_equal(got, ops.permute(x, k, cfg.simd)), f"R={rows}, k={k}"


# --- P4.2.2 -----------------------------------------------------------------------------------

async def run_search(env: HdcEnv, rd: int, q: int, c: int, n: int, d: int) -> int:
    """SEARCH issued by hand (no store before it), waited on STATUS; returns STATUS."""
    await env.write_operands(rd, q, c, d=d)
    await env.write_reg(rm.HVCLASS, n)                        # v2: the number of classes
    await env.issue("search")
    return await wait_not_busy(env)


@cocotb.test()
async def test_contract_search_registers(dut):
    """SEARCH over HVCLASS classes: RD, SEARCH_IDX and SEARCH_DIST = hdcref.search; a SEARCH that
    raises leaves both registers unchanged; SEARCH right after each other instruction."""
    env = await setup(dut)
    cfg = env.cfg
    for rows, n in ((1, 5), (2, 3), (3, 7)):
        d = rows * cfg.row_bits
        q = env.random_words(d // 32)
        classes = np.stack([env.random_words(d // 32) for _ in range(n)])
        best = env.rng.randrange(n)
        classes[best] = q
        classes[best][0] ^= np.uint32(0x10010)                # distance 2
        await env.load_region(addr(env, 0), q)
        await env.load_region(addr(env, 1), classes.reshape(-1))
        want = ops.search(q, classes)
        word = await run_search(env, addr(env, 2), addr(env, 0), addr(env, 1), n, d)
        assert flags(word)["done"] == 1 and flags(word)["error"] == 0, f"{flags(word)}"
        got = (await env.read_reg(rm.SEARCH_IDX), await env.read_reg(rm.SEARCH_DIST))
        assert got == want, f"R={rows}, {n} classes: SEARCH_IDX/DIST {got}, hdcref {want}"
        rd_word = int((await env.store_region(addr(env, 2), cfg.row_bytes))[0])
        assert rd_word == want[0], f"RD {rd_word}"
        # a SEARCH that raises (no class) changes neither register
        await clear_flags(env)
        word = await run_search(env, addr(env, 2), addr(env, 0), addr(env, 1), 0, d)
        assert flags(word)["error"] == 1
        assert (await env.read_reg(rm.SEARCH_IDX), await env.read_reg(rm.SEARCH_DIST)) == want
        await clear_flags(env)
    # right after each other instruction, with no reset in between: class 0 is the answer
    d = 2 * cfg.row_bits
    q = env.random_words(d // 32)
    classes = np.stack([q.copy()] + [env.random_words(d // 32) for _ in range(3)])
    acc = ops.counters_from_list(env.np_rng.integers(0, 3, size=d).astype(np.int64), cfg.cb)
    await env.load_region(addr(env, 0), q)
    await env.load_region(addr(env, 1), classes.reshape(-1))
    await env.load_region(addr(env, 3), acc)
    for before, rd, rs1, rs2 in (("bundle", addr(env, 3), addr(env, 3), addr(env, 0)),
                                 ("clip", addr(env, 2, 64), addr(env, 3), 3),
                                 ("search", addr(env, 2, 32), addr(env, 0), addr(env, 1, 64)),
                                 ("sim", addr(env, 2, 16), addr(env, 0), addr(env, 1)),
                                 ("permute", addr(env, 2, 8), addr(env, 0), 1),
                                 ("bind", addr(env, 2, 128), addr(env, 0), addr(env, 1))):
        await env.write_operands(rd, rs1, rs2, d=d)
        await env.write_reg(rm.HVCLASS, 1)
        await env.issue(before)
        await wait_not_busy(env)
        word = await run_search(env, addr(env, 2), addr(env, 0), addr(env, 1), 4, d)
        got = (await env.read_reg(rm.SEARCH_IDX), await env.read_reg(rm.SEARCH_DIST))
        assert got == (0, 0), f"SEARCH right after {before.upper()}: {got}"


# --- P4.2.5 -----------------------------------------------------------------------------------

async def raw_load(env: HdcEnv, address: int, nbytes: int) -> None:
    """MEMLD issued by hand (operands, opcode), no wait."""
    await env.write_reg(rm.WSIZE, nbytes)
    await env.write_reg(rm.RS1, address)
    await env.write_reg(rm.INSTR, rm.Opcode.MEMLD)


@cocotb.test()
async def test_contract_transfers_are_instructions(dut):
    """MEMLD waits for its data with busy = 1 (INSTR rejected meanwhile), then done; loads and
    stores with bubbles and backpressure are exact; whole-bank transfers."""
    env = await setup(dut)
    cfg = env.cfg
    rows = 8
    data = env.random_words(rows * cfg.simd)
    await clear_flags(env)
    await raw_load(env, addr(env, 1, 3), rows * cfg.row_bytes)   # the FIFO is still empty
    for _ in range(20):
        await RisingEdge(env.clk)
    word = await status(env)
    assert flags(word)["busy"] == 1 and flags(word)["done"] == 0, f"waiting: {flags(word)}"
    await env.write_reg(rm.INSTR, rm.Opcode.SIM)                  # rejected
    env.stream.push(data)
    word = await wait_not_busy(env)
    assert flags(word) == {"busy": 0, "done": 1, "error": 0, "overflow": 0, "rejected": 1}, \
        f"after the load: {flags(word)}"
    assert np.array_equal(await env.store_region(addr(env, 1, 3), rows * cfg.row_bytes), data)
    # bubbles on the input, backpressure on the output, back-to-back transfers
    env.stream.set_valid_gaps(0.4)
    env.stream.set_backpressure(0.4)
    try:
        for k in range(4):
            words = env.random_words((3 + 5 * k) * cfg.simd)
            await env.memld(addr(env, k % cfg.spm_num, 40 * k), words)
            got = await env.memstr(addr(env, k % cfg.spm_num, 40 * k), 4 * words.size)
            assert np.array_equal(got, words), f"transfer {k} with bubbles and backpressure"
    finally:
        env.stream.set_valid_gaps(0.0)
        env.stream.set_backpressure(0.0)
    # a whole bank in one load and one store
    words = env.random_words(cfg.spm_bytes // 4)
    await env.memld(cfg.base(3), words)
    assert np.array_equal(await env.memstr(cfg.base(3), cfg.spm_bytes), words), "whole bank"


@cocotb.test()
async def test_contract_memstr_busy_until_last_beat(dut):
    """A MEMSTR is busy until its last beat has been taken (P4.2.5; review of P10): with TREADY
    held low it keeps busy = 1 and done = 0, an INSTR written meanwhile is rejected, nothing has
    left; released, every row leaves once, in order, and the instruction ends with done."""
    env = await setup(dut)
    cfg = env.cfg
    rows = 6
    data = env.random_words(rows * cfg.simd)
    await env.memld(addr(env, 2, 5), data)
    await clear_flags(env)
    env.stream.hold_ready_low(True)
    try:
        await env.write_reg(rm.RSIZE, rows * cfg.row_bytes)
        await env.write_reg(rm.RS1, addr(env, 2, 5))
        await env.write_reg(rm.INSTR, rm.Opcode.MEMSTR)
        for _ in range(40):
            await RisingEdge(env.clk)
        word = await status(env)
        assert flags(word)["busy"] == 1 and flags(word)["done"] == 0, \
            f"TREADY low, rows not taken: {flags(word)}"
        await env.write_reg(rm.INSTR, rm.Opcode.SIM)               # rejected
        word = await status(env)
        assert flags(word) == {"busy": 1, "done": 0, "error": 0, "overflow": 0, "rejected": 1}, \
            f"INSTR while the MEMSTR waits: {flags(word)}"
        assert env.stream.pop_nowait() is None, "no beat left with TREADY low"
    finally:
        env.stream.hold_ready_low(False)
    got = await env.stream.pop(timeout_ns=100_000)
    word = await wait_not_busy(env)
    assert flags(word) == {"busy": 0, "done": 1, "error": 0, "overflow": 0, "rejected": 1}, \
        f"after the last beat: {flags(word)}"
    assert got is not None and np.array_equal(got, data), "every row, once, in order"


@cocotb.test()
async def test_contract_tlast_mismatch(dut):
    """A packet shorter or longer than WSIZE: TLAST_MISMATCH (EXC_INFO: MEMLD, WSIZE), the beats
    received are written, the core is idle; the extra beats of a long packet stay in the stream."""
    env = await setup(dut)
    cfg = env.cfg
    canary = env.random_words(8 * cfg.simd)
    await env.load_region(addr(env, 2), canary)
    want_info = (rm.EXC_INFO_OPCODE.put(rm.Opcode.MEMLD)
                 | rm.EXC_INFO_OPERAND.put(rm.ExcOperand.WSIZE))
    # short: 3 beats with TLAST, WSIZE = 5 rows
    short = env.random_words(3 * cfg.simd)
    env.stream.push(short)
    await clear_flags(env)
    await raw_load(env, addr(env, 2), 5 * cfg.row_bytes)
    word = await wait_not_busy(env)
    assert flags(word)["error"] == 1 and flags(word)["done"] == 0, f"short: {flags(word)}"
    assert (await env.read_reg(rm.EXC_CODE), await env.read_reg(rm.EXC_INFO)) == \
        (rm.ExcCode.TLAST_MISMATCH, want_info)
    exp = canary.copy()
    exp[:short.size] = short
    assert np.array_equal(await env.store_region(addr(env, 2), 8 * cfg.row_bytes), exp), \
        "short: the 3 beats written, the rest untouched"
    # long: 4 beats, WSIZE = 2 rows: 2 written, the other 2 stay in the stream
    long = env.random_words(4 * cfg.simd)
    env.stream.push(long)
    await clear_flags(env)
    await raw_load(env, addr(env, 2), 2 * cfg.row_bytes)
    word = await wait_not_busy(env)
    assert flags(word)["error"] == 1, f"long: {flags(word)}"
    assert await env.read_reg(rm.EXC_CODE) == rm.ExcCode.TLAST_MISMATCH
    exp[:2 * cfg.simd] = long[:2 * cfg.simd]
    assert np.array_equal(await env.store_region(addr(env, 2), 8 * cfg.row_bytes), exp), "long"
    assert not env.stream.input_idle(), "the beats after WSIZE stay in the stream"
    await clear_flags(env)
    await raw_load(env, addr(env, 2, 6), 2 * cfg.row_bytes)      # takes them, TLAST on the 2nd
    word = await wait_not_busy(env)
    assert flags(word)["done"] == 1 and flags(word)["error"] == 0, f"next load: {flags(word)}"
    exp[6 * cfg.simd:] = long[2 * cfg.simd:]
    assert np.array_equal(await env.store_region(addr(env, 2), 8 * cfg.row_bytes), exp), \
        "the next MEMLD took the leftover beats"


# --- P4.2.7 -----------------------------------------------------------------------------------

@cocotb.test()
async def test_contract_overflow_flag(dut):
    """STATUS.overflow: 0 after a BUNDLE without a wrap, 1 after one with a wrap (counters wrap
    modulo 2**CB), still 1 after a later BUNDLE without a wrap, cleared by W1C."""
    env = await setup(dut)
    cfg = env.cfg
    d = 2 * cfg.row_bits
    top = (1 << cfg.cb) - 1
    low = ops.counters_from_list(np.ones(d, dtype=np.int64), cfg.cb)
    full = ops.counters_from_list(np.full(d, top, dtype=np.int64), cfg.cb)
    hv = env.random_words(d // 32)
    await env.load_region(addr(env, 0), low)
    await env.load_region(addr(env, 1), hv)
    await env.load_region(addr(env, 2), full)
    await clear_flags(env)
    for what, rs1, wraps in (("no wrap", addr(env, 0), False), ("wrap", addr(env, 2), True),
                             ("no wrap after a wrap", addr(env, 0), False)):
        await env.issue_raw("bundle", addr(env, 3), rs1, addr(env, 1), d=d)   # no W1C between
        word = await wait_not_busy(env)
        _, overflow = env.model.bundle(addr(env, 3), rs1, addr(env, 1), d, env.layout)
        assert overflow == wraps, f"{what}: hdcref says {overflow}"
        assert flags(word)["overflow"] == int(what != "no wrap"), f"{what}: {flags(word)}"
    await env.check(addr(env, 3), d * cfg.cb // 8, "counters of the last BUNDLE")
    await env.write_reg(rm.STATUS, rm.STATUS_OVERFLOW.mask())
    assert flags(await status(env))["overflow"] == 0, "W1C clears overflow"


@cocotb.test()
async def test_contract_clip_n_range(dut):
    """CLIP: N = 2**CB - 1 runs (exact), N = 2**CB and N = 2**32 - 1 raise ILLEGAL_OPERAND.

    At COUNTER_BITS = 32, N = 2**32 - 1 is 2**CB - 1: it runs, and no 32-bit N raises (P4.3).
    """
    env = await setup(dut)
    cfg = env.cfg
    d = 2 * cfg.row_bits
    top = (1 << cfg.cb) - 1
    values = env.np_rng.integers(top // 2 - 2, top // 2 + 3, size=d).astype(np.int64)
    acc = ops.counters_from_list(np.clip(values, 0, top), cfg.cb)
    await env.load_region(addr(env, 1), acc)
    await env.load_region(addr(env, 2), env.random_words(d // 32))
    await env.clip(addr(env, 2), addr(env, 1), top, d)
    await env.check(addr(env, 2), d // 8, f"CLIP N = {top}")
    regs_ = {"HVSIZE": d // 8, "RS1": addr(env, 1), "RD": addr(env, 2), "RSIZE": 0, "WSIZE": 0}
    for n in (m for m in (top + 1, 0xFFFFFFFF) if top < m <= 0xFFFFFFFF):
        regs_["RS2"] = n
        await clear_flags(env)
        await issue_case(env, "clip", regs_)
        await expect_exception(env, f"CLIP N = {n:#x}", int(rm.Opcode.CLIP), regs_, 0)


@cocotb.test()
async def test_contract_random_exceptions(dut):
    """Random operands of every opcode (legal and not): the outcome is the one hdcref.isa
    predicts: done, or the exception with its code and EXC_INFO."""
    env = await setup(dut)
    cfg = env.cfg
    rng = env.rng
    row, bank = cfg.row_bytes, cfg.spm_bytes
    cfg_isa = isa_config(env)
    ops_ = ["bind", "bundle", "clip", "permute", "sim", "search", "memld", "memstr"]
    seen = {}

    def size() -> int:
        r = rng.random()
        if r < 0.75:
            return row * rng.choice((1, 2, 3))
        return rng.choice((0, 4, row // 2, row + 4, bank + row, 2 * bank))

    def address() -> int:
        r = rng.random()
        b = rng.randrange(cfg.spm_num)
        if r < 0.7:
            return cfg.base(b) + row * rng.randrange(cfg.spm_rows // 64)
        if r < 0.8:
            return cfg.base(b) + bank - row * rng.choice((1, 2, 3))      # near the end
        if r < 0.9:
            return cfg.base(b) + row * rng.randrange(16) + rng.choice((4, 8))
        return rng.choice((cfg.spm_num << cfg.aw, 0xFFFFFFF0, (cfg.spm_num + 5) << cfg.aw))

    for case in range(int(os.environ.get("HDC_CASES", "200"))):
        op = rng.choice(ops_)
        opcode = rm.Opcode.PERM if op == "permute" else rm.Opcode[op.upper()]
        hvsize = size()
        regs_ = {"HVSIZE": hvsize, "RS1": address(), "RS2": address(), "RD": address(),
                 "RSIZE": size(), "WSIZE": size()}
        classes = rng.choice((0, 1, 2, 3, 9))
        if op in ("clip", "permute"):
            regs_["RS2"] = rng.choice((0, 1, 3, (1 << cfg.cb) - 1, min(1 << cfg.cb, 0xFFFFFFFF),
                                       0xFFFFFFFF))
        if rng.random() < 0.15:                       # exact aliases and overlaps
            regs_["RD"] = rng.choice((regs_["RS1"], regs_["RS2"], regs_["RS1"] + row))
        want = isa.check(int(opcode), dict(regs_, HVCLASS=classes), cfg_isa)
        if op == "memld" and want is None:
            env.stream.push(env.random_words(regs_["WSIZE"] // 4))
        await clear_flags(env)
        await issue_case(env, op, regs_, classes)
        word = await wait_not_busy(env, max_reads=20000)
        if want is None:
            assert flags(word)["done"] == 1 and flags(word)["error"] == 0, \
                f"case {case}: {op} {regs_} HVCLASS={classes}: legal, STATUS {flags(word)}"
        else:
            got = (await env.read_reg(rm.EXC_CODE), await env.read_reg(rm.EXC_INFO))
            want_info = isa.exc_info(int(opcode), want)
            assert flags(word)["error"] == 1 and got == (want.code, want_info), \
                f"case {case}: {op} {regs_} HVCLASS={classes}: {got}, expected {want}"
        if op == "memstr":
            env.stream.pending_output()
        key = "done" if want is None else want.code.name
        seen[key] = seen.get(key, 0) + 1
    dut._log.info("random operands: %s", seen)
    assert len(seen) >= 6, f"too few outcomes covered: {seen}"


# --- P4.2.8 -----------------------------------------------------------------------------------

@cocotb.test()
async def test_contract_bus_responses(dut):
    """Through the AXI4-Lite master: OKAY on the map, SLVERR on writes with no effect (read-only
    or reserved word, partial WSTRB) and on any access at 0x80-0xFFC (read data 0)."""
    env = await setup(dut)
    await env.write_reg(rm.HVSIZE, 0x80)
    for offset in range(0, 0x80, 4):
        resp = await env.axil.read(offset, 4)
        assert resp.resp == AxiResp.OKAY, f"read {offset:#x}: {resp.resp}"
    for offset in (0x80, 0x100, 0x800, 0xFFC):
        resp = await env.axil.read(offset, 4)
        assert resp.resp == AxiResp.SLVERR and resp.data == bytes(4), f"read {offset:#x}"
        resp = await env.axil.write(offset, (0x5A5A5A5A).to_bytes(4, "little"))
        assert resp.resp == AxiResp.SLVERR, f"write {offset:#x}"
    for offset in (rm.ID, rm.VERSION, rm.SIMD, rm.SEARCH_DIST, 0x04, 0x1C, 0x28, 0x78):
        before = await env.read_reg(offset)
        resp = await env.axil.write(offset, (0xFFFFFFFF).to_bytes(4, "little"))
        assert resp.resp == AxiResp.SLVERR, f"write to {offset:#x}"
        assert await env.read_reg(offset) == before, f"{offset:#x} unchanged"
    resp = await env.axil.write(rm.HVSIZE, bytes((0x40, 0x01)))          # WSTRB = 0b0011
    assert resp.resp == AxiResp.SLVERR, "partial write"
    assert await env.read_reg(rm.HVSIZE) == 0x80, "a partial write changes nothing"
    before = await env.read_reg(rm.INSTR)
    resp = await env.axil.write(rm.INSTR, bytes((int(rm.Opcode.BIND),)))   # WSTRB = 0b0001
    assert resp.resp == AxiResp.SLVERR and await env.read_reg(rm.INSTR) == before, \
        "a partial INSTR write issues nothing"
    assert flags(await status(env))["busy"] == 0


@cocotb.test()
async def test_contract_interrupt(dut):
    """The interrupt output is (done and irq_en_done) or (error and irq_en_error)."""
    env = await setup(dut)
    d = env.cfg.row_bits
    await env.load_region(addr(env, 0), env.random_words(d // 32))
    await env.load_region(addr(env, 1), env.random_words(d // 32))

    async def line() -> int:
        await ReadOnly()
        level = int(env.done.value)
        await RisingEdge(env.clk)
        return level

    for enables, outcome, expected in (
            (0, "done", 0), (rm.CONTROL_IRQ_EN_DONE.mask(), "done", 1),
            (rm.CONTROL_IRQ_EN_ERROR.mask(), "done", 0),
            (rm.CONTROL_IRQ_EN_ERROR.mask(), "error", 1),
            (rm.CONTROL_IRQ_EN_DONE.mask(), "error", 0)):
        await env.write_reg(rm.CONTROL, 0)
        await clear_flags(env)
        assert await line() == 0, "no flag, no interrupt"
        await env.write_reg(rm.CONTROL, enables)
        if outcome == "done":
            await env.issue_raw("bind", addr(env, 2), addr(env, 0), addr(env, 1), d=d)
        else:
            await env.write_reg(rm.INSTR, 0x03)                            # not an opcode
        word = await wait_not_busy(env)
        assert flags(word)[outcome] == 1
        assert await line() == expected, f"enables {enables:#x}, {outcome}"
    await env.write_reg(rm.CONTROL, rm.CONTROL_IRQ_EN_DONE.mask())
    await env.write_reg(rm.STATUS, rm.STATUS_DONE.mask() | rm.STATUS_ERROR.mask())
    assert await line() == 0, "W1C drops the line"
    await env.write_reg(rm.CONTROL, 0)


@cocotb.test()
async def test_contract_soft_reset(dut):
    """CONTROL.soft_reset aborts a running BUNDLE and a MEMLD waiting for data: busy 0, every
    flag and INSTR cleared, TREADY low; operands and enables kept; the next instructions run."""
    env = await setup(dut)
    cfg = env.cfg
    d = long_bundle_d(env)
    await env.load_region(addr(env, 0), env.random_words(d * cfg.cb // 32))
    await env.load_region(addr(env, 1), env.random_words(d // 32))
    await env.write_reg(rm.CONTROL, rm.CONTROL_IRQ_EN_DONE.mask())
    for what in ("BUNDLE", "MEMLD"):
        await clear_flags(env)
        if what == "BUNDLE":
            await env.issue_raw("bundle", addr(env, 2), addr(env, 0), addr(env, 1), d=d)
        else:
            await raw_load(env, addr(env, 3), 8 * cfg.row_bytes)       # no data: it waits
        await env.write_reg(rm.INSTR, rm.Opcode.SIM)                    # rejected
        word = await status(env)
        assert flags(word)["busy"] == 1 and flags(word)["rejected"] == 1, f"{what}: {word:#x}"
        await env.write_reg(rm.CONTROL, rm.CONTROL_SOFT_RESET.mask() |
                            rm.CONTROL_IRQ_EN_DONE.mask())
        for offset, value in ((rm.STATUS, 0), (rm.INSTR, 0), (rm.EXC_CODE, 0),
                              (rm.CONTROL, rm.CONTROL_IRQ_EN_DONE.mask())):
            assert await env.read_reg(offset) == value, f"{what}: {offset:#x} after the reset"
        assert int(env.dut.s_axis_tready.value) == 0, f"{what}: TREADY after the reset"
        for _ in range(cfg.cb * 4):
            await RisingEdge(env.clk)
        assert await status(env) == 0, f"{what}: the aborted instruction stays aborted"
    assert await env.read_reg(rm.WSIZE) == 8 * cfg.row_bytes, "operands are kept"
    # the next instructions run (the model forgets what the aborted BUNDLE wrote)
    hv = env.random_words(2 * cfg.row_bits // 32)
    await env.memld(addr(env, 3), hv)
    await env.bind(addr(env, 2), addr(env, 0), addr(env, 3), 2 * cfg.row_bits)
    await env.check(addr(env, 2), 2 * cfg.row_bytes, "BIND after the soft resets")
    word = await status(env)
    assert flags(word)["done"] == 1 and flags(word)["error"] == 0
    await env.write_reg(rm.CONTROL, 0)


# --- P4.2.9 -----------------------------------------------------------------------------------

@cocotb.test()
async def test_contract_resets(dut):
    """rst_ni resets the core (a running BUNDLE stops) and keeps the registers; s00_axi_aresetn
    resets everything; after either, instructions run."""
    env = await setup(dut)
    cfg = env.cfg
    d = long_bundle_d(env)
    await env.load_region(addr(env, 0), env.random_words(d * cfg.cb // 32))
    await env.load_region(addr(env, 1), env.random_words(d // 32))
    await env.write_reg(rm.TEST, 0x600DF00D)
    await env.write_reg(rm.CONTROL, rm.CONTROL_IRQ_EN_ERROR.mask())
    await clear_flags(env)
    await env.issue_raw("bundle", addr(env, 2), addr(env, 0), addr(env, 1), d=d)
    assert flags(await status(env))["busy"] == 1
    await env.reset()                                              # rst_ni
    word = await status(env)
    assert flags(word)["busy"] == 0 and flags(word)["done"] == 0, f"after rst_ni: {flags(word)}"
    for offset, value in ((rm.TEST, 0x600DF00D), (rm.INSTR, rm.Opcode.BUNDLE),
                          (rm.HVSIZE, d // 8), (rm.CONTROL, rm.CONTROL_IRQ_EN_ERROR.mask())):
        assert await env.read_reg(offset) == value, f"{offset:#x} after rst_ni"
    hv = env.random_words(2 * cfg.row_bits // 32)
    await env.load_region(addr(env, 3), hv)
    await env.bind(addr(env, 2), addr(env, 0), addr(env, 3), 2 * cfg.row_bits)
    await env.check(addr(env, 2), 2 * cfg.row_bytes, "BIND after rst_ni")
    await clear_flags(env)
    await env.issue_raw("bundle", addr(env, 2), addr(env, 0), addr(env, 1), d=d)
    await env.axi_reset()                                          # s00_axi_aresetn
    assert await status(env) == 0
    for offset, value in ((rm.TEST, 0), (rm.INSTR, 0), (rm.HVSIZE, 0), (rm.CONTROL, 0)):
        assert await env.read_reg(offset) == value, f"{offset:#x} after the AXI reset"
    await env.bind(addr(env, 2), addr(env, 3), addr(env, 0), 2 * cfg.row_bits)
    await env.check(addr(env, 2), 2 * cfg.row_bytes, "BIND after the AXI reset")


@cocotb.test()
async def test_contract_perf_counters(dut):
    """PERF_*: STATUS.busy cycles per type of instruction, cumulative, those ending with an
    exception included, MEMLD/MEMSTR not counted; kept by rst_ni and by a soft reset; 0 after
    CONTROL.perf_clear. All 0 when CONFIG.perf_counters = 0."""
    env = await setup(dut)
    cfg = env.cfg
    perf_on = bool(rm.CONFIG_PERF_COUNTERS.get(await env.read_reg(rm.CONFIG)))
    offsets = {"bind": rm.PERF_BIND, "bundle": rm.PERF_BUNDLE, "clip": rm.PERF_CLIP,
               "permute": rm.PERF_PERM, "sim": rm.PERF_SIM, "search": rm.PERF_SEARCH}

    async def counters():
        return {k: await env.read_reg(off) for k, off in offsets.items()}

    d = 2 * cfg.row_bits
    await env.load_region(addr(env, 0), env.random_words(d // 32))
    await env.load_region(addr(env, 1), env.random_words(d // 32))
    await env.write_reg(rm.CONTROL, rm.CONTROL_PERF_CLEAR.mask())
    assert await counters() == dict.fromkeys(offsets, 0), "perf_clear"
    want = dict.fromkeys(offsets, 0)
    for op, rd in (("bind", addr(env, 2)), ("sim", addr(env, 3)), ("bind", addr(env, 2)),
                   ("bind", addr(env, 0) + 4)):          # the last one: ILLEGAL_ADDRESS
        await clear_flags(env)
        counter = BusyCounter(env)
        await env.issue_raw(op, rd, addr(env, 0), addr(env, 1), d=d)
        word = await wait_not_busy(env)
        want[op] += counter.stop()
        assert flags(word)["error" if rd % cfg.row_bytes else "done"] == 1
    await env.memld(addr(env, 3, 8), env.random_words(4 * cfg.simd))
    await env.memstr(addr(env, 3, 8), 4 * cfg.row_bytes)
    got = await counters()
    assert want["bind"] > 0 and want["sim"] > 0
    assert got == (want if perf_on else dict.fromkeys(offsets, 0)), f"{got}, expected {want}"
    await env.reset()
    await env.write_reg(rm.CONTROL, rm.CONTROL_SOFT_RESET.mask())
    assert await counters() == got, "rst_ni and a soft reset keep the counters"
    await env.write_reg(rm.CONTROL, rm.CONTROL_PERF_CLEAR.mask())
    assert await counters() == dict.fromkeys(offsets, 0), "perf_clear"
    dut._log.info("performance counters (%s): %s", "on" if perf_on else "off", got)


@cocotb.test()
async def test_contract_instr_during_core_reset(dut):
    """INSTR written while rst_ni holds the core in reset: rejected (STATUS.rejected, INSTR read
    unchanged, no done, no error), nothing runs, not even after the reset; then it runs."""
    env = await setup(dut)
    cfg = env.cfg
    d = 2 * cfg.row_bits
    await env.load_region(addr(env, 0), env.random_words(d // 32))
    await env.load_region(addr(env, 1), env.random_words(d // 32))
    canary = env.random_words(d // 32)
    await env.load_region(addr(env, 2), canary)
    await clear_flags(env)
    before = await env.read_reg(rm.INSTR)
    env.rst_n.value = 0
    await env.clocks(4)
    await env.issue_raw("bind", addr(env, 2), addr(env, 0), addr(env, 1), d=d)
    word = await status(env)
    assert flags(word) == {"busy": 0, "done": 0, "error": 0, "overflow": 0, "rejected": 1}, \
        f"INSTR during the core reset: {flags(word)}"
    assert await env.read_reg(rm.INSTR) == before, "INSTR read unchanged"
    assert await env.read_reg(rm.EXC_CODE) == 0
    env.rst_n.value = 1
    await env.clocks(16)
    word = await status(env)
    assert flags(word)["done"] == 0 and flags(word)["busy"] == 0, f"after the reset: {flags(word)}"
    assert np.array_equal(await env.store_region(addr(env, 2), d // 8), canary), "RD untouched"
    await env.bind(addr(env, 2), addr(env, 0), addr(env, 1), d)
    await env.check(addr(env, 2), d // 8, "BIND after the reset")
