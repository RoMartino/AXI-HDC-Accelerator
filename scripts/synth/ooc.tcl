# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
#
# Out-of-context synthesis of the accelerator (rtl/; the v1 tree hdl/ is at the tag v1.0.0), on
# resources and estimated timing. Used by scripts/synth/run_ooc.sh:
#
#   vivado -mode batch -source ooc.tcl -tclargs <out_dir> <top> <period_ns> <generics> <files...>
#
# <generics> is a comma-separated list NAME=VALUE. Every clock input of the top gets the same
# period: s00_axi_aclk (the only clock of rtl/ since P4.2.9) and, on hdl/, clk_i too (both are
# FCLK0 in the Zybo block design).
# Outputs in <out_dir>: utilization.rpt, utilization_hier.rpt, timing_summary.rpt,
# summary.tsv (LUT, FF, BRAM, DSP, WNS, TNS, WHS), synth.dcp is not written (disk space).

set out_dir [lindex $argv 0]
set top     [lindex $argv 1]
set period  [lindex $argv 2]
set gens    [split [lindex $argv 3] ","]
set files   [lrange $argv 4 end]

file mkdir $out_dir
set_part xc7z020clg400-1
foreach f $files {
  read_vhdl -vhdl2008 $f
}
set generic_args {}
foreach g $gens {
  lappend generic_args -generic $g
}
synth_design -top $top -part xc7z020clg400-1 -mode out_of_context {*}$generic_args

create_clock -name aclk -period $period [get_ports s00_axi_aclk]
if {[llength [get_ports -quiet clk_i]]} {
  create_clock -name clk -period $period [get_ports clk_i]
}

report_utilization -file $out_dir/utilization.rpt
report_utilization -hierarchical -file $out_dir/utilization_hier.rpt
report_timing_summary -max_paths 20 -file $out_dir/timing_summary.rpt
report_methodology -file $out_dir/methodology.rpt

set util [report_utilization -return_string]
proc used {util name} {
  if {[regexp "\\|\\s*$name\\s*\\|\\s*(\[0-9.\]+)" $util -> v]} { return $v }
  return NA
}
set wns [get_property SLACK [get_timing_paths -max_paths 1 -nworst 1 -setup]]
set whs [get_property SLACK [get_timing_paths -max_paths 1 -nworst 1 -hold]]
set tns 0.0
foreach p [get_timing_paths -max_paths 10000 -nworst 1 -setup -slack_lesser_than 0] {
  set tns [expr {$tns + [get_property SLACK $p]}]
}
set fh [open $out_dir/summary.tsv w]
puts $fh "LUT\t[used $util {Slice LUTs\*?}]"
puts $fh "FF\t[used $util {Slice Registers}]"
puts $fh "BRAM\t[used $util {Block RAM Tile}]"
puts $fh "DSP\t[used $util {DSPs}]"
puts $fh "WNS\t$wns"
puts $fh "TNS\t$tns"
puts $fh "WHS\t$whs"
puts $fh "PERIOD_NS\t$period"
close $fh
