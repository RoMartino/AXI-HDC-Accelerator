<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2025-2026 Rocco Martino -->
# Verification

**Status: draft (work package P2).** This page describes the RTL simulation environment and
what it shows about the v1 RTL in `hdl/`. The sections on xsim, the v2 RTL, the C++ library
and the board are filled in by later work packages (list at the end).

## 1. The idea in one paragraph

The Python package `hdcref` (`python/hdcref`) is the executable specification of every
operation (design spec, section 4). The C++ library and the RTL are checked against it, either
through shared golden-vector files (`tests/vectors/*.hdcvec`) or by computing the expected
result on the fly. For the RTL, a cocotb test bench drives the accelerator top level through
AXI4-Lite and AXI4-Stream exactly as software would, reads whole scratchpad regions back, and
compares them word by word with a model of the scratchpads updated with `hdcref`.

## 2. Tools

| Tool | Version | Notes |
|---|---|---|
| GHDL | 4.1.0, mcode back end | VHDL-2008 (`--std=08`); the GHDL 0.37 of Ubuntu 20.04 lacks the VHDL-2008 libraries |
| cocotb | 1.9.2 | Python 3.8 |
| cocotbext-axi | 0.1.28 | AXI4-Lite master, AXI-Stream source and sink |
| numpy | system | used by `hdcref` and the test bench |
| ruff | 0.15 | `ruff check sim` (settings in `sim/ruff.toml`) |

GHDL must be on `PATH` (on the development PC: `source ~/opt/hdl-tools.env`). The Makefile sets
`PYTHONPATH` to `sim/cocotb`, the test directory and `python/`; nothing is installed.

A GHDL 4.1 limit shapes the test bench: VPI cannot index ports whose type is an array of
vectors (`array_2d` in v1). The unit tests therefore wrap each v1 functional unit in an entity
with flat ports (`sim/wrappers/`), and the v2 rules forbid such ports in entities that cocotb
drives.

## 3. Running the simulations

```sh
make -C sim help                     # this list
make -C sim smoke                    # identity registers (0x2C = SIMD, 0x30 = SPM_NUM), TEST register
make -C sim char                     # characterisation (section 5)
make -C sim golden                   # golden vectors (section 6)
make -C sim bugs                     # audit bug reproductions (section 7)
make -C sim unit                     # unit tests of the functional units (section 8)
make -C sim ci                       # CI-reduced suite (< 10 minutes on one core)
make -C sim -j4 full                 # every suite on every configuration (section 4)
make -C sim report                   # one line per JUnit file
make -C sim fuzz                     # register fuzzer on the lockstep harness (section 10)
make -C sim lockstep                 # fuzzer, characterisation and bugs on the harness
make -C sim lockstep-selftest        # the lockstep checker must catch an injected fault
make -C sim -j3 gate                 # the check of every P3 step (self-test + lockstep, 2 configs)
make -C sim lint                     # GHDL -Wall on rtl/; any warning fails
```

Parameters: `SIMD` (16), `CB` = COUNTER_BITS (16), `AW` = ADDR_WIDTH (16), `SPM_NUM` (4),
`SEED` (1, the cocotb random seed), `CASES` (200 random cases per operation), `RTL` (`v1` =
`hdl/`, `v2` = `rtl/`, `lockstep` = both side by side), `TESTCASE` (run one test), `PERF`
(performance counters, `true`), `FUZZ_ACTIONS` (400). With `RTL=v2`, `make -C sim unit` tests
the functional units of `rtl/fu/` instead of the v1 ones.

Outputs, under `build/sim/`: `results/<suite>_<rtl>_s<SIMD>_cb<CB>_aw<AW>.xml` (JUnit),
`logs/` (one log per run), `cycles_v1.json` (section 5.4), `work/` (GHDL libraries).
cocotb 1.9 always exits with status 0, so after every run `sim/scripts/check_results.py`
reads the JUnit file and fails the make target if a test failed, errored or is missing.

Every result can be regenerated with one command from the versioned sources; the seed is in the
run name and in the log.

## 4. Configuration matrix

| Suite | Configurations |
|---|---|
| smoke, char, bugs, golden | SIMD {4, 8, 16, 32} x CB {4, 8, 16} x AW 16, plus AW 20 with SIMD 16 and CB {4, 8, 16} (15) |
| unit | SIMD {4, 8, 16, 32} x CB {4, 8, 16} (12; the units do not depend on AW) |

SPM_NUM is 4 everywhere (the deployed value). The clock period is 11 ns (90.909 MHz, FCLK0 of
the Zybo design); both v1 clock ports get the same clock, as in the V9 block design.

## 5. Characterisation of v1 (`sim/top/test_characterization.py`)

### 5.1 What "safe conditions" means

The characterisation describes v1 where it works, so that the restructured RTL (P3) can be
shown to behave identically before the bugs are fixed (P4). It uses the sequences of the v1
driver (`lib/src/hdc_class.cpp`) and the operand rules the driver obeys. Each rule exists
because breaking it hits a defect listed in section 7:

| Rule | Why |
|---|---|
| A GPIO reset (`rst_ni`) after every MEMLD and MEMSTR | A.4, A.3 (load/store checked against leftover RS2/RD) |
| MEMLD finds its packet already in the PS-to-PL FIFO (driver order) | the order of the driver; with the reset it avoids A.4 |
| MEMSTR with TREADY always high | A.5 (the V9 FIFO, 64 KiB, absorbs one store) |
| Transfers of whole rows, at most 1024 beats and 65535 bytes | V9 FIFO depth and 16-bit DMA length |
| After a compute instruction, wait a computed number of cycles | A.1 (no status register; live operand registers) |
| A MEMSTR of the query (and so a reset) right before every SEARCH | A.2, N1, N3 (the driver's `accl_encoding` does it) |
| D a whole number of rows (HVSIZE a multiple of 4 x SIMD bytes) | A.6 |
| Row-aligned addresses, every footprint inside its bank as v1 checks it (`addr + HVSIZE - 1`) | A.3, A.6 |
| The two sources of BIND, BUNDLE, SIM, SEARCH in different banks | READ_SAME_SCRATCHPAD |
| RD disjoint from the sources, or exactly equal where the ISA allows it (BIND, BUNDLE rd = rs1, SIM, SEARCH) | design spec section 4, aliasing |
| CLIP: N < 2^CB, N + HVSIZE <= 2^AW, counters not in bank 0 | A.10, A.3 (v1 checks N as if it were an address in bank 0) |
| PERM: R >= 2 and k < R | A.7, AS1 |
| SEARCH: R >= 2 and some class nearer than 8192 | N2, A.2 |

The random tests keep D <= 4096 to keep the run time short; `test_char_large_d` shows that v1
also works at D = 8192 and 16384.

### 5.2 Tests

| Test | What it checks |
|---|---|
| `test_char_memld_memstr_roundtrip` | MEMLD then MEMSTR gives back exactly what was loaded, in every bank, first and last row, one row and the largest V9 transfer, random sizes; guard rows around each transfer unchanged |
| `test_char_memld_valid_gaps` | loads with random bubbles on TVALID (probability 0.3) |
| `test_char_bind`, `_bundle`, `_clip`, `_permute`, `_sim`, `_search` | `CASES` random cases of one operation (section 5.3) |
| `test_char_mixed_sequence` | `CASES` instructions of all six kinds in random order, no reset between them |
| `test_char_large_d` | every operation at D = 8192 and 16384 (bank capacity permitting) |
| `test_char_permute_direction` | tags every source row and decodes the destination for every k < R: confirms `rd.row[(r + k) mod R] = rs1.row[r]` |

### 5.3 How the random cases are built and checked

Cases are grouped in batches. Each batch allocates its operands and results in the banks with a
guard row between allocations, loads random data over the whole allocated span (operands patched
in, results and guards random), runs its instructions one after the other, then reads the whole
span back and compares it with the scoreboard. A difference anywhere (a wrong result, a write
outside RD, a modified source) fails the test with the address, bank, row and lane of the first
differing words and the instruction that wrote there.

The random generators favour small vectors (half the cases have D <= 1024) but cover every
whole-row D up to 4096, and include edge values: equal, complementary, nearly equal and zero
vectors (BIND, SIM); counters at 0, near 2^CB - 1 (wrap) and uniform (BUNDLE); thresholds with
ties (CLIP, even N with counter = N/2); duplicated classes so the first minimum must win
(SEARCH); aliased RD (BIND, BUNDLE, SIM, SEARCH).

### 5.4 Cycles per instruction (information only)

`build/sim/cycles_v1.json` lists, per configuration, operation and D, the cycles with
`busy_hdc_o` high and the value of the v1 performance counter. v2 is free to take a different
number of cycles; its timing is specified in `docs/microarchitecture.md` (P4).

## 6. Golden vectors (`sim/top/test_golden.py`)

Every applicable `tests/vectors` file runs case by case: BIND, SIM and SEARCH files whose D is a
whole number of rows, BUNDLE and CLIP files with the CB and counter layout of the run, PERM files
with the SIMD of the run. A bulk case (`bulk=1`, thousands of seeded sub-cases summarised by a
CRC) is expanded to its first `HDC_GOLDEN_BULK` sub-cases (default 8), rebuilt with
`hdcref.vectors.bulk_inputs`, so the RTL sees the same inputs as the C++ parity tests. Bulk cases
are always in the v2 counter layout, so BUNDLE and CLIP bulk cases do not run on v1.

On v1, cases outside the safe conditions are skipped and counted in the log (PERM k >= R, CLIP
N rejected by the v1 checks, SEARCH with every distance >= 8192), and two outputs cannot be
observed because v1 has no status register: the BUNDLE overflow flag and the SEARCH distance.

## 7. Bug reproductions (`sim/top/test_bugs.py`)

One test per defect of the RTL audit (section A of the 25/11 audit), plus the defects found
while building this environment (N1-N3). The name is `test_bug_<id>_<short description>`.
Suspected items of audit section A are `AS1`-`AS4`; `BS2` is the RTL-related suspicion of
audit section B.

Each test asserts the behaviour v2 specifies. On an RTL that still has the bug, the test is a
**strict expected failure** (cocotb `expect_fail=True`): the run stays green only if the test
fails, and a bug test that passes turns the run red. The list of expected failures per RTL is
`EXPECTED_FAILURES` in `sim/cocotb/hdc_tb/bugs.py`; P4 removes a name in the same commit that
fixes the bug.

A test may only fail in the expected way. `verdict()` passes if the specified behaviour is
seen, raises the expected failure only if the observed behaviour matches the documented
signature of that defect (for example "bank B untouched, row 2 of bank A = first row of Y,
beats left in the FIFO"), and raises a test-bench error (never expected, always red) for
anything else. Every set-up step is checked the same way (`control()`). A bug test is therefore
green on v1 only when it reproduces *that* bug.

One test cannot run on v1: `test_bug_A6_search_packed_classes` makes GHDL stop the whole
simulation with "overflow detected" (a 32-bit size wraps below zero and is converted with
`to_integer`). It is skipped on v1 (`SIMULATION_FATAL` in `bugs.py`) and runs on v2;
`make -C sim bugs TESTCASE=test_bug_A6_search_packed_classes HDC_RUN_FATAL=1` reproduces the
stop.

The table of tests, with the behaviour observed on v1, is in section 11.

## 8. Unit tests of the functional units (`sim/unit/`)

Each v1 functional unit (`hdl/FUs/`) runs alone inside a wrapper with flat ports
(`sim/wrappers/hdc_v1_*_wrap.vhd`). Two kinds of test per unit:

* a cycle model: 2000-3000 cycles of random enables, halts, recover pulses and operands,
  compared after every clock edge with a Python model of the unit;
* a data test against `hdcref`: a stream of rows as the core feeds them gives `hdcref.ops`'s
  result (BIND, BUNDLE in natural order at unit level, CLIP with the v1 threshold, SIM, SEARCH
  first minimum with strict comparison).

The similarity unit also carries `test_bug_AS3_sim_gap_clears_accumulator` (section 7).

## 9. Checking the checkers

`HDC_TB_MUTATE=1` corrupts one bit of every expected value (scoreboard, golden outputs) and of
every output a unit test reads. With it, every characterisation, golden and unit test must
fail; if one passed, it would not be checking anything.

## 10. The restructured RTL: lockstep harness and register fuzzer (P3)

P3 rewrote the RTL into `rtl/` (one entity per file, docs/microarchitecture.md) without changing
its behaviour, cycle by cycle. Two kinds of evidence:

* every suite of this page runs on `rtl/` with `RTL=v2`, with the same expected failures as v1;
* the lockstep harness `sim/lockstep/hdc_lockstep.vhd` runs `hdl/` (compiled into library
  `hdc_v1`) and `rtl/` side by side on the same inputs. Its outputs are those of v1, so every
  test of this page also runs on it unchanged (`RTL=lockstep`). At every rising edge of either
  clock it compares every output of the two tops and, through VHDL-2008 external names, the
  write port (enable, address, data) of every lane RAM; the scratchpads start at zero, so equal
  write ports mean equal scratchpad contents. The first difference stops the simulation with the
  signal name and the time.

The fuzzer (`sim/lockstep/test_lockstep_fuzz.py`) needs no model, because v1 is the reference.
It writes random registers at random times, also while an instruction runs; issues
instructions with short or no waits, multi-bit opcodes, transfers with packets shorter or longer
than the size register, stream bubbles and backpressure; applies GPIO and AXI resets; and reads
registers. It stays inside the limits where v1 itself does not stop GHDL with an integer
overflow (whole-row HVSIZE and HVCLASS, no multi-bit opcode that contains SEARCH, AXI reset only
while idle): outside them nothing could be compared. Partial rows are still covered on the
harness by the bug reproductions. The fuzzer reports how many cycles the v1 core spent in its
"halt" state, the only way to reach the halt/recover logic.

`make -C sim lockstep-selftest` builds the harness with `SELF_TEST=true` (bit 0 of every AXI
write flipped on the `rtl/` side only) and requires the checker to report the difference.

## 11. Status on v1 (3 December 2026, seed 1)

`make -C sim -j4 full` on `hdl/`: **927 tests in 120 result files, 0 failed, 15 skipped** (the
simulator-stopping test of section 7, once per configuration). Wall time 20 min 26 s with 4
parallel jobs on a shared 8-core PC (4650 s of CPU).

| Suite | Per configuration | Result |
|---|---|---|
| smoke | 2 tests | 30 / 30 pass |
| char | 11 tests: 200 random cases for each of the 6 operations, 200 mixed instructions, 41 round trips, 7 loads with bubbles, 36-44 cases at D = 8192 / 16384, PERM direction on 9-22 (R, k) pairs | 165 / 165 pass |
| golden | 265-596 vector cases (more files apply at small SIMD) | 15 / 15 pass |
| bugs | 39 tests | 585 pass (strict expected failures included), 15 skipped |
| unit | 11 tests over 5 units | 132 / 132 pass |

`make -C sim ci` (smoke, unit, golden and bugs on the Zybo configuration, char with 40 cases per
operation on SIMD 16/CB 16, SIMD 4/CB 4 and SIMD 32/CB 8): all green in 237 s on one core.

Self-check (section 9, SIMD 8, CB 8): with `HDC_TB_MUTATE=1` all 23 characterisation, golden
and unit tests fail, each on a data mismatch.

What the bug tests show on v1 (every row holds in all 15 configurations):

| Test | Audit item | Observed on v1 |
|---|---|---|
| `test_bug_A1_no_status_register` | A.1 | no register tells software busy, done, error or exception code |
| `test_bug_A1_live_operands` | A.1 | RD/RS1/RS2 rewritten during a BUNDLE: 30-126 of 32-128 counter rows wrong, and the next instruction's RD overwritten |
| `test_bug_A1_back_to_back_dropped` | A.1 | a BIND written while a BUNDLE runs is not executed and nothing is flagged |
| `test_bug_A2_search_state_kept` | A.2 | second SEARCH without reset returns 4 (the first search's index) instead of 1 |
| `test_bug_A2_search_index_not_restarted` | A.2 | second SEARCH returns 6 = 2 + 4: the class counter continues |
| `test_bug_A2_search_d_over_8192` | A.2 | D = 16384, distances 15784 and 15384: returns 0 instead of 1 |
| `test_bug_A3_exception_not_reported` | A.3 | illegal address: nothing reported, busy stays high |
| `test_bug_A3_hvsize_zero_hangs` | A.3 | HVSIZE = 0: busy stays high |
| `test_bug_A3_false_exception_clip_scalar` | A.3 | CLIP with counters in bank 0 and N = 5: false exception, busy high, RD untouched |
| `test_bug_A3_missed_overflow_bundle` | A.3 | counter block crossing the bank end: no exception, the BUNDLE runs |
| `test_bug_A3_memld_checks_leftover_rs2` | A.3 | MEMLD into the bank of a leftover RS2: busy stuck high after the load |
| `test_bug_A3_false_overflow_sim_result` | A.3 | SIM with RD in the last row of a bank (4 bytes fit): false overflow, busy high, RD untouched |
| `test_bug_A3_missed_overflow_search_classes` | A.3 | classes crossing the bank end: no exception, an index is written |
| `test_bug_A4_second_load_dropped` | A.4 | second MEMLD without reset: bank B untouched, its first row lands in bank A row 2, the rest stays in the FIFO |
| `test_bug_A4_second_load_dropped_fifo_empty` | A.4 | same with the data arriving after the opcode: nothing written, data left in the FIFO |
| `test_bug_A4_leftover_beats_shift_later_loads` | A.4 | after a reset the next load gets the leftover beat in its row 0 and its own packet stays in the FIFO |
| `test_bug_A5_memstr_backpressure` | A.5 | TREADY low 30 % of the time: 14 of 64 rows wrong, each holding the next row |
| `test_bug_A6_unaligned_address` | A.6 | RS1 = row + 4 bytes: silently aligned down |
| `test_bug_A6_hvsize_not_whole_rows` | A.6 | HVSIZE = 1.5 rows: SIM counts the whole second row (503 instead of 384 at SIMD 16) |
| `test_bug_A6_clip_partial_rows_hangs` | A.6 | CLIP with 1.5 rows: busy stays high |
| `test_bug_A6_bundle_phase_left_mid_cycle` | A.6 | after a 1.5-row BUNDLE the next correct BUNDLE is wrong |
| `test_bug_A6_search_packed_classes` | A.6 | skipped: GHDL stops with "overflow detected" (section 7) |
| `test_bug_A7_perm_k_ge_r` | A.7 | k = R + 1: R rows written after RD, RD wrong |
| `test_bug_A7_perm_reads_live_rs2` | A.7 | RS2 rewritten to 0 during PERM: 1 row wrong |
| `test_bug_A8_arready_ignores_rvalid` | A.8 | with RREADY low a second read address is accepted while RVALID is high, and its response never comes |
| `test_bug_A8_interrupt_enable_ignored` | A.8 | interrupt line high with the enable bit clear |
| `test_bug_A9_unsynchronised_clocks` | A.9 | AXI clock 3x faster than the core: 3 of 8 BINDs executed |
| `test_bug_A10_bundle_overflow_not_flagged` | A.10 | every counter wraps to 0, no flag |
| `test_bug_A10_clip_threshold_truncated` | A.10 | N >= 2^CB: threshold (N >> 1) mod 2^CB, no exception |
| `test_bug_A12_sim_rd_aliases_rs1` | A.12 | passes: SIM with RD = RS1 is exact and overwrites word 0 of the query (the defect is in the v1 driver) |
| `test_bug_A13_pi_counter_layout` | A.13 | CLIP(BUNDLE(0, x), 1) = pi(x) |
| `test_bug_AS1_perm_single_row` | suspected | confirmed: PERM with one row writes nothing |
| `test_bug_AS2_first_instr_after_axi_reset` | suspected | confirmed: row 0 of the first BIND after an AXI reset uses one operand only (the other read as zeros) |
| `test_bug_AS3_sim_gap_clears_accumulator` | suspected | confirmed at unit level: a one-cycle gap drops the rows already summed (latent at top level, where the read stream never stalls) |
| `test_bug_AS4_memld_tlast_after_wsize` | suspected | confirmed: the extra beat stays in the FIFO, nothing flagged |
| `test_bug_AS4_memld_tlast_before_wsize` | suspected | confirmed: the load stops at TLAST after 2 of 3 rows and the next packet is left in the FIFO |
| `test_bug_BS2_perm_uses_previous_rs2` | suspected (B) | refuted: PERM uses its own k right after a BIND or another PERM |
| `test_bug_N1_search_after_search` | new | SEARCH, reset, SEARCH with 2 rows per class: returns 1 instead of 0 |
| `test_bug_N2_search_single_row` | new | SEARCH with 1 row per class: returns 0 instead of 2 |
| `test_bug_N3_search_after_bundle` | new | SEARCH right after BUNDLE with 2 rows per class: returns 1 instead of 0 |

A.11 (dead logic) is not a behaviour and has no test; P3 removes the dead code only where the
regression shows it is unreachable.

## 12. To be completed

* v2 protocol (`V2Protocol`, STATUS register): P4.
* xsim: the same top-level regression on the Zybo configuration, and the post-synthesis netlist
  on a subset (design spec 10.3).
* Top-level random valid/ready and backpressure on stores, exceptions with codes and recovery,
  1000 cases per operation: on v2 (design spec 10.2).
* C++ library tests and the hdcref <-> C++ parity (`sw/tests`), including the order in which
  bulk sub-cases draw their inputs (contract of `hdcref.vectors`), and the dataset tests that
  run only with the dataset cache: P9.3.
* Board tests (`tests/board/`): P8, P10.
