<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2025-2026 Rocco Martino -->
# V1 hardware diagnostics (deployed V9 bitstream)

One-off diagnostics for the bitstream currently deployed on the Zybo Z7-20
(`petalinux/boot/BOOT.BIN`, V9: SIMD=16, COUNTER_BITS=16, ADDR_WIDTH=16,
SPM_NUM=4, no performance counters). Each diagnostic tests one hypothesis
about the RTL in `hdl/` or the driver in `lib/`, prints **one JSON line** on
stdout and a human-readable summary on stderr:

```json
{"test":"e_memld_prefill","hypothesis":"...","expected_if_bug":"...","observed":"...",
 "verdict":"bug-confirmed|bug-not-reproduced|inconclusive","details":{...}}
```

The programs do **not** use `lib/src/hdc_class.cpp`: they have their own
register-level helper (`src/common/`) so that every GPIO reset, DMA order and
instruction issue is explicit.

## Quick start

```sh
make test                 # host: unit + model tests, fault injection, run_all/collect self-tests (~1.5 min from clean, mostly compiling)
./collect.sh              # host: cross-build, push, run on the board as root, pull results/<UTC>/
./collect.sh --build-on-board      # same, compiling with the board's g++ 11.2
```

On the board directly: `make native && sudo ./run_all.sh` (results in
`results/<UTC>/`). Every binary has `--help`; `--sim` / `--sim=ideal` runs it
against the model instead of `/dev/mem`.

| file | role |
|---|---|
| `src/common/hwdefs.hpp` | V9 address map, registers, opcodes, DMA bits (checked against `design_1.hwh` of the XSA) |
| `src/common/platform*.{hpp,cpp}` | `/dev/mem` backend: RAII mappings, allow-list, SLCR read-only, emergency reset |
| `src/common/dma.{hpp,cpp}` | AXI DMA 7.1 direct mode, timeouts, DMASR decoding |
| `src/common/accel.{hpp,cpp}` | accelerator driver for diagnostics: reset pulse, issue, load/store in both orders, stream hygiene |
| `src/common/ref.{hpp,cpp}` | host reference (popcount, bundle/clip with and without the bit-group reversal, permutation recovery, row tags) |
| `src/common/sim.{hpp,cpp}` | behavioural model of V9 (RTL-faithful and ideal) for host tests |
| `src/diag/*.cpp` | the eight diagnostics |
| `run_all.sh` | board: runs all, shell watchdog (no `timeout` on the rootfs), `results.jsonl`, `summary.txt` |
| `collect.sh` | host: build, push, run through `sudo -n`, pull |
| `src/tests/` | `test_ref`, `test_sim`, `run_all_selftest.sh`, `collect_selftest.sh` |

## Safety

* `/dev/mem` mappings are limited to: accelerator `0x40000000` (4 KiB), AXI DMA
  `0x40400000`, AXI GPIO `0x41200000`, the reserved DDR buffers `0x30000000`
  (TX) and `0x34000000` (RX), the SLCR page opened `O_RDONLY`/`PROT_READ`,
  where reads are further limited to the clock registers (`ARM/DDR/IO_PLL_CTRL`,
  `PLL_STATUS`, `ARM_CLK_CTRL`, `FPGAn_CLK_CTRL`), and the L2C-310 page
  (`0xF8F02000`), used only to write its Cache Sync register (`+0x730`) and
  poll it back to 0 (see *DMA doorbell*); `--no-l2-sync` disables that.
  Only ARM builds contain the `/dev/mem` backend: a host build refuses to open
  it, so the tools can never map a PC's physical memory.
* Before touching the PL, both `run_all.sh` and every PL diagnostic require
  `/sys/class/fpga_manager/fpga0/state` to read exactly `operating` (on Zynq
  `unknown` means PCFG_DONE is clear, i.e. the PL is not configured; a missing
  file is refused too; `--force` overrides). Then the identity registers must
  read SIMD=16, SPM_NUM=4 (plus a TEST register round trip and a direct-mode
  DMA). Otherwise nothing else is touched and `run_all.sh` stops.
  `V1DIAG_FPGA_STATE_FILE` overrides the state file path (self-tests).
* Every poll has a timeout; every binary has a watchdog (`--watchdog-s`,
  1..3600, 0 is rejected) and handlers for SIGINT/SIGTERM/SIGHUP/SIGBUS/SIGSEGV
  that reset the DMA and then pulse the accelerator reset. These handlers are
  armed only after the identity check of a diagnostic that touches the
  accelerator (never for `a_clock`). `run_all.sh` adds a shell watchdog and an
  EXIT safety net (DMA reset, GPIO=1) armed only once the PL is known to be
  configured and disarmed after an identity failure.
* Prologue and epilogue of every diagnostic: DMA reset, reset pulse, drain of
  the PL->PS FIFO, resynchronisation of the PS->PL FIFO (see *Stream hygiene*),
  reset pulse, HVSIZE restored. The accelerator is left reset-released and idle.
* DMA interrupts stay disabled (see *Corrections*: IRQ_F2P is the DMA).
* Compute instructions have no visible completion (done/busy are not wired in
  V9), so every instruction is followed by `--settle-us` (default 2 ms, the
  longest operation used here takes a few microseconds).
* Every diagnostic reads back (verifies) the inputs it loads before
  interpreting a result: a broken load/store path gives `inconclusive`, never
  `bug-confirmed`. Diagnostics e and f return `bug-confirmed` only when the
  data matches the failure pattern predicted from the RTL.
* `h_baseline` is a gate: when it does not report a healthy baseline,
  `run_all.sh` adds `"baseline_ok":false` to the details of every later JSON
  line and downgrades its summary row to `inconclusive*` (the raw verdict is
  kept in the JSON and shown in the row).

## DMA doorbell and the DDR mapping type

Before every DMA LENGTH write (the doorbell) the program executes `dsb sy`,
writes 0 to the L2C-310 Cache Sync register, polls it until it reads 0
(bounded) and executes `dsb sy` again. This matters if the reserved DDR is
mapped by `/dev/mem` as Normal non-cacheable memory, whose writes may wait in
the L2C-310 store buffer; it is unnecessary (but harmless) if the mapping is
Device/Strongly-ordered. Each PL diagnostic records which case applies in
`details.ddr_mapping_probe`: a child process performs one unaligned 32-bit
load from the TX mapping; on Device/Strongly-ordered memory that takes an
alignment fault (SIGBUS, or a kernel fix-up counted in `/proc/cpu/alignment`),
on Normal memory it does not.

ARM builds use `-mcpu=cortex-a9 -mfpu=neon -mfloat-abi=hard` (the Vitis
wrapper compiler defaults to armv5t); the source refuses to build for an
older ARM architecture.

## Corrections to the brief (from the V9 hardware handoff and the RTL)

1. **The V9 hardware is not the one in `automation/BD_SIMD_16_CB_16_AW_16.tcl`.**
   `design_1.hwh` inside `petalinux/hw/ZYNQ_HDC_HW_ACCL_V9.xsa` (whose bitstream
   is byte-identical to the one in `BOOT.BIN`) has:
   * both AXI-Stream FIFOs **1024 x 64 B = 64 KiB** deep (the TCL has 512 = 32 KiB);
   * **IRQ_F2P = {s2mm_introut, mm2s_introut} of the AXI DMA**; `busy_hdc_o`,
     `load_store_busy_o` and `done_hdc_o` are not connected to anything
     readable. The device tree declares the same two interrupts for the DMA
     node, so the kernel `xilinx_dma` driver (if bound) owns them: user space
     must not enable DMA interrupts (its handler would acknowledge IOC first).
     `lib/` writes `ENABLE_ALL_IRQ` but then `RUN_DMA` (0x1) overwrites DMACR,
     so in practice the interrupts are off there too.
   * both DMA masters reach the reserved buffers through HP2
     (`0x30000000-0x3FFFFFFF`); the buffer length register is 16 bits
     (`c_sg_length_width = 16`), so one transfer is at most 65535 B.
2. **(f) cannot happen as formulated on V9.** One HVMEMSTR moves at most 65472 B
   (RSIZE and the S2MM length are 16-bit), which fits the 64 KiB FIFO, so the
   driver order (store first, S2MM armed afterwards) does not overflow it. The
   *mechanism* is real in the RTL (see f below), so the diagnostic checks the
   driver order at 48 KiB and 65472 B and then forces back-pressure with two
   48 KiB stores queued before any S2MM (1536 beats for 1024 slots).
3. **(e) is worse than "first beat misplaced".** See e below: the second load
   is dropped altogether and its data stays in the PS->PL FIFO, which the GPIO
   reset does not clear, so *later* loads (even after a reset) are shifted.
4. **The GPIO reset (rst_ni) resets the FSMs and engines only**: not the AXI
   register file (it is in the `s00_axi_aresetn` domain), not the SPMs, and not
   the two AXI-Stream FIFOs (`peripheral_aresetn`). `lib`'s
   `initialize_hardware()` pulses GPIO channel 2 (`GPIO_DATA_2`, offset 0x08),
   which does not exist in V9 (`C_IS_DUAL=0`): that reset is a no-op;
   `reset_hardware()` uses channel 1 correctly.

## The diagnostics

Run order (`run_all.sh`): a, h, b, c, d, e, f, g. `h` comes right after `a`:
if the baseline fails, the other verdicts are not trustworthy.

### a_clock — PL clock
*Hypothesis:* `lib/inc/config.hpp` assumes 110 MHz, the PS configures FCLK0 =
IO PLL / 11 / 1 = 90.909 MHz (`ps7_init`: `FPGA0_CLK_CTRL & 0x03F03F30 = 0x00100B00`,
IO PLL FDIV = 30 with PS_CLK = 33.333 MHz).
*Method:* read the SLCR clock registers (read-only, no PL access at all),
compute FCLK0; cross-check PS_CLK by comparing the CPU clock computed from
`ARM_PLL_CTRL`/`ARM_CLK_CTRL` with cpufreq; also report the Linux clock
framework value if debugfs is mounted.
*Verdict:* confirmed if FCLK0 = 90.909 MHz (+-0.5%), not reproduced if 110 MHz,
inconclusive otherwise or if the PS_CLK cross-check fails. Impact: any
cycles-to-time conversion with `CLOCK_PERIOD_NS` is 17% short (V9 has no
performance counters, so today only printed timings would be affected).

### b_pi_bundle_clip — bit-group reversal ("pi")
*RTL:* `mappings.vhd` l.179-182 feeds the bundling unit with
`v_in_bundle(1)(32i+2k+1 .. 32i+2k) := hv(32i+31-2k .. 32i+30-2k)`: the 2-bit
groups of every 32-bit word are reversed, bit order inside the group kept, so
operand bit p = HV bit pi(p), **pi(p) = 30-p (p even), 32-p (p odd)**; the
bundling unit increments counter slot 2i+k with operand bit 2i+k of word w
(`bundle_offset`), and `clipping_unit.vhd` maps slot p back to output bit p
without undoing pi. Hence `clip(bundle(0, x), N=1) = pi(x)` word by word.
*Method:* bundle into zeroed counters and clip with N=1 (threshold
`RS2>>1 = 0`), for 10 index-coded vectors (vector t has bit b set iff bit t
of b is 1) and their complements: the outputs spell, for every output bit, the
index of the input bit it copies, so the full 1024-bit mapping is recovered
(and any output bit not driven by exactly one input bit is detected). A random
vector checks the recovered mapping; the counters after the first bundle are
compared with `lib`'s `bundle()` model.
*Verdict:* confirmed if the mapping is exactly pi, not reproduced if identity
(the zeroed counters and the vectors are verified after loading).
*Note:* `lib/src/hdc_class.cpp::bundle()`/`clip()` reproduce pi too (tested in
`test_ref`), so the library's HW-vs-SW comparisons cannot see it. pi is an
involution: a vector that goes through bundle+clip twice comes back in the
original order. Whether this breaks classification depends on whether queries
and prototypes cross bundle+clip the same number of times in a given flow;
that has to be checked against the training/inference code, it is not claimed
here.

### c_sim_rd_eq_rs1 — hvsim with rd == rs1
*RTL:* hvsim writes 4 bytes (`HVSIZE_WRITE = 4`) at RD after reading both
operands; `accl_inference` uses `hvsim(SPM_C, SPM_C, AM + i*128)`, so word 0 of
the query is replaced by the distance and every following class is compared
with a corrupted query.
*Method:* control with RD in another SPM (distance and untouched query), then
rd == rs1, read the query row back, then the next class on the corrupted query.
*Verdict:* confirmed if word 0 == distance and words 1..31 intact. This is the
documented hardware behaviour, so the "bug" is the driver's use of it: the
model gives *confirmed* for an ideal accelerator too.
*Related RTL observation (not tested):* the distance is driven on lane 0 only
while the word enable follows `RD[5:2]`, so an RD that is not 64-byte aligned
stores 0 instead of the distance (same for hvsearch).

### d_search_state — hvsearch without a reset in between
*RTL:* `search_unit.vhd` keeps `temp_best_class_sim/index` and `exec_ctrl.vhd`
keeps `class_index_r`; both are cleared only by `rst_ni`, not at instruction
start.
*Method:* AM of 26 random classes; controls with a reset before each search;
then (d1) exact match of class k1 then exact match of k2 without reset —
expected-if-bug: the second returns k1 (best distance 0 cannot be beaten,
`>` is strict); (d2) far query then exact match of k2 — expected-if-bug: an
index offset by the class count of the first search. Results go to different
rows of SPM_C so nothing is read (and no reset happens) between the searches.

### e_memld_prefill — two HVMEMLD without a reset in between
*RTL (`HDC_Scratchpad_Memory_Interface.vhd` l.277-308, 369-376, 450-470):*
a load normally ends on TLAST (the MM2S always sends it): that branch clears
`DMA_writing` but leaves `DMA_w_counter = size` and `DMA_addr_w_int = start +
size`; `DMA_SPM_sel_w_int` is never cleared (l.282 is commented out). The next
start does not clear the counter. Consequently:
1. in the start cycle `DMA_writing_int` is already 1 (combinational) while the
   select is still the previous SPM: with data already waiting in the FIFO
   (driver order: MM2S completed before HVMEMLD) beat 0 is written to the
   **previous SPM at the previous end address** (for A then B of 128 B:
   SPM_A row 2);
2. one cycle later `counter (128) >= size (128)` ends the load: **nothing is
   written to SPM_B** and the remaining beats stay in the PS->PL FIFO — where
   the next load, even after a GPIO reset, will find them first.
*Method:* e1 = driver order for both loads; e2 = second HVMEMLD issued before
its MM2S (FIFO empty in the start cycle), which separates mechanism 1 (needs a
pre-filled FIFO) from mechanism 2 (does not). After the two loads a probe load
into a scratch area catches whatever is left in the FIFO.
*Predicted (RTL model):* e1: SPM_B untouched, B[0] in SPM_A row 2, B[1] left
in the FIFO; e2: SPM_B untouched, SPM_A row 2 untouched, B[0..1] left.
*Verdict:* not reproduced if both variants are fully correct; confirmed if
every variant is either fully correct or exactly its predicted failure (and
at least one fails); any other wrong pattern is inconclusive.
The driver itself is safe because it resets after every load and the first
load after a reset starts with the select cleared.

### f_memstr_backpressure — HVMEMSTR under back-pressure
*RTL (l.234-269, 407-439):* the RAM read address is advanced once when the
transfer starts (`DMA_data_valid` path) and then on every handshake, so it
runs one row ahead of `m_axis_tdata`; the RAM output register follows the
address every cycle. While `m_axis_tready` is low the address is held at row
k+1, so after one cycle `tdata` changes from row k to row k+1 with `tvalid`
high: AXI-Stream data is not held, row k is lost. With isolated stalls row k
is replaced by k+1 and k+1 appears twice; with continuous one-slot stalls the
whole tail is shifted by one row.
*Method:* SPM_A and SPM_B filled with self-describing row tags (1023 rows),
verified with back-pressure-free stores (C1); driver-order single stores of
48 KiB (C2) and 65472 B (C3); stress: two 48 KiB stores queued before any S2MM
(with a reset pulse between the two HVMEMSTR, so only back-pressure differs
from C2). *Verdict:* confirmed only if every wrong beat is a well-formed tag
of the same SPM carrying a later row (the signature of the address running
ahead; the one beat past the 1023 tagged rows at the tail of C3 is allowed);
other corruption is inconclusive.
The analysis decodes every beat and reports mismatches, first wrong beat and a
histogram of row deltas; the first wrong beat of packet 2 estimates the FIFO
capacity (768 + first mismatch).
*Predicted (RTL model):* C2/C3 clean, packet 2 wrong from beat 256 with delta
+1. With the 512-deep FIFO of the TCL, C2 would already be corrupted (covered
in `test_sim`).

### g_back_to_back — hvbundle immediately followed by hvbind
*RTL:* `pipeline_ctrl.vhd` sets a functional-unit enable only when the FSM is
in `hdc_init` in the cycle of the one-cycle INSTR pulse (instruction dropped
otherwise), and `exec_ctrl.vhd` re-samples `hdc_rs1/rs2/rd_to_sc` from the live
AXI registers every cycle of `hdc_exec`, so writing the next instruction's
RD/RS1/RS2 redirects the one that is running. Software cannot wait for
completion (done/busy not readable).
*Method:* g0 control (settle in between), g1 driver style (bundle, INTERRUPT
2/1, then bind), g2 bare writes, g3 bare with a 256-row bundle (HVSIZE = 1024)
that certainly overlaps. HVSIZE = 1024 is validated neither by h nor by g0, so
a second control at 1024 B runs first and g3 counts only if it passes
(`details.g3_counted`). Checks: bind result present, bundle counters correct
(either bit mapping accepted, b owns that question), SPM_C (the bind's
destination SPM) not overwritten. The AXI-Lite write time is measured to
interpret g1/g2 (a 32-row bundle takes ~40 cycles = 0.44 us).

### h_baseline — safe usage works
Load/store round trips in all four SPMs (first, second and last row, and a
4 KiB transfer), bind, hvsim (aligned RD) and hvsearch (query = class k with
100 flipped bits) with a reset around every transfer and before each
instruction. All must match the host reference. "bug-not-reproduced" means
the board, the image and the DMA path are healthy.

## Stream hygiene

Because the GPIO reset does not empty the AXI-Stream FIFOs, a diagnostic that
leaves beats behind (e does, by design) would poison every later load or
store. Each prologue/epilogue therefore:
* drains the PL->PS FIFO with S2MM transfers until one times out (empty);
* resynchronises the PS->PL FIFO: pushes a 64-byte random marker and repeats
  "reset, HVMEMLD of up to 1023 beats into the last row of SPM_D, reset,
  store that row" until the row equals the marker (each iteration consumes one
  stale packet up to its TLAST; a marker swallowed by a TLAST-less leftover is
  detected and replaced). This scribbles over SPM_D, which every diagnostic
  reloads afterwards.

The counts of flushed packets are in `details.prologue` / `details.epilogue`.

## Behavioural model and tests

`src/common/sim.cpp` models the V9 system: register file, GPIO reset domain,
AXI DMA in direct mode, two 1024-beat FIFOs, the HVMEMLD/HVMEMSTR engines
cycle by cycle as written in the RTL, and functional compute units with busy
windows. `SIM_RTL` includes the behaviours above; `SIM_IDEAL` removes them.
`test_sim` asserts the verdict of every diagnostic in both modes (RTL: a..g
confirmed, h healthy; ideal: only c confirmed) and key predicted details (e.g.
f's first wrong beat = 256, e's leftovers). With fault injection
(`--sim-fault=drop:N`: every Nth MM2S beat dropped; `--sim-fault=zero-s2mm`)
h must flag the broken baseline and b, d, e, f, g must not confirm; c may
legitimately confirm when its own verified inputs survived, which is why
`run_all_selftest.sh` checks the end-to-end property instead: under both
faults no summary row of b..g says `bug-confirmed`. The model is a test fixture, not
evidence about the hardware: only the board results are.

Unit tests (`test_ref`): pi formula against mappings.vhd, involution,
`bundle_ref`/`clip_ref` against a transcription of `lib`'s `bundle()`/`clip()`,
permutation recovery, tags, JSON, DMASR decoding, the SLCR allow-list.

## Other observations from the code (not diagnosed)

* `lib/example/HDC_Search_Test.cpp` stores 64 bytes (`sizeof(uint32_t)*SIMD`)
  into a 4-byte `int` (stack overflow).
* `config.hpp` maps `HDC_MAP_SIZE = 1 MiB` at `0x40000000`, but the segment is
  4 KiB and the register file 128 bytes (C_S00_AXI_ADDR_WIDTH = 7, aliased).
* `lib`'s DMA waits (`dma_*_sync`) have no timeout: a lost transfer hangs the
  program.
