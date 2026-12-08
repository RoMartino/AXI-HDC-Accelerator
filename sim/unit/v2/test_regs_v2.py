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
PERF = os.environ.get("HDC_PERF") == "true"


class Regs:
    """Clock, reset, core-side inputs and a cycle-exact AXI4-Lite driver."""

    CORE_INPUTS = ("busy_i", "running_i", "core_reset_i", "done_set_i", "exc_set_i",
                   "exc_code_i", "exc_info_i", "overflow_set_i", "search_set_i",
                   "search_dist_i", "search_idx_i")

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

    async def write(self, offset: int, value: int, during=None, strobe: int = 0xF) -> int:
        """Write one word; ``during`` maps core inputs to values held in the write cycle.

        The write cycle is the one whose rising edge stores the data (AWREADY and WREADY high).
        Returns BRESP.
        """
        dut = self.dut
        dut.s_axi_awaddr_i.value = offset
        dut.s_axi_wdata_i.value = value
        dut.s_axi_wstrb_i.value = strobe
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
        return (await self.read_resp(offset))[0]

    async def read_resp(self, offset: int):
        """Read one word; returns (RDATA, RRESP)."""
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
                data = int(dut.s_axi_rdata_o.value), int(dut.s_axi_rresp_o.value)
                break
            await FallingEdge(dut.s_axi_aclk_i)
            dut.s_axi_arvalid_i.value = 0
        await FallingEdge(dut.s_axi_aclk_i)
        dut.s_axi_arvalid_i.value = 0
        return data

    async def pulse(self, name: str, cycles: int = 1) -> None:
        """Hold a core input high for ``cycles`` clock cycles."""
        getattr(self.dut, name).value = 1
        for _ in range(cycles):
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


# --- P4.2.8 -----------------------------------------------------------------------------------

OKAY, SLVERR = 0, 2


@cocotb.test()
async def test_regs_bus_responses(dut):
    """OKAY/SLVERR as rtl/regmap.yaml says; a write that answers SLVERR changes nothing."""
    regs = await setup(dut)
    assert await regs.write(rm.HVSIZE, 0x40) == OKAY
    assert await regs.write(rm.HVSIZE, 0x1234, strobe=0x3) == SLVERR, "partial WSTRB"
    assert await regs.read(rm.HVSIZE) == 0x40, "a partial write changes nothing"
    for offset in (rm.SIMD, rm.ID, rm.EXC_CODE, rm.PERF_BIND, 0x04, 0x28, 0x70):
        before = await regs.read(offset)
        assert await regs.write(offset, 0xFFFFFFFF) == SLVERR, f"write {offset:#x}"
        assert await regs.read(offset) == before, f"{offset:#x} unchanged"
    for offset in (0x80, 0x84, 0xFFC):
        assert await regs.write(offset, 0x55) == SLVERR, f"write {offset:#x}"
        assert await regs.read_resp(offset) == (0, SLVERR), f"read {offset:#x}"
    assert await regs.read(rm.HVSIZE) == 0x40, "0x80 is not an alias of 0x00"
    for offset in range(0, 0x80, 4):
        assert (await regs.read_resp(offset))[1] == OKAY, f"read {offset:#x}"
    for offset in (rm.TEST, rm.CONTROL, rm.STATUS, rm.INSTR):
        assert await regs.write(offset, 0) == OKAY, f"write {offset:#x}"


@cocotb.test()
async def test_regs_arready_waits_for_rvalid(dut):
    """With RREADY low, a second read address is not accepted while RVALID is high."""
    regs = await setup(dut)
    await regs.write(rm.TEST, 0xCAFE)
    dut.s_axi_rready_i.value = 0
    dut.s_axi_araddr_i.value = rm.SIMD
    dut.s_axi_arvalid_i.value = 1
    accepted_while_pending = 0
    for _ in range(20):
        await RisingEdge(dut.s_axi_aclk_i)
        await ReadOnly()
        if int(dut.s_axi_arready_o.value) and int(dut.s_axi_rvalid_o.value):
            accepted_while_pending += 1
        rvalid = int(dut.s_axi_rvalid_o.value)
        await FallingEdge(dut.s_axi_aclk_i)
        if rvalid:
            dut.s_axi_araddr_i.value = rm.TEST                 # a second read, held
    assert accepted_while_pending == 0
    assert int(dut.s_axi_rdata_o.value) == SIMD, "the first response is still the first read"
    dut.s_axi_rready_i.value = 1
    data = None
    for _ in range(20):
        await RisingEdge(dut.s_axi_aclk_i)
        await ReadOnly()
        if int(dut.s_axi_rvalid_o.value) and int(dut.s_axi_rdata_o.value) == 0xCAFE:
            data = 0xCAFE
        await FallingEdge(dut.s_axi_aclk_i)
    dut.s_axi_arvalid_i.value = 0
    assert data == 0xCAFE, "the second read is answered after the first one is taken"


@cocotb.test()
async def test_regs_interrupt_enables(dut):
    """irq_o = (done and irq_en_done) or (error and irq_en_error)."""
    regs = await setup(dut)
    await regs.pulse("done_set_i")
    assert int(dut.irq_o.value) == 0, "done without its enable"
    await regs.write(rm.CONTROL, rm.CONTROL_IRQ_EN_DONE.mask())
    assert int(dut.irq_o.value) == 1, "done with its enable"
    await regs.write(rm.STATUS, rm.STATUS_DONE.mask())
    assert int(dut.irq_o.value) == 0, "done cleared"
    dut.exc_code_i.value = rm.ExcCode.ILLEGAL_ADDRESS
    dut.exc_info_i.value = 0x201
    await regs.pulse("exc_set_i")
    assert int(dut.irq_o.value) == 0, "error without its enable"
    await regs.write(rm.CONTROL, rm.CONTROL_IRQ_EN_ERROR.mask())
    assert int(dut.irq_o.value) == 1, "error with its enable"
    await regs.write(rm.CONTROL, 0)
    assert int(dut.irq_o.value) == 0, "enable cleared"


@cocotb.test()
async def test_regs_soft_reset(dut):
    """CONTROL.soft_reset: one-cycle soft_reset_o; flags, INSTR, EXC_*, SEARCH_* cleared;
    operands, CONTROL enables and TEST kept."""
    regs = await setup(dut)
    for offset, value in ((rm.HVSIZE, 0x40), (rm.RS1, 0x100), (rm.TEST, 0x77)):
        await regs.write(offset, value)
    await regs.write(rm.CONTROL, rm.CONTROL_IRQ_EN_DONE.mask())
    await regs.write(rm.INSTR, rm.Opcode.BIND)
    for name in ("done_set_i", "overflow_set_i"):
        await regs.pulse(name)
    dut.exc_code_i.value = rm.ExcCode.READ_SAME_SCRATCHPAD
    dut.exc_info_i.value = 0x301
    await regs.pulse("exc_set_i")
    dut.search_dist_i.value = 123
    dut.search_idx_i.value = 4
    await regs.pulse("search_set_i")
    dut.running_i.value = 1
    await regs.write(rm.INSTR, rm.Opcode.SIM)                   # rejected
    dut.running_i.value = 0
    assert await regs.read(rm.STATUS) == 0x1E, "every flag set before the soft reset"
    pulses = []

    async def watch():
        while True:
            await RisingEdge(dut.s_axi_aclk_i)
            await ReadOnly()
            pulses.append(int(dut.soft_reset_o.value))

    task = cocotb.start_soon(watch())
    await regs.write(rm.CONTROL, rm.CONTROL_SOFT_RESET.mask() | rm.CONTROL_IRQ_EN_DONE.mask())
    for _ in range(3):
        await RisingEdge(dut.s_axi_aclk_i)
    task.kill()
    assert sum(pulses) == 1, f"one soft-reset pulse: {pulses}"
    for offset, value in ((rm.STATUS, 0), (rm.INSTR, 0), (rm.EXC_CODE, 0), (rm.EXC_INFO, 0),
                          (rm.SEARCH_DIST, 0), (rm.SEARCH_IDX, 0), (rm.HVSIZE, 0x40),
                          (rm.RS1, 0x100), (rm.TEST, 0x77),
                          (rm.CONTROL, rm.CONTROL_IRQ_EN_DONE.mask())):
        assert await regs.read(offset) == value, f"{offset:#x} after the soft reset"


# --- P4.2.9 -----------------------------------------------------------------------------------

PERF_OF = {rm.Opcode.BUNDLE: rm.PERF_BUNDLE, rm.Opcode.BIND: rm.PERF_BIND,
           rm.Opcode.SIM: rm.PERF_SIM, rm.Opcode.CLIP: rm.PERF_CLIP, rm.Opcode.PERM: rm.PERF_PERM,
           rm.Opcode.SEARCH: rm.PERF_SEARCH}


@cocotb.test()
async def test_regs_perf_counters(dut):
    """Each cycle with busy_i high counts for the last accepted opcode; perf_clear zeroes the
    counters; a soft reset keeps them. All 0 with PERFORMANCE_COUNTER = false."""
    regs = await setup(dut)
    want = dict.fromkeys(PERF_OF.values(), 0)
    for opcode, cycles in ((rm.Opcode.BIND, 5), (rm.Opcode.SIM, 7), (rm.Opcode.BIND, 3),
                           (rm.Opcode.SEARCH, 1), (rm.Opcode.MEMLD, 4), (rm.Opcode.PERM, 2)):
        await regs.write(rm.INSTR, opcode)
        await regs.pulse("busy_i", cycles)
        if opcode in PERF_OF:
            want[PERF_OF[opcode]] += cycles
    # a rejected INSTR does not change the type being counted
    dut.running_i.value = 1
    await regs.write(rm.INSTR, rm.Opcode.CLIP)
    dut.running_i.value = 0
    await regs.pulse("busy_i", 2)
    want[rm.PERF_PERM] += 2
    got = {off: await regs.read(off) for off in want}
    assert got == (want if PERF else dict.fromkeys(want, 0)), f"{got}, expected {want}"
    await regs.write(rm.CONTROL, rm.CONTROL_SOFT_RESET.mask())
    assert {off: await regs.read(off) for off in want} == got, "kept by a soft reset"
    await regs.write(rm.CONTROL, rm.CONTROL_PERF_CLEAR.mask())
    assert [await regs.read(off) for off in want] == [0] * len(want), "perf_clear"


@cocotb.test()
async def test_regs_soft_reset_ignores_core_pulses(dut):
    """Core pulses in the cycle after the soft-reset write (the core still runs) are ignored."""
    regs = await setup(dut)
    await regs.write(rm.CONTROL, rm.CONTROL_SOFT_RESET.mask())
    # write() returns at the falling edge after the write edge: soft_reset_o is high now
    assert int(dut.soft_reset_o.value) == 1
    for name in ("done_set_i", "exc_set_i", "overflow_set_i", "search_set_i"):
        getattr(dut, name).value = 1
    dut.search_dist_i.value = 7
    await RisingEdge(dut.s_axi_aclk_i)
    await FallingEdge(dut.s_axi_aclk_i)
    for name in ("done_set_i", "exc_set_i", "overflow_set_i", "search_set_i"):
        getattr(dut, name).value = 0
    for offset in (rm.STATUS, rm.EXC_CODE, rm.SEARCH_DIST):
        assert await regs.read(offset) == 0, f"{offset:#x}"
    await regs.pulse("done_set_i")
    assert rm.STATUS_DONE.get(await regs.read(rm.STATUS)) == 1, "pulses count again"


@cocotb.test()
async def test_regs_instr_rejected_during_core_reset(dut):
    """INSTR written while core_reset_i is high: STATUS.rejected, no instr_o pulse, INSTR read
    unchanged, no exception (review of P4.2: the pulse would be lost in the reset core)."""
    regs = await setup(dut)
    await regs.write(rm.INSTR, rm.Opcode.SIM)
    pulses = []

    async def watch():
        while True:
            await RisingEdge(dut.s_axi_aclk_i)
            await ReadOnly()
            pulses.append(int(dut.instr_o.value))

    dut.core_reset_i.value = 1
    task = cocotb.start_soon(watch())
    await regs.write(rm.INSTR, rm.Opcode.BIND)
    await regs.write(rm.INSTR, 0x03)                            # not an opcode: rejected too
    task.kill()
    dut.core_reset_i.value = 0
    assert sum(pulses) == 0, f"no pulse while the core is in reset: {pulses}"
    word = await regs.read(rm.STATUS)
    assert rm.STATUS_REJECTED.get(word) == 1 and rm.STATUS_ERROR.get(word) == 0, f"{word:#x}"
    assert await regs.read(rm.INSTR) == rm.Opcode.SIM, "INSTR read unchanged"
    assert await regs.read(rm.EXC_CODE) == 0



@cocotb.test()
async def test_regs_write_spacing(dut):
    """Two writes are stored at least three cycles apart, with AWVALID/WVALID held high and
    BREADY high: so no operand register is written in the cycle before an INSTR write, the
    rule the operand checks of hdc_issue rely on (hdc_axil_regs, aw_channel)."""
    await setup(dut)
    dut.s_axi_awaddr_i.value = rm.TEST
    dut.s_axi_wdata_i.value = 0x1234
    dut.s_axi_wstrb_i.value = 0xF
    dut.s_axi_awvalid_i.value = 1
    dut.s_axi_wvalid_i.value = 1
    stored = []
    for cycle in range(40):
        await RisingEdge(dut.s_axi_aclk_i)
        await ReadOnly()
        if (int(dut.s_axi_awready_o.value) and int(dut.s_axi_wready_o.value)):
            stored.append(cycle)            # the next edge stores a write
    await FallingEdge(dut.s_axi_aclk_i)
    dut.s_axi_awvalid_i.value = 0
    dut.s_axi_wvalid_i.value = 0
    gaps = [b - a for a, b in zip(stored, stored[1:])]
    assert len(stored) >= 10 and min(gaps) >= 3, f"writes stored at {stored} (gaps {gaps})"
    dut._log.info("back-to-back writes: one every %d cycles", min(gaps))
