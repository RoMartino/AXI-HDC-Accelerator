# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""How software drives the accelerator: one object per hardware generation (contract K5).

:class:`V1SafeProtocol` reproduces the v1 driver ``lib/src/hdc_class.cpp`` under the
conditions in which v1 works today:

* every MEMLD and MEMSTR is followed by a GPIO reset of the accelerator (``reset_hardware``,
  l.103), which clears the core and the stream engines but not the AXI registers, the
  scratchpads or the AXI-Stream FIFOs;
* MEMLD finds its data already in the PS->PL FIFO: the driver completes the MM2S DMA before it
  writes WSIZE, RS1 and the opcode (``hvmemld``, l.454-537);
* MEMSTR is issued before the S2MM DMA is armed (``hvmemstr``, l.540-625); the 1024-beat
  PL->PS FIFO absorbs the packet, so TREADY stays high;
* after a compute instruction the test bench waits a computed number of cycles before the next
  register access (in V9 neither busy nor done is visible to software, so the only safe
  protocol is a sufficient wait); then it writes INTERRUPT = 0x2, 0x1 like the driver;
* every SEARCH is preceded by a MEMSTR of its query (and so by a reset), as in the driver,
  whose ``accl_encoding`` stores the clipped query right before ``hvsearch``. v1 needs it:
  the search state is cleared only by ``rst_ni`` (audit A.2); if the instruction before the
  reset was itself a SEARCH, the AMSIZE pipeline registers follow HVSIZE while the core is
  idle and the first class is scored wrongly (finding N1 of P2); and right after a BUNDLE or
  CLIP the stale ``HVSIZE_READ_lat`` (HVSIZE x CB) rewinds the query pointer too early, so
  the first class is scored wrongly again (finding N3). N1 and N3 show only with two rows per
  class (R = 2). A store in between leaves MEMSTR as the last instruction and a reset as the
  last event, which avoids all three.

The test bench samples the ``busy_hdc_o`` port during the wait only to *measure* the cycles of
each instruction (``cycles_v1.json``) and to check that the computed wait was long enough; the
protocol never uses it to decide anything.

On v2 hardware (recognised, as software does, by the ID register; P4.2.1 on) the same sequences
run, except that INTERRUPT is not written (a reserved word in v2) and :meth:`status` reads
STATUS, EXC_CODE, EXC_INFO, SEARCH_DIST and SEARCH_IDX. This is how the bug reproductions and
the characterisation keep running unchanged on ``rtl/`` while P4.2 fixes the defects one by one.

:class:`V2Protocol` is the STATUS-register protocol of v2 (P4.2.5, when transfers became
instructions): the driver sequence of ``rtl/regmap.yaml``, completion read from STATUS. It is the
default protocol of ``rtl/`` (``sim/Makefile``, ``RTL=v2``) from P4.2.5.
"""

from __future__ import annotations

import contextlib
import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Dict, List, Optional

import cocotb
import cocotb.utils
import numpy as np
from cocotb.triggers import RisingEdge

from . import regs
from .cycles import PERM_MOD_CYCLES  # k mod R of a PERM with k >= R (v2)
from .stream import DMA_MAX_BYTES, FIFO_DEPTH_BEATS

if TYPE_CHECKING:   # pragma: no cover
    from .env import HdcEnv


class HdcTimeout(AssertionError):
    """The accelerator did not finish within the protocol's wait (stuck or too slow).

    It is an :class:`AssertionError` on purpose: a stuck core is a functional failure, and the
    bug reproductions (``expect_fail``) count it as the expected failure.
    """


class ProtocolError(RuntimeError):
    """The test bench was asked for something the protocol does not allow (a test bug)."""


@dataclass
class Status:
    """Software-visible status of the core (v2 STATUS register and exception code)."""

    busy: bool
    done: bool
    error: bool
    overflow: bool
    rejected: bool
    exception_code: int = 0
    distance: Optional[int] = None
    exception_info: int = 0
    search_index: Optional[int] = None

    @classmethod
    async def read(cls, env: HdcEnv) -> Status:
        """Read the v2 status registers.

        STATUS first, then EXC_CODE and EXC_INFO (which a later W1C of STATUS.error would
        clear), SEARCH_DIST and SEARCH_IDX.
        """
        from hdcref import regmap as rm
        word = await env.read_reg(rm.STATUS)
        return cls(busy=bool(rm.STATUS_BUSY.get(word)), done=bool(rm.STATUS_DONE.get(word)),
                   error=bool(rm.STATUS_ERROR.get(word)),
                   overflow=bool(rm.STATUS_OVERFLOW.get(word)),
                   rejected=bool(rm.STATUS_REJECTED.get(word)),
                   exception_code=await env.read_reg(rm.EXC_CODE),
                   exception_info=await env.read_reg(rm.EXC_INFO),
                   distance=await env.read_reg(rm.SEARCH_DIST),
                   search_index=await env.read_reg(rm.SEARCH_IDX))


async def is_v2_hardware(env: HdcEnv) -> bool:
    """Recognise a v2 accelerator the way software does: by the magic number in ID.

    On v1 the word is a scratch register that reads 0 after the AXI reset.
    """
    from hdcref import regmap as rm
    return await env.read_reg(rm.ID) == rm.ID_MAGIC_VALUE


@dataclass
class InstrRecord:
    """Measured timing of one instruction (information only, see cycles_v1.json)."""

    op: str
    d: int
    rows: int
    classes: int = 0
    wait_cycles: int = 0
    busy_cycles: int = 0
    perf_cycles: Optional[int] = None
    extra: Dict[str, int] = field(default_factory=dict)


def rows_of(cfg, d: int) -> int:
    """Rows of a D-dimensional HV (0 if D is not a whole number of rows)."""
    return d // cfg.row_bits if d % cfg.row_bits == 0 else 0


class Protocol:
    """Interface used by :class:`hdc_tb.env.HdcEnv`."""

    name = "abstract"

    async def init(self, env: HdcEnv) -> None:
        """Called once after :meth:`HdcEnv.start` released the resets."""

    async def memld(self, env: HdcEnv, addr: int, words: np.ndarray) -> None:
        raise NotImplementedError

    async def memstr(self, env: HdcEnv, addr: int, nbytes: int) -> np.ndarray:
        raise NotImplementedError

    async def execute(self, env: HdcEnv, op: str, rd: int, rs1: int, rs2: int, *, d: int,
                      classes: int = 0) -> InstrRecord:
        raise NotImplementedError

    async def status(self, env: HdcEnv) -> Optional[Status]:
        """The software-visible status, or None if the hardware has none (v1)."""
        return None

    async def settle(self, env: HdcEnv, op: str, d: int, classes: int = 0) -> None:
        """Wait, the protocol's way, for an instruction issued by hand to finish."""
        raise NotImplementedError

    async def clear_done(self, env: HdcEnv) -> None:
        """What the driver writes after an instruction to acknowledge it (nothing by default)."""

    def hvclass(self, classes: int, d: int) -> int:
        """The value of HVCLASS for a SEARCH of ``classes`` classes of D bits (v2: classes)."""
        return classes


class V1SafeProtocol(Protocol):
    """The v1 driver sequences, under the conditions in which v1 works (see module doc)."""

    name = "v1safe"

    def __init__(self, *, reset_after_transfer: bool = True, store_before_search: bool = True,
                 prefill: bool = True, wait_margin: int = 32, reset_cycles: int = 8,
                 record_perf: bool = False) -> None:
        self.reset_after_transfer = reset_after_transfer
        self.store_before_search = store_before_search
        self.prefill = prefill
        self.wait_margin = wait_margin
        self.reset_cycles = reset_cycles
        self.record_perf = record_perf
        self.v2_hw = False

    async def init(self, env: HdcEnv) -> None:
        """Refuse a top level without a busy port: the computed waits are checked against it.

        Then recognise v2 hardware (ID register): it has STATUS and no INTERRUPT register.
        """
        if env.busy is None:
            raise ProtocolError("V1SafeProtocol needs the busy port of the top level: without it "
                                "a wait that is too short, or a stuck core, would go unnoticed")
        self.v2_hw = await is_v2_hardware(env)

    async def status(self, env: HdcEnv) -> Optional[Status]:
        """STATUS and the exception registers on v2 hardware, None on v1."""
        return await Status.read(env) if self.v2_hw else None

    async def clear_done(self, env: HdcEnv) -> None:
        """What the v1 driver writes after every instruction: INTERRUPT = 0x2, then 0x1.

        INTERRUPT is reserved in v2, so nothing is written there.
        """
        if not self.v2_hw:
            await env.write_reg(regs.INTERRUPT, regs.INTERRUPT_CLEAR_DONE)
            await env.write_reg(regs.INTERRUPT, regs.INTERRUPT_ENABLE)

    # --- computed waits ------------------------------------------------------------------------
    def wait_cycles(self, cfg, op: str, d: int, classes: int = 0) -> int:
        """Cycles the test bench waits after a compute instruction before touching the core.

        An upper bound of the v1 timing (rows read plus pipeline latency, measured in
        cycles_v1.json) with a margin; it plays the role of the usleep() of the driver.
        """
        rows = max(1, rows_of(cfg, d) or math.ceil(d / cfg.row_bits))
        if op in ("bundle", "clip"):
            work = rows * cfg.cb
        elif op == "search":
            work = rows * max(1, classes)
        else:
            work = rows
        extra = 0
        if op == "permute" and self.v2_hw:
            extra = PERM_MOD_CYCLES       # v2 computes k mod R first when k >= R
        return 2 * work + self.wait_margin + extra

    async def settle(self, env: HdcEnv, op: str, d: int, classes: int = 0) -> None:
        await env.clocks(self.wait_cycles(env.cfg, op, d, classes))

    def transfer_cycles(self, cfg, nbytes: int, stall: float = 0.0) -> int:
        """Cycles allowed for a transfer; ``stall`` is the probability of a bubble per cycle."""
        beats = math.ceil(nbytes / cfg.row_bytes)
        return int(2 * beats / max(0.05, 1.0 - stall)) + self.wait_margin

    @staticmethod
    def check_transfer(cfg, addr: int, nbytes: int) -> None:
        """The V9 limits a driver transfer obeys: whole rows, DMA length, FIFO depth."""
        if nbytes <= 0 or nbytes % cfg.row_bytes:
            raise ProtocolError(f"transfer of {nbytes} B is not a whole number of "
                                f"{cfg.row_bytes}-byte rows")
        if nbytes > DMA_MAX_BYTES or nbytes // cfg.row_bytes > FIFO_DEPTH_BEATS:
            raise ProtocolError(f"transfer of {nbytes} B exceeds the V9 DMA/FIFO limits")
        if addr % cfg.row_bytes:
            raise ProtocolError(f"transfer address {addr:#x} is not row aligned")

    # --- transfers -----------------------------------------------------------------------------
    async def memld(self, env: HdcEnv, addr: int, words: np.ndarray) -> None:
        cfg = env.cfg
        words = np.asarray(words, dtype=np.uint32).ravel()
        nbytes = 4 * words.size
        self.check_transfer(cfg, addr, nbytes)
        if self.prefill:
            # MM2S completed before the instruction: the FIFO holds the whole packet.
            env.stream.push(words)
            await env.clocks(2)
        await env.write_reg(regs.WSIZE, nbytes)
        await env.write_reg(regs.RS1, addr)
        await env.write_reg(regs.INSTR, regs.OP_MEMLD)
        if not self.prefill:
            env.stream.push(words)
        drained = await env.stream.wait_input_idle(
            env.cycles_to_ns(self.transfer_cycles(cfg, nbytes, env.stream.valid_gaps)))
        if self.v2_hw:
            await env.wait_idle(64)         # v2: the MEMLD writes its last beat after taking it
        await self.clear_done(env)
        if self.reset_after_transfer:
            await env.reset()
        if not drained:
            raise HdcTimeout(f"MEMLD of {nbytes} B to {addr:#x}: the accelerator did not "
                             f"consume the packet within the computed wait")

    async def memstr(self, env: HdcEnv, addr: int, nbytes: int) -> np.ndarray:
        cfg = env.cfg
        self.check_transfer(cfg, addr, nbytes)
        await env.write_reg(regs.RSIZE, nbytes)
        await env.write_reg(regs.RS1, addr)
        await env.write_reg(regs.INSTR, regs.OP_MEMSTR)
        packet = await env.stream.pop(
            env.cycles_to_ns(self.transfer_cycles(cfg, nbytes, env.stream.backpressure)))
        if self.reset_after_transfer:
            await env.reset()
        if packet is None:
            raise HdcTimeout(f"MEMSTR of {nbytes} B from {addr:#x}: no complete packet "
                             f"(TLAST) within the computed wait")
        if packet.size != nbytes // 4:
            raise AssertionError(f"MEMSTR of {nbytes} B from {addr:#x} returned "
                                 f"{4 * packet.size} B")
        return packet

    # --- compute -------------------------------------------------------------------------------
    def hvclass(self, classes: int, d: int) -> int:
        """HVCLASS for a SEARCH of ``classes`` classes of D bits: bytes in v1, classes in v2."""
        from .bugs import pending
        if self.v2_hw and not pending("hvclass count"):
            return classes
        return classes * d // 8

    async def execute(self, env: HdcEnv, op: str, rd: int, rs1: int, rs2: int, *, d: int,
                      classes: int = 0) -> InstrRecord:
        cfg = env.cfg
        if op == "search":
            if self.store_before_search:
                await self.memstr(env, rs1, d // 8)     # the driver stores the query first
            await env.write_reg(regs.HVCLASS, self.hvclass(classes, d))
        # Driver order: RD, RS1, RS2, then the opcode.
        await env.write_reg(regs.RD, rd)
        await env.write_reg(regs.RS1, rs1)
        await env.write_reg(regs.RS2, rs2)
        wait = self.wait_cycles(cfg, op, d, classes)
        record = InstrRecord(op=op, d=d, rows=rows_of(cfg, d), classes=classes, wait_cycles=wait)
        await env.write_reg(regs.INSTR, regs.OPCODES[op])
        record.busy_cycles, still_busy = await env.wait_and_measure(wait)
        if still_busy:
            raise HdcTimeout(f"{op.upper()} (D={d}, rd={rd:#x}, rs1={rs1:#x}, rs2={rs2:#x}) "
                             f"still busy after the computed wait of {wait} cycles")
        await self.clear_done(env)
        if self.record_perf and op in regs.PERF_COUNTERS:
            record.perf_cycles = await env.read_reg(regs.PERF_COUNTERS[op])
        return record


class V2Protocol(Protocol):
    """STATUS-register protocol of v2 (contract K5, ``rtl/regmap.yaml``).

    The sequence of the driver (register map notes, "Issuing an instruction"): clear the flags
    with one W1C of STATUS, write the operands the opcode uses, write INSTR, read STATUS until
    busy = 0, then look at done/error. No reset after transfers, no computed waits: completion
    is read from STATUS. An instruction that ends with error raises :class:`HdcError` (with
    EXC_CODE and EXC_INFO) from the instruction methods; ``settle`` and ``status`` never raise,
    so the bug reproductions can look at the outcome themselves.

    The busy port of the top level is sampled only to measure the cycles of each instruction
    (``cycles_v2.json``), never to decide anything.
    """

    name = "v2"

    def __init__(self, *, wait_margin: int = 64, record_perf: bool = False) -> None:
        from hdcref import regmap  # generated from rtl/regmap.yaml (P4.1)
        self.regmap = regmap
        self.wait_margin = wait_margin
        self.record_perf = record_perf
        self.v2_hw = True

    async def init(self, env: HdcEnv) -> None:
        if not await is_v2_hardware(env):
            raise ProtocolError("V2Protocol: the ID register does not read the v2 magic number")

    # --- the driver sequence -------------------------------------------------------------------
    def bound_cycles(self, cfg, op: str, d: int = 0, classes: int = 0, nbytes: int = 0) -> int:
        """Generous bound of the cycles of an instruction (rows, counter rows, classes)."""
        rows = max(1, d // cfg.row_bits) if d else max(1, nbytes // cfg.row_bytes)
        work = {"bundle": rows * cfg.cb, "clip": rows * cfg.cb,
                "search": rows * max(1, classes)}.get(op, rows)
        return 4 * work + PERM_MOD_CYCLES + self.wait_margin

    async def wait_done(self, env: HdcEnv, max_cycles: int) -> Status:
        """Read STATUS until busy = 0; :class:`HdcTimeout` after ``max_cycles`` clock cycles."""
        rm = self.regmap
        deadline = env.cycles_to_ns(max_cycles)
        start = cocotb.utils.get_sim_time("ns")
        while True:
            word = await env.read_reg(rm.STATUS)
            if not rm.STATUS_BUSY.get(word):
                return await Status.read(env)
            if cocotb.utils.get_sim_time("ns") - start > deadline:
                raise HdcTimeout(f"STATUS.busy still 1 after {max_cycles} cycles")

    async def clear_flags(self, env: HdcEnv) -> None:
        await env.write_reg(self.regmap.STATUS, self.regmap.BY_NAME["STATUS"].w1c_mask)

    def check_outcome(self, st: Status, what: str) -> None:
        if st.error or not st.done:
            raise HdcError(f"{what}: {st}", st)

    async def issue(self, env: HdcEnv, op: str) -> None:
        await env.write_reg(self.regmap.INSTR, regs.OPCODES[op])

    # --- transfers -----------------------------------------------------------------------------
    async def memld(self, env: HdcEnv, addr: int, words: np.ndarray) -> None:
        words = np.asarray(words, dtype=np.uint32).ravel()
        nbytes = 4 * words.size
        await self.clear_flags(env)
        await env.write_reg(regs.WSIZE, nbytes)
        await env.write_reg(regs.RS1, addr)
        env.stream.push(words)
        await self.issue(env, "memld")
        st = await self.wait_done(env, self.transfer_cycles(env.cfg, nbytes, env.stream.valid_gaps))
        self.check_outcome(st, f"MEMLD of {nbytes} B to {addr:#x}")

    async def memstr(self, env: HdcEnv, addr: int, nbytes: int) -> np.ndarray:
        await self.clear_flags(env)
        await env.write_reg(regs.RSIZE, nbytes)
        await env.write_reg(regs.RS1, addr)
        await self.issue(env, "memstr")
        packet = await env.stream.pop(
            env.cycles_to_ns(self.transfer_cycles(env.cfg, nbytes, env.stream.backpressure)))
        st = await self.wait_done(env, 64)
        self.check_outcome(st, f"MEMSTR of {nbytes} B from {addr:#x}")
        if packet is None:
            raise HdcTimeout(f"MEMSTR of {nbytes} B from {addr:#x}: no packet")
        if packet.size != nbytes // 4:
            raise AssertionError(f"MEMSTR of {nbytes} B from {addr:#x} returned "
                                 f"{4 * packet.size} B")
        return packet

    def transfer_cycles(self, cfg, nbytes: int, stall: float = 0.0) -> int:
        beats = max(1, nbytes // cfg.row_bytes)
        return int(4 * beats / max(0.05, 1.0 - stall)) + self.wait_margin

    # --- compute -------------------------------------------------------------------------------
    async def execute(self, env: HdcEnv, op: str, rd: int, rs1: int, rs2: int, *, d: int,
                      classes: int = 0) -> InstrRecord:
        await self.clear_flags(env)
        if op == "search":
            await env.write_reg(regs.HVCLASS, classes)
        await env.write_reg(regs.RD, rd)
        await env.write_reg(regs.RS1, rs1)
        await env.write_reg(regs.RS2, rs2)
        record = InstrRecord(op=op, d=d, rows=rows_of(env.cfg, d), classes=classes,
                             extra={"rs2": rs2} if op in ("permute", "clip") else {})
        counter = BusyCounter(env)       # idle until INSTR: every cycle of STATUS.busy counts
        await self.issue(env, op)
        st = await self.wait_done(env, self.bound_cycles(env.cfg, op, d, classes))
        record.busy_cycles = counter.stop()
        self.check_outcome(st, f"{op.upper()} (D={d}, rd={rd:#x}, rs1={rs1:#x}, rs2={rs2:#x})")
        if self.record_perf and op in regs.PERF_COUNTERS:
            record.perf_cycles = await env.read_reg(regs.PERF_COUNTERS[op])
        return record

    async def status(self, env: HdcEnv) -> Optional[Status]:
        return await Status.read(env)

    async def settle(self, env: HdcEnv, op: str, d: int, classes: int = 0) -> None:
        """Wait for busy = 0 (STATUS), at most the bound of the instruction; never raises."""
        with contextlib.suppress(HdcTimeout):
            await self.wait_done(env, self.bound_cycles(env.cfg, op, d, classes))


class BusyCounter:
    """Count the rising edges with the busy port high, from creation to :meth:`stop`.

    Measurement only (cycles per instruction); the protocol never decides on the busy port.
    """

    def __init__(self, env: HdcEnv) -> None:
        self.env = env
        self.count = 0
        self.task = cocotb.start_soon(self._run()) if env.busy is not None else None

    async def _run(self) -> None:
        while True:
            await RisingEdge(self.env.clk)
            if self.env.busy_now():
                self.count += 1

    def stop(self) -> int:
        if self.task is not None:
            self.task.kill()
        return self.count


class HdcError(AssertionError):
    """An instruction ended with STATUS.error (or without done) under the v2 protocol."""

    def __init__(self, message: str, status: Optional[Status] = None) -> None:
        super().__init__(message)
        self.status = status


PROTOCOLS = {"v1safe": V1SafeProtocol, "v2": V2Protocol}


def make_protocol(name: str, **kwargs) -> Protocol:
    """Build a protocol by name (HDC_PROTOCOL in the Makefile)."""
    try:
        return PROTOCOLS[name](**kwargs)
    except KeyError:
        raise ProtocolError(f"unknown protocol {name!r}; known: {sorted(PROTOCOLS)}") from None


__all__: List[str] = ["BusyCounter", "HdcError", "HdcTimeout", "InstrRecord", "Protocol",
                      "ProtocolError", "Status", "V1SafeProtocol", "V2Protocol", "is_v2_hardware",
                      "make_protocol", "rows_of"]
