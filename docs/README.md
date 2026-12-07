# Documentation index

Pages marked **planned** are not written yet; they are part of the v2.0.0 rework and will be
added as the corresponding work packages are completed. A page is linked only when it exists.

| Page | Content | Status |
|---|---|---|
| getting-started | From a clean checkout to a first run: prebuilt images, build from source | planned |
| architecture | Block diagram, core and functional units, data flow | planned |
| [microarchitecture](microarchitecture.md) | v1 pipeline cycle by cycle, v1 → v2 RTL map, functional-unit interface, timing plan | P3 done; v2 timing in P4 |
| isa | Instruction set: opcodes, operands, exception codes, exact operation semantics | planned |
| [register-map](register-map.md) | AXI4-Lite register map (generated from `rtl/regmap.yaml`) | specification of v2; the v2 RTL that implements it is in progress |
| memory-map | Scratchpad layout, DMA windows, reserved memory | planned |
| parameters | Configuration parameters (SIMD width, counter bits, address width) and their limits | planned |
| hardware-build | Vivado 2022.1 flow for the Zybo Z7-20, IP packaging | planned |
| linux | Boot images, SD-card layout, device tree, reserved memory | planned |
| software | C++ library guide and API reference | planned |
| verification | Test strategy, golden vectors, how to run the simulations | planned |
| results | Resource use, timing and measured results per configuration | planned |
| board-lab | Board-level test tooling and procedures | planned |
| troubleshooting | Common problems and fixes | planned |
| migrating-from-v1 | Differences from v1.0.0 and how to port | planned |

Other documents:

* [`../README.md`](../README.md): overview and quickstart
* [`../datasets/README.md`](../datasets/README.md): example datasets, sources and licences
* [`../CONTRIBUTING.md`](../CONTRIBUTING.md): how to build, test and contribute
