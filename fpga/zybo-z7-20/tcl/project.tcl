# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
#
# Create the Vivado project OUT/vivado/hdc_zybo.xpr: block design (bd.tcl),
# HDL wrapper, constraints, run settings.
#
# Usage: vivado -mode batch -source tcl/project.tcl -tclargs PROFILE=... KEY=VALUE...

source [file join [file dirname [info script]] common.tcl]
set cfg [hdc_config $argv]
set out [file normalize [dict get $cfg OUT]]
file mkdir $out
set_param general.maxThreads [dict get $cfg THREADS]

hdc_time_step $out project {
  set proj_dir [file join $out vivado]
  create_project -force $hdc_project $proj_dir -part $hdc_part
  set_property board_part $hdc_board_part [current_project]
  set_property target_language VHDL [current_project]
  set_property ip_repo_paths [list [file normalize [dict get $cfg IP_REPO]]] [current_project]
  update_ip_catalog

  source [file join $hdc_board_dir bd.tcl]
  hdc_create_bd $hdc_bd_name $cfg

  set bd_file [get_files $hdc_bd_name.bd]
  # Global synthesis of the block design: one synthesis process instead of one
  # out-of-context run per IP (keeps the build within the shared job budget).
  set_property synth_checkpoint_mode None $bd_file
  generate_target all $bd_file
  add_files -norecurse [make_wrapper -files $bd_file -top]
  set_property top ${hdc_bd_name}_wrapper [current_fileset]
  add_files -fileset constrs_1 -norecurse \
    [lsort [glob [file join $hdc_board_dir constraints *.xdc]]]

  # Thread budget for the child synthesis/implementation processes.
  set hook [file join $out vivado threads.tcl]
  set fh [open $hook w]
  puts $fh "set_param general.maxThreads [dict get $cfg THREADS]"
  close $fh
  add_files -fileset utils_1 -norecurse $hook
  # Implementation: default strategy unless IMPL_STRATEGY names another one,
  # plus post-route physical optimisation, which closes the few tens of ps the
  # legacy RTL misses at 90.909 MHz with the default placement.
  set strategy [dict get $cfg IMPL_STRATEGY]
  if {$strategy ne "default"} { set_property strategy $strategy [get_runs impl_1] }
  set_property STEPS.POST_ROUTE_PHYS_OPT_DESIGN.IS_ENABLED true [get_runs impl_1]
  set_property STEPS.SYNTH_DESIGN.TCL.PRE $hook [get_runs synth_1]
  set_property STEPS.OPT_DESIGN.TCL.PRE $hook [get_runs impl_1]
  set_property STEPS.WRITE_BITSTREAM.TCL.PRE $hook [get_runs impl_1]

  # For review and diffs: the block design as Vivado would write it back.
  file mkdir [file join $out bd]
  write_bd_tcl -force [file join $out bd $hdc_bd_name.tcl]
  set fh [open [file join $out config.txt] w]
  dict for {k v} $cfg { puts $fh "$k=$v" }
  close $fh
  close_project
}
