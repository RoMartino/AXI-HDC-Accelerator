# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Register fuzzer for the lockstep harness (sim/lockstep/hdc_lockstep.vhd).

v1 is the reference: the harness compares the two accelerators at every clock edge, so this
test needs no model. It only has to drive the inputs in many different ways, including the
ones the v1 driver never uses: registers rewritten while an instruction runs, an opcode
written while busy, multi-bit opcodes, MEMLD packets shorter or longer than WSIZE, stream
bubbles and backpressure, resets in the middle of an instruction.

Limits (the fuzzer stays inside them because outside them v1 itself stops GHDL with an
integer overflow, so nothing could be compared):

* every register value is below 2**24;
* HVSIZE is a whole, positive number of rows (4 * SIMD bytes) and HVCLASS a whole number of
  rows: otherwise a byte counter of ``exec_ctrl.vhd`` (``HVSIZE_READ`` at l.379 and l.387,
  ``AMSIZE_READ`` at l.373) can go below zero while the opcode register says SEARCH, and the
  next ``to_integer`` stops GHDL (found by this fuzzer; P2 found the same stop with HVSIZE
  below one row). Partial rows are still covered on the harness by the P2 bug tests;
* an opcode with the SEARCH bit has no other bit set (same reason);
* the AXI4-Lite reset is applied only while the core is idle, and HVSIZE is rewritten at once.

At the end the test reports how many cycles the v1 core spent with ``halt_hdc`` high, so that
the halt/recover logic is known to have been exercised (or not).
"""

from __future__ import annotations

import os

import cocotb
from cocotb.triggers import ReadOnly, RisingEdge
from hdc_tb import HdcEnv, regs

ACTIONS = int(os.environ.get("HDC_FUZZ_ACTIONS", "400"))
OPS = ["bind", "bundle", "clip", "permute", "sim", "search"]
WRITABLE = [regs.HVSIZE, regs.HVTYPE, regs.RS1, regs.RS2, regs.RD, regs.INSTR, regs.HVCLASS,
            regs.HDC_REQ, regs.RSIZE, regs.WSIZE, regs.INTERRUPT, regs.TEST,
            0x4C, 0x50, 0x60, 0x78, regs.SIMD, regs.PERF_BUNDLE]


class Fuzzer:
    """Random stimulus for the harness, inside the limits of the module docstring."""

    def __init__(self, env: HdcEnv) -> None:
        self.env = env
        self.cfg = env.cfg
        self.rng = env.rng
        self.row = self.cfg.row_bytes
        self.bank = 1 << self.cfg.aw
        self.verbose = os.environ.get("HDC_FUZZ_LOG", "0") not in ("", "0")

    # --- random values inside the limits of the module docstring ------------------------------
    def hvsize(self) -> int:
        return self.row * self.rng.choice([1, 1, 2, 2, 3, 4, 5, 8])    # whole rows only

    def address(self) -> int:
        r = self.rng.random()
        bank = self.rng.randrange(0, 4)
        if r < 0.05:
            bank = self.rng.randrange(4, 8)                          # outside the scratchpad
        row = self.rng.randrange(0, 64)
        offset = 0 if self.rng.random() < 0.85 else 4 * self.rng.randrange(0, self.cfg.simd)
        if self.rng.random() < 0.05:                                 # near the end of the bank
            row = (self.bank // self.row) - self.rng.randrange(1, 3)
        return bank * self.bank + row * self.row + offset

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
        return self.rng.randrange(0, 1 << 24)

    # --- actions --------------------------------------------------------------------------------
    async def wait(self, cycles: int) -> None:
        await self.env.clocks(cycles)

    async def write(self, offset: int, value: int) -> None:
        if offset == regs.HVSIZE:
            assert value >= self.row and value % self.row == 0
        if self.verbose:
            self.env.dut._log.info("fuzz write %#04x = %#x", offset, value)
        await self.env.write_reg(offset, value)

    async def instruction(self) -> None:
        """A plausible instruction: operands, then the opcode, then a random wait."""
        op = self.rng.choice(OPS)
        if self.rng.random() < 0.3:
            await self.write(regs.HVSIZE, self.hvsize())
        if op == "search":
            await self.write(regs.HVCLASS, self.row * self.rng.randrange(0, 8))
        await self.write(regs.RD, self.address())
        await self.write(regs.RS1, self.address())
        await self.write(regs.RS2, self.scalar() if op in ("clip", "permute")
                         else self.address())
        await self.write(regs.INSTR, regs.OPCODES[op])
        await self.wait(self.rng.choice([0, 1, 3, 8, 20, 60, 150]))

    async def load(self) -> None:
        """MEMLD with a packet that may be shorter or longer than WSIZE, and stream bubbles."""
        beats = self.rng.randrange(1, 6)
        self.env.stream.set_valid_gaps(self.rng.choice([0.0, 0.0, 0.3]))
        if self.rng.random() < 0.7:
            self.env.stream.push(self.env.random_words(beats * self.cfg.simd))
        await self.write(regs.WSIZE, self.row * self.rng.choice([beats, beats, beats + 1,
                                                                  max(1, beats - 1)]))
        await self.write(regs.RS1, self.address())
        await self.write(regs.INSTR, regs.OP_MEMLD)
        if self.rng.random() < 0.3:
            self.env.stream.push(self.env.random_words(beats * self.cfg.simd))
        await self.wait(self.rng.choice([2, 10, 40]))

    async def store(self) -> None:
        """MEMSTR with random backpressure on the output stream."""
        self.env.stream.set_backpressure(self.rng.choice([0.0, 0.0, 0.3]))
        await self.write(regs.RSIZE, self.row * self.rng.randrange(1, 6))
        await self.write(regs.RS1, self.address())
        await self.write(regs.INSTR, regs.OP_MEMSTR)
        await self.wait(self.rng.choice([2, 10, 40]))
        self.env.stream.pending_output()                              # drop what came out

    async def axi_reset(self) -> None:
        """AXI4-Lite reset, only with the core idle; HVSIZE is rewritten at once."""
        if not await self.env.wait_idle(400):
            await self.env.reset()
        await self.env.axi_reset()
        await self.write(regs.HVSIZE, self.hvsize())

    async def step(self) -> None:
        r = self.rng.random()
        if r < 0.40:
            await self.instruction()
        elif r < 0.70:
            offset = self.rng.choice(WRITABLE)
            await self.write(offset, self.value_for(offset))
            await self.wait(self.rng.choice([0, 0, 1, 2, 5, 13]))
        elif r < 0.78:
            await self.load()
        elif r < 0.85:
            await self.store()
        elif r < 0.90:
            await self.env.reset()                                    # GPIO reset
        elif r < 0.91:
            await self.axi_reset()
        elif r < 0.96:
            await self.env.read_reg(self.rng.choice(range(0, 0x80, 4)))
        else:
            await self.wait(self.rng.choice([10, 50, 200]))


async def check_clean(dut, label: str) -> None:
    await RisingEdge(dut.clk_i)
    await ReadOnly()
    assert int(dut.mismatch_o.value) == 0, f"{label}: lockstep mismatch (see the log)"


@cocotb.test()
async def test_lockstep_fuzz(dut):
    """Random register traffic, instructions, transfers and resets: v1 and rtl/ stay equal."""
    env = HdcEnv(dut)
    await env.start()
    fz = Fuzzer(env)
    await fz.write(regs.HVSIZE, 2 * fz.row)
    # Random data in the first rows of every bank (the scratchpads start at zero).
    for bank in range(4):
        await env.memld(bank * fz.bank, env.random_words(64 * env.cfg.simd))
    for i in range(ACTIONS):
        await fz.step()
        if i % 50 == 49:
            await check_clean(dut, f"after {i + 1} actions")
    await env.wait_idle(2000)
    await check_clean(dut, "end")
    halts = int(dut.halt_cycles_o.value)
    dut._log.info("lockstep fuzz: %d actions, v1 halt_hdc high for %d cycles", ACTIONS, halts)


@cocotb.test()
async def test_lockstep_back_to_back(dut):
    """Legal instructions issued with short or no waits, so they overlap in the core."""
    env = HdcEnv(dut)
    await env.start()
    fz = Fuzzer(env)
    await fz.write(regs.HVSIZE, 2 * fz.row)
    for bank in range(4):
        await env.memld(bank * fz.bank, env.random_words(64 * env.cfg.simd))
    for _ in range(ACTIONS // 2):
        op = fz.rng.choice(OPS)
        await fz.write(regs.HVSIZE, fz.row * fz.rng.choice([1, 2, 3]))
        if op == "search":
            await fz.write(regs.HVCLASS, fz.row * fz.rng.randrange(1, 4))
        await fz.write(regs.RD, 2 * fz.bank + fz.row * fz.rng.randrange(0, 32))
        await fz.write(regs.RS1, 0 * fz.bank + fz.row * fz.rng.randrange(0, 32))
        await fz.write(regs.RS2, fz.scalar() if op in ("clip", "permute")
                       else 1 * fz.bank + fz.row * fz.rng.randrange(0, 32))
        await fz.write(regs.INSTR, regs.OPCODES[op])
        await fz.wait(fz.rng.choice([0, 0, 2, 6, 30]))
    await env.wait_idle(2000)
    await check_clean(dut, "end")


@cocotb.test()
async def test_lockstep_self_check(dut):
    """The checker must see a difference: rtl/ gets a different HVSIZE through a backdoor.

    Runs only with HDC_LOCKSTEP_SELFTEST=1 (the harness is then built with
    STOP_ON_MISMATCH=false and SELF_TEST=true); there it must end with mismatch_o = 1.
    """
    if os.environ.get("HDC_LOCKSTEP_SELFTEST", "0") in ("", "0"):
        return
    env = HdcEnv(dut)
    await env.start()
    fz = Fuzzer(env)
    await fz.write(regs.HVSIZE, 2 * fz.row)
    await env.memld(0, env.random_words(64 * env.cfg.simd))
    await env.memld(fz.bank, env.random_words(64 * env.cfg.simd))
    await fz.write(regs.RD, 2 * fz.bank)
    await fz.write(regs.RS1, 0)
    await fz.write(regs.RS2, fz.bank)
    await fz.write(regs.INSTR, regs.OP_BIND)
    await fz.wait(50)
    await RisingEdge(dut.clk_i)
    await ReadOnly()
    assert int(dut.mismatch_o.value) == 1, "the lockstep checker did not see the injected fault"
    dut._log.info("lockstep self-check: the injected fault was detected")
