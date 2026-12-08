# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Cycles per instruction of v2 = the formulas of docs/microarchitecture.md section 12 (P4.3).

For every compute instruction the test measures the cycles with ``busy_o`` high (STATUS.busy,
the issue cycle included) and the increment of its performance counter, and requires both to
equal :func:`hdc_tb.cycles.busy_cycles`:

* BIND R + 5, BUNDLE and CLIP R*CB + 5, PERM R + 4 (k < R) and R + 4 + 33 (k >= R), SIM R + 7,
  SEARCH R*C + 8, an instruction that raises at issue 1;
* R from 1 up to the largest footprint of a bank (a whole bank of rows for BIND, PERM, SIM; a
  whole bank of counter rows for BUNDLE and CLIP; R*C = a whole bank for SEARCH), small values,
  and random values; C from 1 up to one class per row of the bank;
* PERM with k = 0, R - 1, R, R + 1, multiples of R, 2**32 - 1;
* operands in random banks and rows: the timing must not depend on where they are.

The contents of the scratchpad do not matter for the timing (the characterisation suite checks
the results, and ``sim/scripts/check_cycles.py`` checks that every instruction it ran with random
data also lies on the formula). v2 hardware only (``make -C sim cycles RTL=v2``).
"""

from __future__ import annotations

from typing import List, Optional, Tuple

import cocotb
import cocotb.utils
from cocotb.triggers import FallingEdge, ReadOnly, RisingEdge, with_timeout
from hdc_tb import HdcEnv, is_v2_hardware
from hdc_tb.cycles import EXCEPTION_CYCLES, busy_cycles, formula_text
from hdc_tb.protocol import BusyCounter
from hdcref import regmap as rm

PERF = {"bind": rm.PERF_BIND, "bundle": rm.PERF_BUNDLE, "clip": rm.PERF_CLIP,
        "permute": rm.PERF_PERM, "sim": rm.PERF_SIM, "search": rm.PERF_SEARCH}
OPCODE = {"bind": rm.Opcode.BIND, "bundle": rm.Opcode.BUNDLE, "clip": rm.Opcode.CLIP,
          "permute": rm.Opcode.PERM, "sim": rm.Opcode.SIM, "search": rm.Opcode.SEARCH}
SMALL_R = (1, 2, 3, 4, 5, 7, 8, 9, 16, 17, 31, 64, 100, 255, 256)
RANDOM_POINTS = 6
RANDOM_R_MAX = 1024          # random R are drawn up to this (the whole bank is a fixed point)


class Meter:
    """Issue one instruction with the driver sequence and measure busy and PERF.

    The busy cycles are timed from the rising to the falling edge of ``busy_o`` (each edge
    confirmed at the end of its time step), and STATUS is read once busy_o has fallen: no
    per-cycle Python activity during the instruction, so a whole-bank instruction at AW 20 costs
    only its simulated cycles. PERF_* (counted by the hardware) is the independent cross-check.
    """

    def __init__(self, env: HdcEnv) -> None:
        self.env = env
        self.perf_on = False
        self.points = 0

    async def start(self) -> None:
        self.perf_on = bool(rm.CONFIG_PERF_COUNTERS.get(await self.env.read_reg(rm.CONFIG)))

    async def run(self, op: str, rd: int, rs1: int, rs2: int, *, rows: int, classes: int = 0,
                  expect_error: bool = False) -> Tuple[int, Optional[int]]:
        env = self.env
        perf0 = await env.read_reg(PERF[op]) if self.perf_on else None
        await env.write_reg(rm.STATUS, rm.BY_NAME["STATUS"].w1c_mask)
        await env.write_reg(rm.HVSIZE, rows * env.cfg.row_bytes)
        env._hvsize = None            # written here, not through set_hvsize
        if op == "search":
            await env.write_reg(rm.HVCLASS, classes)
        await env.write_reg(rm.RD, rd)
        await env.write_reg(rm.RS1, rs1)
        await env.write_reg(rm.RS2, rs2)
        bound = 8 * busy_cycles(op, rows, env.cfg.cb, classes=classes or 1, k=rs2) + 100
        pulse = cocotb.start_soon(self._busy_pulse())
        await env.write_reg(rm.INSTR, OPCODE[op])
        busy = await with_timeout(pulse, env.cycles_to_ns(bound), "ns")
        word = await env.read_reg(rm.STATUS)
        assert not rm.STATUS_BUSY.get(word), f"{op.upper()} R={rows}: busy_o low, STATUS.busy 1"
        error, done = rm.STATUS_ERROR.get(word), rm.STATUS_DONE.get(word)
        what = f"{op.upper()} R={rows}" + (f" C={classes}" if op == "search" else "") + \
            (f" RS2={rs2}" if op in ("permute", "clip") else "")
        if expect_error:
            assert error and not done, f"{what}: expected an exception, STATUS={word:#x}"
        else:
            assert done and not error, \
                f"{what}: STATUS={word:#x} EXC_CODE={await env.read_reg(rm.EXC_CODE):#x}"
        perf = None
        if self.perf_on:
            perf = (await env.read_reg(PERF[op]) - perf0) & 0xFFFFFFFF
        self.points += 1
        return busy, perf

    async def _busy_pulse(self) -> int:
        """Cycles from the rising to the falling edge of busy_o (one contiguous pulse)."""
        busy = self.env.busy
        period_ps = round(self.env.period_ns * 1000)
        while True:
            await RisingEdge(busy)
            await ReadOnly()
            if busy.value == 1:
                t0 = cocotb.utils.get_sim_time("ps")
                break
        while True:
            await FallingEdge(busy)
            await ReadOnly()
            if busy.value == 0:
                t1 = cocotb.utils.get_sim_time("ps")
                break
        cycles, rest = divmod(t1 - t0, period_ps)
        assert rest == 0, f"busy_o pulse of {t1 - t0} ps is not a whole number of cycles"
        return int(cycles)

    async def check(self, op: str, rd: int, rs1: int, rs2: int, *, rows: int,
                    classes: int = 0) -> None:
        cb = self.env.cfg.cb
        want = busy_cycles(op, rows, cb, classes=classes or 1, k=rs2)
        busy, perf = await self.run(op, rd, rs1, rs2, rows=rows, classes=classes)
        what = (f"{op.upper()} R={rows}" + (f" C={classes}" if op == "search" else "") +
                (f" k={rs2}" if op == "permute" else "") +
                f": {formula_text(op, op == 'permute' and rs2 >= rows)} = {want}")
        assert busy == want, f"{what}, measured {busy} busy cycles"
        assert perf is None or perf == want, f"{what}, PERF_{op.upper()} grew by {perf}"


async def setup(dut) -> Tuple[HdcEnv, Meter]:
    env = HdcEnv(dut)
    await env.start()
    assert await is_v2_hardware(env), "the cycle tests need v2 hardware (ID register)"
    meter = Meter(env)
    await meter.start()
    return env, meter


def r_points(env: HdcEnv, r_max: int) -> List[int]:
    """Small R, a random sample up to RANDOM_R_MAX, and the largest R (a whole bank)."""
    pts = {r for r in SMALL_R if r <= r_max} | {r_max}
    if r_max <= RANDOM_R_MAX:
        pts.add(max(1, r_max - 1))
    pts |= {env.rng.randint(1, min(r_max, RANDOM_R_MAX)) for _ in range(RANDOM_POINTS)}
    return sorted(pts)


def place(env: HdcEnv, bank: int, rows: int) -> int:
    """A random row-aligned address in ``bank`` with room for ``rows`` rows."""
    cfg = env.cfg
    return cfg.base(bank) + env.rng.randint(0, cfg.spm_rows - rows) * cfg.row_bytes


def banks(env: HdcEnv, n: int) -> List[int]:
    return env.rng.sample(range(env.cfg.spm_num), n)


async def two_source_op(dut, op: str) -> None:
    """BIND or SIM: sources in two banks, RD in a third (or aliased to a source)."""
    env, meter = await setup(dut)
    cfg = env.cfg
    for rows in r_points(env, cfg.spm_rows):
        b1, b2, b3 = banks(env, 3)
        rs1, rs2 = place(env, b1, rows), place(env, b2, rows)
        alias = env.rng.random()
        rd = rs1 if alias < 0.2 else rs2 if alias < 0.4 else \
            place(env, b3, rows if op == "bind" else 1)
        await meter.check(op, rd, rs1, rs2, rows=rows)
    dut._log.info("%s: %d points on %s, R up to %d", op.upper(), meter.points,
                  formula_text(op), cfg.spm_rows)


@cocotb.test()
async def test_cycles_bind(dut):
    """BIND: R + 5 for R from 1 to a whole bank."""
    await two_source_op(dut, "bind")


@cocotb.test()
async def test_cycles_sim(dut):
    """SIM: R + 7 for R from 1 to a whole bank."""
    await two_source_op(dut, "sim")


@cocotb.test()
async def test_cycles_bundle(dut):
    """BUNDLE: R*CB + 5, counters up to a whole bank (in place or not)."""
    env, meter = await setup(dut)
    cfg = env.cfg
    r_max = cfg.spm_rows // cfg.cb
    for rows in r_points(env, r_max):
        b1, b2, b3 = banks(env, 3)
        rs1, rs2 = place(env, b1, rows * cfg.cb), place(env, b2, rows)
        rd = rs1 if env.rng.random() < 0.5 else place(env, b3, rows * cfg.cb)
        await meter.check("bundle", rd, rs1, rs2, rows=rows)
    dut._log.info("BUNDLE: %d points on R*CB + 5, R*CB up to %d", meter.points, r_max * cfg.cb)


@cocotb.test()
async def test_cycles_clip(dut):
    """CLIP: R*CB + 5, counters up to a whole bank, any N < 2**CB."""
    env, meter = await setup(dut)
    cfg = env.cfg
    r_max = cfg.spm_rows // cfg.cb
    n_max = (1 << cfg.cb) - 1 if cfg.cb < 32 else 0xFFFFFFFF
    for rows in r_points(env, r_max):
        b1, b2 = banks(env, 2)
        rs1, rd = place(env, b1, rows * cfg.cb), place(env, b2, rows)
        n = env.rng.choice([0, 1, 2, n_max, env.rng.randint(0, n_max)])
        await meter.check("clip", rd, rs1, n, rows=rows)
    dut._log.info("CLIP: %d points on R*CB + 5, R*CB up to %d", meter.points, r_max * cfg.cb)


@cocotb.test()
async def test_cycles_permute(dut):
    """PERM: R + 4 for k < R, R + 4 + 33 for k >= R (k up to 2**32 - 1), R up to a bank."""
    env, meter = await setup(dut)
    cfg = env.cfg
    ge = 0
    for rows in r_points(env, cfg.spm_rows):
        if rows > RANDOM_R_MAX:       # the large points: one k < R and one k >= R
            ks = {rows - 1, env.rng.randint(rows, 0xFFFFFFFF)}
        else:
            ks = {0, rows - 1, env.rng.randrange(rows), rows, rows + 1, 2 * rows,
                  rows * env.rng.randint(2, 1000) + env.rng.randrange(rows), 0xFFFFFFFF,
                  env.rng.randint(rows, 0xFFFFFFFF)}
        for k in sorted(ks):
            b1, b2 = banks(env, 2)
            rs1, rd = place(env, b1, rows), place(env, b2, rows)
            await meter.check("permute", rd, rs1, k, rows=rows)
            ge += k >= rows
    dut._log.info("PERM: %d points (%d with k >= R) on R + 4 and R + 4 + 33", meter.points, ge)


@cocotb.test()
async def test_cycles_search(dut):
    """SEARCH: R*C + 8 for (R, C) from (1, 1) to R*C = a whole bank."""
    env, meter = await setup(dut)
    cfg = env.cfg
    pairs = {(1, 1), (1, 2), (2, 1), (2, 2), (3, 5), (1, cfg.spm_rows), (cfg.spm_rows, 1),
             (3, 26)}
    for _ in range(RANDOM_POINTS + 4):
        rows = env.rng.randint(1, min(64, cfg.spm_rows))
        pairs.add((rows, env.rng.randint(1, min(64, cfg.spm_rows // rows))))
    for rows, classes in sorted(pairs):
        b1, b2, b3 = banks(env, 3)
        rs1, rs2 = place(env, b1, rows), place(env, b2, rows * classes)
        alias = env.rng.random()
        rd = rs1 if alias < 0.2 else rs2 if alias < 0.4 else place(env, b3, 1)
        await meter.check("search", rd, rs1, rs2, rows=rows, classes=classes)
    dut._log.info("SEARCH: %d (R, C) points on R*C + 8, R*C up to %d", meter.points,
                  cfg.spm_rows)


@cocotb.test()
async def test_cycles_exception(dut):
    """An instruction that raises at issue (unaligned RD, every opcode): 1 busy cycle, PERF + 1.

    A value of INSTR that is not an opcode raises ILLEGAL_INSTRUCTION in the register file and
    never reaches the core: 0 busy cycles, no performance counter moves.
    """
    env, meter = await setup(dut)
    cfg = env.cfg
    rows = 2
    for op in PERF:
        b1, b2, b3 = banks(env, 3)
        rs1 = place(env, b1, rows * cfg.cb)
        rs2 = place(env, b2, rows) if op not in ("permute", "clip") else 1
        rd = place(env, b3, rows) + 4                       # not row aligned: ILLEGAL_ADDRESS
        busy, perf = await meter.run(op, rd, rs1, rs2, rows=rows, classes=1, expect_error=True)
        code = await env.read_reg(rm.EXC_CODE)
        assert code == rm.ExcCode.ILLEGAL_ADDRESS, f"{op.upper()}: EXC_CODE {code:#x}"
        assert busy == EXCEPTION_CYCLES, f"{op.upper()} raising at issue: {busy} busy cycles"
        assert perf is None or perf == EXCEPTION_CYCLES, f"{op.upper()}: PERF grew by {perf}"
    before = [await env.read_reg(off) for off in PERF.values()]
    await env.write_reg(rm.STATUS, rm.BY_NAME["STATUS"].w1c_mask)
    counter = BusyCounter(env)
    await env.write_reg(rm.INSTR, 0x3)                       # two opcode bits: not an opcode
    word = await env.read_reg(rm.STATUS)
    busy = counter.stop()
    assert rm.STATUS_ERROR.get(word), f"INSTR = 0x3: STATUS={word:#x}"
    assert await env.read_reg(rm.EXC_CODE) == rm.ExcCode.ILLEGAL_INSTRUCTION
    assert busy == 0, f"ILLEGAL_INSTRUCTION: {busy} busy cycles"
    assert [await env.read_reg(off) for off in PERF.values()] == before, "PERF moved"
    dut._log.info("exceptions at issue: 1 busy cycle and PERF + 1 for each of the 6 opcodes; "
                  "ILLEGAL_INSTRUCTION: 0 busy cycles")
