# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Smoke test of the cocotb environment: the identity registers read back the generics.

The register tests follow the map of the hardware under test: the v1 map (``hdl/``), or the v2
map of ``rtl/regmap.yaml`` (``hdcref.regmap``) when the ID register says so.
"""

import os

import cocotb
import numpy as np
from hdc_tb import HdcEnv, is_v2_hardware, regs
from hdcref import ops
from hdcref import regmap as rm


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
    if await is_v2_hardware(env):
        cfg = env.cfg
        version = await env.read_reg(rm.VERSION)
        config = await env.read_reg(rm.CONFIG)
        want = rm.pack_config(cfg.simd, cfg.spm_num, cfg.cb, cfg.aw,
                              os.environ.get("HDC_PERF") == "true")
        assert (rm.VERSION_MAJOR.get(version), rm.VERSION_MINOR.get(version),
                rm.VERSION_PATCH.get(version)) == rm.HW_VERSION, f"VERSION {version:#010x}"
        assert config == want, f"CONFIG reads {config:#010x}, expected {want:#010x}"
        dut._log.info("v2: ID %#010x, VERSION %#010x, CONFIG %#010x", rm.ID_MAGIC_VALUE,
                      version, config)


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


def v2_words():
    """(offset, read/write mask, value after reset or None) of the words of the v2 map.

    INSTR (it issues an instruction when written) and STATUS (its W1C flags are checked by the
    contract tests) are left out.
    """
    words = []
    for reg in rm.REGISTERS:
        if reg.name in ("INSTR", "STATUS"):
            continue
        fixed = None if reg.name.startswith("PERF_") else reg.reset   # PERF: running counters
        words.append((reg.offset, reg.rw_mask, fixed))
    return words


async def v2_register_readback(dut, env: HdcEnv) -> None:
    """v2: every word reads its reset value; read/write fields read back what was written.

    The other bits and words keep their value (constants, generics, reserved words reading 0).
    """
    cfg = env.cfg
    generic_value = {rm.SIMD: rm.pack_simd(cfg.simd), rm.SPM_NUM: rm.pack_spm_num(cfg.spm_num),
                     rm.CONFIG: rm.pack_config(cfg.simd, cfg.spm_num, cfg.cb, cfg.aw,
                                               os.environ.get("HDC_PERF") == "true")}
    words = v2_words()
    after_reset = {}
    for off, _, fixed in words:
        got = await env.read_reg(off)
        want = generic_value.get(off, fixed)
        if want is not None:
            assert got == want, f"{off:#04x} reads {got:#010x} after reset, expected {want:#010x}"
        after_reset[off] = got
    assert await env.read_reg(rm.INSTR) == 0, "INSTR reads 0 after reset"
    assert await env.read_reg(rm.STATUS) == 0, "STATUS reads 0 after reset"
    for pattern in (0xA5A55A5A, 0x5A5AA5A5, 0xFFFFFFFF, 0x00000000):
        for off, mask, fixed in words:
            if off == rm.CONTROL:
                pattern &= ~(rm.CONTROL_SOFT_RESET.mask() | rm.CONTROL_PERF_CLEAR.mask())
            await env.write_reg(off, pattern)
            got = await env.read_reg(off)
            keep = after_reset[off] & ~mask
            if fixed is not None or mask:
                assert got == (pattern & mask) | keep, (f"{off:#04x}: wrote {pattern:#010x}, "
                                                        f"read {got:#010x}")
    for off, mask, _ in words:
        if mask:
            await env.write_reg(off, 0x1000_0000 | (off << 8) | off)
    for off, mask, _ in words:
        if mask:
            want = (0x1000_0000 | (off << 8) | off) & mask
            got = await env.read_reg(off)
            assert got == want, f"{off:#04x} aliased: read {got:#010x}, expected {want:#010x}"
    for off, mask, _ in words:
        if mask:
            await env.write_reg(off, 0)
    dut._log.info("v2 map: %d words checked (%d with read/write fields)", len(words),
                  sum(1 for _, m, _ in words if m))


@cocotb.test()
async def test_smoke_register_readback(dut):
    """Every writable register reads back what was written, without aliasing.

    v1: INSTR (0x14) is a one-cycle strobe that reads 0 and starts an instruction when written.
    Read-only registers (SIMD, SPM_NUM, the performance counters) keep their value when
    written. All writable registers read 0 after the AXI reset. v2: the map of
    ``rtl/regmap.yaml`` (:func:`v2_register_readback`).
    """
    env = HdcEnv(dut)
    await env.start()
    if await is_v2_hardware(env):
        await v2_register_readback(dut, env)
        return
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
    """Each performance counter equals the cycles the busy output was high for its instruction.

    v1: the counter holds the cycles of the last instruction of its type (``busy_hdc_o``). v2
    (regmap.yaml): it accumulates the cycles with STATUS.busy = 1 (``busy_o``) of every
    instruction of its type, so the test compares the increments, and the other counters do not
    move. With PERFORMANCE_COUNTER = false (HDC_PERF != true, as in the V9 IP) they read 0.
    """
    env = HdcEnv(dut)
    await env.start()
    cfg = env.cfg
    if await is_v2_hardware(env):
        await perf_counters_v2(env)
        return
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


async def perf_counters_v2(env: HdcEnv) -> None:
    cfg = env.cfg
    d = 4 * cfg.row_bits
    a, b = env.random_words(d // 32), env.random_words(d // 32)
    await env.load_region(cfg.base(0), a)
    await env.load_region(cfg.base(1), np.concatenate([b, a, b]))
    await env.load_region(cfg.base(2), ops.zero_counters(d, cfg.cb))
    perf_on = os.environ.get("HDC_PERF") == "true"
    names = sorted(regs.PERF_COUNTERS)

    async def counters():
        return {k: await env.read_reg(regs.PERF_COUNTERS[k]) for k in names}

    runs = (lambda: env.bind(cfg.base(3), cfg.base(0), cfg.base(1), d),
            lambda: env.bundle(cfg.base(2), cfg.base(2), cfg.base(1), d),
            lambda: env.clip(cfg.base(3), cfg.base(2), 1, d),
            lambda: env.permute(cfg.base(3) + 64 * cfg.row_bytes, cfg.base(0), 1, d),
            lambda: env.sim(cfg.base(3) + 128 * cfg.row_bytes, cfg.base(0), cfg.base(1), d),
            lambda: env.search(cfg.base(3) + 160 * cfg.row_bytes, cfg.base(0), cfg.base(1), 3, d),
            lambda: env.bind(cfg.base(3), cfg.base(0), cfg.base(1), d))
    for run in runs:
        before = await counters()
        await run()
        r = env.records[-1]
        after = await counters()
        assert r.busy_cycles > 0, f"{r.op}: busy never seen high"
        for k in names:
            want = r.busy_cycles if perf_on and k == r.op else 0
            got = (after[k] - before[k]) % (1 << 32)
            assert got == want, (f"{r.op}: PERF_{k.upper()} grew by {got}, expected {want} "
                                 f"(busy cycles {r.busy_cycles}, PERF {perf_on})")
    totals = await counters()
    env.dut._log.info("performance counters (%s), cumulative: %s", "on" if perf_on else "off",
                      ", ".join(f"{k}={v}" for k, v in totals.items()))
