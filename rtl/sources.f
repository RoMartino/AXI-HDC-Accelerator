# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
#
# VHDL-2008 sources of the accelerator, relative to rtl/, in compilation order.
# Read by sim/Makefile and by the synthesis scripts. Comment lines start with '#'.
hdc_pkg.vhd
hdc_regmap_pkg.vhd
mem/hdc_spm_bank.vhd
mem/hdc_spm.vhd
mem/hdc_stream_if.vhd
axi/hdc_axil_regs.vhd
fu/hdc_fu_bind.vhd
fu/hdc_fu_bundle.vhd
fu/hdc_fu_clip.vhd
fu/hdc_fu_sim.vhd
fu/hdc_fu_search.vhd
core/hdc_issue.vhd
core/hdc_sequencer.vhd
core/hdc_core.vhd
hdc_accel_top.vhd
