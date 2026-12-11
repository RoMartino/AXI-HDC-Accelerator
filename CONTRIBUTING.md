# Contributing

Thank you for your interest. This file explains how to build, test and submit changes.
The repository language is English (code, comments, documentation, commit messages).

## Branches and versions

* `develop` is the working branch: changes and pull requests go there.
* `main` holds the released versions; each release is a tag `vX.Y.Z` with its downloads on the
  GitHub *Releases* page.
* The first version of the accelerator (v1: `hdl/`, `lib/`) is at the tag `v1.0.0`; it is
  deprecated and no longer in the tree.

## Layout

See the repository layout in [README.md](README.md). In short: `rtl/` (VHDL-2008), `sim/`
(cocotb and xsim testbenches), `fpga/zybo-z7-20/` (Vivado flow), `sw/` (C++17 library),
`python/hdcref/` (executable reference model), `datasets/`, `scripts/`, `docs/`.

## Tools

| Area | Tools |
|---|---|
| RTL simulation | GHDL (mcode backend), Python 3.8, cocotb, cocotbext-axi |
| FPGA build | Vivado 2022.1 (Zybo Z7-20 board files) |
| Software | CMake >= 3.16, a C++17 compiler (g++ 9 or newer), an `arm-linux-gnueabihf` cross compiler for the board |
| Python | Python 3.8 or newer, numpy, pytest, ruff |

## Build and test

```sh
# Python: dataset preparation tests (offline, a few seconds)
python3 -m pytest datasets/tests

# Python: reference model tests
python3 -m pytest python/tests

# C++ library on the host
cmake -S sw -B build/sw -DCMAKE_BUILD_TYPE=Release
cmake --build build/sw
ctest --test-dir build/sw --output-on-failure

# RTL unit and top-level simulations (cocotb + GHDL): the CI-reduced suite
make -C sim ci

# FPGA flow, release and board tools (offline checks)
python3 -m pytest fpga/zybo-z7-20/tests scripts/tests scripts/release/tests tests/board/jtag/tests

```

A change is ready for review when the tests of the area you touched pass locally (there is no
hosted CI yet).

## Coding style

The `.editorconfig` file sets indentation, line endings (LF) and final newlines; please use an
editor that honours it.

* **Licence header.** Every source file starts with
  `SPDX-License-Identifier: Apache-2.0` and `Copyright (c) 2025-2026 Rocco Martino`, in the
  comment syntax of the language.
* **VHDL.** VHDL-2008, `ieee.numeric_std` only (no `std_logic_arith`), one entity per file with the
  file named after the entity, `hdc_` prefix, two-space indentation, lower-case keywords. Do not
  put 2-D array types on the ports of entities that cocotb drives; use flat vectors.
* **C++.** C++17, built with `-Wall -Wextra -Wpedantic -Werror` in CI, namespace `hdc`, no output
  from the library, errors reported with `hdc::Error`. Four-space indentation.
* **Python.** Python 3.8 compatible, standard library plus numpy, formatted and linted with
  `ruff` (line length 110), identifiers in English, type hints where they help.
* **Shell and Tcl.** Four-space indentation, `set -eu` in shell scripts, no absolute paths to a
  home directory.
* **Generated files** (register map package, header, Python module and docs page) are produced by
  `python3 scripts/gen_regmap.py` from `rtl/regmap.yaml`; edit the YAML, never the outputs.
* **Documentation** is Markdown under `docs/`; only claims backed by a test, a report or a
  measurement belong there.

## Commits and pull requests

* Small, focused commits; imperative subject line of at most about 70 characters
  ("Add ...", "Fix ...", "Refactor ..."), a blank line, then a body that explains why.
* Do not mix formatting changes with functional ones.
* Add or update tests with the change; a bug fix comes with a test that fails without it.
* Do not commit build products, bitstreams, Vivado project directories or downloaded datasets;
  the `.gitignore` covers the usual ones.
* By contributing you agree that your contribution is licensed under the Apache License 2.0.
