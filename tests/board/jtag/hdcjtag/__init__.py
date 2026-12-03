# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Board tests of the accelerator over JTAG, without Linux, SD card or network.

* :mod:`hdcjtag.xsdb`: persistent xsdb session.
* :mod:`hdcjtag.board`: bring-up (reset, bitstream, ps7_init, FCLK0), program runs with
  timeout, recovery after a hang.
* :mod:`hdcjtag.program`: programs for the bare-metal executor (``executor/``).
* :mod:`hdcjtag.config`: JSON configuration (bitstream, ps7_init, clock, register map).
* :mod:`hdcjtag.accel_v1`: register-level driver of the v1 accelerator that emits programs.
"""
