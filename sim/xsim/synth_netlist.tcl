# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
#
# Post-synthesis functional netlist of hdc_accel_top for the xsim replay (P4.4):
#
#   vivado -mode batch -source synth_netlist.tcl -tclargs <out_dir> <generics> <files...>
#
# <generics> is a comma-separated list NAME=VALUE. Out-of-context synthesis on the Zybo Z7-20
# part (as scripts/synth/ooc.tcl), then write_vhdl -mode funcsim: <out_dir>/hdc_accel_top_funcsim.vhd
# (UNISIM primitives, generics fixed), utilization.rpt and timing_summary.rpt.

set out_dir [lindex $argv 0]
set gens    [split [lindex $argv 1] ","]
set files   [lrange $argv 2 end]

file mkdir $out_dir
set_part xc7z020clg400-1
foreach f $files {
  read_vhdl -vhdl2008 $f
}
set generic_args {}
foreach g $gens {
  lappend generic_args -generic $g
}
synth_design -top hdc_accel_top -part xc7z020clg400-1 -mode out_of_context {*}$generic_args
create_clock -name aclk -period 11.0 [get_ports s00_axi_aclk]
report_utilization -file $out_dir/utilization.rpt
report_timing_summary -max_paths 5 -file $out_dir/timing_summary.rpt
write_vhdl -mode funcsim -force $out_dir/hdc_accel_top_funcsim.vhd
