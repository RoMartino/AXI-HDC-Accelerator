<!--
SPDX-License-Identifier: Apache-2.0
Copyright (c) 2025-2026 Rocco Martino
-->
# Hardware build (Zybo Z7-20)

This page explains how to rebuild the FPGA design of the accelerator from the
sources with a scripted Vivado flow, how to check the result against the
deployed **V9** hardware, and how to produce the boot files for the board.

The flow lives in `fpga/zybo-z7-20/` (block design, Vivado scripts, checks),
`ip/package_ip.tcl` (IP packaging) and `scripts/release/` (boot files).
Everything it generates goes under `build/`, which is not tracked by git.

## Prerequisites

| What | Version / location | Notes |
|---|---|---|
| Vivado | **2022.1** exactly | Default `~/Programmi/Xilinx/Vivado/2022.1`; set `VIVADO_ROOT=` (or `VIVADO_SETTINGS=` to the `settings64.sh`) on the `make` command line otherwise. The scripts stop with an error on any other version. |
| Digilent board files | `zybo-z7-20`, file version **1.2** | Board part `digilentinc.com:zybo-z7-20:part0:1.2`, installed under `<Vivado>/data/boards/board_files/zybo-z7-20/` (from [digilent/vivado-boards](https://github.com/Digilent/vivado-boards)). |
| bootgen | from Vivado 2022.1 | Only for `make boot` / `make_bootbin.sh`; found in `PATH` or through `settings64.sh`. |
| Python | ≥ 3.8 | Standard library only; `pytest` to run the tests. |
| Host | Linux, ~4 GB of RAM and ~250 MB of disk per configuration | Each step runs one Vivado process at a time (see *Build time*). |

No license is needed: the xc7z020 is covered by the free Vivado edition.

## Quick start

```sh
# Rebuild the V9 hardware from the legacy RTL (hdl/) and check it against V9:
make -C fpga/zybo-z7-20 all SIMD=16 RTL=hdl

# Only the bitstream:
make -C fpga/zybo-z7-20 bitstream SIMD=16 RTL=hdl
```

`all` runs, in order: IP packaging, project, synthesis, implementation,
bitstream, hardware export (XSA), reports, the checks against V9 and the boot
files.  Every step is a separate `vivado -mode batch` run with its own log;
`make` reruns only what is out of date (stamp files in the output directory).

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `RTL` | `hdl` | RTL tree to package: `hdl` (legacy, V9) or `rtl` (v2, top `rtl/hdc_accel_top.vhd`). |
| `SIMD`, `CB`, `AW` | `16`, `16`, `16` | Accelerator generics `SIMD`, `COUNTER_BITS`, `ADDR_WIDTH`. The streams, FIFOs and DMA are `SIMD × 32` bits wide. |
| `PROFILE` | `v9` if `RTL=hdl`, else `v2` | Platform settings, `fpga/zybo-z7-20/configs/<PROFILE>.tcl`. |
| `CONFIG` | `<RTL>-simd<SIMD>-cb<CB>-aw<AW>` | Name of the output directory `build/fpga/<CONFIG>/`. |
| `THREADS` | `4` | `general.maxThreads` of the Vivado processes. |
| `IMPL_STRATEGY` | `default` | Strategy of `impl_1` (`default` = Vivado Implementation Defaults; any Vivado strategy name without spaces, e.g. `Performance_Explore`). |
| `V9_XSA`, `V9_BOOTBIN` | `petalinux/hw/ZYNQ_HDC_HW_ACCL_V9.xsa`, `petalinux/boot/BOOT.BIN` | Reference V9 artefacts for the checks and the boot files (attached to the v2.0.0 release once `petalinux/` leaves the tree). |

Profile keys, overridable as `KEY=VALUE` on the `make` command line:

| Key | `v9` | `v2` | Meaning |
|---|---|---|---|
| `SPM_NUM` | 4 | 4 | Scratchpad banks. |
| `PERF` | `false` | `true` | Generic `PERFORMANCE_COUNTER`. |
| `DMA_LEN_WIDTH` | 16 | 23 | AXI DMA buffer length register (`c_sg_length_width`): 64 KiB − 1 or 8 MiB − 1 bytes per transfer. |
| `ACCEL_IRQ` | `none` | `irq_o` | Accelerator output wired to `IRQ_F2P[2]` (`none`: only the two DMA interrupts, as V9). |
| `FIFO_DEPTH` | 1024 | 1024 | Depth of the two AXI-Stream FIFOs. |
| `DMA_BURST` | 32 | 32 | DMA MM2S/S2MM burst length. |
| `FCLK0_MHZ` | `v9` | `v9` | `v9` keeps the V9 PS7 clock request (FCLK0 = 90.909 MHz). Any other value changes the PS7 and is for timing exploration only: the V9 FSBL programs 90.909 MHz at boot anyway. |
| `IP_VLNV` | `user.org:user:HDC_HW_Accelerator_v1_0_wrapper:1.0` | `RoMartino:hdc:hdc_accel:2.0` | VLNV given to the packaged IP. |
| `STREAM_RESET` | `system` | `gpio` | What AXI GPIO bit 0 resets; see *Stream reset* below. |

The `v2` values of `ACCEL_IRQ` and `IP_VLNV` must match the v2 top level
(`rtl/hdc_accel_top.vhd`); they are not used before that RTL exists.

## Targets

| Target | Output (in `build/fpga/<CONFIG>/` unless noted) |
|---|---|
| `ip` | `build/ip/<RTL>/component.xml`: the IP, packaged from the sources (see below). |
| `project` | `vivado/hdc_zybo.xpr` with the block design `design_1`, its wrapper and the constraints; `bd/design_1.tcl` (the block design as written back by Vivado, for review); `config.txt`. |
| `synth` | Synthesis run `synth_1`. |
| `impl` | Implementation run `impl_1` up to `route_design`. |
| `bitstream` | `hdc_zybo.bit`. |
| `xsa` | `hdc_zybo.xsa` (fixed platform, bitstream included). |
| `reports` | `reports/`: `utilization.rpt`, `utilization_hier.rpt`, `utilization_synth.rpt`, `timing_summary.rpt`, `power.rpt` (information only), `drc.rpt`, `methodology.rpt`, `clock_utilization.rpt`, `critical_warnings.txt` (all critical warnings of the logs) and `summary.tsv` (LUT, FF, BRAM, DSP, WNS/TNS/WHS/THS, DRC counts). |
| `check` | `check-ps7`, `check-timing` and (profile `v9`) `compare-v9`; see below. |
| `boot` | `boot/BOOT.BIN` and `boot/hdc_zybo.bit.bin`; see *Boot files*. |
| `all` | All of the above. |
| `ps7-tcl` | Regenerates `fpga/zybo-z7-20/ps7_v9.tcl` from the V9 export. |
| `test` | Unit tests of the Python tools (`pytest`). |
| `clean` | Removes `build/fpga/<CONFIG>/`. |

Logs: `logs/<step>.log` (one per `make` step) and `logs/synth_1.log`,
`logs/impl_1*.log` (copies of the Vivado run logs). `times.tsv` records the
wall-clock time of every step.

## What the flow builds

`fpga/zybo-z7-20/bd.tcl` creates the block design of the deployed V9 hardware
(from `design_1.hwh` of the V9 export, not from the older `automation/` scripts,
which use a SmartConnect and route the accelerator busy signals to the
interrupts):

```
PS7 M_AXI_GP0 ─ ps7_0_axi_periph ─ M00 ─ axi_gpio_0 ............ 0x41200000 / 64 KiB
                                 ├ M01 ─ accelerator S00_AXI ... 0x40000000 / 4 KiB
                                 └ M02 ─ axi_dma_0 S_AXI_LITE .. 0x40400000 / 64 KiB
axi_dma_0 MM2S ─ AXI_STREAM_PS_TO_PL (FIFO) ─ accelerator S_AXIS
accelerator M_AXIS ─ AXI_STREAM_PL_TO_PS (FIFO) ─ axi_dma_0 S2MM
axi_dma_0 M_AXI_MM2S/S2MM ─ axi_mem_intercon ─ S_AXI_HP0 0x00000000, HP1 0x10000000,
                                               HP3 0x20000000, HP2 0x30000000 (256 MiB each)
IRQ_F2P[0] = mm2s_introut, IRQ_F2P[1] = s2mm_introut, IRQ_F2P[2] = ACCEL_IRQ (v2 only)
axi_gpio_0 gpio_io_o[0] ─ accelerator rst_ni, external port rst_status_0 (LED LD0)
                          (STREAM_RESET=gpio: also both FIFOs, see below)
one clock (FCLK_CLK0, 90.909 MHz), one reset block (rst_ps7_0_50M)
```

The DMA works in direct register mode (no scatter-gather); the user-space
driver reaches the reserved memory at `0x30000000` (128 MiB, no-map in the V9
device tree) through HP2.

**PS7.** `ps7_v9.tcl` is generated by `check_ps7.py extract` (`make ps7-tcl`)
from the V9 `design_1.hwh`: it sets every `PCW_*` parameter whose V9 value
differs from the default of a new `processing_system7:5.5` cell in Vivado 2022.1,
except the ten read-only ones that Vivado derives from the connected nets
(AXI port clock frequencies, number of fabric interrupts). With the clocks and
interrupts connected as in V9, all 876 `PCW_*` parameters come out identical
(`check-ps7`).

**IP packaging.** `ip/package_ip.tcl RTL=hdl|rtl OUT=<dir>` packages the IP
from the RTL tree: `component.xml` points to the files in `hdl/` (or `rtl/`)
through relative paths, there are no copies (Vivado copies the sources into
`<OUT>/src` even with `-import_files false`; the script points the file entries
back to the tree and removes the copies, hence the expected warning
`IP_Flow 19-5905`). Files are VHDL-2008 except, for `hdl/`, the top wrapper,
which V9 packaged as VHDL-93. The interfaces carry the V9 names `S00_AXI`,
`S_AXIS`, `M_AXIS`, all associated with the clock `s00_axi_aclk`; `clk_i` and
`rst_ni` stay plain ports, as in V9. `SIMD` is restricted to 1, 2, 4, 8, 16,
32 and `COUNTER_BITS` to 4, 8, 16, 32.

**Stream reset (`STREAM_RESET`).** AXI GPIO bit 0 (`0x41200000`, output,
default 1) is the software reset of the accelerator.

- `system` (profile `v9`, as V9): the two AXI-Stream FIFOs, the AXI-Lite slave
  of the accelerator and the DMA follow the system reset `peripheral_aresetn`
  only; GPIO bit 0 drives the accelerator core reset `rst_ni` directly (its
  reset value is 1, so the system reset reaches the accelerator only through
  `s00_axi_aresetn`).
- `gpio` (profile `v2`): a 1-bit AND (`util_vector_logic` cell
  `stream_rst_and`) of GPIO bit 0 and `peripheral_aresetn` drives the reset of
  **both FIFOs and of the accelerator core** (`rst_ni`; for an IP without
  `rst_ni`, its single reset `s00_axi_aresetn`). Writing 0 then 1 to bit 0
  therefore drops any stale stream data left by an aborted transfer, in the
  FIFOs and inside the accelerator, and the system reset now resets the
  accelerator too. The DMA is not affected: the driver resets it through its
  own control register (`DMACR.Reset`) before or together with the stream path,
  so that no channel is left waiting for data. The FIFOs (XPM, common clock;
  PG085) need the reset low for a few cycles and keep `s_axis_tready` low for
  a few cycles after it rises, so the driver should hold bit 0 low across at
  least one read-back of the GPIO register (tens of FCLK0 cycles) and restart
  the DMA only afterwards.

Only `gpio` changes the topology: one extra cell and the FIFO and accelerator
reset nets (`compare-v9` would list exactly these; it is run for profile `v9`
only). Built with the legacy IP (`STREAM_RESET=gpio`, otherwise profile `v9`):
PS7 and `ps7_init` identical to V9, 28 248 LUT, 26 043 FF, WNS +0.016 ns,
WHS +0.055 ns.

**Constraints.** `constraints/zybo-z7-20.xdc` places `rst_status_0` on LED LD0
(M14, LVCMOS33). The PS7 IP constrains DDR and MIO and creates the FCLK_CLK0
clock (period 11.000 ns) from the PS7 configuration.

**Synthesis mode.** The block design is synthesised globally
(`synth_checkpoint_mode None`) instead of one out-of-context run per IP: a
single synthesis process, which keeps a build within one Vivado job.

**Implementation.** Vivado Implementation Defaults plus post-route
`phys_opt_design`. Without the post-route step the legacy RTL misses
90.909 MHz by 0.120 ns on 3 endpoints (paths from the `HVSIZE` register to the
scratchpad BRAM enables, 14 logic levels); this is a property of the legacy
RTL (no timing work is in scope) and of placement, not of the platform.

## Checking a build against V9

```sh
make -C fpga/zybo-z7-20 check SIMD=16 RTL=hdl
```

1. **`check-ps7`**: `check_ps7.py compare <V9.xsa> <build.xsa>` compares all
   876 `PCW_*` parameters of the PS7 and, byte for byte, the generated PS
   initialisation files (`ps7_init.c/.h/.tcl`, `ps7_init_gpl.c/.h`) of the two
   exports (exit status 1 on any difference; output in `reports/check_ps7.txt`). With an accelerator interrupt on `IRQ_F2P[2]`
   (`ACCEL_IRQ` ≠ `none`), `PCW_NUM_F2P_INTR_INPUTS` becomes 3: the target
   passes `--ignore PCW_NUM_F2P_INTR_INPUTS` and lists it as *ignored*. It only
   sizes the `IRQ_F2P` port; it does not enter `ps7_init` or the FSBL.
2. **`check-timing`**: WNS ≥ 0 and WHS ≥ 0 at FCLK0 = 90.909 MHz
   (`reports/summary.tsv`).
3. **`compare-v9`** (profile `v9`): `compare_hwh.py <V9.xsa> <build.xsa>`
   compares, between the two hardware handoffs, the IP cells and their VLNV,
   all IP parameters (PS7 `PCW_*` excluded, `Component_Name` ignored), port
   and bus-interface connectivity, the address map and the used resources that
   Vivado records in `sysdef.xml` (LUT, FF, BRAM, DSP; tolerance ±5 %).
   A port missing on one side and unconnected on the other counts as equal.
   Output in `reports/compare_v9.txt`.

Expected, documented differences of the rebuild (listed as *ignored* or not
reported):

- `axi_mem_intercon` M02/M03 and PS7 `S_AXI_HP2/HP3` ID ports: the rebuilt
  interconnect boundary has 1-bit ID ports on M02/M03 wired to the HP2/HP3 ID
  inputs, V9 has none. Inside the interconnect the four master couplers are
  identical (512→64 bit width converter followed by an AXI4→AXI3 protocol
  converter with `ID_WIDTH` 0), so the ports carry nothing; the order in which
  V9 was assembled interactively is not reproducible from a script.
  `compare-v9` passes these 16 port entries with `--ignore-port`.
- The legacy wrapper in `hdl/` has the outputs `done_hdc_o` and `busy_hdc_o`,
  which the IP used for V9 did not have. They stay unconnected, as do
  `load_store_busy_o` (V9 too).
- `rst_status_0` is placed on LED LD0. V9 left it unconstrained (DRC
  `NSTD-1`/`UCIO-1` would stop `write_bitstream`, and an unplaced output may
  drive any free pin).

The bitstream is not expected to be bit-identical to V9 (different RTL
snapshot, synthesis mode and placement seed). The reference numbers of V9 are
those of its `sysdef.xml`: 29 082 LUT, 26 676 FF, 111 BRAM tiles, 0 DSP.

## Boot files

```sh
make -C fpga/zybo-z7-20 boot SIMD=16 RTL=hdl
# or directly:
scripts/release/make_bootbin.sh --bit build/fpga/hdl-simd16-cb16-aw16/hdc_zybo.bit \
    --out build/fpga/hdl-simd16-cb16-aw16/boot [--ref petalinux/boot/BOOT.BIN]
```

- `boot/BOOT.BIN`: the V9 `BOOT.BIN` (FSBL, U-Boot, device tree) with only the
  bitstream partition replaced. `bootgen -split` in 2022.1 splits partitions
  only while it builds an image from a BIF, so `scripts/release/bootbin.py`
  reads the header tables of the existing image, writes each partition under
  its original name (FSBL and U-Boot re-wrapped as one-segment ELF files with
  their load and entry addresses, device tree trimmed to its FDT size) and a
  BIF; `make_bootbin.sh` puts the new `.bit` in place of `system.bit`, runs
  `bootgen` and verifies with `bootbin.py compare` that every other partition
  (data, load/execution address, attributes, name) is unchanged and that the
  bitstream partition equals the `.bit.bin` below. Rebuilding with the V9
  bitstream gives a file byte-identical to the V9 `BOOT.BIN` (unit test).
- `boot/hdc_zybo.bit.bin`: the bitstream for run-time loading on the board
  (`fpgautil -b hdc_zybo.bit.bin`), produced by
  `bootgen -arch zynq -process_bitstream bin`; it is the same byte-swapped
  form stored in `BOOT.BIN`.
- `boot/SHA256SUMS`, `boot/parts/` (partitions and BIF), `boot/bitbin/`.

The device tree inside the V9 image describes the DMA with
`xlnx,sg-length-width = <16>`; with `DMA_LEN_WIDTH=23` (profile `v2`) the
kernel DMA driver still limits itself to 16 bits, while the v2 user-space
driver programs the DMA registers directly, splits transfers and validates
their length.

## Regenerating `ps7_v9.tcl`

```sh
make -C fpga/zybo-z7-20 ps7-tcl
```

A short Vivado run dumps the defaults of a fresh PS7 cell to
`build/fpga/ps7/ps7_defaults.tsv`, then `check_ps7.py extract` writes the file.
The tests check that every value in the committed `ps7_v9.tcl` equals the V9
export.

## Tests

```sh
make -C fpga/zybo-z7-20 test        # python3 -m pytest fpga/zybo-z7-20/tests scripts/release/tests
```

- `test_check_ps7.py`: V9 against itself (0 differences), doctored copies
  (changed and missing parameter, changed `ps7_init.tcl` reported, `--ignore`),
  and `ps7_v9.tcl` against the V9 export.
- `test_compare_hwh.py`: V9 against itself, doctored parameter, address, VLNV,
  connection and utilization (±5 %).
- `test_package_ip.py` (after `make ip`): VLNV, file references into the tree,
  VHDL standards, no test-bench files, interfaces, parameter restrictions.
- `test_bootbin.py`: partition table of the V9 image; `make_bootbin.sh` round
  trip (byte-identical `BOOT.BIN`) and replacement of the bitstream only.

## Results of the V9 rebuild

`make -C fpga/zybo-z7-20 all SIMD=16 RTL=hdl` (configuration
`hdl-simd16-cb16-aw16`, profile `v9`), 25 November 2026:

| | V9 export (`sysdef.xml`) | Rebuild (`sysdef.xml`) | Difference |
|---|---|---|---|
| LUT | 29 082 | 28 251 | −2.9 % |
| FF | 26 676 | 26 049 | −2.4 % |
| BRAM tiles | 111 | 111 (111.5 in `utilization.rpt`) | 0 % |
| DSP | 0 | 0 | — |

- Timing at FCLK0 = 90.909 MHz (11.000 ns): WNS +0.066 ns, TNS 0, WHS
  +0.023 ns, THS 0 (after post-route `phys_opt_design`; −0.120 ns without it).
- `check-ps7`: 876 `PCW_*` parameters, 0 differences; `ps7_init` files
  byte-identical to V9.
- `compare-v9`: cells, 1 892 parameters, port and bus connectivity and address
  map equivalent (16 documented ID ports ignored); utilization within ±5 %.
- DRC: 0 errors, 0 critical warnings; 71 warnings, 18 advisories (see below).
  Critical warnings of the whole flow: only `PSU-1`…`PSU-4`.
- Power (`report_power`, default activity, information only): 1.79 W total
  on chip (1.64 W dynamic, of which 1.42 W in the PS7).
- Rebuilding `BOOT.BIN` with the new bitstream: FSBL, U-Boot and device tree
  partitions identical to V9, bitstream partition equal to `hdc_zybo.bit.bin`.

## Expected warnings

- `PSU-1`…`PSU-4` (critical, block design): negative DQS-to-clock delays of
  the Digilent DDR preset, identical in V9; the V9 FSBL initialises the DDR
  with these values anyway.
- `IP_Flow 19-5905`, `IP_Flow 19-3158` (packaging): files outside the IP
  directory by design; the stream interfaces are associated with
  `s00_axi_aclk` right after inference.
- `BD 41-1306` (GPIO output wired as a single net, as in V9), `BD 41-927`
  (clock properties propagated to the accelerator pin).
- Synthesis warnings come from the Xilinx IP (`axi_dma`, interconnect,
  `xpm_fifo`) and from unused logic of the legacy RTL.
- DRC warnings: `REQP-1839`/`REQP-1840` (40) — BRAM enable/address pins of the
  scratchpad and of the PL→PS FIFO driven by registers of the legacy RTL with
  asynchronous reset (`SPM_Interfance_inst/DMA_*`, `hdcu_read_prev_*`): the
  v2 RTL uses a synchronous reset; `PDCN-1569` (28) and `RTSTAT-10` (1) inside
  the interconnect width converters; `CHECK-3` (report limit). Methodology:
  `LUTAR-1` (28, interconnect FIFOs) and `TIMING-18` (no output delay on the
  LED output `rst_status_0`, intentionally unconstrained in time).

## Build time

Wall-clock times (`times.tsv`) of `hdl-simd16-cb16-aw16` on the development
host (8 cores, 62 GB RAM, `THREADS=4`, other unrelated Vivado sessions
running), peak memory 3.9 GB:

| Step | Time |
|---|---|
| `ip` | 7 s |
| `project` | 26 s |
| `synth` | 182 s |
| `impl` (with post-route phys_opt) | 374 s |
| `bitstream` | 53 s |
| `xsa` | 27 s |
| `reports` | 67 s |
| `make all` total (including checks and boot files) | 12 min 57 s |
