# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Offline proof that every verdict of the audit suite can go both ways.

On the fake board (``fakeboard.py``, an ideal accelerator with the v2 contract) every audit
record must be green (pass / bug-not-reproduced / info). Then, for every record that is not
``info``, some corruption must turn it into ``fail``: wrong data (``garbage``) or no data
(``unwritten``) written by all the checked operations or by one of them, or broken register
observations (``regs``: STATUS, burst reads, error answers). So a correct build can
pass every test, and wrong or missing results cannot pass unnoticed.

Run: ``python3 -m pytest tests/board/jtag/tests -q`` (no board, no Vivado; about 2 minutes).
"""

from __future__ import annotations

import tempfile

import pytest

import suites.audit as audit
from offline import GREEN, ideal_config, run_test, verdicts

CFG = None


def cfg():
    global CFG
    if CFG is None:
        CFG = ideal_config(tempfile.mkdtemp(prefix="offline-cfg-"))
    return CFG


def candidates(n: int):
    """Corruptions to try, cheapest first: everything, then one checked operation at a time
    (all of them if few, else an even sample of 60 plus the first and last ten)."""
    yield "garbage", None
    yield "unwritten", None
    yield "regs", None
    if n <= 80:
        idx = list(range(n))
    else:
        step = max(1, n // 60)
        idx = sorted(set(list(range(10)) + list(range(0, n, step)) + list(range(n - 10, n))))
    for i in idx:
        yield "garbage", {i}
        yield "unwritten", {i}


@pytest.mark.parametrize("name,fn", audit.TESTS, ids=[n for n, _ in audit.TESTS])
def test_green_on_ideal_build_and_fail_on_bad_data(name, fn):
    recs, board = run_test(cfg(), audit, name, fn)
    assert recs, "no record"
    not_green = [(r["test"], r["verdict"], r["observed"][:200]) for r in recs
                 if r["verdict"] not in GREEN or not r["as_expected"]]
    assert not not_green, "ideal build not green: %s" % not_green
    need = {r["test"] for r in recs if r["verdict"] != "info"}
    seen = {}
    for mode, mut in candidates(board.checked):
        if not need - set(seen):
            break
        rr, _ = run_test(cfg(), audit, name, fn, mode=mode, mutate=mut)
        for test, vs in verdicts(rr).items():
            if "fail" in vs and test not in seen:
                seen[test] = (mode, sorted(mut) if mut else "all")
    missing = sorted(need - set(seen))
    assert not missing, "no corruption gives fail for %s" % missing
