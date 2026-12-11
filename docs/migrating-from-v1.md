<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2025-2026 Rocco Martino -->
# Migrating from v1

Version 1 of the accelerator (tag `v1.0.0`: RTL in `hdl/`, C++ library in `lib/`, V9 bitstream)
is deprecated. Version 2 keeps the same idea, the same AXI interfaces and the same board
platform, but fixes the defects found by the audit and by the tests on the board; the report
`docs/report/REPORT-v2.html` explains every change with its test. This page is the short list for
someone who used v1.

## What stays the same

* Binary hypervectors (BSC): BIND is XOR, BUNDLE adds into counters and CLIP takes the majority,
  PERM rotates whole rows, SIM is the Hamming distance, SEARCH returns the class at minimum
  distance (the first one on ties).
* The block design of the Zybo Z7-20 (PS7 configuration, AXI DMA, AXI GPIO, address map
  `0x40000000` / `0x40400000` / `0x41200000`) and the PetaLinux 2022.1 images in `petalinux/`.
* The offsets of the v1 registers `0x00`-`0x48` and `0x7C` (`HVSIZE`, `RS1`, `RS2`, `RD`, `INSTR`,
  `HVCLASS`, `RSIZE`, `WSIZE`, `SIMD`, `SPM_NUM`, `PERF_*`, `TEST`) and the opcodes.

## What changes in the hardware

| v1 | v2 |
|---|---|
| Counters of BUNDLE in a permuted order that CLIP did not undo (wrong prototypes) | Natural order: CLIP of one BUNDLE gives back the vector |
| No way to know when an instruction ended: fixed waits in software; an instruction written while busy was lost | `STATUS` (busy, done, error, overflow, rejected): the driver polls it; a write while busy sets `rejected` |
| Operand checks computed a code that no register exposed; a failed instruction ran later | `EXC_CODE` and `EXC_INFO` (read them **before** clearing `STATUS.error`); a failed instruction is discarded |
| SIM with `RD = RS1` overwrote word 0 of the query, and the v1 driver read the label from it | `SEARCH` gives index and distance (`SEARCH_IDX`, `SEARCH_DIST`); SIM/SEARCH may write at the base of a source on purpose, the library never does |
| `HVCLASS` in bytes (classes x HVSIZE) | `HVCLASS` is the number of classes |
| Any multiple of 4 bytes as size (wrong results on partial rows) | Sizes and addresses in whole rows (4 x SIMD bytes), checked |
| CLIP threshold truncated to the counter width | `N >= 2^COUNTER_BITS` raises `ILLEGAL_OPERAND` |
| Performance counters of the last instruction only | Cumulative busy cycles per instruction type, cleared by `CONTROL.perf_clear` |
| No identification | `ID` ("HDCA"), `VERSION`, `CONFIG` (SIMD, banks, counter bits, address width) |
| GPIO bit 0 reset the core only; stale data could stay in the stream FIFOs | GPIO bit 0 resets the core and both FIFOs; `CONTROL.soft_reset` resets the core alone |
| Two clocks in the wrapper, 90.909 MHz | One clock; timing met at 100 MHz for SIMD 4, 8 and 16 |
| — | Interrupt output `irq_o` (level, `IRQ_F2P[2]`) |

A v1 driver does not work on v2 hardware (it writes registers v2 reports as errors and relies on
fixed waits); a v2 driver refuses a v1 bitstream (no `ID`).

## What changes in the software

| v1 (`lib/`) | v2 (`sw/`) |
|---|---|
| Configuration at compile time (`config.hpp`: dimension, features, classes, 110 MHz) | Read from the hardware (`CONFIG`) and from the model at run time |
| `HDC` class doing everything, waits with `usleep`, GPIO reset after each transfer | `hdc::Accelerator` (one instruction, STATUS polling, exceptions as `hdc::Error`), `hdc::Classifier` with `RefBackend` (software) or `AccelBackend` (accelerator), identical results |
| `rand()` for the base and level vectors | `Xoshiro128**` with a seed stored in the model, as the Python reference `hdcref` |
| Quantiser with L + 2 thresholds | Uniform quantiser of `hdcref` |
| CSV with a header of names, label in the last column, optional labels from 1 | The CSV of `datasets/prepare.py`: `# features=<n> classes=<k>`, label first, labels from 0, values in [0, 1] |
| `model.txt` dump | `.hdcm` binary model with CRC (`docs/software.md`, *Formats*) |
| DMA buffers at `0x30000000`, unchecked | The same reserved region by default, checked against `/proc/iomem` |
| No automated tests | Unit tests on a simulated accelerator, `hdc-selftest` on the board |

Programs: `hdc-train` and `hdc-predict` replace the training and inference examples of `lib/`;
`hdc-selftest` checks a board; `hdc-info` prints the configuration. See `docs/software.md`.

## Results are different, on purpose

Because the counter order, the quantiser and the generator of the vectors changed, a v2 model
does not reproduce the numbers of v1. The reference is the Python model `hdcref`: on the Iris
example (D = 1024, seed 20261203) the accelerator gives 90.0 %, bit for bit as `hdcref`.
