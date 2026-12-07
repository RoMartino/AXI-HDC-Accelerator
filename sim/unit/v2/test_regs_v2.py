# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Unit tests of the register file ``rtl/axi/hdc_axil_regs.vhd`` (P4.2).

The register file runs alone; the test drives its AXI4-Lite pins with a small driver of its own
(one transaction at a time, valid signals held until the handshake), so that a register write
can be lined up with a status pulse of the core in the same clock cycle: that is how the "set
wins over clear" rule of the sticky flags is checked (``rtl/regmap.yaml``, STATUS).
"""

from __future__ import annotations

import os

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, ReadOnly, RisingEdge
from hdcref import regmap as rm

SIMD = int(os.environ.get("HDC_SIMD") or 16)
CB = int(os.environ.get("HDC_CB") or 16)
AW = int(os.environ.get("HDC_AW") or 16)


class Regs:
    """Clock, reset, core-side inputs and a cycle-exact AXI4-Lite driver."""

    CORE_INPUTS = ("busy_i", "running_i", "done_set_i", "exc_set_i", "exc_code_i", "exc_info_i",
                   "overflow_set_i", "search_set_i", "search_dist_i", "search_idx_i",
                   "perf_bundle_i", "perf_bind_i", "perf_sim_i", "perf_clip_i", "perf_perm_i",
                   "perf_search_i")

    def __init__(self, dut) -> None:
        self.dut = dut

    def _set_optional(self, name: str, value: int) -> None:
        if hasattr(self.dut, name):
            getattr(self.dut, name).value = value

    async def start(self) -> None:
        dut = self.dut
        cocotb.start_soon(Clock(dut.s_axi_aclk_i, 10, units="ns").start())
        for name in self.CORE_INPUTS:
            self._set_optional(name, 0)
        for name in ("awvalid", "wvalid", "arvalid"):
            getattr(dut, f"s_axi_{name}_i").value = 0
        dut.s_axi_awaddr_i.value = 0
        dut.s_axi_araddr_i.value = 0
        dut.s_axi_wdata_i.value = 0
        dut.s_axi_wstrb_i.value = 0xF
        dut.s_axi_bready_i.value = 1
        dut.s_axi_rready_i.value = 1
        dut.s_axi_aresetn_i.value = 0
        for _ in range(4):
            await RisingEdge(dut.s_axi_aclk_i)
        await FallingEdge(dut.s_axi_aclk_i)
        dut.s_axi_aresetn_i.value = 1
        await FallingEdge(dut.s_axi_aclk_i)

    async def write(self, offset: int, value: int, during=None) -> int:
        """Write one word; ``during`` maps core inputs to values held in the write cycle.

        The write cycle is the one whose rising edge stores the data (AWREADY and WREADY high).
        Returns BRESP.
        """
        dut = self.dut
        dut.s_axi_awaddr_i.value = offset
        dut.s_axi_wdata_i.value = value
        dut.s_axi_awvalid_i.value = 1
        dut.s_axi_wvalid_i.value = 1
        while True:
            await RisingEdge(dut.s_axi_aclk_i)
            await ReadOnly()
            if int(dut.s_axi_awready_o.value) and int(dut.s_axi_wready_o.value):
                break
        # AWREADY and WREADY are high: the next rising edge is the handshake that stores the
        # data; the core inputs of ``during`` are sampled at the same edge.
        await FallingEdge(dut.s_axi_aclk_i)
        for name, v in (during or {}).items():
            getattr(dut, name).value = v
        await RisingEdge(dut.s_axi_aclk_i)
        await ReadOnly()
        resp = int(dut.s_axi_bresp_o.value)
        await FallingEdge(dut.s_axi_aclk_i)
        dut.s_axi_awvalid_i.value = 0
        dut.s_axi_wvalid_i.value = 0
        for name in (during or {}):
            getattr(dut, name).value = 0
        return resp

    async def read(self, offset: int) -> int:
        dut = self.dut
        dut.s_axi_araddr_i.value = offset
        dut.s_axi_arvalid_i.value = 1
        while True:
            await RisingEdge(dut.s_axi_aclk_i)
            await ReadOnly()
            if int(dut.s_axi_arready_o.value):
                break
        # ARREADY is high: the next rising edge is the address handshake.
        while True:
            await RisingEdge(dut.s_axi_aclk_i)
            await ReadOnly()
            if int(dut.s_axi_rvalid_o.value):
                data = int(dut.s_axi_rdata_o.value)
                break
            await FallingEdge(dut.s_axi_aclk_i)
            dut.s_axi_arvalid_i.value = 0
        await FallingEdge(dut.s_axi_aclk_i)
        dut.s_axi_arvalid_i.value = 0
        return data

    async def pulse(self, name: str) -> None:
        """Hold a core input high for one clock cycle."""
        getattr(self.dut, name).value = 1
        await RisingEdge(self.dut.s_axi_aclk_i)
        await FallingEdge(self.dut.s_axi_aclk_i)
        getattr(self.dut, name).value = 0


async def setup(dut) -> Regs:
    regs = Regs(dut)
    await regs.start()
    return regs


# --- P4.2.1 -----------------------------------------------------------------------------------

@cocotb.test()
async def test_regs_done_sticky_set_wins(dut):
    """STATUS.done: set by a pulse, kept, cleared by W1C; a set in the W1C cycle wins."""
    regs = await setup(dut)
    assert await regs.read(rm.STATUS) == 0
    await regs.pulse("done_set_i")
    assert rm.STATUS_DONE.get(await regs.read(rm.STATUS)) == 1, "set by the pulse"
    await regs.write(rm.STATUS, 0)
    assert rm.STATUS_DONE.get(await regs.read(rm.STATUS)) == 1, "W1C of 0 keeps it"
    await regs.write(rm.STATUS, rm.STATUS_DONE.mask())
    assert rm.STATUS_DONE.get(await regs.read(rm.STATUS)) == 0, "W1C of 1 clears it"
    await regs.pulse("done_set_i")
    await regs.write(rm.STATUS, rm.STATUS_DONE.mask(), during={"done_set_i": 1})
    assert rm.STATUS_DONE.get(await regs.read(rm.STATUS)) == 1, "set in the W1C cycle wins"
    assert int(dut.done_o.value) == 1


@cocotb.test()
async def test_regs_instr_accept_and_reject(dut):
    """INSTR: one-cycle pulse and read-back when idle; rejected (sticky) when busy."""
    regs = await setup(dut)
    assert await regs.read(rm.INSTR) == 0
    seen = []

    async def watch():
        while True:
            await RisingEdge(dut.s_axi_aclk_i)
            await ReadOnly()
            seen.append(int(dut.instr_o.value))

    task = cocotb.start_soon(watch())
    await regs.write(rm.INSTR, rm.Opcode.BIND)
    for _ in range(3):
        await RisingEdge(dut.s_axi_aclk_i)
    assert seen.count(rm.Opcode.BIND) == 1 and set(seen) <= {0, rm.Opcode.BIND}, \
        f"one pulse of the opcode, got {seen}"
    assert await regs.read(rm.INSTR) == rm.Opcode.BIND
    dut.busy_i.value = 1
    dut.running_i.value = 1
    seen.clear()
    await regs.write(rm.INSTR, rm.Opcode.SIM)
    for _ in range(3):
        await RisingEdge(dut.s_axi_aclk_i)
    task.kill()
    assert set(seen) == {0}, f"no pulse while busy, got {seen}"
    word = await regs.read(rm.STATUS)
    assert rm.STATUS_BUSY.get(word) == 1 and rm.STATUS_REJECTED.get(word) == 1, hex(word)
    assert await regs.read(rm.INSTR) == rm.Opcode.BIND, "a rejected write does not change INSTR"
    dut.busy_i.value = 0
    dut.running_i.value = 0
    await regs.write(rm.STATUS, rm.STATUS_REJECTED.mask())
    assert await regs.read(rm.STATUS) == 0, "W1C clears rejected"


# --- P4.2.3 -----------------------------------------------------------------------------------

async def exception(regs: Regs, code: int, info: int) -> None:
    """One exception reported by the core (one-cycle pulse with its code and info)."""
    regs.dut.exc_code_i.value = code
    regs.dut.exc_info_i.value = info
    await regs.pulse("exc_set_i")


async def error_state(regs: Regs):
    word = await regs.read(rm.STATUS)
    return (rm.STATUS_ERROR.get(word), await regs.read(rm.EXC_CODE),
            await regs.read(rm.EXC_INFO))


@cocotb.test()
async def test_regs_exception_first_wins_and_clears_with_error(dut):
    """EXC_CODE/EXC_INFO keep the first exception; W1C of error clears them; set wins."""
    regs = await setup(dut)
    assert await error_state(regs) == (0, 0, 0)
    await exception(regs, rm.ExcCode.ILLEGAL_ADDRESS, 0x201)
    assert await error_state(regs) == (1, rm.ExcCode.ILLEGAL_ADDRESS, 0x201)
    await exception(regs, rm.ExcCode.READ_SAME_SCRATCHPAD, 0x310)
    assert await error_state(regs) == (1, rm.ExcCode.ILLEGAL_ADDRESS, 0x201), "first one kept"
    await regs.write(rm.STATUS, rm.STATUS_DONE.mask() | rm.STATUS_REJECTED.mask())
    assert await error_state(regs) == (1, rm.ExcCode.ILLEGAL_ADDRESS, 0x201), "W1C of other flags"
    await regs.write(rm.STATUS, rm.STATUS_ERROR.mask())
    assert await error_state(regs) == (0, 0, 0), "cleared together with error"
    await exception(regs, rm.ExcCode.SCRATCHPAD_OVERFLOW, 0x402)
    dut.exc_code_i.value = rm.ExcCode.WRITE_SAME_SCRATCHPAD
    dut.exc_info_i.value = 0x404
    await regs.write(rm.STATUS, rm.STATUS_ERROR.mask(), during={"exc_set_i": 1})
    assert await error_state(regs) == (1, rm.ExcCode.WRITE_SAME_SCRATCHPAD, 0x404), \
        "an exception in the cycle of the clearing write is recorded"


@cocotb.test()
async def test_regs_illegal_instruction(dut):
    """Any INSTR value but the eight opcodes: ILLEGAL_INSTRUCTION, no pulse, INSTR unchanged."""
    regs = await setup(dut)
    pulses = []

    async def watch():
        while True:
            await RisingEdge(dut.s_axi_aclk_i)
            await ReadOnly()
            if int(dut.instr_o.value):
                pulses.append(int(dut.instr_o.value))

    task = cocotb.start_soon(watch())
    await regs.write(rm.INSTR, rm.Opcode.SIM)
    for value in (0, 0x03, 0x81, 0x100, 0x101, 0xFFFFFFFF):
        await regs.write(rm.INSTR, value)
        assert await regs.read(rm.INSTR) == rm.Opcode.SIM, f"{value:#x}: INSTR unchanged"
        assert await error_state(regs) == (1, rm.ExcCode.ILLEGAL_INSTRUCTION,
                                           rm.EXC_INFO_OPERAND.put(rm.ExcOperand.INSTR)), \
            f"{value:#x}: ILLEGAL_INSTRUCTION, EXC_INFO.opcode 0"
        await regs.write(rm.STATUS, rm.STATUS_ERROR.mask())
    task.kill()
    assert pulses == [rm.Opcode.SIM], f"only the legal opcode was passed to the core: {pulses}"


# --- P4.2.7 -----------------------------------------------------------------------------------

@cocotb.test()
async def test_regs_overflow_sticky_set_wins(dut):
    """STATUS.overflow: set by a pulse, kept, cleared by W1C; a set in the W1C cycle wins."""
    regs = await setup(dut)
    await regs.pulse("overflow_set_i")
    assert rm.STATUS_OVERFLOW.get(await regs.read(rm.STATUS)) == 1
    await regs.write(rm.STATUS, rm.STATUS_DONE.mask())
    assert rm.STATUS_OVERFLOW.get(await regs.read(rm.STATUS)) == 1, "W1C of another flag"
    await regs.write(rm.STATUS, rm.STATUS_OVERFLOW.mask())
    assert rm.STATUS_OVERFLOW.get(await regs.read(rm.STATUS)) == 0, "W1C clears it"
    await regs.write(rm.STATUS, rm.STATUS_OVERFLOW.mask(), during={"overflow_set_i": 1})
    assert rm.STATUS_OVERFLOW.get(await regs.read(rm.STATUS)) == 1, "set in the W1C cycle wins"
