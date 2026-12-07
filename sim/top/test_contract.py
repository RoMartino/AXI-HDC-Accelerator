# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""The control contract of v2 (design section 4, ``rtl/regmap.yaml``), on the top level.

These tests run on v2 hardware only (``make -C sim contract RTL=v2``): each one checks a part of
the contract that P4.2 adds, through AXI4-Lite and AXI-Stream as software would. They complement
the bug reproductions (``test_bugs.py``), which check the audit defects one by one.

P4.2.1: STATUS (busy, sticky done and rejected, W1C), INSTR reads the last accepted opcode, an
instruction written while busy is rejected and changes nothing, operands captured at issue.
"""

from __future__ import annotations

import cocotb
import numpy as np
from cocotb.triggers import RisingEdge
from hdc_tb import HdcEnv, is_v2_hardware
from hdcref import ops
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
    assert flags(word) == {"busy": 0, "done": 1, "error": 0, "overflow": 0, "rejected": 1}, \
        f"after the BUNDLE: {flags(word)}"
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
