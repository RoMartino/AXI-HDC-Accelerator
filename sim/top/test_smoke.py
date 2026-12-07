# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Smoke test of the cocotb environment: the identity registers read back the generics."""

import os

import cocotb
import numpy as np
from hdc_tb import HdcEnv, regs
from hdcref import ops


@cocotb.test()
async def test_smoke_identity_registers(dut):
    """Register 0x2C reads SIMD and 0x30 reads SPM_NUM after reset."""
    env = HdcEnv(dut)
    await env.start()
    simd = await env.read_reg(regs.SIMD)
    spm_num = await env.read_reg(regs.SPM_NUM)
    dut._log.info("SIMD register = %d, SPM_NUM register = %d", simd, spm_num)
    assert simd == env.cfg.simd, f"0x2C reads {simd}, expected SIMD = {env.cfg.simd}"
    assert spm_num == env.cfg.spm_num, f"0x30 reads {spm_num}, expected {env.cfg.spm_num}"


@cocotb.test()
async def test_smoke_test_register_round_trip(dut):
    """The scratch register 0x7C keeps what is written (AXI-Lite write path works)."""
    env = HdcEnv(dut)
    await env.start()
    for value in (0xA5A55A5A, 0x00000000, 0xFFFFFFFF, 0x12345678):
        await env.write_reg(regs.TEST, value)
        got = await env.read_reg(regs.TEST)
        assert got == value, f"TEST register: wrote {value:#010x}, read {got:#010x}"


# Registers of the v1 AXI4-Lite map (hdl/Controllers/axi_regs.vhd, write decode and read mux).
# Plain read/write: HVSIZE .. INTERRUPT except INSTR, the spare registers 0x4C-0x78, TEST.
PLAIN = [regs.HVSIZE, regs.HVTYPE, regs.RS1, regs.RS2, regs.RD, regs.HVCLASS, regs.HDC_REQ,
         regs.RSIZE, regs.WSIZE, regs.INTERRUPT] + list(range(0x4C, 0x7C, 4)) + [regs.TEST]
# Read only: the generics and the performance counters (writes are ignored).
READ_ONLY = [regs.SIMD, regs.SPM_NUM] + sorted(regs.PERF_COUNTERS.values())


@cocotb.test()
async def test_smoke_register_readback(dut):
    """Every writable v1 register reads back what was written, without aliasing.

    Not covered: INSTR (0x14) is a one-cycle strobe that reads 0 and starts an instruction when
    written. Read-only registers (SIMD, SPM_NUM, the performance counters) keep their value when
    written. All writable registers read 0 after the AXI reset.
    """
    env = HdcEnv(dut)
    await env.start()
    for off in PLAIN:
        got = await env.read_reg(off)
        assert got == 0, f"{off:#04x} reads {got:#010x} after reset, expected 0"
    assert await env.read_reg(regs.INSTR) == 0, "INSTR reads 0 when idle"
    for pattern in (0xA5A55A5A, 0x5A5AA5A5, 0xFFFFFFFF, 0x00000000):
        for off in PLAIN:
            await env.write_reg(off, pattern)
            got = await env.read_reg(off)
            assert got == pattern, f"{off:#04x}: wrote {pattern:#010x}, read {got:#010x}"
    # A distinct value in every register, then read them all: no two registers alias.
    for off in PLAIN:
        await env.write_reg(off, 0x1000_0000 | (off << 8) | off)
    for off in PLAIN:
        got = await env.read_reg(off)
        assert got == 0x1000_0000 | (off << 8) | off, f"{off:#04x} aliased: read {got:#010x}"
    before = {off: await env.read_reg(off) for off in READ_ONLY}
    for off in READ_ONLY:
        await env.write_reg(off, 0xDEADBEEF)
    for off in READ_ONLY:
        got = await env.read_reg(off)
        assert got == before[off], f"read-only {off:#04x} changed to {got:#010x} on a write"
    for off in PLAIN:
        await env.write_reg(off, 0)
    dut._log.info("%d plain registers read back, %d read-only registers unchanged by writes",
                  len(PLAIN), len(READ_ONLY))


@cocotb.test()
async def test_smoke_perf_counters_match_busy(dut):
    """Each v1 performance counter equals the cycles busy_hdc_o was high for its instruction.

    With PERFORMANCE_COUNTER = false (HDC_PERF != true, as in the V9 IP) the counters read 0.
    """
    env = HdcEnv(dut)
    await env.start()
    cfg = env.cfg
    d = 4 * cfg.row_bits
    a, b = env.random_words(d // 32), env.random_words(d // 32)
    await env.load_region(cfg.base(0), a)
    await env.load_region(cfg.base(1), np.concatenate([b, a, b]))
    await env.load_region(cfg.base(2), ops.zero_counters(d, cfg.cb))
    perf_on = os.environ.get("HDC_PERF") == "true"
    env.protocol.record_perf = True
    await env.bind(cfg.base(3), cfg.base(0), cfg.base(1), d)
    await env.bundle(cfg.base(2), cfg.base(2), cfg.base(1), d)
    await env.clip(cfg.base(3), cfg.base(2), 1, d)
    await env.permute(cfg.base(3) + 64 * cfg.row_bytes, cfg.base(0), 1, d)
    await env.sim(cfg.base(3) + 128 * cfg.row_bytes, cfg.base(0), cfg.base(1), d)
    await env.search(cfg.base(3) + 160 * cfg.row_bytes, cfg.base(0), cfg.base(1), 3, d)
    for r in env.records:
        want = r.busy_cycles if perf_on else 0
        assert r.busy_cycles > 0, f"{r.op}: busy never seen high"
        assert r.perf_cycles == want, (f"{r.op}: performance counter {r.perf_cycles}, "
                                       f"busy cycles {r.busy_cycles} (PERF {perf_on})")
    dut._log.info("performance counters (%s): %s", "on" if perf_on else "off",
                  ", ".join(f"{r.op}={r.perf_cycles}/{r.busy_cycles}" for r in env.records))
