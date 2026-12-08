# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Offline proof of the v2 bench (driver ``accel_v2``, configurations ``v2*.json``), before any
board run.

* The configuration agrees with the generated register map (``hdcref.regmap``) and the cycle
  formulas of the driver with those of the simulation (``sim/cocotb/hdc_tb/cycles.py``).
* The driver emits the protocol of ``docs/register-map.md``: wait for busy = 0, W1C of the
  flags, operands, INSTR, poll of STATUS, EXC_CODE and EXC_INFO read before the next write
  that clears ``error``; no GPIO reset, no settle delay.
* Every test of every suite the v2 driver runs is green on :class:`fakeboard.FakeBoardV2` (an
  ideal v2 with the generics of the configuration) at SIMD 4, 8 and 16: every record has the
  verdict the configuration expects (``defects`` empty: no v1 defect may show).
* For every record that is not ``info``, some fault of the fake board makes it differ from the
  expected verdict (the gate of ``hdcboard.py`` would exit 1): wrong or missing data, broken
  register observations, wrong EXC_CODE/EXC_INFO, done never set, no SLVERR, no interrupt, a
  rejected instruction that runs later, wrong cycle counts, a hang, flags that W1C does not
  clear, a soft reset that does nothing, no TLAST_MISMATCH, no ``rejected`` flag, wrong
  SEARCH_DIST/SEARCH_IDX.

Run: ``python3 -m pytest tests/board/jtag/tests -q`` (no board, no Vivado).
"""

from __future__ import annotations

import importlib
import importlib.util
import os
import tempfile

import pytest

from conftest import JTAG, REPO
from offline import run_v2, v2_config

from hdcjtag import program as P
from hdcjtag.accel_v2 import STATUS_W1C, busy_cycles
from hdcjtag.config import load_raw

SUITES = ("info", "contract", "bsc", "regress", "iris", "audit", "diag", "edge", "stress")
SCALE = {"regress": 0.02, "stress": 0.25, "iris": 1.0}
FAULTS = ("garbage", "unwritten", "regs", "exc", "nodone", "noslverr", "noirq", "late", "perf",
          "hang", "sticky", "softreset", "tlast", "noreject", "searchreg", "ident", "rw",
          "clock", "bus")
CFGS = {}


def cfg(simd: int):
    if simd not in CFGS:
        CFGS[simd] = v2_config(tempfile.mkdtemp(prefix="offline-v2-cfg-"), simd)
    return CFGS[simd]


def suite_tests(name: str):
    mod = importlib.import_module("suites." + name)
    return mod, list(getattr(mod, "TESTS", None) or [(name, mod.run)])


CASES = [(s, n) for s in SUITES for n, _ in suite_tests(s)[1]]


# -- configuration and driver ------------------------------------------------------------------
def test_configuration_matches_the_register_map():
    from hdcref import regmap as RM
    for name in ("v2.json", "v2-simd8.json", "v2-simd4.json"):
        raw = load_raw(os.path.join(JTAG, "configs", name))
        regs = {k: int(v, 16) for k, v in raw["accel"]["regs"].items()}
        assert regs == {r.name: r.offset for r in RM.REGISTERS if not r.reserved}, name
        opc = {k: int(v, 16) for k, v in raw["accel"]["opcodes"].items()}
        assert opc == {o.name: int(o) for o in RM.Opcode}, name
        assert raw["driver"] == "accel_v2" and raw["protocol"]["name"] == "v2"
        assert raw["defects"] == [] and raw["accel"]["layout"] == "v2"
    simd = {n: load_raw(os.path.join(JTAG, "configs", n))["accel"]["generics"]["SIMD"]
            for n in ("v2.json", "v2-simd8.json", "v2-simd4.json")}
    assert simd == {"v2.json": 16, "v2-simd8.json": 8, "v2-simd4.json": 4}


def test_cycle_formulas_match_the_simulation():
    path = os.path.join(REPO, "sim", "cocotb", "hdc_tb", "cycles.py")
    spec = importlib.util.spec_from_file_location("sim_cycles", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    names = {"BIND": "bind", "BUNDLE": "bundle", "CLIP": "clip", "PERM": "permute",
             "SIM": "sim", "SEARCH": "search"}
    for op, sim_op in names.items():
        for rows in (1, 2, 3, 17, 1024):
            for cb in (4, 8, 16, 32):
                for classes in (1, 3, 26):
                    for k in (0, rows - 1, rows, 2**32 - 1):
                        assert busy_cycles(op, rows, cb, classes, k) == \
                            mod.busy_cycles(sim_op, rows, cb, classes, k), (op, rows, cb)


def _ops(prog):
    """(opcode name, args) of every op of a program."""
    names = {P.OP_WR: "WR", P.OP_RD: "RD", P.OP_POLL: "POLL", P.OP_DELAY_US: "DELAY",
             P.OP_FILL: "FILL", P.OP_END: "END"}
    w, i, out = prog.words, 0, []
    nargs = {P.OP_WR: 2, P.OP_RD: 1, P.OP_POLL: 4, P.OP_DELAY_US: 1, P.OP_FILL: 4,
             P.OP_END: 0, P.OP_TS: 0}
    while i < len(w):
        op = w[i] & 0xFF
        n = nargs[op]
        out.append((names.get(op, str(op)), tuple(w[i + 1:i + 1 + n])))
        i += 1 + n
    return out


def test_protocol_sequence():
    c = cfg(16)
    prog = P.Program()
    from hdcjtag.accel_v2 import V2
    a = V2(c, prog)
    base = c.accel["base"]
    R = {k: base + v for k, v in c.accel["regs"].items()}
    a.execute("BIND", a.spm(2), a.spm(0), a.spm(1), 128)
    a.execute("SEARCH", a.spm(2), a.spm(0), a.spm(1), 128, classes=3)
    seq = _ops(prog)
    gpio = c.gpio["base"]
    assert not any(op == "WR" and args[0] == gpio for op, args in seq), "a reset in the protocol"
    assert not any(op == "DELAY" for op, _ in seq), "a settle delay in the protocol"
    # first instruction: poll idle, W1C, operands, INSTR, poll, EXC_CODE, EXC_INFO, PERF
    assert seq[0] == ("POLL", (R["STATUS"], 1, 0, 1000))
    assert seq[1] == ("WR", (R["STATUS"], STATUS_W1C))
    writes = [args[0] for op, args in seq[2:7]]
    assert writes == [R["HVSIZE"], R["RD"], R["RS1"], R["RS2"], R["INSTR"]]
    assert seq[7][0] == "POLL" and seq[7][1][:3] == (R["STATUS"], 1, 0)
    assert seq[8] == ("RD", (R["EXC_CODE"],)) and seq[9] == ("RD", (R["EXC_INFO"],))
    # EXC_* of the first instruction are read before the W1C of the second
    first_w1c_after = next(i for i, (op, args) in enumerate(seq) if i > 1 and op == "WR"
                           and args[0] == R["STATUS"])
    assert first_w1c_after > 9
    # HVCLASS of a SEARCH is the number of classes
    assert ("WR", (R["HVCLASS"], 3)) in seq
    assert a.hvclass_value(128, 3 * 128) == 3


def test_problems_detects_a_wrong_outcome():
    """The host-side judgement of one instruction: done when isa predicts it, error with the
    exact EXC_CODE/EXC_INFO otherwise, never rejected, PERF growth = formula."""
    from fakeboard import FakeBoardV2
    c = cfg(16)
    board = FakeBoardV2(c)
    prog = P.Program()
    from hdcjtag.accel_v2 import V2
    a = V2(c, prog)
    a.pl_reset()
    i1 = a.execute("BIND", a.spm(2), a.spm(0), a.spm(1), 128)
    i2 = a.execute("BIND", a.spm(2), a.spm(0), a.spm(1), 128)
    i3 = a.execute("BIND", a.spm(2), a.spm(0), a.spm(0, 128), 128)      # READ_SAME_SCRATCHPAD
    r = board.run(prog)
    assert a.check(r) == []
    assert i1.expect is None and i3.expect is not None
    assert a.outcome(r, i2)["perf_delta"] == busy_cycles("BIND", 2, 16)
    for mode in ("exc", "nodone", "perf"):
        board = FakeBoardV2(c, mode=mode)
        prog = P.Program()
        a = V2(c, prog)
        a.pl_reset()
        a.execute("BIND", a.spm(2), a.spm(0), a.spm(1), 128)
        a.execute("BIND", a.spm(2), a.spm(0), a.spm(1), 128)
        a.execute("BIND", a.spm(2), a.spm(0), a.spm(0, 128), 128)
        assert a.check(board.run(prog)), mode


# -- every suite: green on the ideal v2, and every verdict can be broken --------------------
@pytest.mark.parametrize("simd", [16, 8, 4])
@pytest.mark.parametrize("suite,name", CASES, ids=["%s.%s" % c for c in CASES])
def test_green_on_ideal_v2(suite, name, simd):
    mod, tests = suite_tests(suite)
    fn = dict(tests)[name]
    recs, _ = run_v2(cfg(simd), mod, name, fn, scale=SCALE.get(suite, 0.2))
    assert recs, "no record"
    bad = [(r["test"], r["verdict"], r["expected"], r["observed"][:300]) for r in recs
           if not r["as_expected"]]
    assert not bad, "not as expected on the ideal v2 (SIMD %d): %s" % (simd, bad)


def _candidates(n: int):
    for mode in FAULTS:
        yield mode, None
    idx = list(range(n)) if n <= 40 else sorted(set(list(range(8)) + list(range(0, n, max(
        1, n // 30))) + list(range(n - 8, n))))
    for i in idx:
        yield "garbage", {i}
        yield "unwritten", {i}


@pytest.mark.parametrize("suite,name", CASES, ids=["%s.%s" % c for c in CASES])
def test_every_verdict_can_fail(suite, name):
    mod, tests = suite_tests(suite)
    fn = dict(tests)[name]
    scale = SCALE.get(suite, 0.2)
    recs, board = run_v2(cfg(16), mod, name, fn, scale=scale)
    need = {r["test"] for r in recs if r["verdict"] != "info"}
    seen = {}
    for mode, mut in _candidates(board.checked):
        if not need - set(seen):
            break
        rr, _ = run_v2(cfg(16), mod, name, fn, mode=mode, mutate=mut, scale=scale)
        for r in rr:
            if not r["as_expected"] and r["test"] not in seen:
                seen[r["test"]] = (mode, sorted(mut) if mut else "all", r["verdict"])
    missing = sorted(need - set(seen))
    assert not missing, "no fault makes these records differ from the expected verdict: %s" \
        % missing
