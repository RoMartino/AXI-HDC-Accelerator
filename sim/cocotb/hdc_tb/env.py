# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""The test environment of the accelerator top level (contract K5): :class:`HdcEnv`.

``HdcEnv(dut)`` wraps one accelerator instance: clocks and resets, the AXI4-Lite master
(cocotbext-axi), the AXI-Stream FIFOs (:mod:`hdc_tb.stream`), the scoreboard
(:class:`hdc_tb.model.SpmModel`) and a :class:`hdc_tb.protocol.Protocol` that decides how the
instructions are sequenced. Generics come from the environment variables HDC_SIMD, HDC_CB,
HDC_AW and HDC_SPM_NUM, which ``sim/Makefile`` sets from the same values it passes to GHDL.

Every instruction method updates the scoreboard with ``hdcref`` and returns; results are
checked by reading scratchpad regions back with :meth:`HdcEnv.check`.

Port names come from :data:`PORTS`, chosen by HDC_RTL (the v1 wrapper
``HDC_HW_Accelerator_v1_0_wrapper`` for ``v1``); a test may also pass its own :class:`Ports`.
"""

from __future__ import annotations

import os
import random
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

import cocotb
import numpy as np
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, ReadOnly, RisingEdge
from cocotbext.axi import AxiLiteBus, AxiLiteMaster

from . import regs
from .model import HdcConfig, SpmModel
from .protocol import InstrRecord, Protocol, Status, make_protocol
from .stream import DMA_MAX_BYTES, FIFO_DEPTH_BEATS, StreamPort

CLOCK_PERIOD_NS = 11.0
"""FCLK0 of the Zybo design is 90.909 MHz; both clock ports are tied to it in V9."""


@dataclass(frozen=True)
class Ports:
    """Names of the top-level ports the environment drives or observes."""

    clk: str = "clk_i"
    axi_clk: Optional[str] = "s00_axi_aclk"     # None: single clock
    rst_n: str = "rst_ni"                       # accelerator reset (GPIO in V9)
    axi_rst_n: Optional[str] = "s00_axi_aresetn"
    axil_prefix: str = "s00_axi"
    s_axis_prefix: str = "s_axis"
    m_axis_prefix: str = "m_axis"
    busy: Optional[str] = "busy_hdc_o"           # observed for measurements only
    done: Optional[str] = "done_hdc_o"
    ls_busy: Optional[str] = "load_store_busy_o"


PORTS: Dict[str, Ports] = {
    "v1": Ports(),
    # rtl/hdc_accel_top.vhd since P4.2.9: one clock, the AXI reset resets everything, rst_ni the
    # core; irq_o is the interrupt, busy_o is STATUS.busy.
    "v2": Ports(clk="s00_axi_aclk", axi_clk=None, busy="busy_o", done="irq_o"),
}
"""Port names of each RTL under test, selected by HDC_RTL (sim/Makefile ``RTL=``)."""


def ports_for_rtl(rtl: Optional[str] = None) -> Ports:
    """Port names for ``rtl`` (default: the HDC_RTL environment variable, else ``v1``)."""
    name = rtl or os.environ.get("HDC_RTL") or "v1"
    try:
        return PORTS[name]
    except KeyError:
        raise ValueError(f"no port names for RTL {name!r}; known: {sorted(PORTS)}") from None


def _handle(dut, name: Optional[str]):
    if name is None:
        return None
    try:
        return getattr(dut, name)
    except AttributeError:
        return None


class HdcEnv:
    """One accelerator under test, with its scoreboard and its software protocol."""

    def __init__(self, dut, protocol: Optional[Protocol] = None, *,
                 cfg: Optional[HdcConfig] = None, ports: Optional[Ports] = None,
                 seed: Optional[int] = None, valid_gaps: float = 0.0,
                 backpressure: float = 0.0, clock_period_ns: float = CLOCK_PERIOD_NS,
                 axi_clock_period_ns: Optional[float] = None,
                 layout: Optional[str] = None) -> None:
        self.dut = dut
        self.cfg = cfg or HdcConfig.from_env()
        self.ports = ports = ports or ports_for_rtl()
        self.seed = cocotb.RANDOM_SEED if seed is None else seed
        self.rng = random.Random(self.seed)
        self.np_rng = np.random.default_rng(self.seed)
        self.layout = layout or os.environ.get("HDC_LAYOUT") or "v1"
        self.protocol = protocol or make_protocol(os.environ.get("HDC_PROTOCOL") or "v1safe")
        if hasattr(self.protocol, "record_perf") and os.environ.get("HDC_PERF") == "true":
            self.protocol.record_perf = True   # read the v1 performance counter of each op
        self.period_ns = clock_period_ns
        self.axi_period_ns = axi_clock_period_ns or clock_period_ns

        self.clk = getattr(dut, ports.clk)
        self.axi_clk = _handle(dut, ports.axi_clk)
        self.rst_n = getattr(dut, ports.rst_n)
        self.axi_rst_n = _handle(dut, ports.axi_rst_n)
        self.busy = _handle(dut, ports.busy)
        self.done = _handle(dut, ports.done)
        self.ls_busy = _handle(dut, ports.ls_busy)

        axil_clk = self.axi_clk if self.axi_clk is not None else self.clk
        self.axil = AxiLiteMaster(AxiLiteBus.from_prefix(dut, ports.axil_prefix), axil_clk,
                                  self.axi_rst_n, reset_active_level=False)
        for log in (self.axil.write_if.log, self.axil.read_if.log):
            log.setLevel("WARNING")
        self.stream = StreamPort(dut, self.clk, self.cfg.simd, valid_gaps=valid_gaps,
                                 backpressure=backpressure, seed=self.seed + 1,
                                 in_prefix=ports.s_axis_prefix, out_prefix=ports.m_axis_prefix)
        self.model = SpmModel(self.cfg)
        self.records: List[InstrRecord] = []
        self.record_cycles = True
        self._hvsize: Optional[int] = None
        self._started = False

    # --- time ----------------------------------------------------------------------------------
    def cycles_to_ns(self, cycles: float) -> float:
        return cycles * self.period_ns

    async def clocks(self, n: int) -> None:
        """Wait ``n`` rising edges of the accelerator clock."""
        if n > 0:
            await ClockCycles(self.clk, n)

    # --- reset and start -----------------------------------------------------------------------
    async def start(self) -> None:
        """Start the clocks, apply both resets and initialise the protocol."""
        if self._started:
            return
        self._started = True
        if self.axi_clk is None:                 # single-clock v2 top: optional pin trace (P4.4)
            from .trace import maybe_start
            maybe_start(self.dut)
        cocotb.start_soon(Clock(self.clk, self.period_ns, units="ns").start())
        if self.axi_clk is not None:
            self._axi_clock_task = cocotb.start_soon(
                Clock(self.axi_clk, self.axi_period_ns, units="ns").start())
        self.rst_n.value = 0
        if self.axi_rst_n is not None:
            self.axi_rst_n.value = 0
        await self.clocks(8)
        self.rst_n.value = 1
        if self.axi_rst_n is not None:
            self.axi_rst_n.value = 1
        await self.clocks(8)
        harness_rows = _handle(self.dut, "checked_rows_o")
        if harness_rows is not None:      # results-only lockstep harness: show its progress
            self.dut._log.info("results harness: %d rows and %d output beats compared so far",
                               int(harness_rows.value), int(self.dut.stream_beats_o.value))
        await self.protocol.init(self)

    async def set_axi_clock(self, period_ns: float) -> None:
        """Restart the AXI-Lite clock with another period (two-clock top levels only)."""
        if self.axi_clk is None:
            raise RuntimeError("this top level has a single clock")
        await RisingEdge(self.clk)
        self._axi_clock_task.kill()
        period_ps = 2 * round(period_ns * 500)          # whole, even number of picoseconds
        self.axi_period_ns = period_ps / 1000
        self._axi_clock_task = cocotb.start_soon(
            Clock(self.axi_clk, period_ps, units="ps").start())

    async def reset(self, cycles: Optional[int] = None) -> None:
        """Pulse the accelerator reset (``rst_ni``, the GPIO of V9).

        It clears the core and the stream engines; it does not clear the AXI registers, the
        scratchpads or the AXI-Stream FIFOs (as in V9).
        """
        cycles = cycles or getattr(self.protocol, "reset_cycles", 8)
        await RisingEdge(self.clk)
        self.rst_n.value = 0
        await self.clocks(cycles)
        self.rst_n.value = 1
        await self.clocks(4)

    async def axi_reset(self, cycles: int = 8) -> None:
        """Pulse the AXI-Lite reset (``s00_axi_aresetn``).

        On v1 it clears the register file only; on v2 everything (register file, core, stream
        engines).
        """
        if self.axi_rst_n is None:
            raise RuntimeError("this top level has no separate AXI reset")
        await RisingEdge(self.clk)
        self.axi_rst_n.value = 0
        await self.clocks(cycles)
        self.axi_rst_n.value = 1
        await self.clocks(4)
        self._hvsize = None

    # --- registers -----------------------------------------------------------------------------
    async def write_reg(self, offset: int, value: int) -> None:
        await self.axil.write_dword(offset, int(value) & 0xFFFFFFFF)
        if offset == regs.HVSIZE:
            self._hvsize = int(value) & 0xFFFFFFFF

    async def read_reg(self, offset: int) -> int:
        return int(await self.axil.read_dword(offset))

    async def set_hvsize(self, d: int) -> None:
        """Write HVSIZE = D / 8 bytes (skipped when unchanged)."""
        nbytes = d // 8
        if self._hvsize != nbytes:
            await self.write_reg(regs.HVSIZE, nbytes)

    async def status(self) -> Optional[Status]:
        """Software-visible status (None on v1, which has no status register)."""
        return await self.protocol.status(self)

    # --- observation (measurement only) --------------------------------------------------------
    def busy_now(self) -> bool:
        return self.busy is not None and bool(self.busy.value)

    async def wait_and_measure(self, cycles: int) -> Tuple[int, bool]:
        """Wait ``cycles`` clock cycles; return (cycles with busy high, busy still high).

        The busy port is sampled at every rising edge until it is seen low after the start;
        the rest of the wait is a plain timer.
        """
        if self.busy is None:
            await self.clocks(cycles)
            return 0, False
        busy_cycles = 0
        waited = 0
        while waited < cycles:
            await RisingEdge(self.clk)
            waited += 1
            if self.busy.value:
                busy_cycles += 1
            elif busy_cycles or waited > 4:
                break
        if waited < cycles:
            await self.clocks(cycles - waited)
        await ReadOnly()
        still = bool(self.busy.value)
        await RisingEdge(self.clk)
        return busy_cycles, still

    async def wait_idle(self, max_cycles: int) -> bool:
        """Test-bench helper: wait until busy is low (sampled per cycle); False on timeout."""
        for _ in range(max_cycles):
            await RisingEdge(self.clk)
            if not self.busy_now():
                return True
        return False

    # --- transfers -----------------------------------------------------------------------------
    def max_transfer_bytes(self) -> int:
        """Largest single MEMLD/MEMSTR of the V9 system: FIFO depth and 16-bit DMA length."""
        rows = min(FIFO_DEPTH_BEATS, DMA_MAX_BYTES // self.cfg.row_bytes)
        return rows * self.cfg.row_bytes

    async def memld(self, addr: int, words) -> None:
        """Load ``words`` (uint32) into the scratchpad at byte address ``addr``."""
        words = np.asarray(words, dtype=np.uint32).ravel()
        await self.protocol.memld(self, addr, words)
        self.model.write(addr, words)

    async def memstr(self, addr: int, nbytes: int) -> np.ndarray:
        """Store ``nbytes`` from the scratchpad at ``addr``; return the words read."""
        return await self.protocol.memstr(self, addr, nbytes)

    async def load_region(self, addr: int, words) -> None:
        """MEMLD of any length, split into transfers the V9 system allows."""
        words = np.asarray(words, dtype=np.uint32).ravel()
        chunk = self.max_transfer_bytes() // 4
        for start in range(0, words.size, chunk):
            await self.memld(addr + 4 * start, words[start:start + chunk])

    async def store_region(self, addr: int, nbytes: int) -> np.ndarray:
        """MEMSTR of any length, split into transfers the V9 system allows."""
        chunk = self.max_transfer_bytes()
        parts = []
        for start in range(0, nbytes, chunk):
            parts.append(await self.memstr(addr + start, min(chunk, nbytes - start)))
        return np.concatenate(parts) if parts else np.zeros(0, dtype=np.uint32)

    async def check(self, addr: int, nbytes: int, what: str = "") -> np.ndarray:
        """Read a region back and compare it with the scoreboard (raises on mismatch)."""
        got = await self.store_region(addr, nbytes)
        self.model.check(addr, got, what)
        return got

    # --- compute instructions ------------------------------------------------------------------
    async def execute(self, op: str, rd: int, rs1: int, rs2: int, d: int,
                      classes: int = 0) -> InstrRecord:
        """Run one instruction through the protocol without updating the scoreboard."""
        await self.set_hvsize(d)
        record = await self.protocol.execute(self, op, rd, rs1, rs2, d=d, classes=classes)
        if self.record_cycles:
            self.records.append(record)
        return record

    async def bind(self, rd: int, rs1: int, rs2: int, d: int) -> np.ndarray:
        """BIND rd = rs1 XOR rs2 (D bits); returns the expected result."""
        await self.execute("bind", rd, rs1, rs2, d)
        return self.model.bind(rd, rs1, rs2, d)

    async def bundle(self, rd: int, rs1: int, rs2: int, d: int) -> Tuple[np.ndarray, bool]:
        """BUNDLE rd.c = rs1.c + rs2 (counters at rs1/rd, HV at rs2)."""
        await self.execute("bundle", rd, rs1, rs2, d)
        return self.model.bundle(rd, rs1, rs2, d, self.layout)

    async def clip(self, rd: int, rs1: int, n: int, d: int) -> np.ndarray:
        """CLIP rd = (rs1.c > floor(n / 2)); n is the scalar operand in RS2."""
        await self.execute("clip", rd, rs1, n, d)
        return self.model.clip(rd, rs1, n, d, self.layout)

    async def permute(self, rd: int, rs1: int, k: int, d: int) -> np.ndarray:
        """PERM rd = rs1 rotated by k rows (k is the scalar operand in RS2)."""
        await self.execute("permute", rd, rs1, k, d)
        return self.model.permute(rd, rs1, k, d)

    async def sim(self, rd: int, rs1: int, rs2: int, d: int) -> int:
        """SIM rd (one word) = Hamming distance of rs1 and rs2."""
        await self.execute("sim", rd, rs1, rs2, d)
        return self.model.sim(rd, rs1, rs2, d)

    async def search(self, rd: int, rs1: int, rs2: int, classes: int, d: int) -> Tuple[int, int]:
        """SEARCH rd (one word) = first class at minimum distance from rs1 (classes at rs2)."""
        await self.execute("search", rd, rs1, rs2, d, classes)
        return self.model.search(rd, rs1, rs2, classes, d)

    # --- raw register sequences (bug reproductions) ---------------------------------------------
    async def write_operands(self, rd: int, rs1: int, rs2: int, *, d: Optional[int] = None,
                             classes: Optional[int] = None) -> None:
        """Write HVSIZE (if ``d``), HVCLASS (if ``classes``), RD, RS1, RS2 without issuing."""
        if d is not None:
            await self.set_hvsize(d)
        if classes is not None:
            await self.write_reg(regs.HVCLASS,
                                 self.protocol.hvclass(classes, d or 8 * (self._hvsize or 0)))
        await self.write_reg(regs.RD, rd)
        await self.write_reg(regs.RS1, rs1)
        await self.write_reg(regs.RS2, rs2)

    async def issue(self, op: str) -> None:
        """Write the opcode register only: no wait, no scoreboard update."""
        await self.write_reg(regs.INSTR, regs.OPCODES[op])

    async def issue_raw(self, op: str, rd: int, rs1: int, rs2: int, *, d: Optional[int] = None,
                        classes: Optional[int] = None) -> None:
        """Operands then opcode, with no wait (what software does without a protocol)."""
        await self.write_operands(rd, rs1, rs2, d=d, classes=classes)
        await self.issue(op)

    async def wait_done(self, max_cycles: int = 100000) -> None:
        """Wait for the end of the current instruction (busy port; test-bench helper)."""
        if not await self.wait_idle(max_cycles):
            from .protocol import HdcTimeout
            raise HdcTimeout(f"busy still high after {max_cycles} cycles")

    # --- random data ---------------------------------------------------------------------------
    def random_words(self, n: int) -> np.ndarray:
        return self.np_rng.integers(0, 2**32, size=n, dtype=np.uint64).astype(np.uint32)
