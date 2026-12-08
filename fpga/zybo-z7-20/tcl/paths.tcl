# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
#
# Setup paths of the implemented design by region, for timing work (e.g. a
# shorter FCLK0 period): the accelerator IP against the rest of the platform
# (interconnects, DMA, FIFOs).  Reads the implemented design, changes nothing.
#
#   OUT/reports/paths_by_region.tsv   ten worst setup paths ending in the
#                                     accelerator and ten ending elsewhere
#   OUT/reports/paths_lt_1ns.tsv      setup endpoints with less than 1 ns of
#                                     slack, counted by top-level cell
#
# Usage: vivado -mode batch -source tcl/paths.tcl -tclargs PROFILE=... KEY=VALUE...
# (make paths), or, on any routed checkpoint already open:
#   set hdc_paths_lib 1; source tcl/paths.tcl; hdc_paths_by_region <reports dir>

set hdc_accel_cell design_1_i/HDC_HW_Accelerator_v_0

proc hdc_path_row {region rank p} {
  join [list $region $rank [get_property SLACK $p] [get_property LOGIC_LEVELS $p] \
    [get_property DATAPATH_DELAY $p] [get_property DATAPATH_NET_DELAY $p] \
    [get_property STARTPOINT_PIN $p] [get_property ENDPOINT_PIN $p]] \t
}

proc hdc_paths_by_region {rdir} {
  global hdc_accel_cell
  file mkdir $rdir
  # One path per endpoint, by slack; the accelerator endpoints are those of
  # its sequential cells (registers, block RAMs, DSP).
  set accel_seq [get_cells -hierarchical -quiet -filter \
    "NAME =~ $hdc_accel_cell/* && IS_PRIMITIVE && IS_SEQUENTIAL"]
  set accel [get_timing_paths -delay_type max -max_paths 10 -nworst 1 -unique_pins \
               -sort_by slack -to $accel_seq]
  set near [get_timing_paths -delay_type max -max_paths 100000 -nworst 1 \
              -slack_lesser_than 1.0 -sort_by slack]
  set other {}
  set counts [dict create]
  foreach p $near {
    set ep [get_property ENDPOINT_PIN $p]
    set top [lindex [split $ep /] 1]
    if {$top eq ""} { set top $ep }
    dict incr counts $top
    if {[string first "$hdc_accel_cell/" $ep] != 0 && [llength $other] < 10} {
      lappend other $p
    }
  }
  set fh [open [file join $rdir paths_by_region.tsv] w]
  puts $fh [join {region rank slack_ns logic_levels datapath_ns net_ns startpoint endpoint} \t]
  set r 0
  foreach p $accel { puts $fh [hdc_path_row accelerator [incr r] $p] }
  set r 0
  foreach p $other { puts $fh [hdc_path_row platform [incr r] $p] }
  close $fh
  set fh [open [file join $rdir paths_lt_1ns.tsv] w]
  puts $fh "cell\tendpoints_with_setup_slack_lt_1ns"
  # Tcl 8.5 (Vivado 2022.1): no lsort -stride.
  set pairs {}
  dict for {k v} $counts { lappend pairs [list $k $v] }
  foreach kv [lsort -index 1 -integer -decreasing $pairs] { puts $fh [join $kv \t] }
  puts $fh "total\t[llength $near]"
  close $fh
  puts "HDC-FLOW: paths by region in $rdir ([llength $near] endpoints below 1 ns)"
}

if {[info exists hdc_paths_lib]} { return }

source [file join [file dirname [info script]] common.tcl]
set cfg [hdc_config $argv]
set out [file normalize [dict get $cfg OUT]]
set xpr [file join $out vivado $hdc_project.xpr]
if {![file exists $xpr]} { error "project $xpr not found: run 'make impl' first" }
set_param general.maxThreads [dict get $cfg THREADS]
open_project $xpr
open_run impl_1
hdc_paths_by_region [file join $out reports]
close_project
