# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Bookkeeping of the BSC algebra tests (``sim/unit/v2/test_bsc_algebra.py``).

Every test checks one rule of the Binary Spatter Code algebra that the accelerator must obey
(design section 4, user ruling of 7 December 2026). Where an RTL still violates a rule, the test
is a strict expected failure there (cocotb ``expect_fail``), exactly like the bug reproductions
of :mod:`hdc_tb.bugs`: the run stays green only if the rule is violated, and a test that starts
passing turns the run red until its name leaves :data:`BSC_EXPECTED_FAILURES` (the fix that
makes the rule hold removes it in the same commit).

Only a :class:`BscViolation` (a rule observed not to hold) or a scoreboard :class:`Mismatch` (a
result that is not bit-exact with ``hdcref``) can be the expected failure. Any other
``AssertionError`` raised on the way, for example a protocol timeout of a stuck core, becomes a
:class:`hdc_tb.bugs.TestbenchError`, which always fails the run.
"""

from __future__ import annotations

import functools
import os
from typing import Dict, Set

import cocotb

from .bugs import TestbenchError
from .model import Mismatch


class BscViolation(AssertionError):
    """A rule of the BSC algebra does not hold on the RTL (or a result differs from hdcref)."""


V1_BSC_FAILURES: Set[str] = {
    # pi (audit A.13): BUNDLE reverses the bit groups of every word before adding them
    "test_bsc_bundle_counters_bitexact",
    "test_bsc_bundle_clip_same_group_order",
    "test_bsc_bundle_majority",
    "test_bsc_bundle_similar_to_addends",
    "test_bsc_bind_distributes_over_bundle",
    # A.7: k is not reduced modulo R; AS1: a one-row vector is not written
    "test_bsc_permute_mod_d",
    "test_bsc_permute_single_row",
    # N2 (one row per class), N1/N3 and A.2 (state left by the previous instruction), A.2 (8192)
    "test_bsc_search_single_row",
    "test_bsc_search_class0_back_to_back",
    "test_bsc_search_large_d",
    # N2 again: the tie test includes one row per class (ties with R >= 2 hold on v1)
    "test_bsc_search_tie_first_class",
}
"""BSC tests that fail on the v1 RTL (``hdl/``)."""

BSC_EXPECTED_FAILURES: Dict[str, Set[str]] = {
    "v1": V1_BSC_FAILURES,
    # rtl/: the v1 set minus the rules each fix makes hold.
    "v2": V1_BSC_FAILURES - {
        # P4.2.4: PERM rotates by k mod R rows, also with one row
        "test_bsc_permute_mod_d",
        "test_bsc_permute_single_row",
        # P4.2.2: SEARCH finds the nearest class with one row per class, right after another
        # instruction, and for D > 8192
        "test_bsc_search_single_row",
        "test_bsc_search_class0_back_to_back",
        "test_bsc_search_large_d",
        "test_bsc_search_tie_first_class",
        # P4.2.6: BUNDLE adds every bit to its own counter (pi removed)
        "test_bsc_bundle_counters_bitexact",
        "test_bsc_bundle_clip_same_group_order",
        "test_bsc_bundle_majority",
        "test_bsc_bundle_similar_to_addends",
        "test_bsc_bind_distributes_over_bundle",
    },
}


def rtl() -> str:
    return os.environ.get("HDC_RTL") or "v1"


def bsc_test(func):
    """Decorator: a cocotb test of one BSC rule, a strict expected failure where it is broken."""
    @functools.wraps(func)
    async def strict(dut):
        try:
            await func(dut)
        except (BscViolation, Mismatch) as exc:
            dut._log.info("%s: rule violated: %s", func.__name__, exc)
            raise
        except AssertionError as exc:
            raise TestbenchError(f"assertion outside the rule check: {exc!r}") from exc

    expected = func.__name__ in BSC_EXPECTED_FAILURES.get(rtl(), set())
    return cocotb.test(expect_fail=expected)(strict)


def rule(condition: bool, message: str) -> None:
    """Raise :class:`BscViolation` unless ``condition`` holds."""
    if not condition:
        raise BscViolation(message)


def check_expected_names(namespace) -> None:
    """Raise if a name of BSC_EXPECTED_FAILURES has no test (stale entry)."""
    listed: Set[str] = set()
    for names in BSC_EXPECTED_FAILURES.values():
        listed |= set(names)
    defined = {name for name in namespace if name.startswith("test_bsc_")}
    stale = sorted(listed - defined)
    if stale:
        raise TestbenchError(f"BSC_EXPECTED_FAILURES lists tests that do not exist: {stale}")
