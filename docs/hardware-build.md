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
| Vivado | **2022.1** exactly | A `vivado` already on `PATH` is used first; otherwise the flow sources the `settings64.sh` of `VIVADO_ROOT` (default `~/Programmi/Xilinx/Vivado/2022.1`); set `VIVADO_ROOT=` or `VIVADO_SETTINGS=` (the `settings64.sh` itself) on the `make` command line to use another installation. The scripts stop with an error on any other version. |
| Digilent board files | `zybo-z7-20`, file version **1.2** | Board part `digilentinc.com:zybo-z7-20:part0:1.2`, installed under `<Vivado>/data/boards/board_files/zybo-z7-20/` (from [digilent/vivado-boards](https://github.com/Digilent/vivado-boards)). |
| bootgen | from Vivado 2022.1 | Only for `make boot` / `make_bootbin.sh`; found in `PATH` or through `settings64.sh`. |
| Python | ≥ 3.8 | Standard library only; `pytest` to run the tests. |
| Host | Linux, about 4 GB of free RAM and 300 MB of disk per configuration | Each step runs one Vivado process at a time (see *Build time*). |

No license is needed: the xc7z020 is covered by the free Vivado edition.

## Quick start

```sh
# Rebuild the V9 hardware from the legacy RTL (hdl/) and check it against V9:
make -C fpga/zybo-z7-20 all SIMD=16 RTL=hdl

# Only the bitstream:
make -C fpga/zybo-z7-20 bitstream SIMD=16 RTL=hdl

# The v2 RTL (rtl/) on the v2 platform, SIMD 8:
make -C fpga/zybo-z7-20 all SIMD=8 RTL=rtl

# Only the block design and its comparison with V9 (about a minute, no synthesis):
make -C fpga/zybo-z7-20 bd-check SIMD=8 RTL=hdl

# build/INDEX.md: commit, timing, resources, power and SHA-256 of every build:
make -C fpga/zybo-z7-20 index
```

`all` runs, in order: IP packaging, project, synthesis, implementation,
reports, the timing gate, bitstream, hardware export (XSA), the checks against
V9 and the boot files.  Every step is a separate `vivado -mode batch` run with its own log;
`make` reruns only what is out of date (stamp files in the output directory).
`make` steps run one after the other: do not use `make -j`.

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `RTL` | `hdl` | RTL tree to package: `hdl` (legacy, V9) or `rtl` (v2, top `rtl/hdc_accel_top.vhd`). |
| `SIMD`, `CB`, `AW` | `16`, `16`, `16` | Accelerator generics `SIMD`, `COUNTER_BITS`, `ADDR_WIDTH`. The streams, FIFOs and DMA are `SIMD × 32` bits wide. |
| `PROFILE` | `v9` if `RTL=hdl`, else `v2` | Platform settings, `fpga/zybo-z7-20/configs/<PROFILE>.tcl`. |
| `CONFIG` | `<RTL>-simd<SIMD>-cb<CB>-aw<AW>`, plus `-<PROFILE>` if the profile is not the default of `RTL` | Name of the output directory `build/fpga/<CONFIG>/`. Overrides of profile keys do not change the name: give such builds their own `CONFIG`. |
| `THREADS` | `4` | `general.maxThreads` of the Vivado processes. |
| `IMPL_STRATEGY` | `default` | Strategy of `impl_1` (`default` = Vivado Implementation Defaults; any Vivado strategy name without spaces, e.g. `Performance_Explore`). |
| `POST_ROUTE_PHYS_OPT` | `1` | `1` runs `phys_opt_design` after `route_design`, `0` skips it. |
| `ALLOW_TIMING_FAILURE` | `0` | `1` lets a design with negative slack through the timing gate (exploration only; never for boot files that will be used): the bitstream, XSA and boot files are then marked by a `TIMING_NOT_MET.txt` next to them, and `make all` builds the boot files and still ends with the failure of the strict gates. |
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
| `FCLK0_MHZ` | `v9` | `v9` | `v9` keeps the V9 PS7 clock request (FCLK0 = 90.909 MHz). An integer number of MHz (`FCLK0_MHZ=100`: the v2 RTL at 100 MHz, see *Results of the v2 RTL at 100 MHz*) changes the PS7 in FCLK0 only (`expected/fclk0_mhz.txt`), constrains the design at that frequency and builds in its own directory, `<CONFIG>-<F>mhz`. The `BOOT.BIN` of such a build still holds the V9 FSBL, which programs 90.909 MHz at boot (the design meets timing there too); the JTAG test bench programs the build's own clock. |
| `IP_VLNV` | `user.org:user:HDC_HW_Accelerator_v1_0_wrapper:1.0` | `RoMartino:hdc:hdc_accel:2.0` | VLNV given to the packaged IP. |
| `STREAM_RESET` | `system` | `gpio` | What AXI GPIO bit 0 resets; see *Stream reset* below. |

`bd.tcl` requires the accelerator IP to have the interfaces `S00_AXI`,
`S_AXIS`, `M_AXIS` and the ports of its RTL tree, and stops otherwise:

- `RTL=hdl` (legacy wrapper): two clock inputs, `clk_i` and `s00_axi_aclk`,
  both on FCLK_CLK0; `s00_axi_aresetn` (registers only) and `rst_ni` (core).
- `RTL=rtl` (v2 top): one clock, `s00_axi_aclk` (an IP with a `clk_i` is an
  error); `s00_axi_aresetn` resets everything, `rst_ni` the core and the stream
  engines (the register file keeps its contents). The interrupt `irq_o` (a
  level, high while `STATUS.done`/`STATUS.error` is set with its enable in
  `CONTROL`) goes to `IRQ_F2P[2]`, that is GIC SPI 63; `busy_o` and
  `load_store_busy_o` stay unconnected, like `done_hdc_o`/`busy_hdc_o` of the
  legacy wrapper in V9.

The `v2` platform can also be built around the legacy RTL, whose spare output
`done_hdc_o` stands in for the interrupt (a check of the platform, not v2
hardware):

```sh
make -C fpga/zybo-z7-20 all RTL=hdl PROFILE=v2 ACCEL_IRQ=done_hdc_o SIMD=16
```

## Targets

| Target | Output (in `build/fpga/<CONFIG>/` unless noted) |
|---|---|
| `ip` | `ip/component.xml`: the IP, packaged from the sources (see below and `ip/README.md`); one repository per configuration. |
| `project` | `vivado/hdc_zybo.xpr` with the block design `design_1`, its wrapper and the constraints; `bd/design_1.tcl` (the block design as written back by Vivado, for review); `config.txt` (resolved configuration), `v9_deltas.txt` (design keys that differ from V9), `provenance.txt` (Vivado version, board part, git commit and whether the tree was modified). |
| `synth` | Synthesis run `synth_1`. |
| `impl` | Implementation run `impl_1`, up to the post-route `phys_opt_design` (or `route_design`). |
| `bitstream` | `hdc_zybo.bit`, only if the timing gate passes (`reports/timing.ok`). |
| `xsa` | `hdc_zybo.xsa` (fixed platform, bitstream included) and `ps7_init.tcl` extracted from it (input of the JTAG test bench, see *Loading a build over JTAG*). |
| `reports` | `reports/`: `utilization.rpt`, `utilization_hier.rpt`, `utilization_synth.rpt`, `timing_summary.rpt`, `top_paths.tsv` and `top_paths.rpt` (the ten worst setup paths, one per endpoint), `power.rpt` (information only), `drc.rpt`, `methodology.rpt`, `clock_utilization.rpt`, `critical_warnings.txt` (all critical warnings of the logs) and `summary.tsv` (LUT, FF, BRAM, DSP, WNS/TNS/WHS/THS/WPWS/TPWS, setup endpoints with less than 1 ns of slack, DRC counts). |
| `check` | `check-ps7`, `check-timing`, `compare-v9` and `check-warnings`, for every profile; see below. |
| `boot` | `boot/BOOT.BIN` and `boot/hdc_zybo.bit.bin`, behind the same timing gate; see *Boot files*. |
| `bd-check` | Project only, `hdc_zybo_presynth.xsa`, PS7 and block-design comparison with V9 (no resources, no timing). |
| `all` | All of the above (without `bd-check`). |
| `index` | `build/INDEX.md`: for every `build/fpga/<CONFIG>/` with an XSA, configuration, commit, timing, resources, power, checks, build time and SHA-256 of the bitstream, XSA, `ps7_init.tcl` and boot files; fails if the bitstream or `ps7_init.tcl` differ from those inside the XSA. |
| `ps7-tcl` | Regenerates `fpga/zybo-z7-20/ps7_v9.tcl` from the V9 export. |
| `test` | Unit tests of the Python tools and of the timing gate (`pytest`). |
| `clean` | Removes `build/fpga/<CONFIG>/`. |

Logs: `logs/<step>.log` (one per `make` step) and `logs/synth_1.log`,
`logs/impl_1*.log` (copies of the Vivado run logs). `times.tsv` records the
wall-clock time of every step.

**What reruns.** A change of the RTL files (content or list), of a profile or
of a design variable repackages the IP and rebuilds everything; a change of
`IMPL_STRATEGY` or `POST_ROUTE_PHYS_OPT` reruns from `impl`; a change of
`tcl/run.tcl` reruns from `synth`. `provenance.txt` is written by the `project`
step: for a release build start from `make clean` on a clean tree.

**Nothing stale.** The `project` and `impl` steps, and a failing timing gate,
remove the bitstream, XSA, `ps7_init.tcl` and boot files of the
configuration, so that no file of an earlier build is left to load on a board.
A design key that differs from V9 without its expected-differences file (see
below) stops the build before synthesis.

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

**IP packaging.** `ip/package_ip.tcl RTL=hdl|rtl VLNV=<v:l:n:v> OUT=<dir>`
packages the IP from the RTL tree: `component.xml` points to the files in `hdl/` (or `rtl/`)
through relative paths, there are no copies (Vivado copies the sources into
`<OUT>/src` even with `-import_files false`; the script points the file entries
back to the tree and removes the copies, hence the expected warning
`IP_Flow 19-5905`). Files are VHDL-2008 except the top: for `hdl/` the wrapper,
which is VHDL-93 as in the packaged copy `ip/HDC_ACCL_IP/component.xml`; for
`rtl/` `hdc_accel_top.vhd`, which uses no VHDL-2008 feature and is packaged as
VHDL-93 because the packager does not fully support a VHDL-2008 top (critical
warning `IP_Flow 19-5655`). The interfaces carry the V9 names `S00_AXI`,
`S_AXIS`, `M_AXIS`, all associated with the clock `s00_axi_aclk`; `clk_i` and
`rst_ni` stay plain ports, as in V9. For `rtl/`, `irq_o` is an interrupt
interface with `SENSITIVITY` `LEVEL_HIGH`, so the hardware handoff records the
line type on `IRQ_F2P` (`LEVEL_HIGH:LEVEL_HIGH:LEVEL_HIGH`; a plain port would
leave it `NULL`). `SIMD` is restricted to 1, 2, 4, 8, 16, 32 and
`COUNTER_BITS` to 4, 8, 16, 32 (`hdl/`) or 4, 8, 16 (`rtl/`, whose
elaboration checks reject 32).

**Stream reset (`STREAM_RESET`).** AXI GPIO bit 0 (`0x41200000`, output,
default 1) is the software reset of the accelerator. In both modes the
AXI-Lite port `s00_axi_aresetn` and the DMA follow the system reset
`peripheral_aresetn`.

- `system` (profile `v9`, as V9): the two AXI-Stream FIFOs follow the system
  reset only; GPIO bit 0 drives the accelerator core reset `rst_ni` directly
  (the reset value of the bit is 1).
- `gpio` (profile `v2`): a 1-bit AND (`util_vector_logic` cell
  `stream_rst_and`) of GPIO bit 0 and `peripheral_aresetn` drives the reset of
  **both FIFOs and of the accelerator core** (`rst_ni`). The intent is that
  writing 0 then 1 to bit 0 drops the stream data left by an aborted transfer,
  and that the system reset reaches the core too. The build flow checks the
  wiring only; the behaviour has to be shown on the board. Software has to
  reset the DMA itself (`DMACR.Reset`), keep bit 0 low for several FCLK0 cycles
  (a read-back of the GPIO register is a simple way) and, following the XPM
  FIFO reset requirements, allow some cycles after the release before
  restarting the DMA.

**Constraints.** `constraints/zybo-z7-20.xdc` places `rst_status_0` on LED LD0
(M14, LVCMOS33). The PS7 IP constrains DDR and MIO and creates the FCLK_CLK0
clock (period 11.000 ns) from the PS7 configuration.

**Synthesis mode.** The block design is synthesised globally
(`synth_checkpoint_mode None`) instead of one out-of-context run per IP: a
single synthesis process, which keeps a build within one Vivado job.

**Implementation.** Vivado Implementation Defaults plus post-route
`phys_opt_design` (`POST_ROUTE_PHYS_OPT=1`). In the first V9 rebuild of
25 November 2026 the routed design missed 90.909 MHz by 0.120 ns on 3
endpoints (paths from the `HVSIZE` register to the scratchpad BRAM enables, 14
logic levels) and the post-route step closed them. The margin of the legacy RTL
is a few tens of picoseconds and depends on placement.

## Checking a build against V9

```sh
make -C fpga/zybo-z7-20 check SIMD=16 RTL=hdl
```

1. **`check-ps7`**: `check_ps7.py compare <V9.xsa> <build.xsa>` compares all
   876 `PCW_*` parameters of the PS7 and, byte for byte, the generated PS
   initialisation files (`ps7_init.c/.h/.tcl`, `ps7_init_gpl.c/.h`) of the two
   exports (output in `reports/check_ps7.txt`). With `ps7init <text>` entries
   in the expected files (only `fclk0_mhz.txt` has them) a file may differ in
   the code lines that hold the text on both sides; comments are then not
   compared, and the differing lines are listed.
2. **`check-timing`**: WNS ≥ 0, WHS ≥ 0 and WPWS ≥ 0 (pulse width) at the
   FCLK0 of the build, 90.909 MHz unless `FCLK0_MHZ` says otherwise
   (`reports/summary.tsv`), whatever `ALLOW_TIMING_FAILURE` says.
3. **`compare-v9`**: `compare_hwh.py <V9.xsa> <build.xsa>` compares, between the
   two hardware handoffs, the IP cells and their VLNV, all IP parameters (PS7
   `PCW_*` excluded, `Component_Name` ignored), port connections (as a set of
   edges), bus interfaces, the address map and the used resources that Vivado
   records in `sysdef.xml` (LUT, FF, BRAM, DSP; tolerance ±5 %). A port that
   exists on one side only and is unconnected counts as equal. Output in
   `reports/compare_v9.txt`.
4. **`check-warnings`**: DRC without errors or critical warnings, and no
   critical warning in the logs of any step other than `PSU-1`…`PSU-4`
   (`KNOWN_CRITICAL_WARNINGS` in the Makefile; see *Expected warnings*). Output
   in `reports/check_warnings.txt`.

**Expected differences.** Both comparisons read
`fpga/zybo-z7-20/expected/v9-rebuild.txt` and one file `expected/<key>.txt`
for every design key whose value differs from `configs/v9.tcl`. A differing key
without a file is an error. Entries either tolerate a difference or require a
change (value of a parameter, new or removed connection; syntax in
`expected_diffs.py`), so that, for instance, a `v2` build fails if the
accelerator interrupt is not on `IRQ_F2P[2]`, if the DMA length register does
not have `DMA_LEN_WIDTH` bits or if a FIFO is not reset by `stream_rst_and`.
Addresses have no tolerated difference.

| File | Differences |
|---|---|
| `v9-rebuild.txt` | The eight PS7 `S_AXI_HP2/HP3` ID pins, wired in the rebuild to 1-bit ID ports of `axi_mem_intercon` M02/M03 and unconnected in V9. The XSA does not show the inside of the interconnect; connecting the interfaces in another order did not remove the difference. |
| `simd.txt` | Stream width of FIFOs, DMA and accelerator (`SIMD × 32` bits); resources not compared. |
| `perf.txt` | `PERFORMANCE_COUNTER`. |
| `dma_len_width.txt` | `c_sg_length_width`. |
| `accel_irq.txt` | Third interrupt: `xlconcat_0`, `IRQ_F2P` width, `PCW_NUM_F2P_INTR_INPUTS` = 3 (it only sizes the port; `ps7_init` is unchanged). |
| `stream_reset.txt` | The cell `stream_rst_and` and the reset connections around it. |
| `ip_vlnv.txt` | VLNV of the accelerator IP. |
| `fclk0_mhz.txt` | FCLK0 other than V9's: the PS7 clock request (`PCW_FPGA0_PERIPHERAL_FREQMHZ` = `FCLK0_MHZ`, required), the divisors Vivado picks, the frequency the AXI ports of the PS7 inherit from `FCLK_CLK0` (required), and in `ps7_init` only the `FPGA0_CLK_CTRL` writes (`0xF8000170`) and the `FPGA0_FREQ` define (`ps7init` entries: every other code line, DDR, MIO and PLLs included, must stay identical to V9). |
| `rtl.txt` | The v2 top: `C_S00_AXI_ADDR_WIDTH` 12 instead of 7 (12-bit decode of the 4 KiB segment V9 already assigns), no `clk_i` connection; resources not compared. |

There are no files for `CB`, `AW`, `SPM_NUM`, `FIFO_DEPTH` and `DMA_BURST`: a
build that changes them stops before synthesis until the file exists. To write one, create it empty, run `make bd-check` with the same
variables and review the differences it lists.

Differences that need no entry: the legacy wrapper in `hdl/` has the outputs
`done_hdc_o` and `busy_hdc_o`, which the V9 IP did not have (unconnected unless
`ACCEL_IRQ` names one), and the v2 top has `busy_o` and `load_store_busy_o`
(unconnected); the type of the interrupt line (`SENSITIVITY`) is a port
attribute, not compared; `rst_status_0` is placed on LED LD0, while V9 left it
unconstrained (a constraint, not part of the hardware handoff).

The bitstream is not expected to be bit-identical to V9. The reference numbers
of V9 are those of its `sysdef.xml`: 29 082 LUT, 26 676 FF, 111 BRAM tiles,
0 DSP.

## Boot files

```sh
make -C fpga/zybo-z7-20 boot SIMD=16 RTL=hdl
# or directly:
scripts/release/make_bootbin.sh --bit build/fpga/hdl-simd16-cb16-aw16/hdc_zybo.bit \
    --out build/fpga/hdl-simd16-cb16-aw16/boot [--ref petalinux/boot/BOOT.BIN]
```

Through `make`, boot files are built only when the timing gate passes (or
marked with `TIMING_NOT_MET.txt` under `ALLOW_TIMING_FAILURE=1`);
`make_bootbin.sh` run directly has no gate and does not check the bitstream.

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
kernel DMA driver would still assume 16 bits; the v2 user-space driver (separate
work package) is meant to program the DMA registers directly and to split and
validate transfers.

## Loading a build over JTAG

The bare-metal test bench `tests/board/jtag/hdcboard.py` programs the PL with
a bitstream and initialises the PS with a `ps7_init.tcl` (xsdb). Its
configuration file (`tests/board/jtag/configs/*.json`) takes either
`"xsa": "build/fpga/<CONFIG>/hdc_zybo.xsa"`, which it unpacks itself, or
`"bitstream": "build/fpga/<CONFIG>/hdc_zybo.bit"` and
`"ps7_init": "build/fpga/<CONFIG>/ps7_init.tcl"`; paths are relative to the
repository root (`--set xsa=...` overrides them on the command line). The
`ps7_init.tcl` of every 90.909 MHz build is byte-identical to that of V9
(`check-ps7`), so FCLK0 is the IO PLL divided by 11 (`FPGA0_CLK_CTRL` =
`0x00100B00`). `make index` lists the SHA-256 of these files and checks that
they are the ones inside the XSA.

A 100 MHz build (`FCLK0_MHZ=100`) differs from V9 only in FCLK0: the
`ps7_init.tcl` that Vivado generates programs IO PLL / 5 / 2
(`0x00200500`, Vivado's pick for 100 MHz). The configurations
`configs/v2-100mhz.json`, `v2-100mhz-simd8.json` and `v2-100mhz-simd4.json`
load the XSA of `rtl-simd<S>-cb16-aw16-100mhz` and set `fclk0.divisor0` = 10,
`fclk0.divisor1` = 1: after `ps7_init` the bench rewrites `FPGA0_CLK_CTRL` to
IO PLL / 10 / 1 = `0x00100A00` (the same 100 MHz; the V9 value with only
DIVISOR0 changed, as in the V9 runs at 100 MHz), records the value it reads
back and checks the measured FCLK0 against `fclk0.expected_hz` = 100 MHz. On
any other configuration `--set fclk0.divisor0=10 --set fclk0.divisor1=1` does
the same. Forcing 10 × 1 in the PS7 itself is not done: it needs
`PCW_OVERRIDE_BASIC_CLOCK`, which also changes DDR controller timings in
`ps7_init` (measured with `make bd-check`). The configurations extend `v2.json`
of the v2 bench configurations (driver `accel_v2`).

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
make -C fpga/zybo-z7-20 test        # pytest -rs on fpga/zybo-z7-20/tests and scripts/release/tests
```

- `test_check_ps7.py`: V9 against itself (0 differences), doctored copies
  (changed and missing parameter, changed or absent `ps7_init` files,
  `--ignore`, expected files), and `ps7_v9.tcl` against the V9 export.
- `test_compare_hwh.py`: V9 against itself, doctored parameter, address, VLNV,
  connection and utilization (±5 %), expected-differences files and required
  changes.
- `test_check_timing.py`, `test_check_warnings.py`, `test_flow.py`: the timing
  and warning gates, alone and through the Makefile (no Vivado needed: a
  stand-in records the Vivado steps): removal of stale products, marking under
  `ALLOW_TIMING_FAILURE=1`, order of `make all`, early failure on a missing
  expected-differences file; the files in `expected/`.
- `test_build_index.py`: `build/INDEX.md` on a fake build directory.
- `test_package_ip.py` (after `make ip` and `make ip RTL=rtl`): VLNV, file
  references into the tree, VHDL standards, no test-bench files, interfaces,
  parameter restrictions; for `rtl/`, one clock and `irq_o` as a level-high
  interrupt.
- `test_bootbin.py`: partition table of the V9 image; `make_bootbin.sh` round
  trip (byte-identical `BOOT.BIN`) and replacement of the bitstream only.

Tests that need the V9 files, bootgen or a packaged IP are skipped when those
are missing; `-rs` prints why. The integration test of the `bd.tcl` parameters
is `make bd-check` (needs Vivado), not part of `make test`.

## Results of the V9 rebuild

`make -C fpga/zybo-z7-20 all SIMD=16 RTL=hdl` (configuration
`hdl-simd16-cb16-aw16`, profile `v9`), 25 November 2026, with the first version
of the flow (bitstream before reports, no timing gate); the block design of the
current flow was compared again with `bd-check` on 3 December 2026
(equivalent), without a new full build:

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
  map equivalent (only the HP2/HP3 ID connections differ); utilization within
  ±5 %.
- DRC: 0 errors, 0 critical warnings; 71 warnings, 18 advisories (see below).
  Critical warnings of the whole flow: only `PSU-1`…`PSU-4`.
- Power (`report_power`, default activity, information only): 1.79 W total
  on chip (1.64 W dynamic, of which 1.42 W in the PS7).
- Rebuilding `BOOT.BIN` with the new bitstream: FSBL, U-Boot and device tree
  partitions identical to V9, bitstream partition equal to `hdc_zybo.bit.bin`.

## Results of the v2 platform on the legacy RTL

`make -C fpga/zybo-z7-20 all RTL=hdl PROFILE=v2 ACCEL_IRQ=done_hdc_o SIMD=16`
(configuration `hdl-simd16-cb16-aw16-v2`), 3 December 2026, commit `68d20f5`.
`rtl/` does not exist yet: this checks the `v2` platform and the flow, not the
v2 RTL.

| | V9 export | Build | Difference |
|---|---|---|---|
| LUT | 29 082 | 28 656 | −1.5 % |
| FF | 26 676 | 26 738 | +0.2 % |
| BRAM tiles | 111 | 111 (111.5 in `utilization.rpt`) | 0 % |
| DSP | 0 | 0 | — |

- Timing at FCLK0 = 90.909 MHz: WNS +0.148 ns, TNS 0, WHS +0.024 ns, THS 0.
- `check-ps7`: 876 `PCW_*` parameters, 1 expected difference
  (`PCW_NUM_F2P_INTR_INPUTS`); `ps7_init` files identical to V9.
- `compare-v9`: equivalent; expected differences only (2 cells, 10 parameters,
  25 connection entries, 9 of them from the interrupt and the stream reset);
  bus interfaces and address map identical.
- DRC: 0 errors, 0 critical warnings, 71 warnings, 18 advisories. Critical
  warnings of the flow: only `PSU-1`…`PSU-4`.
- Boot files: all `BOOT.BIN` partitions other than the bitstream identical to
  V9.
- Wall-clock time (`THREADS=4`): synthesis 293 s, implementation 719 s,
  reports 83 s, bitstream 86 s; about 22 minutes in total.

## Results of the v2 RTL

`make -C fpga/zybo-z7-20 all RTL=rtl SIMD=<4|8|16>` (profile `v2`,
COUNTER_BITS 16, ADDR_WIDTH 16, SPM_NUM 4, performance counters, FCLK0 =
90.909 MHz, Implementation Defaults plus post-route `phys_opt_design`),
8 December 2026, commits `daa4d10` (SIMD 16) and `fb9cfc8` (SIMD 8, 4), clean
trees with the same hardware sources. `build/INDEX.md` (`make index`) has the
SHA-256 of every file. Power is the vectorless estimate of `report_power`
(information only).

| | SIMD 4 | SIMD 8 | SIMD 16 | V9 rebuild (`hdl/`, SIMD 16) |
|---|---|---|---|---|
| LUT (design) | 12 141 | 17 983 | 28 931 | 28 251 |
| FF (design) | 13 102 | 18 186 | 27 900 | 26 049 |
| BRAM tiles / DSP (design) | 77 / 1 | 88 / 1 | 111.5 / 1 | 111.5 / 0 |
| LUT / FF (accelerator) | 4 928 / 3 584 | 8 090 / 5 419 | 14 525 / 9 139 | 13 938 / 7 421 |
| RAMB36 / DSP (accelerator) | 64 / 1 | 64 / 1 | 64 / 1 | 64 / 0 |
| WNS / WHS (ns) | +0.684 / +0.020 | +0.041 / +0.027 | +0.105 / +0.019 | +0.066 / +0.023 |
| WPWS (ns) | +4.250 | +4.250 | +4.250 | +4.250 |
| Setup endpoints with slack < 1 ns | 91 | 454 | 1 835 | 1 615 |
| Power: total / accelerator (W) | 1.719 / 0.110 | 1.730 / 0.114 | 1.791 / 0.140 | 1.792 / 0.138 |

- Every configuration meets timing (TNS 0, THS 0, TPWS 0), passes
  `check-ps7` (876 `PCW_*`, only the expected `PCW_NUM_F2P_INTR_INPUTS`;
  `ps7_init` files identical to V9), `compare-v9` (equivalent with
  `rtl.txt` and the `v2` profile files; address map and bus interfaces
  identical) and `check-warnings` (DRC 0 errors and 0 critical warnings;
  critical warnings of the flow only `PSU-1`…`PSU-4`). Boot files: all
  `BOOT.BIN` partitions other than the bitstream identical to V9.
- The single DSP is the `HVCLASS × HVSIZE` product of the operand checks
  (`hdc_issue`, `cls_len0`).
- Worst setup paths (`reports/top_paths.tsv`, `make paths`):
  SIMD 16, inside the accelerator: from the precomputed operand check
  `u_issue/chk_reg` through the instruction accept (fan-out 835) and the stream
  start (85) to the clock enables of the MEMSTR output FIFO `u_stream/q_reg`
  (513 bits per entry): 6 logic levels, 85 % routing. SIMD 8: in the platform,
  from the `axi_mem_intercon` crossbar to the S2MM skid buffer of the AXI DMA
  (10 levels); the worst accelerator path (+0.363 ns) goes from
  `u_sequencer/HVSIZE_WRITE_reg` to a scratchpad BRAM enable (13 levels).
  SIMD 4: SEARCH class counter `u_sequencer/s_classes_reg` to a scratchpad BRAM
  address (7 levels).
- Wall-clock time of `make all` (`THREADS=4`, a GHDL regression running on the
  same host): 580 s (SIMD 4), 602 s (SIMD 8), 670 s (SIMD 16); synthesis
  139–162 s, implementation 257–304 s.

## Results of the v2 RTL at 100 MHz

`make -C fpga/zybo-z7-20 all RTL=rtl SIMD=<4|8|16> FCLK0_MHZ=100 IMPL_STRATEGY=Performance_ExtraTimingOpt`
(profile `v2`, COUNTER_BITS 16, ADDR_WIDTH 16, SPM_NUM 4, performance counters,
FCLK0 = 100 MHz, post-route `phys_opt_design`), 8 December 2026, RTL of commit
`fb785d8` (the timing changes of P10, docs/microarchitecture.md section 13),
clean tree, each built from an empty directory (SIMD 8 and 16 twice: the
same timing both times). Output directories `build/fpga/rtl-simd<S>-cb16-aw16-100mhz/`; the
JTAG configurations `tests/board/jtag/configs/v2-100mhz*.json` load them.

| | SIMD 4 | SIMD 8 | SIMD 16 |
|---|---|---|---|
| commit / strategy | `fb785d8` / ExtraTimingOpt | `fb785d8` / ExtraTimingOpt | `fb785d8` / ExtraTimingOpt |
| WNS / WHS (ns) | +0.504 / +0.020 | +0.416 / +0.020 | +0.100 / +0.020 |
| WPWS (ns); TNS, THS, TPWS | +3.750; 0, 0, 0 | +3.750; 0, 0, 0 | +3.750; 0, 0, 0 |
| worst accelerator / platform (ns) | +0.504 / +0.584 | +0.541 / +0.416 | +0.485 / +0.100 |
| setup endpoints < 1 ns (acc. / total) | 47 / 64 | 97 / 390 | 46 / 1385 |
| LUT / FF (design) | 11819 / 13251 | 17292 / 18233 | 27231 / 27740 |
| LUT / FF (accelerator) | 4624 / 3731 | 7394 / 5466 | 12814 / 8974 |
| BRAM tiles / DSP (design) | 77 / 1 | 88 / 1 | 111.5 / 1 |
| DRC errors / critical warnings | 0 / 0 | 0 / 0 | 0 / 0 |
| power total / accelerator (W) | 1.745 / 0.126 | 1.774 / 0.140 | 1.826 / 0.153 |
| synth / impl (s) | 175 / 295 | 157 / 250 | 172 / 313 |

- Every configuration meets timing at 10 ns (TNS 0, THS 0, TPWS 0), passes
  `check-ps7` (876 `PCW_*`: only the FCLK0 entries of `fclk0_mhz.txt` and
  `PCW_NUM_F2P_INTR_INPUTS`; `ps7_init` differs from V9 only in the three
  `FPGA0_CLK_CTRL` writes, `0x00200500`, and `FPGA0_FREQ`), `compare-v9`
  (equivalent) and `check-warnings` (DRC 0 errors, 0 critical warnings;
  critical warnings of the flow only `PSU-1`…`PSU-4`).
- The accelerator keeps 0.48 ns of setup slack or more at every SIMD (its
  worst paths: the CLIP comparators at SIMD 16, the latched opcode to a
  scratchpad write address at SIMD 8, the SIM write strobe to a write address
  at SIMD 4); the limit is in the platform IP (AXI DMA S2MM skid buffers and
  `axi_mem_intercon` width converters: the fan-out of their duplicated `ready` registers over
  `32 × SIMD`-bit datapaths), which is not modified: the strategy
  `Performance_ExtraTimingOpt` is the run setting for these builds.
- For comparison, the RTL of P5.5 at 100 MHz (default strategy, `make
  reports paths`): WNS +0.264 / +0.118 / +0.040 ns at SIMD 4 / 8 / 16, worst
  accelerator path +0.264 / +0.230 / +0.040 ns.
- The platform paths move with every placement: at SIMD 16 the same RTL gave
  +0.037 ns with `Performance_ExplorePostRoutePhysOpt` and +0.017 ns with the
  interconnect and the DMA confined to the left clock regions (a placement
  experiment, not part of the flow); with `Performance_ExtraTimingOpt` the
  platform paths of earlier commits ranged from +0.10 to +0.46 ns. The next
  lever would be a register slice in `axi_mem_intercon` (a change of the
  platform IP configuration, not made).

## Expected warnings

- `PSU-1`…`PSU-4` (critical, block design): negative DQS-to-clock delays of
  the Digilent DDR preset, identical in V9; the V9 FSBL initialises the DDR
  with these values too (`ps7_init` identical).
- `IP_Flow 19-5905`, `IP_Flow 19-3158` (packaging): files outside the IP
  directory by design; the stream interfaces are associated with
  `s00_axi_aclk` right after inference.
- `BD 41-1306` (GPIO output wired as a single net, as in V9), `BD 41-927`
  (clock properties propagated to the accelerator pin).
- Synthesis warnings come from the Xilinx IP (`axi_dma`, interconnect,
  `xpm_fifo`) and from unused logic of the legacy RTL.
- DRC warnings, legacy RTL: `REQP-1839`/`REQP-1840` (40) — BRAM enable/address
  pins of the scratchpad and of the PL→PS FIFO driven by registers of the
  legacy RTL with asynchronous reset (`SPM_Interfance_inst/DMA_*`,
  `hdcu_read_prev_*`). v2 RTL: the same class of warning (`REQP-1839` reaches
  the report limit of 20, `CHECK-3`; `REQP-1840` 3 at SIMD 8 and 16): BRAMs of
  the two stream FIFOs and, at SIMD 4, of the scratchpad, whose control pins
  come from registers of the stream engine and of the sequencer
  (`u_stream/q_count_reg`, `writing_reg`, `w_waddr_reg`,
  `u_sequencer/HVSIZE_WRITE_reg`) that the core reset clears asynchronously
  (the core reset of `hdc_accel_top` is asserted at once and released through
  a synchroniser). `DPOP-1`/`DPOP-2` (v2): the DSP of the
  operand checks has no M/P register. Both: `PDCN-1569` (28) and `RTSTAT-10`
  (1) inside the interconnect width converters; `CHECK-3` (report limit).
  Methodology: `LUTAR-1` (28 in the interconnect FIFOs; v2 adds one, the AND
  of `s00_axi_aresetn` and `rst_ni` that clears the core reset synchroniser)
  and `TIMING-18` (no output delay on the LED output `rst_status_0`,
  intentionally unconstrained in time).

## Build time

Wall-clock times (`times.tsv`) of `hdl-simd16-cb16-aw16` on the development
host (8 cores, 62 GB RAM, `THREADS=4`, other unrelated Vivado sessions
running), 25 November 2026:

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
