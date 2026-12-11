# Documentation index

| Page | Content |
|---|---|
| [getting-started](getting-started.md) | **Start here to use the accelerator:** the files of a release on a Zybo Z7-20 (SD card, boot, selftest, Iris), no build needed |
| [migrating-from-v1](migrating-from-v1.md) | What changed from v1 (tag `v1.0.0`) in the hardware and in the software |
| [report/REPORT-v2.html](report/REPORT-v2.html) | The v2 report: every change, with diagrams, a numeric example, the code before and after, and the test that proves it. Open it in a browser. |
| [microarchitecture](microarchitecture.md) | How the RTL is organised: blocks, signals, cycles per instruction, the timing changes for 100 MHz, the map from the v1 files |
| [register-map](register-map.md) | AXI4-Lite register map and the control contract (STATUS, errors, interrupt). Generated from `rtl/regmap.yaml` |
| [software](software.md) | The C++ library and programs in `sw/`: build (host and cross), running on the Zybo, driver protocol, formats, measured times |
| [verification](verification.md) | Test strategy, how to run every simulation, the matrix, xsim (and, as history, the lockstep bench against v1) |
| [hardware-build](hardware-build.md) | Vivado 2022.1 flow for the Zybo Z7-20: IP packaging, block design, timing gates, boot files |
| [board-lab](board-lab.md) | Board-level test tooling over JTAG |
| [img/architecture-v2.png](img/architecture-v2.png) | Block diagram of the v2 architecture |

Other documents:

* [`../README.md`](../README.md): overview, status and quickstart
* [`../datasets/README.md`](../datasets/README.md): example datasets, sources and licences
* [`../CONTRIBUTING.md`](../CONTRIBUTING.md): how to build, test and contribute

The first version of the accelerator (v1) is deprecated; its sources are at the tag `v1.0.0`.
