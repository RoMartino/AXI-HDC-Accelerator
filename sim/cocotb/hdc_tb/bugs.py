# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Bookkeeping of the audit bug reproductions (P2.4): which tests must fail on which RTL.

Every bug test asserts the behaviour that v2 specifies (design section 4 and the fix of the
audit item). On an RTL that still has the bug it is declared with cocotb's
``expect_fail=True``, the strict expected failure of cocotb 1.9: the run stays green only if
the test fails with an :class:`AssertionError`, and a bug test that *passes* is reported as a
failure ("passed but we expected a failure") and turns the run red. P4 removes a test from
:data:`EXPECTED_FAILURES` in the same commit that fixes the bug, so the test flips from expected
failure to required pass.

Strictness inside a test:

* :func:`control` checks of the set-up raise :class:`TestbenchError`, which is not an
  ``AssertionError``: a broken set-up is a red run even where a failure is expected;
* :func:`verdict` passes if the specified behaviour is observed, raises ``AssertionError``
  ("reproduced") only if the observed behaviour matches the documented signature of the bug,
  and raises :class:`TestbenchError` for anything else. A bug test is therefore green on v1
  only when it reproduces *that* bug.
"""

from __future__ import annotations

import functools
import os
from typing import Dict, Set

import cocotb


class TestbenchError(RuntimeError):
    """The test bench or the set-up of a reproduction is wrong (never an expected failure)."""


class BugReproduced(AssertionError):
    """Raised by :func:`verdict` when the documented signature of the defect is observed."""


V1_EXPECTED_FAILURES: Set[str] = {
    "test_bug_A1_no_status_register",
    "test_bug_A1_live_operands",
    "test_bug_A1_back_to_back_dropped",
    "test_bug_A2_search_state_kept",
    "test_bug_A2_search_index_not_restarted",
    "test_bug_A2_search_d_over_8192",
    "test_bug_A3_exception_not_reported",
    "test_bug_A3_hvsize_zero_hangs",
    "test_bug_A3_false_exception_clip_scalar",
    "test_bug_A3_missed_overflow_bundle",
    "test_bug_A3_memld_checks_leftover_rs2",
    "test_bug_A3_false_overflow_sim_result",
    "test_bug_A3_missed_overflow_search_classes",
    "test_bug_A4_second_load_dropped",
    "test_bug_A4_second_load_dropped_fifo_empty",
    "test_bug_A4_leftover_beats_shift_later_loads",
    "test_bug_A5_memstr_backpressure",
    "test_bug_A6_unaligned_address",
    "test_bug_A6_hvsize_not_whole_rows",
    "test_bug_A6_clip_partial_rows_hangs",
    "test_bug_A6_bundle_phase_left_mid_cycle",
    "test_bug_A6_search_packed_classes",
    "test_bug_A7_perm_k_ge_r",
    "test_bug_A7_perm_reads_live_rs2",
    "test_bug_A8_arready_ignores_rvalid",
    "test_bug_A8_interrupt_enable_ignored",
    "test_bug_A9_unsynchronised_clocks",
    "test_bug_A10_bundle_overflow_not_flagged",
    "test_bug_A10_clip_threshold_truncated",
    "test_bug_A13_pi_counter_layout",
    "test_bug_AS1_perm_single_row",
    "test_bug_AS2_first_instr_after_axi_reset",
    "test_bug_AS3_sim_gap_clears_accumulator",     # unit level (sim/unit/similarity)
    "test_bug_AS4_memld_tlast_after_wsize",
    "test_bug_AS4_memld_tlast_before_wsize",
    "test_bug_N1_search_after_search",
    "test_bug_N2_search_single_row",
    "test_bug_N3_search_after_bundle",
    "test_bug_N3_search_after_clip",
    "test_bug_N4_bundle_64k",
    "test_bug_N4_clip_64k",
    "test_bug_N4_search_64k",
    "test_bug_N5_rejected_instruction_runs_later",
    "test_bug_N5_hvsize_zero_deferred",
}
"""Bug tests that fail on the v1 RTL (``hdl/``). Tests not listed must pass there."""

EXPECTED_FAILURES: Dict[str, Set[str]] = {
    "v1": V1_EXPECTED_FAILURES,
    # rtl/: the v1 set minus the defects P4.2 has fixed (each fix removes its names).
    "v2": V1_EXPECTED_FAILURES - {
        # P4.2.1: operands captured at issue, STATUS, instructions written while busy rejected
        "test_bug_A1_no_status_register",
        "test_bug_A1_live_operands",
        "test_bug_A1_back_to_back_dropped",
        "test_bug_A7_perm_reads_live_rs2",
        "test_bug_AS2_first_instr_after_axi_reset",
        # P4.2.3: per-opcode checks, exceptions reported (STATUS.error, EXC_CODE, EXC_INFO), the
        # core idle again and the instruction discarded
        "test_bug_A3_exception_not_reported",
        "test_bug_A3_hvsize_zero_hangs",
        "test_bug_A3_false_exception_clip_scalar",
        "test_bug_A3_missed_overflow_bundle",
        "test_bug_A3_memld_checks_leftover_rs2",
        "test_bug_A3_false_overflow_sim_result",
        "test_bug_A3_missed_overflow_search_classes",
        "test_bug_N5_rejected_instruction_runs_later",
        "test_bug_N5_hvsize_zero_deferred",
        # P4.2.4: whole rows, row-aligned addresses, footprints up to a whole bank, PERM k mod R
        # and R = 1, the BUNDLE step counter restarted by every instruction
        "test_bug_A6_unaligned_address",
        "test_bug_A6_hvsize_not_whole_rows",
        "test_bug_A6_clip_partial_rows_hangs",
        "test_bug_A6_bundle_phase_left_mid_cycle",
        "test_bug_A6_search_packed_classes",
        "test_bug_A7_perm_k_ge_r",
        "test_bug_AS1_perm_single_row",
        "test_bug_N4_bundle_64k",
        "test_bug_N4_clip_64k",
        "test_bug_N4_search_64k",
        # P4.2.2: SEARCH and SIM state per instruction (best distance all ones, index 0, sums
        # restarted), rows and classes counted by the sequencer
        "test_bug_A2_search_state_kept",
        "test_bug_A2_search_index_not_restarted",
        "test_bug_A2_search_d_over_8192",
        "test_bug_N1_search_after_search",
        "test_bug_N2_search_single_row",
        "test_bug_N3_search_after_bundle",
        "test_bug_N3_search_after_clip",
        "test_bug_AS3_sim_gap_clears_accumulator",
        # P4.2.5: transfers are instructions: TREADY of this transfer, beats counted on the
        # handshakes, the output FIFO holds a beat under backpressure, TLAST_MISMATCH
        "test_bug_A4_second_load_dropped",
        "test_bug_A4_second_load_dropped_fifo_empty",
        "test_bug_A4_leftover_beats_shift_later_loads",
        "test_bug_A5_memstr_backpressure",
        "test_bug_AS4_memld_tlast_after_wsize",
        "test_bug_AS4_memld_tlast_before_wsize",
        # P4.2.6: natural counter layout, the same bit order in BUNDLE and CLIP (pi removed)
        "test_bug_A13_pi_counter_layout",
        # P4.2.7: STATUS.overflow when a BUNDLE counter wraps; CLIP N >= 2**CB is ILLEGAL_OPERAND
        "test_bug_A10_bundle_overflow_not_flagged",
        "test_bug_A10_clip_threshold_truncated",
        # P4.2.8: ARREADY waits for RVALID to be taken; interrupt with its enable bits
        "test_bug_A8_arready_ignores_rvalid",
        "test_bug_A8_interrupt_enable_ignored",
        # P4.2.9: one clock
        "test_bug_A9_unsynchronised_clocks",
    },
    # The lockstep harness (sim/lockstep) has the outputs of v1.
    "lockstep": set(V1_EXPECTED_FAILURES),
}

V1_SIMULATION_FATAL: Dict[str, str] = {
    "test_bug_A6_search_packed_classes":
        "a SEARCH with HVSIZE < 4 * SIMD bytes makes GHDL stop with 'overflow detected' about "
        "4 cycles after the opcode write (cause not isolated: it is not in exec_ctrl.vhd); the "
        "simulator exit would end every later test of the module",
}
"""Bug tests that cannot run on the v1 RTL because the defect stops the simulator itself.

They are skipped there (the reason is in docs/verification.md). ``HDC_RUN_FATAL=1`` runs them
anyway, to reproduce the stop: ``make -C sim bugs TESTCASE=<name> HDC_RUN_FATAL=1``.
"""

SIMULATION_FATAL: Dict[str, Dict[str, str]] = {
    "v1": V1_SIMULATION_FATAL,
    # P4.2.4 turned a SEARCH with classes shorter than a row into an exception: the test runs.
    "v2": {},
    "lockstep": V1_SIMULATION_FATAL,
}


PENDING_V2: Dict[str, Set[str]] = {
    # Parts of the v2 contract that rtl/ does not implement yet: the fix that adds one removes
    # its name, and from then on the test bench uses or compares it.
    # P4.2.7 implemented the last one (STATUS.overflow after BUNDLE).
    "v2": set(),
}
"""Parts of the v2 contract not implemented yet, per RTL (used by test_golden.py)."""


def rtl() -> str:
    return os.environ.get("HDC_RTL") or "v1"


def pending(name: str) -> bool:
    """True while the RTL under test does not implement the v2 feature ``name`` yet."""
    return name in PENDING_V2.get(rtl(), set())


def pending_output(name: str) -> bool:
    """True while the RTL under test does not drive the v2 status output ``name`` yet."""
    return pending(name)


def expected_to_fail(name: str) -> bool:
    return name in EXPECTED_FAILURES.get(rtl(), set())


def bug_test(func):
    """Decorator: a cocotb test that is a strict expected failure where the bug is present.

    Only the :class:`BugReproduced` raised by :func:`verdict` can be the expected failure: any
    other ``AssertionError`` raised on the way (a mismatch in the set-up, a protocol timeout)
    is turned into a :class:`TestbenchError`, which fails the run.
    """
    @functools.wraps(func)
    async def strict(dut):
        try:
            await func(dut)
        except BugReproduced:
            raise
        except AssertionError as exc:
            raise TestbenchError(f"assertion outside the verdict: {exc}") from exc

    fatal = func.__name__ in SIMULATION_FATAL.get(rtl(), {})
    skip = fatal and os.environ.get("HDC_RUN_FATAL", "0") in ("", "0")
    return cocotb.test(expect_fail=expected_to_fail(func.__name__), skip=skip)(strict)


OTHER_MODULES: Dict[str, str] = {
    "test_bug_AS3_sim_gap_clears_accumulator": "sim/unit/similarity/test_similarity_v1.py",
}
"""Bug tests listed above that live outside ``sim/top/test_bugs.py``."""


def check_expected_names(namespace) -> None:
    """Raise if a name of EXPECTED_FAILURES or SIMULATION_FATAL has no test (stale entry).

    ``namespace`` is the ``globals()`` of ``sim/top/test_bugs.py``.
    """
    listed: Set[str] = set()
    for names in EXPECTED_FAILURES.values():
        listed |= set(names)
    for names in SIMULATION_FATAL.values():
        listed |= set(names)
    defined = {name for name in namespace if name.startswith("test_bug_")} | set(OTHER_MODULES)
    stale = sorted(listed - defined)
    if stale:
        raise TestbenchError(f"EXPECTED_FAILURES/SIMULATION_FATAL list tests that do not exist: "
                             f"{stale}")


def control(condition: bool, message: str) -> None:
    """Set-up check of a reproduction: a failure here is a test-bench error, never expected."""
    if not condition:
        raise TestbenchError(f"set-up check failed: {message}")


def verdict(log, title: str, correct: bool, signature: bool, observed: str) -> None:
    """Decide the outcome of a bug test (see the module documentation)."""
    if correct:
        log.info("%s: behaves as specified (%s)", title, observed)
        return
    if signature:
        log.info("%s: bug reproduced: %s", title, observed)
        raise BugReproduced(f"{title}: bug reproduced: {observed}")
    raise TestbenchError(f"{title}: neither the specified behaviour nor the documented bug "
                         f"signature: {observed}")
