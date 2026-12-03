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
  foreach key [concat [hdc_design_keys] {OUT IP_REPO THREADS IMPL_STRATEGY POST_ROUTE_PHYS_OPT}] {
    if {![dict exists $cfg $key]} { error "configuration key $key is not set" }
  }
  return $cfg
}

# Keys that define the hardware: those of the V9 reference profile.
proc hdc_design_keys {} {
  global hdc_board_dir
  set hdc_profile [dict create]
  source [file join $hdc_board_dir configs v9.tcl]
  return [dict keys $hdc_profile]
}

# Design keys whose value differs from the V9 reference profile
# (configs/v9.tcl): each one selects expected/<key>.txt for the V9 checks.
proc hdc_v9_deltas {cfg} {
  global hdc_board_dir
  set hdc_profile [dict create]
  source [file join $hdc_board_dir configs v9.tcl]
  set deltas {}
  dict for {k v} $hdc_profile {
    if {[dict get $cfg $k] ne $v} { lappend deltas $k }
  }
  return $deltas
}

# Hook that limits the threads of the child run processes.
proc hdc_threads_hook {out threads} {
  set hook [file join $out vivado threads.tcl]
  set fh [open $hook w]
  puts $fh "set_param general.maxThreads $threads"
  close $fh
  return $hook
}

# Where a build comes from: tool version, board files, git commit of the tree.
proc hdc_write_provenance {out} {
  global hdc_repo hdc_board_part
  set commit unknown
  set dirty unknown
  catch {
    set commit [exec git -C $hdc_repo rev-parse HEAD]
    set dirty [expr {[exec git -C $hdc_repo status --porcelain] eq "" ? "no" : "yes"}]
  }
  set fh [open [file join $out provenance.txt] w]
  puts $fh "vivado=[version -short]"
  puts $fh "board_part=$hdc_board_part"
  puts $fh "git_commit=$commit"
  puts $fh "git_dirty=$dirty"
  close $fh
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
