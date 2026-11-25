# AXI HDC Accelerator

An open-source FPGA accelerator for Hyperdimensional Computing (HDC) on Xilinx Zynq-7000 SoCs,
controlled over AXI4-Lite and fed over AXI-Stream through an AXI DMA. The v2 rework aims to add
a C++ library, an executable Python reference model and a scripted build flow for the Digilent
Zybo Z7-20; these are being developed in separate work packages and are not all in the
repository yet (see Status).

## Status

This branch is the **v2.0.0 rework** of the project, in progress. Tag
[`v1.0.0`](../../tree/v1.0.0) is the version that accompanies the publication cited
[below](#related-publication). Sections marked *to be completed in v2.0.0* are placeholders:
they are filled in only once the corresponding feature has been verified, and nothing in this
README should be read as a verified claim until the section is complete.

| Configuration | Board | Status |
|---|---|---|
| (table of tested configurations: SIMD width, counter bits, clock, resources, results) | Zybo Z7-20 | to be completed in v2.0.0 |

## What it is

The accelerator offloads the vector operations of HDC from the ARM processor of a Zynq SoC to
programmable logic: binding, bundling with clipping, permutation, similarity (Hamming distance)
and associative search over binary hypervectors, working on a local scratchpad memory. The
processing system configures it through memory-mapped registers and moves hypervectors with an
AXI DMA.

## Features

The list below states the intended scope of v2.0.0; each item is checked against the test
evidence before the release.

* Operations: bind, bundle, clip, permute, similarity, search. *Exact semantics, with the
  tests that prove them: to be completed in v2.0.0.*
* Configurable parallelism (SIMD width), counter width and scratchpad address width. *Tested
  combinations: to be completed in v2.0.0.*
* AXI4-Lite register interface and AXI-Stream data path. *Register map: to be completed in
  v2.0.0.*
* C++17 library with a software backend and a hardware backend. *To be completed in v2.0.0.*
* Python reference model (`hdcref`) and golden test vectors shared by Python, C++ and RTL.
  *To be completed in v2.0.0.*
* Example classification datasets with a reproducible preparation script
  ([`datasets/`](datasets/README.md)).

## Quickstart

*To be completed in v2.0.0.*

1. Prebuilt images and bitstreams: *to be completed in v2.0.0.*
2. Build from source (hardware flow, software library): *to be completed in v2.0.0.*
3. Run a classification example on the board: *to be completed in v2.0.0.*

What can be run today from a checkout: prepare the example datasets and run their tests.

```sh
python3 datasets/prepare.py iris
python3 -m pytest datasets/tests
```

## Repository layout

Target layout of v2.0.0. Directories are added as the work packages land; legacy v1 directories
(`hdl/`, `ip/HDC_ACCL_IP/`, `lib/`, `tb/`, `automation/`, `petalinux/`) remain only until the
migration is complete and are not described here.

```
rtl/                  VHDL-2008 sources: register map, top level, AXI, core, functional units, memories
sim/                  cocotb and xsim testbenches (unit, top level, wrappers)
ip/                   Vivado IP packaging script
fpga/zybo-z7-20/      Vivado block design, constraints and configurations for the Zybo Z7-20
linux/                Linux image notes: SD layout, device tree, reserved memory
sw/                   C++17 library: headers, sources, applications, examples, tests, CMake files
python/               hdcref reference model and its tests
datasets/             dataset preparation script, checksums, Iris data
scripts/              register-map generator, board lab tools, release scripts
tests/                golden vectors and board tests
docs/                 documentation
```

## Documentation

See the [documentation index](docs/README.md). Pages not yet written are marked as planned
there. Contribution guidelines: [CONTRIBUTING.md](CONTRIBUTING.md).

## Results

*To be completed in v2.0.0.*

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


