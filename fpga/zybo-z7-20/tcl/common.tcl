# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
#
# Shared helpers of the Zybo Z7-20 flow: board constants, argument parsing,
# build configuration and step timing.  Sourced by the other scripts in tcl/.

set hdc_board_dir [file normalize [file join [file dirname [info script]] ..]]
set hdc_repo      [file normalize [file join $hdc_board_dir .. ..]]

set hdc_part        xc7z020clg400-1
set hdc_board_part  digilentinc.com:zybo-z7-20:part0:1.2
set hdc_project     hdc_zybo
set hdc_bd_name     design_1

if {[version -short] ne "2022.1"} {
  error "This flow is validated with Vivado 2022.1 only (found [version -short])"
}

# Parse "KEY=VALUE" words of argv into a dict.
proc hdc_parse_args {argv} {
  set d [dict create]
  foreach a $argv {
    set i [string first = $a]
    if {$i < 1} { error "bad argument '$a' (expected KEY=VALUE)" }
    dict set d [string range $a 0 [expr {$i - 1}]] [string range $a [expr {$i + 1}] end]
  }
  return $d
}

# Build configuration: profile defaults (configs/<PROFILE>.tcl) overridden by
# the KEY=VALUE arguments.  Every key a script needs must end up defined.
proc hdc_config {argv} {
  global hdc_board_dir
  set args [hdc_parse_args $argv]
  if {![dict exists $args PROFILE]} { error "PROFILE=<name> is required" }
  set profile_file [file join $hdc_board_dir configs "[dict get $args PROFILE].tcl"]
  if {![file exists $profile_file]} { error "unknown profile: $profile_file" }
  set hdc_profile [dict create]
  source $profile_file
  set cfg [dict merge $hdc_profile $args]
  foreach key {RTL SIMD CB AW SPM_NUM PERF DMA_LEN_WIDTH ACCEL_IRQ FIFO_DEPTH
               DMA_BURST FCLK0_MHZ IP_VLNV OUT IP_REPO THREADS IMPL_STRATEGY STREAM_RESET} {
    if {![dict exists $cfg $key]} { error "configuration key $key is not set" }
  }
  return $cfg
}

# Record the wall-clock time of a flow step in OUT/times.tsv.
proc hdc_time_step {out step script} {
  set t0 [clock seconds]
  uplevel 1 $script
  set dt [expr {[clock seconds] - $t0}]
  set fh [open [file join $out times.tsv] a]
  puts $fh "$step\t$dt\t[clock format $t0 -format {%Y-%m-%dT%H:%M:%S}]"
  close $fh
  puts "HDC-FLOW: step $step took $dt s"
}
