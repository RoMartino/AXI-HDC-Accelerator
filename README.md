# AXI HDC Accelerator

An open-source FPGA accelerator for Hyperdimensional Computing (HDC) on Xilinx Zynq-7000 SoCs.
It works on binary hypervectors (Binary Spatter Codes), is controlled over AXI4-Lite and is fed
over AXI-Stream through an AXI DMA. The reference board is the Digilent Zybo Z7-20.

![Internal architecture of the v2 accelerator](docs/img/architecture-v2.png)

## Where to start

| You want to... | Read |
|---|---|
| understand what changed from v1 and why, one section per change | [`docs/report/REPORT-v2.html`](docs/report/REPORT-v2.html) (open it in a browser) |
| see how the RTL is organised | [`docs/microarchitecture.md`](docs/microarchitecture.md) |
| program the accelerator (registers, instructions, errors) | [`docs/register-map.md`](docs/register-map.md) |
| run the simulations | [`docs/verification.md`](docs/verification.md) |
| build the bitstream for the Zybo | [`docs/hardware-build.md`](docs/hardware-build.md) |
| test on a board over JTAG | [`docs/board-lab.md`](docs/board-lab.md) |
| learn to use the accelerator, step by step, on the board | [`docs/tutorial/hdc_tutorial.py`](docs/tutorial/hdc_tutorial.py) (Python, in Italian, runs on the Zybo under Linux) |
| use the C++ library and the programs (selftest, train, predict) on the board or on the simulator | [`docs/software.md`](docs/software.md) |

## Status

Branch `v2` is the rework of the project. Tag [`v1.0.0`](../../tree/v1.0.0) is the version that
accompanies the publication cited [below](#related-publication). The v2 RTL in `rtl/` fixes the
defects of v1 found by the audit and by tests on the board (the report lists every one) and keeps
the BSC rules: bind is XOR, bundling is a majority over counters with the same bit order as
clipping, permutation is a cyclic rotation, search returns the first minimum Hamming distance.

What has been checked, and where:

| Check | Result |
|---|---|
| Simulation, SIMD {4, 8, 16, 32} x counter bits {4, 8, 16, 32} x address width {16, 20} | 4960 tests, 0 failed |
| Zybo Z7-20, SIMD 4 / 8 / 16, counter bits 16, 90.909 MHz | all expected verdicts; Iris 90.0 %, equal to the Python model |
| Zybo Z7-20, SIMD 4 / 8 / 16, counter bits 16, 100 MHz | same results; timing slack +0.504 / +0.416 / +0.100 ns |
| xsim and post-synthesis netlist replay, 3 configurations | no differences |
| Zybo Z7-20 under Linux, SIMD 16, 100 MHz, C++ library (`sw/`, `hdc-selftest`, `hdc-train`, `hdc-predict`) | selftest 17879 cases, 0 failures; Iris 90.0 %, model identical to the software one |

Not verified yet: the C++ library on silicon with SIMD 4 / 8 or other counter widths, SIMD 32 on
silicon, more than one board, post-implementation simulation with delays. The SIMD 16 build has
a small timing margin (+0.100 ns, set by the Xilinx DMA and interconnect, not by the accelerator).

## What it is

The accelerator offloads the vector operations of HDC from the ARM processor to the programmable
logic: bind, bundle with clip, permute, similarity (Hamming distance) and associative search,
working on a local scratchpad memory. The processing system writes an instruction and its
operands to registers, polls `STATUS` (or waits for the interrupt) and moves hypervectors with the
AXI DMA. Parallelism (`SIMD`), counter width (`COUNTER_BITS`) and scratchpad size (`ADDR_WIDTH`,
`SPM_NUM`) are generics.

## Repository layout

```
rtl/                  v2 VHDL-2008 sources: register file, issue, sequencer, functional units, memories
sim/                  cocotb and xsim testbenches, lockstep bench against v1
fpga/zybo-z7-20/      Vivado block design, constraints and build flow for the Zybo Z7-20
ip/                   Vivado IP packaging script
tests/board/jtag/     bare-metal board tests over JTAG (and a simulated board to test the tests)
tests/vectors/        golden vectors shared by Python, C++ and RTL
python/               hdcref: executable reference model of the accelerator
sw/                   C++17 library, applications, examples
datasets/             dataset preparation script and the Iris data
scripts/              register-map generator, synthesis, board and release tools
docs/                 documentation and the final report
```

The register map is generated from one file, `rtl/regmap.yaml` (`scripts/gen_regmap.py`), into
VHDL, C++, Python and the documentation.

Legacy v1 directories, kept only until the migration is complete:
`hdl/` (the v1 RTL, still used by the lockstep bench as the reference),
`ip/HDC_ACCL_IP/`, `lib/`, `tb/`, `automation/`, `petalinux/`. New work does not go there.

## Quickstart

```sh
# simulation (GHDL 4 and cocotb): the fast suite, then the full v2 matrix
make -C sim ci
make -C sim -j3 matrix-v2 RTL=v2 CASES=1000

# bitstream for the Zybo Z7-20 (Vivado 2022.1), SIMD 8, 90.909 MHz
make -C fpga/zybo-z7-20 all SIMD=8 RTL=rtl
# the same at 100 MHz (own build directory)
make -C fpga/zybo-z7-20 all SIMD=8 RTL=rtl FCLK0_MHZ=100

# board tests over JTAG (board connected, boot jumper on JTAG)
tests/board/jtag/hdcboard.py all --config tests/board/jtag/configs/v2.json

# example datasets
python3 datasets/prepare.py iris
python3 -m pytest datasets/tests
```

See [`docs/verification.md`](docs/verification.md), [`docs/hardware-build.md`](docs/hardware-build.md)
and [`docs/board-lab.md`](docs/board-lab.md) for options and prerequisites. Contribution
guidelines: [CONTRIBUTING.md](CONTRIBUTING.md).

## License

This project is licensed under the **Apache License 2.0**. See the [LICENSE](LICENSE) file for
details, [NOTICE](NOTICE) for third-party notices (datasets under CC BY 4.0; pre-built Linux
images contain GPL software) and [AUTHORS](AUTHORS).

## Related Publication

This repository accompanies the following paper:

Martino, R.; Pisani, M.; Angioli, M.; Barbirotta, M.; Mastrandrea, A.; Rosato, A.; Olivieri, M. **A General-Purpose AXI Plug-and-Play Hyperdimensional Computing Accelerator.** *Electronics* **2026**, *15*, 489. https://doi.org/10.3390/electronics15020489

### BibTeX

```bibtex
@article{Martino2026AXIPlugAndPlayHDC,
  author         = {Martino, Rocco and Pisani, Marco and Angioli, Marco and Barbirotta, Marcello and Mastrandrea, Antonio and Rosato, Antonello and Olivieri, Mauro},
  title          = {A General-Purpose AXI Plug-and-Play Hyperdimensional Computing Accelerator},
  journal        = {Electronics},
  year           = {2026},
  volume         = {15},
  article-number = {489},
  doi            = {10.3390/electronics15020489}
}


