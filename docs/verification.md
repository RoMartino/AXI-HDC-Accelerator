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
make -C sim smoke                    # identity registers, register readback, performance counters
make -C sim char                     # characterisation (section 5)
make -C sim golden                   # golden vectors (section 6)
make -C sim bugs                     # audit bug reproductions (section 7)
make -C sim unit                     # unit tests of the functional units (section 8)
make -C sim ci                       # CI-reduced suite (< 10 minutes on one core)
make -C sim -j4 full                 # every suite on every configuration (section 4)
make -C sim report                   # one line per JUnit file
make -C sim lint                     # GHDL -Wall on rtl/; any warning fails
make -C sim bsc                      # BSC algebra on the top level (section 12)
make -C sim contract RTL=v2          # the v2 control contract on the top level (section 13)
make -C sim regs RTL=v2              # unit tests of the register file (section 13)
make -C sim e2e RTL=v2               # Iris end to end, RTL = hdcref bit by bit (section 13.1)
make -C sim structure                # no v1 leftovers in rtl/ (P4.2.10)
make -C sim generics                 # the elaboration checks of the generics (P4.2.9)
```

Parameters: `SIMD` (16), `CB` = COUNTER_BITS (16), `AW` = ADDR_WIDTH (16), `SPM_NUM` (4),
`SEED` (1, the cocotb random seed), `CASES` (200 random cases per operation), `RTL` (`v1` =
`hdl/`, `v2` = `rtl/`; the lockstep harnesses of P3 and P4.2 run at `d9bbd04` and `c03edc1`), `TESTCASE` (run one test), `PERF`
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
| SIM and SEARCH write 4 bytes, but their RD still needs HVSIZE bytes before the end of the bank | A.3 (v1 checks `RD + HVSIZE - 1` for every opcode) |
| No footprint of exactly one whole bank (2^AW bytes) | N4 |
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
| `test_char_chain_bind_bundle_clip` | the encoder chain: BIND of base and level vectors, BUNDLE in place, CLIP; the result must also equal `hdcref.encoder.encode` (seen through pi on v1) |
| `test_char_large_d` | every operation at D = 8192 and 16384 (bank capacity permitting) |
| `test_char_permute_direction` | tags every source row and decodes the destination for every k < R: confirms `rd.row[(r + k) mod R] = rs1.row[r]` |

### 5.3 How the random cases are built and checked

Cases are grouped in batches. Each batch picks, in every bank, a random window of a quarter of
the bank (at most 4096 rows); one time in three the window is the end of the bank and is filled
from the top, so the first operand ends on the last row of the bank. Otherwise the window can
start on any row, so the first, middle and last rows of a bank and, with AW = 20, the high
address bits all hold operands. (Measured with `Allocator.random` at AW 16 and 20 for SIMD 4, 16
and 32: 292-534 distinct start rows in 800 windows.) A case that does not fit in a quarter of a
bank (a large D) gets a batch with the whole bank. The golden-vector test uses the same windows.

The batch allocates its operands and results in these windows with a guard row between
allocations, loads random data over the whole allocated span (operands patched in, results and
guards random), runs its instructions one after the other, then reads the whole span back and
compares it with the scoreboard. A difference anywhere (a wrong result, a write outside RD, a
modified source) fails the test with the address, bank, row and lane of the first differing
words and the instruction that wrote there.

The random generators favour small vectors (half the cases have D <= 1024) but cover every
whole-row D up to 4096, and include edge values: equal, complementary, nearly equal and zero
vectors (BIND, SIM); counters at 0, near 2^CB - 1 (wrap) and uniform (BUNDLE); thresholds with
ties (CLIP, even N with counter = N/2); duplicated classes so the first minimum must win
(SEARCH); aliased RD (BIND, BUNDLE, SIM, SEARCH). At every SIMD, SEARCH classes have from 2
up to at least 4 rows, so no width is tested with 2-row classes only.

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
while building this environment (N1-N3) and those found on the V9 silicon by the board tests
(N3 after CLIP, N4, N5; `docs/piani/axi-v2/P8-jtag-report.md` in the project notes). The name
is `test_bug_<id>_<short description>`. Suspected items of audit section A are `AS1`-`AS4`;
`BS2` is the RTL-related suspicion of audit section B.

Each test asserts the behaviour v2 specifies. On an RTL that still has the bug, the test is a
**strict expected failure** (cocotb `expect_fail=True`): the run stays green only if the test
fails, and a bug test that passes turns the run red. The list of expected failures per RTL is
`EXPECTED_FAILURES` in `sim/cocotb/hdc_tb/bugs.py`; P4 removes a name in the same commit that
fixes the bug.

A test may only fail in the expected way. `verdict()` passes if the specified behaviour is
seen, raises the expected failure only if the observed behaviour matches the documented
signature of that defect, and raises a test-bench error (never expected, always red) for
anything else. Every set-up step is checked the same way (`control()`). A bug test is therefore
green on v1 only when it reproduces *that* bug. Two rules keep this true while P4 fixes the
bugs one at a time:

* a signature describes the defect itself (data, busy port), never the absence of the STATUS
  register: when P4 adds STATUS, the tests of the bugs not fixed yet still reproduce them;
* a signature is an exact, deterministic outcome where the RTL allows it ("returns 1", "row 0
  all zeros", "the result equals a BUNDLE whose phase starts at CB / 2", "rows R+1 .. 2R after
  RD hold the source"), not "any wrong result".

A name in `EXPECTED_FAILURES` or `SIMULATION_FATAL` that has no test makes the import of
`test_bugs.py` fail, so the run turns red: a stale entry cannot silently stop expecting a
failure.

Tests that write a register while an instruction runs (A.1, A.7) first check on the busy port
that the instruction is really still running when the write arrives.

One test cannot run on v1: `test_bug_A6_search_packed_classes` makes GHDL stop the whole
simulation with "overflow detected" about 4 cycles after the opcode write (cause not isolated;
it is not in `exec_ctrl.vhd`). It is skipped on v1 (`SIMULATION_FATAL` in `bugs.py`) and runs on v2;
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

`sim/scripts/check_results.py` also checks the number of tests of every suite
(`EXPECTED_TESTS`): a test that disappears, for example after a rename or an import error,
turns the run red. A run of a single test (`TESTCASE=...`) is not counted.

## 10. The restructured RTL: lockstep harness, fuzzer, mutation test (P3)

P3 rewrote the RTL into `rtl/` (one entity per file, docs/microarchitecture.md) without changing
its behaviour, cycle by cycle. The cycle-by-cycle harness, the fuzzer and the mutation test of
this section were retired by the first fix of P4.2 (P4.2.1), which changes `rtl/` on purpose:
their make targets (`fuzz`, `lockstep`, `lockstep-selftest`, `gate`, `fuzz-batch`, `mutants`,
`lockstep-full`) run at commit `d9bbd04`, the last commit before that fix; the files stay in
`sim/lockstep/` until P9.3 removes `hdl/`. From P4.2.1 the reference is the results-only harness
of section 10.4. The evidence of P3:

* every suite of this page runs on `rtl/` with `RTL=v2`, with the same expected failures as v1;
* the **lockstep harness** `sim/lockstep/hdc_lockstep.vhd` runs `hdl/` (compiled into library
  `hdc_v1`) and `rtl/` side by side on the same inputs. Its outputs are those of v1, so every
  test of this page also runs on it unchanged (`RTL=lockstep`). At every rising edge of either
  clock it compares, through VHDL-2008 external names:
  * every output of the two tops;
  * the write port (enable, address, data) of every lane RAM: the scratchpads start at zero,
    so equal write ports mean equal scratchpad contents;
  * the read side of the scratchpad: read address of every lane RAM, which port reads each bank
    in this cycle and in the previous one, the core read data registers (they matter for the
    power-analysis study);
  * the internal state, register by register, following docs/microarchitecture.md section 4:
    the registers the core reads, state, opcode, FU enables, bank decodes, the computed
    exception code, pointers and byte counters, read and write strobes, the registers of the
    functional units, the stream engines.

  The first difference stops the simulation with the signal name and the time.
* `make -C sim gate` first checks that `hdl/` is identical to the tag `v1.0.0` (the reference
  must be the released v1).

### 10.1 Register fuzzer

`sim/lockstep/test_lockstep_fuzz.py` needs no model, because v1 is the reference. It drives the
AXI4-Lite pins with its own driver: address before or after data, partial byte strobes,
BREADY and RREADY held low, a second read address while a response waits (the audit A.8 path).
It writes random registers at random times, also while an instruction runs (RS1, RS2 and RD
take any 32-bit value, including high address bits); issues instructions with short or no
waits; issues **multi-bit opcodes with operands that pass the v1 checks**, so that they really
execute (random opcode bytes alone almost never do); runs SEARCH over tied classes; sends MEMLD
packets shorter or longer than WSIZE, with bubbles, and MEMSTR with backpressure; runs a slow
MEMLD and an instruction on the same bank; resets the accelerator during an instruction;
resets the AXI side while idle; runs some seeds with a slower or faster AXI clock.

Limits: outside them v1 itself stops GHDL with an integer overflow, so nothing could be
compared. HVSIZE and HVCLASS are whole numbers of rows below 2^24 and HVSIZE is never written
with partial strobes; an opcode with the SEARCH bit has no other bit (with partial rows, or a
multi-bit opcode that contains SEARCH, a byte counter of `exec_ctrl.vhd` goes below zero and
the next `to_integer` stops GHDL); the AXI reset is applied only while the core is idle. Partial
rows are covered on the harness by the bug reproductions.

Coverage: the harness counts 31 kinds of events (instructions entering EXEC and completing per
opcode and for multi-bit opcodes, SEARCH with two or more classes, ties, opcodes refused by the
checks, early TLAST, core and stream on the same bank, resets during an instruction, AXI waits
and skews, partial strobes, read addresses accepted while RVALID is high, v1 halt cycles,
transfers, recover during SEARCH, SEARCH compares enabled by recover alone, and SEARCH compares
in the cycle where the two enable registers of the search unit differ). The last two need a
directed action, run once at the start of every fuzzer run and then at random: RD is
rewritten to a bank that does not exist so that v1 halts on the last write-back cycle of a PERM
and returns to INIT with recover still set; a SEARCH refused by the bank check then arms the
search unit while recover is 1, and v1 compares the stale distance in the input register one
cycle after the first enable register rises. Each run writes them to `coverage/*.json`; `sim/scripts/fuzz_coverage.py` fails a
batch where an item never happened, or without a run with `PERF=false` and one with a
different AXI clock.

```sh
make -C sim fuzz SEED=7 FUZZ_ACTIONS=2000      # one run
make -C sim fuzz-batch                         # seeds 1-50 x GATE_MATRIX, 2000 actions, coverage
```

### 10.2 Mutation test

`sim/lockstep/mutate.py` (`make -C sim mutants`) checks the checks: it applies each of 14
mutations of `rtl/` (comparisons, priorities, reset values, strobe alignments, the A.8 and AS3
fixes, the replay of the search compare after a halt, the enable register it waits for) to a copy of the sources and runs a kill suite (fuzzer at two configurations, bug
reproductions on the harness, unit tests of the FUs, characterisation on the harness). Every
mutant must be caught; a mutation whose anchor text no longer matches stops the script.

### 10.3 Self-check

`make -C sim lockstep-selftest` builds the harness with `SELF_TEST=true` (bit 0 of every AXI
write flipped on the `rtl/` side only) and requires the checker to report the difference.
Outside that run the self-check test is reported as skipped.

### 10.4 During P4: "end of instruction, results only"

From P4.2.1 on, `rtl/` changes behaviour on purpose, so the cycle-by-cycle comparison no longer
holds. Until π is removed (P4.2.6) a second harness compares the two designs on their results
only: `sim/lockstep/hdc_lockstep_results.vhd`, selected with `RTL=lockres` (built by the first
P4.2 commit, before any fix, and checked then on the unchanged `rtl/`).

* Stimulus: only the P2 characterisation suite with `V1SafeProtocol` (safe conditions: operands
  written before the opcode, a wait long enough for both designs, a reset after every
  transfer), never the fuzzer. The AXI4-Lite outputs, `done_hdc_o` and the stream outputs of
  the harness are those of v1; `busy_hdc_o` and `load_store_busy_o` are the OR of the two
  designs, so the computed waits of the protocol must cover both (a design still busy after
  the wait is a timeout, a red run).
* Input stream: v1 takes the beats from the test bench; every beat v1 accepts is queued in a
  FIFO of the harness that feeds `rtl/` with its own handshake, so `rtl/` receives exactly the
  beats v1 consumed, whenever it is ready.
* Output stream: both designs see the TREADY of the test bench; their beats are queued and
  compared in order (data and TLAST).
* Scratchpads: every write of either side (lane RAM write ports, through external names)
  updates a shadow copy of that side's scratchpad and marks the row dirty; when both designs
  have been idle for 8 cycles (busy and transfer flags low on both, input FIFO empty, no write)
  every dirty row is compared on the two sides. Both scratchpads start at zero, so equal dirty
  rows at every check mean equal contents.
* The first difference stops the simulation with bank, row, lane and time.
* A P4.2 fix that changes a result under the safe conditions is a regression, not a fix.

`make -C sim lockres` runs `sim/lockstep/test_lockstep_results.py` (one instruction of every
kind: the harness must have compared at least the rows written and some output beats, and found
no difference) and the characterisation suite on the harness. `make -C sim lockres-selftest`
builds the harness with `SELF_TEST` (bit 0 of every beat given to `rtl/` inverted): the checker
must report the first load. `make -C sim -j2 gate-p4` is the check of every P4.2 commit: `hdl/`
unchanged, self-test, then `lockres` on the two gate configurations (SIMD 4/CB 4 and SIMD 16/
CB 16, AW 16).

From P4.2.6 the v1 counter layout differs from v2, so the harness has no reference left; the
suites against `hdcref` (layout v2, `V2Protocol`) take over. Its make targets (`lockres`,
`lockres-selftest`, `gate-p4`) left the Makefile with P4.2.6 and run at commit `c03edc1`, the
last commit before it; the files stay in `sim/lockstep/` until P9.3 removes `hdl/`. Over P4.2.1
to P4.2.5 the gate was green after every commit at SIMD 4/CB 4 and SIMD 16/CB 16 (at SIMD 16
the characterisation compared 81 065 scratchpad rows and 78 218 output beats).

## 11. Status on v1 (seed 1)

Full matrix after review round 1 (`make -C sim -j4 full` on `hdl/`, 3 December 2026): **1032
tests in 120 result files, 0 failed, 15 skipped** (the simulator-stopping test of section 7,
once per configuration); 50 min 21 s with 4 parallel jobs on a shared 8-core PC under heavy load
(7972 s of CPU). Review round 2 (7 December) changed only the smoke suite (two tests added) and
one bug test (B.S2); both were run again on all 15 configurations: 735 tests (60 smoke, 675 bugs), 0
failed, 15 skipped. With the other suites of the full run, the result files now hold **1062 tests,
0 failed, 15 skipped**.

Review round 3 (7 December: quarter-bank windows, latency-proof signatures, stale-name check)
changed char, golden and bugs; they were run again on all 15 configurations, one job at a time:
**870 tests (15 x 12 char, 15 golden, 15 x 45 bugs), 0 failed, 15 skipped**. A power cut stopped
that run after 10 configurations; their result files were complete, the other 5 ran again
(18 min 14 s). The result files now hold **1062 tests, 0 failed, 15 skipped**.

Second seed (`SEED=2`, Zybo configuration SIMD 16, CB 16, AW 16; smoke, char, golden, bugs):
**62 tests, 0 failed, 1 skipped** in 3 min 10 s.

| Suite | Per configuration | Result |
|---|---|---|
| smoke | 4 tests: identity registers, TEST register, readback of every writable register, performance counters against busy | 60 / 60 pass |
| char | 12 tests: 200 random cases for each of the 6 operations, 200 mixed instructions, 41 round trips, 7 loads with bubbles, the encoder chain, 36-44 cases at D = 8192 / 16384, PERM direction on 9-22 (R, k) pairs | 180 / 180 pass |
| golden | 265-596 vector cases (more files apply at small SIMD) | 15 / 15 pass |
| bugs | 45 tests | 660 pass (strict expected failures included), 15 skipped |
| unit | 11 tests over 5 units | 132 / 132 pass |

`make -C sim ci` (smoke, unit, golden and bugs on the Zybo configuration, char with 40 cases per
operation on SIMD 16/CB 16, SIMD 4/CB 4 and SIMD 32/CB 8): all green in 243 s on one core of a
quiet machine (7 December).

Self-check (section 9, SIMD 8, CB 8, `HDC_TB_MUTATE=1`, 7 December): all 24 characterisation,
golden and unit tests fail, each on a data mismatch (AS3 on a test-bench error, because the
altered output matches neither the specified behaviour nor the bug signature).

**Registers.** `test_smoke_register_readback`: the 23 plain registers (0x00-0x28 except INSTR,
the spare registers 0x4C-0x78, TEST) read 0 after the AXI reset and read back four patterns and a
distinct value each (no aliasing); writes to the 8 read-only registers (SIMD, SPM_NUM, the six
performance counters) change nothing. INSTR is not written by this test: it starts an
instruction and reads 0 one cycle later.

**Performance counters.** v2 (since P4.2.9) accumulates the STATUS.busy cycles per type:
`test_smoke_perf_counters_match_busy` compares the increment of each counter with the cycles
`busy_o` is high, and the other counters must not move. The v1 text follows.
With `PERFORMANCE_COUNTER = true` (the `hdl/` wrapper default, `PERF=true`)
each counter equals the number of cycles `busy_hdc_o` is high for its instruction: in the
cycle file, 2046 of 2046 (configuration, operation, D) entries agree after round 3 (2076 of 2076
after round 1), and
`test_smoke_perf_counters_match_busy` checks one instruction of each kind in every run. With
`PERFORMANCE_COUNTER = false` (the V9 IP) the counters read 0, as on the board.

What the bug tests show on v1. Every row holds in all 15 configurations, and the signature named
is exact (section 7).

| Test | Audit item | Observed on v1 |
|---|---|---|
| `test_bug_A1_no_status_register` | A.1 | no register tells software busy, done, error or exception code |
| `test_bug_A1_live_operands` | A.1 | RD/RS1/RS2 rewritten while a BUNDLE runs: RD gets a correct prefix of rows (2 of 256 in each of the 15 configurations of the matrix, from the logs; the signature accepts any length, which depends on when the write lands) and keeps its old contents after it; the rest goes to the bank of the new RD |
| `test_bug_A1_back_to_back_dropped` | A.1 | a BIND written while a BUNDLE runs is not executed and nothing is flagged. In some configurations its RD is also overwritten by the rest of the BUNDLE (in the 15 of the matrix it is; not in others, for example SIMD 32, CB 32, AW 20): this depends on when the write lands and is not required |
| `test_bug_A2_search_state_kept` | A.2 | second SEARCH without reset returns 4 (the first search's index) instead of 1 |
| `test_bug_A2_search_index_not_restarted` | A.2 | second SEARCH returns 6 = 2 + 4: the class counter continues |
| `test_bug_A2_search_d_over_8192` | A.2 | D = 16384, every distance above 8192: returns 0 instead of 1 |
| `test_bug_A3_exception_not_reported` | A.3 | illegal address: nothing reported, busy stays high (the instruction waits, see N5) |
| `test_bug_A3_hvsize_zero_hangs` | A.3 | HVSIZE = 0: busy stays high (see N5) |
| `test_bug_A3_false_exception_clip_scalar` | A.3 | CLIP with counters in bank 0 and N = 5: nothing written, busy high |
| `test_bug_A3_missed_overflow_bundle` | A.3 | no exception; counter rows past the end of the bank are read from the start of the same bank |
| `test_bug_A3_memld_checks_leftover_rs2` | A.3 | MEMLD into the bank of a leftover RS2: busy high after the load (false READ_SAME_SCRATCHPAD); the data and the next BIND are right |
| `test_bug_A3_false_overflow_sim_result` | A.3 | SIM with RD in the last row of a bank: nothing written, busy high |
| `test_bug_A3_missed_overflow_search_classes` | A.3 | no exception; classes past the end of the bank are read from its start (answers 3, the class equal to the query) |
| `test_bug_A4_second_load_dropped` | A.4 | second MEMLD without reset: bank B untouched, its first row lands in bank A row 2, the rest stays in the FIFO |
| `test_bug_A4_second_load_dropped_fifo_empty` | A.4 | same with the data arriving after the opcode: nothing written, data left in the FIFO |
| `test_bug_A4_leftover_beats_shift_later_loads` | A.4 | after a reset the next load gets the leftover beat in its row 0 and its own packet stays in the FIFO |
| `test_bug_A5_memstr_backpressure` | A.5 | TREADY low 30 % of the time: 14 of 64 rows wrong, each holding the next row |
| `test_bug_A6_unaligned_address` | A.6 | RS1 = row + 4 bytes: silently aligned down |
| `test_bug_A6_hvsize_not_whole_rows` | A.6 | HVSIZE = 1.5 rows: SIM counts both whole rows |
| `test_bug_A6_clip_partial_rows_hangs` | A.6 | CLIP with 1.5 rows: busy stays high |
| `test_bug_A6_bundle_phase_left_mid_cycle` | A.6 | the next BUNDLE equals a BUNDLE whose phase starts at CB / 2 |
| `test_bug_A6_search_packed_classes` | A.6 | skipped: GHDL stops with "overflow detected" (section 7) |
| `test_bug_A7_perm_k_ge_r` | A.7 | k = R + 1: source row r lands k + r rows after RD, RD untouched |
| `test_bug_A7_perm_reads_live_rs2` | A.7 | RS2 rewritten to 0 during PERM by 1: the last source row lands after RD instead of on RD row 0 |
| `test_bug_BS2_perm_uses_previous_rs2` | B.S2 | refuted: every PERM read back right after it ran, when it followed at once a BIND with a large RS2 or a PERM with another k, rotates by its own k |
| `test_bug_A8_arready_ignores_rvalid` | A.8 | with RREADY low a second read address is accepted while RVALID is high, and its response never comes |
| `test_bug_A8_interrupt_enable_ignored` | A.8 | interrupt line high with the enable bit clear |
| `test_bug_A9_unsynchronised_clocks` | A.9 | AXI clock 3x faster than the core: 3 of 8 BINDs executed |
| `test_bug_A10_bundle_overflow_not_flagged` | A.10 | every counter wraps to 0, no flag |
| `test_bug_A10_clip_threshold_truncated` | A.10 | N >= 2^CB: threshold (N >> 1) mod 2^CB, no exception |
| `test_bug_A12_sim_rd_aliases_rs1` | A.12 | passes: SIM with RD = RS1 is exact and overwrites word 0 of the query (the defect is in the v1 driver) |
| `test_bug_A13_pi_counter_layout` | A.13 | CLIP(BUNDLE(0, x), 1) = pi(x) |
| `test_bug_AS1_perm_single_row` | suspected | confirmed: PERM with one row writes nothing |
| `test_bug_AS2_first_instr_after_axi_reset` | suspected | confirmed: row 0 of the first BIND after an AXI reset is all zeros, the other rows are right |
| `test_bug_AS3_sim_gap_clears_accumulator` | suspected | confirmed at unit level: a one-cycle gap drops the rows already summed (latent at top level, where the read stream never stalls) |
| `test_bug_AS4_memld_tlast_after_wsize` | suspected | confirmed: the extra beat stays in the FIFO, nothing flagged |
| `test_bug_AS4_memld_tlast_before_wsize` | suspected | confirmed: the load stops at TLAST after 2 of 3 rows and the next packet is left in the FIFO |
| `test_bug_N1_search_after_search` | new | SEARCH, reset, SEARCH with 2 rows per class: returns 1 instead of 0 |
| `test_bug_N2_search_single_row` | new | SEARCH with 1 row per class: always 0 |
| `test_bug_N3_search_after_bundle`, `_after_clip` | new | SEARCH right after BUNDLE or CLIP with 2 rows per class: returns 1 instead of 0 |
| `test_bug_N4_bundle_64k`, `_clip_64k`, `_search_64k` | new (silicon) | footprint of a whole bank: RD never written; the core is free after BUNDLE, busy for good after CLIP and SEARCH (also at AW 20, 1 MiB) |
| `test_bug_N5_rejected_instruction_runs_later` | new (silicon) | the rejected BIND runs with the next SIM's operands; in simulation that SIM is then lost (A.1), on the silicon it also ran |
| `test_bug_N5_hvsize_zero_deferred` | new (silicon) | writing only HVSIZE after a BIND rejected for HVSIZE = 0 makes it run |

A.11 (dead logic) is not a behaviour and has no test; P3 removes the dead code only where the
regression shows it is unreachable.

## 12. The BSC algebra (`sim/unit/v2/test_bsc_algebra.py`, P4.2)

User ruling of 7 December 2026: the algebraic correctness of the Binary Spatter Code operations
is the first acceptance criterion of v2. `make -C sim bsc` drives the accelerator top level
through AXI with the protocol of the run and checks one rule per test, computing with the RTL
only (the result of one instruction is the operand of the next) and comparing every result
bit-exactly with `hdcref` in the **v2 specification** (natural counter layout), whatever the
layout of the RTL under test. Statistical bounds are 6 standard deviations, with fixed seeds.

| Test | Rule |
|---|---|
| `test_bsc_bind_xor_bitexact` | BIND is the XOR of every dimension (random, zero, all-ones, complementary, equal operands) |
| `test_bsc_bind_involution` | `a ^ a = 0`, `(a ^ b) ^ b = a` |
| `test_bsc_bind_commutative` | `a ^ b = b ^ a` (operands swapped between the read ports) |
| `test_bsc_bind_associative` | `(a ^ b) ^ c = a ^ (b ^ c)` |
| `test_bsc_bind_preserves_hamming` | `d(a ^ c, b ^ c) = d(a, b)`, both measured by SIM |
| `test_bsc_random_quasi_orthogonal` | random HVs are `D/2 +- 6 sigma` apart (`sigma = sqrt(D)/2`), SIM = hdcref |
| `test_bsc_bundle_counters_bitexact` | counter `i` + bit `i` in the natural layout, modulo `2^CB`, also in place |
| `test_bsc_clip_threshold_rule` | bit = counter > floor(N/2); a tie (N even, counter = N/2) gives 0 |
| `test_bsc_bundle_clip_same_group_order` | `CLIP(BUNDLE(0, x), 1) = x` (the same bit order in BUNDLE and CLIP) |
| `test_bsc_bundle_majority` | `CLIP(BUNDLE of n HVs, n)` is the bitwise majority, ties to 0 |
| `test_bsc_bundle_similar_to_addends` | the majority of 3 HVs is `D/4` from each addend, `D/2` from an unrelated HV |
| `test_bsc_bind_distributes_over_bundle` | `c ^ maj(x1, x2, x3) = maj(c ^ x1, c ^ x2, c ^ x3)` |
| `test_bsc_permute_rotation` | PERM by `k < R` rotates the D dimensions by `32 * SIMD * k` (bit by bit) |
| `test_bsc_permute_inverse_and_isometry` | PERM by `R - k` undoes PERM by `k`; distances kept; `d(a, PERM a) ~ D/2` |
| `test_bsc_permute_mod_d` | `k >= R` rotates by `32 * SIMD * k mod D` and writes nothing outside RD |
| `test_bsc_permute_single_row` | with one row every rotation is the identity |
| `test_bsc_search_min_hamming` | SEARCH = first class at minimum distance, the same as the SIM of every class |
| `test_bsc_search_single_row` | one row per class, nearest class in every position |
| `test_bsc_search_class0_back_to_back` | class 0 found right after a SEARCH, a BUNDLE or a CLIP, with no reset |
| `test_bsc_search_large_d` | D = 16384, every distance above 8192 |
| `test_bsc_search_tie_first_class` | ties at the minimum: the first class wins (any position, equal or different vectors, distance 0 and D, R = 1); SEARCH_DIST on v2 (added after the review of P4.2) |

Where an RTL violates a rule, the test is a strict expected failure (`BSC_EXPECTED_FAILURES`
in `sim/cocotb/hdc_tb/bsc.py`); only a rule violation or a scoreboard mismatch counts as that
failure, and the log says which rule failed and how. On v1 (and on `rtl/` before the fixes)
eleven tests fail: the five BUNDLE rules (π, A.13), PERM with `k >= R` (A.7) and with one row
(AS1), SEARCH with one row per class (N2, also the R = 1 case of the tie test), right after
another instruction (N1, N3, A.2) and with D > 8192 (A.2). The fix of each defect removes its names in the same commit.

## 13. The v2 control contract (`sim/top/test_contract.py`, `sim/unit/v2/test_regs_v2.py`)

`make -C sim contract RTL=v2` checks on the top level, through AXI as software would, the parts
of the contract of `rtl/regmap.yaml` that P4.2 adds; it runs on v2 hardware only (recognised by
the ID register). `make -C sim regs RTL=v2` runs the register file alone, with an AXI4-Lite
driver that lines a register write up with a status pulse of the core in the same clock cycle
(the "set wins over clear" rule of the sticky flags cannot be timed through the AXI master).
Each test enters with the fix that implements its part:

| Fix | Tests |
|---|---|
| P4.2.1 | `test_contract_status_done_w1c`, `test_contract_busy_visible_after_write_response`, `test_contract_reject_while_busy`, `test_contract_operands_captured`; `test_regs_done_sticky_set_wins`, `test_regs_instr_accept_and_reject` |
| P4.2.3 | `test_contract_exceptions` (25 cases: every code and operand, predicted by `hdcref.isa`; scratchpad and stream untouched, nothing runs later), `test_contract_allowed_aliases_run`, `test_contract_first_exception_kept`, `test_contract_illegal_instruction`; `test_regs_exception_first_wins_and_clears_with_error`, `test_regs_illegal_instruction` |
| P4.2.4 | `test_contract_rows_and_alignment` (sizes and alignment per operand vs `hdcref.isa`), `test_contract_whole_bank_footprints`, `test_contract_perm_any_k` (k up to 2^32 - 1, R = 3 and R = 1) |
| P4.2.2 | `test_contract_search_registers` (SEARCH_IDX/DIST = hdcref for R = 1, 2, 3; unchanged by a SEARCH that raises; SEARCH right after every other instruction); FU tests of SIM (class tags, `start_i`) and SEARCH (model with `start_i`, first minimum across two instructions) |
| P4.2.5 | `test_contract_transfers_are_instructions` (MEMLD waiting for data with busy, INSTR rejected meanwhile, bubbles and backpressure, whole-bank transfers), `test_contract_tlast_mismatch` (short and long packets, beats written, leftover beats taken by the next MEMLD) |
| P4.2.7 | `test_contract_overflow_flag` (sticky across a later BUNDLE without wrap, W1C), `test_contract_clip_n_range` (2^CB - 1 runs, 2^CB and 2^32 - 1 raise), `test_contract_random_exceptions` (`CASES` random operand sets of every opcode vs `hdcref.isa`, every outcome covered); `test_regs_overflow_sticky_set_wins`; FU test `test_bundle_overflow_flag` |
| P4.2.8 | `test_contract_bus_responses` (OKAY on 0x00-0x7C, SLVERR with data 0 on reads at 0x80-0xFFC, SLVERR and no change for writes there, to read-only and reserved words, with partial WSTRB, INSTR included), `test_contract_interrupt` (the line for every combination of enable and outcome, W1C drops it), `test_contract_soft_reset` (a running BUNDLE and a MEMLD waiting for data aborted: busy 0, flags/INSTR/EXC cleared, TREADY low, operands and enables kept, next instructions correct); `test_regs_bus_responses`, `test_regs_arready_waits_for_rvalid`, `test_regs_interrupt_enables`, `test_regs_soft_reset` |
| P4.2.9 | `test_contract_resets` (rst_ni stops a running BUNDLE and keeps the registers, the AXI reset clears them, instructions run after both), `test_contract_instr_during_core_reset` and `test_regs_instr_rejected_during_core_reset` (INSTR while the core is in reset: rejected, nothing runs; added after the review), `test_contract_perf_counters` (busy cycles per type, an ILLEGAL_ADDRESS BIND counted, transfers not counted, kept by rst_ni and soft reset, perf_clear); `test_smoke_perf_counters_match_busy` (increments); `test_regs_perf_counters`, `test_regs_soft_reset_ignores_core_pulses`; `test_bug_A9_unsynchronised_clocks` (one clock); `make -C sim generics` (the elaboration checks) |
| P4.2.10 | `make -C sim structure` (no v1 leftovers in `rtl/`); the equivalence of the removed code shown by temporary assertions over the suites (docs/microarchitecture.md section 11.10); every suite unchanged |

The bug reproductions (section 7) and the BSC suite (section 12) also run on v2 hardware with
`V1SafeProtocol`: it recognises v2 by the ID register, then reads STATUS and the exception and
search registers for `status()` and does not write INTERRUPT (reserved in v2). From P4.2.5,
when transfers became instructions, `rtl/` is driven by default with `V2Protocol` (`RTL=v2`
sets `PROTOCOL=v2`): the driver sequence of `rtl/regmap.yaml` (W1C of the flags, operands,
INSTR, STATUS read until busy = 0, done or error), no reset after transfers and no computed
waits; an instruction that ends with error raises `HdcError` with EXC_CODE and EXC_INFO. The
busy port is sampled only to measure cycles. `PROTOCOL=v1safe` still runs the v1 sequences on
`rtl/` (the results-only harness uses them).
`PENDING_V2` in `sim/cocotb/hdc_tb/bugs.py` listed the parts of the contract `rtl/` did not
implement yet (BUNDLE overflow, SEARCH distance, HVCLASS counting classes): the golden-vector
test counted those outputs as not observed, and the protocol wrote HVCLASS in bytes, until the
fix that added them removed the name. It is empty since P4.2.7.

`python/hdcref/isa.py` (P4.2.3) is the executable form of the operand checks (codes, priority,
operands from `hdcref.regmap`); `python/tests/test_isa.py` pins it with hand-written cases.

### 13.1 End to end: Iris (`sim/top/test_e2e_iris.py`)

`make -C sim e2e RTL=v2` runs the whole classifier of `hdcref` (`encoder.encode`,
`classifier.train`, `classifier.predict`, the instruction order of the v1 driver) twice, in
Python and on the RTL through AXI with the v2 protocol, every step an instruction: per sample,
MEMLD of a zero counter block, BIND and BUNDLE per feature, CLIP; per class, BUNDLE of its
encoded samples and CLIP with N = its sample count; per test sample, SEARCH over the prototypes
and SIM against each. It requires, for every sample, the encoded HV (read back), the
prototypes, the predicted class with SEARCH_DIST and the SIM distances equal to `hdcref`, hence
the same accuracy. Data `datasets/iris` (120 training, 30 test samples), D = 1024, 10 levels,
seed 1; with CB = 4 each class trains on its first 15 samples (a counter holds 15). Results:
SIMD 4/CB 4 (45 training samples) 28/30 = 93.3 %, SIMD 16/CB 16 (120) 27/30 = 90.0 %, the RTL
equal to `hdcref` sample by sample (v1 on the V9 board: 3.3 %, audit, because of pi).

## 14. To be completed

* The full configuration matrix of v2 with 1000 random cases per operation and the cycle
  formulas checked against `docs/microarchitecture.md` section 12: P4.3.
* xsim: the same top-level regression on the Zybo configuration, and the post-synthesis netlist
  on a subset (design spec 10.3).
* Top-level random valid/ready and backpressure on stores, exceptions with codes and recovery,
  1000 cases per operation: on v2 (design spec 10.2).
* C++ library tests and the hdcref <-> C++ parity (`sw/tests`), including the order in which
  bulk sub-cases draw their inputs (contract of `hdcref.vectors`), and the dataset tests that
  run only with the dataset cache: P9.3.
* Board tests (`tests/board/`): P8, P10.
