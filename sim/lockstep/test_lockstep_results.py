# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Checks of the results-only lockstep harness (``sim/lockstep/hdc_lockstep_results.vhd``).

The harness compares v1 and rtl/ at the end of every instruction (docs/verification.md section
10.4). Two tests make sure that the comparison really happens:

* ``test_lockres_compares`` (normal build): one instruction of every kind, in the safe
  conditions, with every result read back; the harness must have compared at least the rows
  written and every output beat, and found no difference;
* ``test_lockres_self_check`` (build with ``SELF_TEST``, ``make -C sim lockres-selftest``): the
  harness inverts bit 0 of every beat given to rtl/, so the first load already differs; the
  checker must raise ``mismatch_o``. Outside that build it is skipped.
"""

from __future__ import annotations

import os

import cocotb
import numpy as np
from hdc_tb import HdcEnv
from hdcref import ops

SELF_TEST = os.environ.get("HDC_LOCKSTEP_SELFTEST", "0") == "1"


async def one_of_each(env: HdcEnv) -> int:
    """Load operands, run one instruction of every kind, read every result back.

    Returns the number of rows the instructions and loads wrote.
    """
    cfg = env.cfg
    d = 2 * cfg.row_bits
    hv = d // 32
    a, b = env.random_words(hv), env.random_words(hv)
    counters = ops.counters_from_list(env.np_rng.integers(0, 4, size=d).astype(np.int64), cfg.cb)
    base = [cfg.base(k) for k in range(cfg.spm_num)]
    row = cfg.row_bytes
    await env.load_region(base[0], a)
    await env.load_region(base[1], np.concatenate([b, a]))
    await env.load_region(base[2], counters)
    await env.load_region(base[3], env.random_words(16 * cfg.simd))
    await env.bind(base[3], base[0], base[1], d)
    await env.bundle(base[2], base[2], base[1], d)
    await env.clip(base[3] + 2 * row, base[2], 3, d)
    await env.permute(base[3] + 4 * row, base[0], 1, d)
    await env.sim(base[3] + 6 * row, base[0], base[1], d)
    await env.search(base[3] + 7 * row, base[0], base[1], 2, d)
    await env.check(base[2], d * cfg.cb // 8, "counters")
    await env.check(base[3], 16 * row, "results")
    return 2 * hv // cfg.simd + d * cfg.cb // (32 * cfg.simd) + 16


@cocotb.test(skip=SELF_TEST)
async def test_lockres_compares(dut):
    """The harness compares every row written and every output beat, and finds no difference."""
    env = HdcEnv(dut)
    await env.start()
    written = await one_of_each(env)
    await env.clocks(32)
    rows = int(dut.checked_rows_o.value)
    beats = int(dut.stream_beats_o.value)
    dut._log.info("results harness: %d rows compared, %d output beats compared", rows, beats)
    assert int(dut.mismatch_o.value) == 0, "the harness found a difference"
    assert rows >= written, f"only {rows} rows compared, at least {written} were written"
    assert beats > 0, "no output beat compared"


@cocotb.test(skip=not SELF_TEST)
async def test_lockres_self_check(dut):
    """With SELF_TEST (bit 0 of every beat inverted on the rtl/ side) the checker fires."""
    env = HdcEnv(dut)
    await env.start()
    cfg = env.cfg
    await env.memld(cfg.base(1), env.random_words(4 * cfg.simd))
    await env.clocks(32)
    assert int(dut.mismatch_o.value) == 1, "the injected fault was not detected"
    dut._log.info("results harness self-check: fault detected after %d rows compared",
                  int(dut.checked_rows_o.value))
