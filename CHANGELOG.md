<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2025-2026 Rocco Martino -->
# Changelog

## 2.0.0 (December 2026)

The second version of the accelerator: the RTL, the software and the verification are new. The
first version is deprecated and stays at the tag `v1.0.0`; `docs/migrating-from-v1.md` lists the
differences and `docs/report/REPORT-v2.html` explains each one with its test.

**Hardware (`rtl/`)**
- Restructured VHDL-2008 RTL, one entity per file; the defects of v1 fixed (counter order of
  BUNDLE/CLIP, SIM overwriting the query, lost and replayed instructions, partial rows, CLIP
  threshold, overflow detection, operand checks).
- Register map generated from one file (`rtl/regmap.yaml`) into VHDL, C++, Python and
  `docs/register-map.md`: `ID`, `VERSION`, `CONFIG`, `STATUS`, `CONTROL`, `EXC_CODE`, `EXC_INFO`,
  `SEARCH_DIST`, `SEARCH_IDX`; v1 offsets unchanged.
- One clock; timing met at 100 MHz on the Zybo Z7-20 for SIMD 4, 8 and 16; level interrupt
  `irq_o`; the GPIO reset covers the core and both AXI-Stream FIFOs.

**FPGA flow (`fpga/zybo-z7-20/`, `ip/`)**
- Scripted Vivado 2022.1 flow: IP packaging from the sources, block design, timing gate,
  bitstream, XSA, checks against the deployed V9 hardware, boot files.

**Software (`sw/`)**
- C++17 library: driver `hdc::Accelerator`, ISA checks identical to the Python reference,
  encoder and single-pass classifier with interchangeable software and accelerator backends
  (identical results), model files, dataset loader, simulated accelerator for tests.
- Programs `hdc-info`, `hdc-selftest`, `hdc-train`, `hdc-predict`, `hdc-bench` (`--sim` or
  `--hw`), example `examples/quickstart.cpp`, cross-compilation for the board.

**Reference model and data**
- `python/hdcref`: executable reference model, golden vectors shared by Python, C++ and RTL.
- `datasets/prepare.py` and the Iris example.

**Verification**
- cocotb/GHDL suites on SIMD {4, 8, 16, 32} x COUNTER_BITS {4, 8, 16, 32} x ADDR_WIDTH {16, 20},
  xsim and post-synthesis netlist replay; JTAG test bench; under Linux on the Zybo:
  `hdc-selftest` 17 879 cases without failures and Iris 90.0 %, bit for bit as `hdcref`.

**Removed**
- The v1 RTL `hdl/`, the packaged v1 IP `ip/HDC_ACCL_IP/`, the v1 library `lib/`, `tb/`,
  `automation/`, the v1 board diagnostics and the lockstep benches (all at the tag `v1.0.0`).

**Release files**
- `hdc-accel-2.0.0-zybo-z7-20-sd-card.zip`, `hdc-accel-2.0.0-zybo-z7-20-bitstreams.zip`,
  `hdc-accel-2.0.0-sw-armhf.tar.gz` and the source archives (without testbenches and test
  suites); start from `docs/getting-started.md`.

## 1.0.0 (January 2026)

The version that accompanies the publication cited in the README (tag `v1.0.0`).
