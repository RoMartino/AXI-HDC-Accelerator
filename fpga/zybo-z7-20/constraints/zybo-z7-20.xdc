# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
#
# Zybo Z7-20 constraints of the HDC accelerator system.
#
# The only PL I/O is rst_status_0, the accelerator reset driven by AXI GPIO
# bit 0 (V9 topology).  V9 left it unconstrained, which fails DRC NSTD-1 and
# UCIO-1 and lets the placer drive an arbitrary pin.  Here it lights LED LD0
# (M14, bank 35, 3.3 V): on = accelerator out of reset.  The PS7 DDR and MIO
# pins are constrained by the processing_system7 IP itself; the FCLK_CLK0
# clock constraint comes from the PS7 configuration (90.909 MHz).
set_property -dict {PACKAGE_PIN M14 IOSTANDARD LVCMOS33} [get_ports {rst_status_0[0]}]
