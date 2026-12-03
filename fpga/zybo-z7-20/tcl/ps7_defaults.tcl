# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
#
# Dump the default PCW_* values of a new processing_system7:5.5 cell, created
# exactly as bd.tcl creates it.  Input of "check_ps7.py extract".
#
# Usage: vivado -mode batch -source tcl/ps7_defaults.tcl -tclargs OUT=<file.tsv>

source [file join [file dirname [info script]] common.tcl]
set args [hdc_parse_args $argv]
set out [dict get $args OUT]

create_project -in_memory -part $hdc_part
set_property board_part $hdc_board_part [current_project]
create_bd_design ps7_defaults
set ps [create_bd_cell -type ip -vlnv xilinx.com:ip:processing_system7:5.5 processing_system7_0]

set fh [open $out w]
puts $fh "# Default PCW_* values of processing_system7:5.5, Vivado [version -short]"
foreach p [lsort [list_property $ps CONFIG.PCW_*]] {
  puts $fh "[string range $p 7 end]\t[get_property $p $ps]"
}
close $fh
puts "HDC-FLOW: wrote $out"
