# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
#
# Package the accelerator IP of one configuration into IP_REPO, with the RTL
# tree and the VLNV of the resolved configuration (configs/<PROFILE>.tcl plus
# overrides): the profile is the single source of IP_VLNV.
#
# Usage: vivado -mode batch -source tcl/ip.tcl -tclargs PROFILE=... KEY=VALUE...

source [file join [file dirname [info script]] common.tcl]
set cfg [hdc_config $argv]
set argv [list RTL=[dict get $cfg RTL] VLNV=[dict get $cfg IP_VLNV] OUT=[dict get $cfg IP_REPO]]
set argc [llength $argv]
source [file join $hdc_repo ip package_ip.tcl]
