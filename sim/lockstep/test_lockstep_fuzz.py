# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Register fuzzer for the lockstep harness (sim/lockstep/hdc_lockstep.vhd).

v1 is the reference: the harness compares the two accelerators at every clock edge (outputs,
internal state, scratchpad read and write ports), so this test needs no model. It only has to
drive the inputs in many different ways, including the ones the v1 driver never uses:

* its own AXI4-Lite driver (the cocotb master always sends address and data together with full
  strobes and is always ready): address before data or data before address, partial byte
  strobes, BREADY and RREADY held low, a second read address sent while a read response waits
  (the path of audit A.8);
* registers rewritten while an instruction runs, an opcode written while busy, multi-bit
  opcodes with legal operands, addresses with high bits set, SEARCH with tied classes, MEMLD
  packets shorter or longer than WSIZE, stream bubbles and backpressure, a transfer and an
  instruction on the same bank, resets during an instruction, a slower or faster AXI clock.

At the end it reads the coverage counters of the harness and writes them, with the seed and
the configuration, to ``$HDC_BUILD/coverage/<run>.json``. ``sim/scripts/fuzz_coverage.py``
checks a batch of such files: every item must have happened somewhere in the batch.

Limits (the fuzzer stays inside them because outside them v1 itself stops GHDL with an integer
overflow, so nothing could be compared):

* HVSIZE is a whole, positive number of rows (4 * SIMD bytes), below 2**24, and is never
  written with partial strobes; HVCLASS is a whole number of rows below 2**24: otherwise a byte
  counter of ``exec_ctrl.vhd`` (``HVSIZE_READ`` at l.379 and l.387, ``AMSIZE_READ`` at l.373)
  can go below zero while the opcode register says SEARCH, and the next ``to_integer`` stops
  GHDL (P2 found the same stop with HVSIZE below one row). Partial rows are covered on the
  harness by the P2 bug tests;
* an opcode with the SEARCH bit has no other bit set (same reason);
* the AXI4-Lite reset is applied only while the core is idle, and HVSIZE is rewritten at once.
RS1, RS2 and RD may take any 32-bit value.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import cocotb
import numpy as np
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, ReadOnly, RisingEdge
from hdc_tb import regs
from hdc_tb.model import HdcConfig
from hdc_tb.stream import StreamPort

ACTIONS = int(os.environ.get("HDC_FUZZ_ACTIONS", "400"))
SELFTEST = os.environ.get("HDC_LOCKSTEP_SELFTEST", "0") not in ("", "0")
OPS = ["bind", "bundle", "clip", "permute", "sim", "search"]
NCOV = 31
COV_NAMES = [
    "exec BIND", "exec BUNDLE", "exec CLIP", "exec PERM", "exec SIM", "exec SEARCH",
    "exec multi-bit", "done BIND", "done BUNDLE", "done CLIP", "done PERM", "done SIM",
    "done SEARCH", "done multi-bit", "SEARCH with >= 2 classes", "SEARCH ties",
    "opcode refused by the checks", "MEMLD early TLAST", "core and stream on one bank",
    "reset during an instruction", "BVALID waiting for BREADY", "RVALID waiting for RREADY",
    "AWVALID != WVALID", "partial write strobes", "read address while RVALID",
    "halt cycles (v1)", "MEMLD started", "MEMSTR started",
    "recover during SEARCH", "SEARCH compare by recover alone", "SEARCH compare at en_r /= en_r2",
]
CLK_NS = 11.0


class AxiLite:
    """Pin-level AXI4-Lite master with the timing variations of the module docstring."""

    def __init__(self, dut, clk) -> None:
        self.dut = dut
        self.clk = clk
        for name in ("awvalid", "wvalid", "bready", "arvalid", "rready"):
            getattr(dut, f"s00_axi_{name}").value = 0
        for name in ("awaddr", "araddr", "wdata", "awprot", "arprot"):
            getattr(dut, f"s00_axi_{name}").value = 0
        dut.s00_axi_wstrb.value = 0xF

    def _get(self, name: str) -> int:
        v = getattr(self.dut, f"s00_axi_{name}").value
        return int(v) if v.is_resolvable else 0

    async def write(self, addr: int, data: int, strb: int = 0xF, skew: int = 0,
                    bready_delay: int = 0, limit: int = 200) -> None:
        """Write one register; skew > 0: address that many cycles first, < 0: data first."""
        d = self.dut
        d.s00_axi_awaddr.value = addr
        d.s00_axi_wdata.value = data & 0xFFFFFFFF
        d.s00_axi_wstrb.value = strb
        aw_at, w_at = (0, skew) if skew >= 0 else (-skew, 0)
        aw_done = w_done = False
        for cycle in range(limit):
            if not aw_done:
                d.s00_axi_awvalid.value = int(cycle >= aw_at)
            if not w_done:
                d.s00_axi_wvalid.value = int(cycle >= w_at)
            await RisingEdge(self.clk)
            if not aw_done and cycle >= aw_at and self._get("awready"):
                aw_done = True
                d.s00_axi_awvalid.value = 0
            if not w_done and cycle >= w_at and self._get("wready"):
                w_done = True
                d.s00_axi_wvalid.value = 0
            if aw_done and w_done:
                break
        d.s00_axi_awvalid.value = 0
        d.s00_axi_wvalid.value = 0
        for cycle in range(limit):
            d.s00_axi_bready.value = int(cycle >= bready_delay)
            await RisingEdge(self.clk)
            if cycle >= bready_delay and self._get("bvalid"):
                break
        d.s00_axi_bready.value = 0

    async def read(self, addr: int, rready_delay: int = 0, limit: int = 200) -> None:
        d = self.dut
        d.s00_axi_araddr.value = addr
        d.s00_axi_arvalid.value = 1
        for _ in range(limit):
            await RisingEdge(self.clk)
            if self._get("arready"):
                break
        d.s00_axi_arvalid.value = 0
        for cycle in range(limit):
            d.s00_axi_rready.value = int(cycle >= rready_delay)
            await RisingEdge(self.clk)
            if cycle >= rready_delay and self._get("rvalid"):
                break
        d.s00_axi_rready.value = 0

    async def read_overlapped(self, addr1: int, addr2: int, hold: int, limit: int = 60) -> None:
        """Second read address while the first response waits (RREADY low): audit A.8."""
        d = self.dut
        d.s00_axi_araddr.value = addr1
        d.s00_axi_arvalid.value = 1
        for _ in range(limit):
            await RisingEdge(self.clk)
            if self._get("arready"):
                break
        d.s00_axi_araddr.value = addr2
        for _ in range(limit):                      # v1 accepts it while RVALID is high
            await RisingEdge(self.clk)
            if self._get("arready"):
                break
        d.s00_axi_arvalid.value = 0
        for _ in range(hold):
            await RisingEdge(self.clk)
        for _ in range(limit):                      # drain whatever answers come
            d.s00_axi_rready.value = 1
            await RisingEdge(self.clk)
        d.s00_axi_rready.value = 0


class Fuzzer:
    """Random stimulus for the harness, inside the limits of the module docstring."""

    def __init__(self, dut, seed: int) -> None:
        import random
        self.dut = dut
        self.cfg = HdcConfig.from_env()
        self.rng = random.Random(seed)
        self.np_rng = np.random.default_rng(seed)
        self.seed = seed
        self.row = self.cfg.row_bytes
        self.bank = 1 << self.cfg.aw
        self.clk = dut.clk_i
        self.aclk = dut.s00_axi_aclk
        self.aclk_ns = self.rng.choice([CLK_NS, CLK_NS, CLK_NS, 7.0, 13.0])
        self.verbose = os.environ.get("HDC_FUZZ_LOG", "0") not in ("", "0")
        self.axi = AxiLite(dut, self.aclk)
        self.stream = StreamPort(dut, self.clk, self.cfg.simd, seed=seed + 1)

    # --- set-up --------------------------------------------------------------------------------
    async def start(self) -> None:
        cocotb.start_soon(Clock(self.clk, CLK_NS, units="ns").start())
        cocotb.start_soon(Clock(self.aclk, self.aclk_ns, units="ns").start())
        self.dut.rst_ni.value = 0
        self.dut.s00_axi_aresetn.value = 0
        await ClockCycles(self.clk, 8)
        self.dut.rst_ni.value = 1
        self.dut.s00_axi_aresetn.value = 1
        await ClockCycles(self.clk, 8)

    async def wait(self, cycles: int) -> None:
        if cycles > 0:
            await ClockCycles(self.clk, cycles)

    async def reset(self, cycles: int = 8) -> None:
        await RisingEdge(self.clk)
        self.dut.rst_ni.value = 0
        await self.wait(cycles)
        self.dut.rst_ni.value = 1
        await self.wait(4)

    def busy(self) -> bool:
        v = self.dut.busy_hdc_o.value
        return v.is_resolvable and int(v) == 1

    async def wait_idle(self, limit: int) -> bool:
        for _ in range(limit):
            await RisingEdge(self.clk)
            if not self.busy():
                return True
        return False

    def words(self, n: int) -> np.ndarray:
        return self.np_rng.integers(0, 2**32, size=n, dtype=np.uint64).astype(np.uint32)

    # --- registers -----------------------------------------------------------------------------
    async def write(self, offset: int, value: int, *, plain: bool = False) -> None:
        """A register write; unless ``plain``, with random skew, strobes and BREADY delay."""
        if offset == regs.HVSIZE:
            assert value >= self.row and value % self.row == 0 and value < (1 << 24)
        strb, skew, bdel = 0xF, 0, 0
        if not plain:
            r = self.rng.random()
            if r < 0.15:
                skew = self.rng.choice([-3, -1, 1, 2, 5])
            elif r < 0.25:
                bdel = self.rng.choice([1, 2, 6])
            if offset not in (regs.HVSIZE,) and self.rng.random() < 0.1:
                strb = self.rng.choice([0x1, 0x2, 0x3, 0xC, 0x6, 0x8])
        if self.verbose:
            self.dut._log.info("fuzz write %#04x = %#x strb %x skew %d", offset, value, strb, skew)
        await self.axi.write(offset, value, strb=strb, skew=skew, bready_delay=bdel)

    async def load(self, addr: int, words: np.ndarray) -> None:
        """MEMLD of whole rows with a clean protocol (data first, then a GPIO reset)."""
        self.stream.set_valid_gaps(0.0)
        self.stream.push(words)
        await self.wait(2)
        await self.write(regs.WSIZE, 4 * words.size, plain=True)
        await self.write(regs.RS1, addr, plain=True)
        await self.write(regs.INSTR, regs.OP_MEMLD, plain=True)
        for _ in range(4 * words.size // self.row + 50):
            await RisingEdge(self.clk)
            if self.stream.input_idle():
                break
        await self.reset()

    # --- random values -------------------------------------------------------------------------
    def hvsize(self) -> int:
        return self.row * self.rng.choice([1, 1, 2, 2, 3, 4, 5, 8])

    def address(self) -> int:
        r = self.rng.random()
        bank = self.rng.randrange(0, 4)
        row = self.rng.randrange(0, 64)
        if self.rng.random() < 0.05:                                 # near the end of the bank
            row = (self.bank // self.row) - self.rng.randrange(1, 3)
        offset = 0 if self.rng.random() < 0.85 else 4 * self.rng.randrange(0, self.cfg.simd)
        value = bank * self.bank + row * self.row + offset
        if r < 0.04:
            value += self.rng.randrange(4, 8) * self.bank                # just outside
        elif r < 0.10:
            value |= 1 << self.rng.randrange(self.cfg.aw + 8, 32)        # high address bits
        return value & 0xFFFFFFFF

    def scalar(self) -> int:
        return self.rng.choice([0, 1, 2, 3, 5, 7, self.rng.randrange(0, 1 << 17)])

    def opcode(self) -> int:
        r = self.rng.random()
        if r < 0.85:
            return regs.OPCODES[self.rng.choice(OPS + ["memld", "memstr"])]
        if r < 0.93:
            return 0
        value = self.rng.randrange(0, 256)                           # multi-bit or none
        if value & regs.OP_SEARCH and value != regs.OP_SEARCH:
            value &= ~regs.OP_SEARCH
        return value

    def value_for(self, offset: int) -> int:
        if offset == regs.HVSIZE:
            return self.hvsize()
        if offset in (regs.RS1, regs.RD):
            return self.address()
        if offset == regs.RS2:
            return self.address() if self.rng.random() < 0.6 else self.scalar()
        if offset == regs.INSTR:
            return self.opcode()
        if offset == regs.HVCLASS:
            return self.row * self.rng.randrange(0, 12)
        if offset in (regs.RSIZE, regs.WSIZE):
            return self.row * self.rng.randrange(0, 6) + (4 * self.rng.randrange(0, 4)
                                                          if self.rng.random() < 0.2 else 0)
        if offset == regs.INTERRUPT:
            return self.rng.choice([0, 1, 2, 3])
        return self.rng.getrandbits(32)

    # --- actions -------------------------------------------------------------------------------
    async def instruction(self) -> None:
        """A plausible instruction: operands, then the opcode, then a random wait."""
        op = self.rng.choice(OPS)
        if self.rng.random() < 0.3:
            await self.write(regs.HVSIZE, self.hvsize())
        if op == "search":
            await self.write(regs.HVCLASS, self.row * self.rng.randrange(0, 8))
        await self.write(regs.RD, self.address())
        await self.write(regs.RS1, self.address())
        await self.write(regs.RS2, self.scalar() if op in ("clip", "permute") else self.address())
        await self.write(regs.INSTR, regs.OPCODES[op])
        await self.wait(self.rng.choice([0, 1, 3, 8, 20, 60, 150]))

    async def multi_bit(self) -> None:
        """A multi-bit opcode (no SEARCH bit) with operands that pass the v1 checks."""
        pairs = [regs.OP_BIND | regs.OP_BUNDLE, regs.OP_BIND | regs.OP_SIM,
                 regs.OP_BUNDLE | regs.OP_SIM, regs.OP_BIND | regs.OP_CLIP,
                 regs.OP_BUNDLE | regs.OP_CLIP, regs.OP_BIND | regs.OP_PERM,
                 regs.OP_SIM | regs.OP_CLIP, regs.OP_BIND | regs.OP_BUNDLE | regs.OP_SIM]
        await self.write(regs.HVSIZE, self.row * self.rng.choice([1, 2]), plain=True)
        await self.write(regs.RD, 2 * self.bank + self.row * self.rng.randrange(0, 32), plain=True)
        await self.write(regs.RS1, 3 * self.bank + self.row * self.rng.randrange(0, 16), plain=True)
        await self.write(regs.RS2, 1 * self.bank + self.row * self.rng.randrange(0, 32), plain=True)
        await self.write(regs.INSTR, self.rng.choice(pairs), plain=True)
        await self.wait(self.rng.choice([20, 60, 120]))
        await self.axi.read(self.rng.choice([regs.PERF_BUNDLE, regs.PERF_BIND, regs.PERF_SIM,
                                             regs.PERF_CLIP, regs.PERF_PERM]))

    async def search_ties(self) -> None:
        """SEARCH over classes where two are identical: ties between class distances."""
        rows = self.rng.choice([1, 2, 3])
        n = self.rng.choice([2, 3, 4])
        words = rows * self.cfg.simd
        query = self.words(words)
        base = self.words(words)
        classes = [base.copy() for _ in range(n)]
        if n > 2:
            classes[0] = self.words(words)
        await self.load(0 * self.bank + 128 * self.row, query)
        await self.load(1 * self.bank + 128 * self.row, np.concatenate(classes))
        await self.write(regs.HVSIZE, rows * self.row, plain=True)
        await self.write(regs.HVCLASS, n * rows * self.row, plain=True)
        await self.write(regs.RD, 2 * self.bank + 200 * self.row, plain=True)
        await self.write(regs.RS1, 0 * self.bank + 128 * self.row, plain=True)
        await self.write(regs.RS2, 1 * self.bank + 128 * self.row, plain=True)
        await self.write(regs.INSTR, regs.OP_SEARCH, plain=True)
        await self.wait(rows * n + 40)
        await self.reset()                                           # v1: search state kept

    async def transfer(self) -> None:
        """MEMLD (packet shorter or longer than WSIZE, bubbles) or MEMSTR (backpressure)."""
        beats = self.rng.randrange(1, 6)
        if self.rng.random() < 0.6:
            self.stream.set_valid_gaps(self.rng.choice([0.0, 0.0, 0.3]))
            if self.rng.random() < 0.7:
                self.stream.push(self.words(beats * self.cfg.simd))
            await self.write(regs.WSIZE, self.row * self.rng.choice([beats, beats, beats + 1,
                                                                      max(1, beats - 1)]))
            await self.write(regs.RS1, self.address())
            await self.write(regs.INSTR, regs.OP_MEMLD)
            if self.rng.random() < 0.3:
                self.stream.push(self.words(beats * self.cfg.simd))
        else:
            self.stream.set_backpressure(self.rng.choice([0.0, 0.0, 0.3]))
            await self.write(regs.RSIZE, self.row * beats)
            await self.write(regs.RS1, self.address())
            await self.write(regs.INSTR, regs.OP_MEMSTR)
        await self.wait(self.rng.choice([2, 10, 40]))
        self.stream.pending_output()

    async def transfer_with_instruction(self) -> None:
        """A slow MEMLD and an instruction that writes the same bank: the core has priority."""
        bank = 2
        beats = self.rng.randrange(4, 12)
        self.stream.set_valid_gaps(0.5)
        self.stream.push(self.words(beats * self.cfg.simd))
        await self.write(regs.WSIZE, self.row * beats, plain=True)
        await self.write(regs.RS1, bank * self.bank + self.row * self.rng.randrange(0, 32),
                         plain=True)
        await self.write(regs.INSTR, regs.OP_MEMLD, plain=True)
        await self.write(regs.HVSIZE, self.row * self.rng.choice([2, 4]), plain=True)
        await self.write(regs.RD, bank * self.bank + self.row * self.rng.randrange(32, 64),
                         plain=True)
        await self.write(regs.RS1, 0 * self.bank, plain=True)
        await self.write(regs.RS2, 1 * self.bank, plain=True)
        await self.write(regs.INSTR, self.rng.choice([regs.OP_BIND, regs.OP_SIM]), plain=True)
        await self.wait(4 * beats + 30)
        await self.reset()
        self.stream.set_valid_gaps(0.0)

    async def reset_during_instruction(self) -> None:
        await self.instruction()
        await self.wait(self.rng.randrange(0, 12))
        await self.reset(self.rng.choice([1, 3, 8]))

    def coverage(self, k: int) -> int:
        """Coverage counter k of the harness (cov_o), now."""
        return (int(self.dut.cov_o.value) >> (32 * k)) & 0xFFFFFFFF

    async def stale_recover_search(self) -> None:
        """Halt/recover during SEARCH: a SEARCH armed while v1 still holds a stale recover.

        v1 halts when the core wants to write and RD decodes to no bank (the write grant is the
        OR of the write enables). If RD is rewritten to a bank that does not exist so that its
        decode turns empty exactly at the last write-back cycle of an instruction, v1 latches
        recover = 1 and goes back to INIT, where recover stays set. A SEARCH refused by the
        bank check (RS2 in bank 8) then arms the search enables while v1 stays in INIT with
        recover still 1, and the search unit compares the distance left in its input register
        (cleared to 0 by the reset) with the best one (8192): the only case where the
        "or v1_replay_i" of hdc_fu_search and the second enable register matter (coverage 29
        and 30). Two conditions: the class-end counter (AMSIZE) must be 0, so the opcode
        register must not hold SEARCH across the reset (v1 reloads AMSIZE from HVSIZE every idle
        cycle while it does, finding N1): INSTR = 0 is written first; and the window is one
        cycle, so the delay of the RD write is swept until both counters move.
        """
        start29, start30 = self.coverage(29), self.coverage(30)
        rows = self.rng.choice([2, 3, 4])
        for delay in range(0, rows + 12):
            await self.write(regs.INSTR, 0, plain=True)
            await self.reset()
            await self.write(regs.HVSIZE, rows * self.row, plain=True)
            await self.write(regs.RS1, 1 * self.bank, plain=True)
            await self.write(regs.RS2, 1, plain=True)
            await self.write(regs.RD, 2 * self.bank + 32 * self.row, plain=True)
            await self.write(regs.INSTR, regs.OP_PERM, plain=True)
            await self.wait(delay)
            await self.write(regs.RD, 10 * self.bank + 37 * self.row, plain=True)   # no such bank
            if not await self.wait_idle(40):                 # halted for good: unblock it
                await self.write(regs.RD, 2 * self.bank + 32 * self.row, plain=True)
                await self.wait_idle(200)
            await self.write(regs.HVCLASS, 2 * self.row, plain=True)
            await self.write(regs.HVSIZE, self.row, plain=True)
            await self.write(regs.RS1, 0, plain=True)
            # RS2 in bank 8: the bank check refuses the SEARCH, v1 stays in INIT
            await self.write(regs.RS2, 8 * self.bank, plain=True)
            await self.write(regs.RD, 3 * self.bank, plain=True)
            await self.write(regs.INSTR, regs.OP_SEARCH, plain=True)
            await self.wait(30)
            if self.coverage(29) > start29 and self.coverage(30) > start30:
                break
        await self.reset()

    async def axi_reset(self) -> None:
        """AXI4-Lite reset, only with the core idle; HVSIZE is rewritten at once."""
        if not await self.wait_idle(400):
            await self.reset()
        await RisingEdge(self.clk)
        self.dut.s00_axi_aresetn.value = 0
        await self.wait(8)
        self.dut.s00_axi_aresetn.value = 1
        await self.wait(4)
        await self.write(regs.HVSIZE, self.hvsize(), plain=True)

    async def read_reg(self) -> None:
        offset = self.rng.choice(range(0, 0x80, 4))
        if self.rng.random() < 0.15:
            await self.axi.read_overlapped(offset, self.rng.choice(range(0, 0x80, 4)),
                                           hold=self.rng.choice([1, 3, 8]))
        else:
            await self.axi.read(offset, rready_delay=self.rng.choice([0, 0, 0, 1, 4]))

    async def step(self) -> None:
        r = self.rng.random()
        if r < 0.34:
            await self.instruction()
        elif r < 0.58:
            offset = self.rng.choice([regs.HVSIZE, regs.HVTYPE, regs.RS1, regs.RS2, regs.RD,
                                      regs.INSTR, regs.HVCLASS, regs.HDC_REQ, regs.RSIZE,
                                      regs.WSIZE, regs.INTERRUPT, regs.TEST, 0x4C, 0x60, 0x78,
                                      regs.SIMD, regs.PERF_BUNDLE])
            await self.write(offset, self.value_for(offset))
            await self.wait(self.rng.choice([0, 0, 1, 2, 5, 13]))
        elif r < 0.66:
            await self.transfer()
        elif r < 0.70:
            await self.multi_bit()
        elif r < 0.72:
            await self.search_ties()
        elif r < 0.74:
            await self.transfer_with_instruction()
        elif r < 0.77:
            await self.reset_during_instruction()
        elif r < 0.795:
            await self.reset()
        elif r < 0.80:
            await self.stale_recover_search()
        elif r < 0.81:
            await self.axi_reset()
        elif r < 0.95:
            await self.read_reg()
        else:
            await self.wait(self.rng.choice([10, 50, 200]))


async def check_clean(dut, label: str) -> None:
    await RisingEdge(dut.clk_i)
    await ReadOnly()
    assert int(dut.mismatch_o.value) == 0, f"{label}: lockstep mismatch (see the log)"
    await RisingEdge(dut.clk_i)                     # leave the read-only phase


def record_coverage(dut, fz: Fuzzer, test: str) -> dict:
    value = int(dut.cov_o.value)
    counts = [(value >> (32 * k)) & 0xFFFFFFFF for k in range(NCOV)]
    data = {
        "test": test, "seed": fz.seed, "actions": ACTIONS,
        "config": {"simd": fz.cfg.simd, "cb": fz.cfg.cb, "aw": fz.cfg.aw,
                   "perf": os.environ.get("HDC_PERF", "true"),
                   "clk_ns": CLK_NS, "aclk_ns": fz.aclk_ns},
        "coverage": dict(zip(COV_NAMES, counts)),
    }
    out = Path(os.environ.get("HDC_BUILD", "build/sim")) / "coverage"
    out.mkdir(parents=True, exist_ok=True)
    name = f"{os.environ.get('HDC_RUN_NAME', 'fuzz')}_{test}_seed{fz.seed}.json"
    (out / name).write_text(json.dumps(data, indent=1))
    return data


@cocotb.test(skip=SELFTEST)
async def test_lockstep_fuzz(dut):
    """Random register traffic, instructions, transfers and resets: v1 and rtl/ stay equal."""
    fz = Fuzzer(dut, cocotb.RANDOM_SEED)
    await fz.start()
    await fz.write(regs.HVSIZE, 2 * fz.row, plain=True)
    for bank in range(4):                       # random data in the first rows of every bank
        await fz.load(bank * fz.bank, fz.words(64 * fz.cfg.simd))
    await fz.stale_recover_search()             # once in every run (coverage 28-30)
    for i in range(ACTIONS):
        await fz.step()
        if i % 50 == 49:
            await check_clean(dut, f"after {i + 1} actions")
    await fz.wait_idle(2000)
    await check_clean(dut, "end")
    data = record_coverage(dut, fz, "fuzz")
    dut._log.info("lockstep fuzz: %d actions, AXI clock %.1f ns, coverage %s", ACTIONS,
                  fz.aclk_ns, data["coverage"])


@cocotb.test(skip=not SELFTEST)
async def test_lockstep_self_check(dut):
    """The checker must see a difference: rtl/ gets different register values (backdoor).

    Runs only with HDC_LOCKSTEP_SELFTEST=1 (the harness is then built with
    STOP_ON_MISMATCH=false and SELF_TEST=true), where it must end with mismatch_o = 1;
    elsewhere it is reported as skipped, never as a pass.
    """
    fz = Fuzzer(dut, 1)
    await fz.start()
    await fz.write(regs.HVSIZE, 2 * fz.row, plain=True)
    await fz.load(0, fz.words(64 * fz.cfg.simd))
    await fz.load(fz.bank, fz.words(64 * fz.cfg.simd))
    await fz.write(regs.RD, 2 * fz.bank, plain=True)
    await fz.write(regs.RS1, 0, plain=True)
    await fz.write(regs.RS2, fz.bank, plain=True)
    await fz.write(regs.INSTR, regs.OP_BIND, plain=True)
    await fz.wait(50)
    await RisingEdge(dut.clk_i)
    await ReadOnly()
    assert int(dut.mismatch_o.value) == 1, "the lockstep checker did not see the injected fault"
    dut._log.info("lockstep self-check: the injected fault was detected")
