# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
#
# One step of the flow on the project created by project.tcl.
#
# Usage: vivado -mode batch -source tcl/run.tcl -tclargs STEP=<step> PROFILE=... KEY=VALUE...
#   STEP=synth      synthesis (synth_1, global mode, one job)
#   STEP=impl       implementation (impl_1) up to route_design, or up to the
#                   post-route phys_opt_design when POST_ROUTE_PHYS_OPT=1;
#                   IMPL_STRATEGY other than "default" selects a Vivado strategy
#   STEP=reports    OUT/reports/: utilization, timing, power, DRC, summary.tsv,
#                   top_paths.tsv/.rpt (the ten worst setup paths)
#   STEP=bitstream  write_bitstream; copies OUT/hdc_zybo.bit (the Makefile runs it
#                   only after the timing gate)
#   STEP=xsa        OUT/hdc_zybo.xsa (fixed platform, bitstream included)
#   STEP=xsa-presynth OUT/hdc_zybo_presynth.xsa right after the project step
#                   (no bitstream, no resources): input of "make bd-check"

source [file join [file dirname [info script]] common.tcl]
set args [hdc_parse_args $argv]
set step [dict get $args STEP]
dict unset args STEP
set argv2 {}
dict for {k v} $args { lappend argv2 "$k=$v" }
set cfg [hdc_config $argv2]
set out [file normalize [dict get $cfg OUT]]
set xpr [file join $out vivado $hdc_project.xpr]
if {![file exists $xpr]} { error "project $xpr not found: run 'make project' first" }
set_param general.maxThreads [dict get $cfg THREADS]

proc run_and_check {run to_step expected} {
  set r [get_runs $run]
  if {$to_step eq ""} {
    launch_runs $run -jobs 1
  } else {
    launch_runs $run -to_step $to_step -jobs 1
  }
  wait_on_run $r
  set status [get_property STATUS $r]
  puts "HDC-FLOW: $run status: $status"
  if {[string first $expected $status] < 0} {
    error "$run did not complete ($status); see [get_property DIRECTORY $r]/runme.log"
  }
}

proc copy_run_log {out run name} {
  file mkdir [file join $out logs]
  set log [file join [get_property DIRECTORY [get_runs $run]] runme.log]
  if {[file exists $log]} { file copy -force $log [file join $out logs $name] }
}

# Numbers that the comparison with V9 and docs/results.md need.
proc write_summary {out} {
  set util [report_utilization -return_string]
  set vals [dict create]
  foreach {key label} {LUT {Slice LUTs} FF {Slice Registers} BRAM {Block RAM Tile} DSP {DSPs}} {
    if {![regexp "\\|\\s*${label}\\*?\\s*\\|\\s*(\[0-9.\]+)" $util -> v]} {
      error "cannot find '$label' in the utilization report"
    }
    dict set vals $key $v
  }
  # Design Timing Summary: header line, dashes, then the values.
  set lines [split [report_timing_summary -no_detailed_paths -return_string] \n]
  set row -1
  for {set i 0} {$i < [llength $lines]} {incr i} {
    if {[regexp {^\s*WNS\(ns\)\s+TNS\(ns\)} [lindex $lines $i]]} { set row [expr {$i + 2}]; break }
  }
  set fields [regexp -all -inline {\S+} [lindex $lines $row]]
  if {$row < 0 || [llength $fields] < 12} { error "cannot parse the design timing summary" }
  lassign $fields wns tns tns_fail tns_tot whs ths ths_fail ths_tot wpws tpws tpws_fail
  foreach k {wns tns tns_fail whs ths ths_fail wpws tpws tpws_fail} {
    dict set vals [string toupper $k] [set $k]
  }
  # Cross-check with the worst setup and hold paths.
  dict set vals WNS_PATH [get_property SLACK [get_timing_paths -delay_type max -max_paths 1]]
  dict set vals WHS_PATH [get_property SLACK [get_timing_paths -delay_type min -max_paths 1]]
  # Setup endpoints with less than 1 ns of slack: an indication (same placement)
  # of what a 1 ns shorter period, e.g. 100 MHz instead of 90.909 MHz, would fail.
  dict set vals SETUP_ENDPOINTS_LT_1NS [llength [get_timing_paths -delay_type max \
    -max_paths 100000 -nworst 1 -slack_lesser_than 1.0]]
  report_drc -quiet -file [file join $out reports drc.rpt]
  foreach sev {Error {Critical Warning} Warning Advisory} {
    set n [llength [get_drc_violations -quiet -filter "SEVERITY == \"$sev\""]]
    dict set vals "DRC_[string map {{ } _} [string toupper $sev]]" $n
  }
  # clk_fpga_0: FCLK_CLK0, created by the processing_system7 constraints.
  set clk [get_clocks -quiet clk_fpga_0]
  if {$clk ne ""} { dict set vals FCLK0_PERIOD_NS [get_property PERIOD $clk] }
  set fh [open [file join $out reports summary.tsv] w]
  dict for {k v} $vals { puts $fh "$k\t$v" }
  close $fh
  return $vals
}

# The ten worst setup paths (one per endpoint), as a table: where the next
# timing work (100 MHz) has to look.
proc write_top_paths {out} {
  set paths [get_timing_paths -delay_type max -max_paths 10 -nworst 1 -unique_pins \
               -sort_by slack]
  set fh [open [file join $out reports top_paths.tsv] w]
  puts $fh [join {rank slack_ns requirement_ns datapath_ns logic_ns net_ns logic_levels
                  startpoint endpoint} \t]
  set rank 0
  foreach p $paths {
    puts $fh [join [list [incr rank] [get_property SLACK $p] [get_property REQUIREMENT $p] \
      [get_property DATAPATH_DELAY $p] [get_property DATAPATH_LOGIC_DELAY $p] \
      [get_property DATAPATH_NET_DELAY $p] [get_property LOGIC_LEVELS $p] \
      [get_property STARTPOINT_PIN $p] [get_property ENDPOINT_PIN $p]] \t]
  }
  close $fh
  report_timing -delay_type max -max_paths 10 -nworst 1 -unique_pins -sort_by slack \
    -input_pins -file [file join $out reports top_paths.rpt]
}

proc collect_critical_warnings {out} {
  set lines {}
  foreach log [lsort [glob -nocomplain [file join $out logs *.log]]] {
    set fh [open $log r]
    set n 0
    while {[gets $fh line] >= 0} {
      incr n
      if {[string match "CRITICAL WARNING:*" $line]} {
        lappend lines "[file tail $log]:$n: $line"
      }
    }
    close $fh
  }
  set fh [open [file join $out reports critical_warnings.txt] w]
  puts $fh [join $lines \n]
  close $fh
  return [llength $lines]
}

open_project $xpr
switch -- $step {
  synth {
    hdc_threads_hook $out [dict get $cfg THREADS]
    hdc_time_step $out synth {
      reset_run synth_1
      run_and_check synth_1 "" "synth_design Complete"
    }
    copy_run_log $out synth_1 synth_1.log
  }
  impl {
    # Run settings are applied here, not in the project, so that changing them
    # reruns the implementation only.  A strategy resets the step properties:
    # set it first.
    set r [get_runs impl_1]
    set strategy [dict get $cfg IMPL_STRATEGY]
    set_property strategy [expr {$strategy eq "default" ? "Vivado Implementation Defaults" : $strategy}] $r
    set physopt [dict get $cfg POST_ROUTE_PHYS_OPT]
    if {$physopt ni {0 1}} { error "POST_ROUTE_PHYS_OPT must be 0 or 1 (got $physopt)" }
    set_property STEPS.POST_ROUTE_PHYS_OPT_DESIGN.IS_ENABLED [expr {$physopt == 1}] $r
    set hook [hdc_threads_hook $out [dict get $cfg THREADS]]
    set_property STEPS.OPT_DESIGN.TCL.PRE $hook $r
    set_property STEPS.WRITE_BITSTREAM.TCL.PRE $hook $r
    # Up to the last step before write_bitstream ("-to_step" takes the
    # displayed step name in 2022.1).
    set last [expr {$physopt == 1 ? "phys_opt_design (Post-Route)" : "route_design"}]
    hdc_time_step $out impl {
      reset_run impl_1
      run_and_check impl_1 $last "Complete"
    }
    copy_run_log $out impl_1 impl_1.log
  }
  bitstream {
    hdc_threads_hook $out [dict get $cfg THREADS]
    hdc_time_step $out bitstream {
      run_and_check impl_1 write_bitstream "write_bitstream Complete"
    }
    copy_run_log $out impl_1 impl_1_bitstream.log
    collect_critical_warnings $out
    set bit [file join [get_property DIRECTORY [get_runs impl_1]] ${hdc_bd_name}_wrapper.bit]
    file copy -force $bit [file join $out $hdc_project.bit]
    puts "HDC-FLOW: wrote [file join $out $hdc_project.bit]"
  }
  xsa {
    hdc_time_step $out xsa {
      # With the implemented design open, sysdef.xml records the used resources.
      open_run impl_1
      write_hw_platform -fixed -include_bit -force -file [file join $out $hdc_project.xsa]
    }
    puts "HDC-FLOW: wrote [file join $out $hdc_project.xsa]"
    # The reports step precedes the bitstream: list its warnings again.
    file mkdir [file join $out reports]
    collect_critical_warnings $out
  }
  xsa-presynth {
    hdc_time_step $out xsa-presynth {
      write_hw_platform -fixed -force -file [file join $out ${hdc_project}_presynth.xsa]
    }
    puts "HDC-FLOW: wrote [file join $out ${hdc_project}_presynth.xsa]"
  }
  reports {
    hdc_time_step $out reports {
      set rdir [file join $out reports]
      file mkdir $rdir
      open_run synth_1 -name synth_1
      report_utilization -file [file join $rdir utilization_synth.rpt]
      close_design
      open_run impl_1
      report_utilization -file [file join $rdir utilization.rpt]
      report_utilization -hierarchical -hierarchical_depth 4 \
        -file [file join $rdir utilization_hier.rpt]
      report_timing_summary -max_paths 20 -report_unconstrained \
        -file [file join $rdir timing_summary.rpt]
      report_power -file [file join $rdir power.rpt]
      report_methodology -file [file join $rdir methodology.rpt]
      report_clock_utilization -file [file join $rdir clock_utilization.rpt]
      write_top_paths $out
      set vals [write_summary $out]
      set ncw [collect_critical_warnings $out]
    }
    puts "HDC-FLOW: summary $vals"
    puts "HDC-FLOW: $ncw critical warnings listed in reports/critical_warnings.txt"
  }
  default { error "unknown STEP '$step'" }
}
close_project
