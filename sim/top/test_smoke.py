# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Smoke test of the cocotb environment: the identity registers read back the generics."""

import cocotb
from hdc_tb import HdcEnv, regs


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
