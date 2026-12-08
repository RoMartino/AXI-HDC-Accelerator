# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
#
# Package the HDC accelerator as a Vivado IP directly from the RTL sources.
# The generated component.xml references the files in the source tree (no
# copies), so the IP always matches the checked-out RTL.
#
# Usage:
#   vivado -mode batch -source ip/package_ip.tcl -tclargs RTL=hdl|rtl VLNV=<v:l:n:v> OUT=<dir>
#
#   RTL=hdl  legacy RTL (hdl/), top HDC_HW_Accelerator_v1_0_wrapper.
#   RTL=rtl  v2 RTL (rtl/), top hdc_accel_top.
#   VLNV     vendor:library:name:version of the IP.  The values used by the
#            board flow live in fpga/zybo-z7-20/configs/<profile>.tcl (IP_VLNV);
#            the Makefile passes them through fpga/zybo-z7-20/tcl/ip.tcl.
#   OUT      output directory (component.xml, xgui/); add it to ip_repo_paths.
# See ip/README.md.

set repo [file normalize [file join [file dirname [info script]] ..]]
set part xc7z020clg400-1

if {[version -short] ne "2022.1"} {
  error "This flow is validated with Vivado 2022.1 only (found [version -short])"
}

set args [dict create]
foreach a $argv {
  set i [string first = $a]
  if {$i < 1} { error "bad argument '$a' (expected KEY=VALUE)" }
  dict set args [string range $a 0 [expr {$i - 1}]] [string range $a [expr {$i + 1}] end]
}
foreach key {RTL VLNV OUT} {
  if {![dict exists $args $key]} { error "$key=<value> is required" }
}
set rtl [dict get $args RTL]
set out [file normalize [dict get $args OUT]]

switch -- $rtl {
  hdl {
    set top      HDC_HW_Accelerator_v1_0_wrapper
    set display  "HDC HW Accelerator (legacy RTL)"
    # The legacy top wrapper was packaged as VHDL-93 in V9; the rest is VHDL-2008.
    set vhdl93   [list HDC_HW_Accelerator_v1_0_wrapper.vhd]
    set cb_values {4 8 16 32}
  }
  rtl {
    set top      hdc_accel_top
    set display  "HDC accelerator v2"
    # The packager does not fully support a VHDL-2008 top file (critical
    # warning IP_Flow 19-5655).  hdc_accel_top.vhd uses no VHDL-2008 feature:
    # it is packaged as VHDL-93, like the legacy wrapper; the rest stays 2008.
    set vhdl93   [list hdc_accel_top.vhd]
    # COUNTER_BITS 32 is rejected by the elaboration checks of hdc_accel_top.
    set cb_values {4 8 16}
  }
  default { error "RTL must be hdl or rtl (got '$rtl')" }
}
set vlnv [dict get $args VLNV]
if {[llength [split $vlnv :]] != 4} { error "VLNV must be vendor:library:name:version (got '$vlnv')" }
lassign [split $vlnv :] vendor library name version

proc find_vhdl {dir} {
  set files [glob -nocomplain -types f -directory $dir *.vhd]
  foreach sub [glob -nocomplain -types d -directory $dir *] {
    set files [concat $files [find_vhdl $sub]]
  }
  return [lsort $files]
}

set src_dir [file join $repo $rtl]
set sources [find_vhdl $src_dir]
if {[llength $sources] == 0} { error "no VHDL sources in $src_dir" }

file delete -force $out
file mkdir $out
set tmp_project [file join $out .package_project]

create_project -force package_ip $tmp_project -part $part
set_property target_language VHDL [current_project]
add_files -norecurse $sources
set_property file_type {VHDL 2008} [get_files $sources]
foreach f $vhdl93 {
  set_property file_type VHDL [get_files -of_objects [current_fileset] */$f]
}
set_property top $top [current_fileset]
update_compile_order -fileset sources_1

ipx::package_project -root_dir $out -vendor $vendor -library $library \
  -taxonomy /UserIP -import_files false -set_current true
set core [ipx::current_core]

# Vivado 2022.1 copies sources from outside root_dir into root_dir/src even with
# -import_files false.  Point every file entry back to the source tree (path
# relative to component.xml) and drop the copies.
proc relative_path {from_dir to_file} {
  set a [file split [file normalize $from_dir]]
  set b [file split [file normalize $to_file]]
  set i 0
  while {$i < [llength $a] && $i < [llength $b] && [lindex $a $i] eq [lindex $b $i]} {
    incr i
  }
  set parts [lrepeat [expr {[llength $a] - $i}] ..]
  return [join [concat $parts [lrange $b $i end]] /]
}
set by_name [dict create]
foreach s $sources {
  set base [file tail $s]
  if {[dict exists $by_name $base]} { error "duplicate source file name $base" }
  dict set by_name $base $s
}
foreach fg [ipx::get_file_groups -of_objects $core] {
  foreach f [ipx::get_files -of_objects $fg] {
    set fname [get_property name $f]
    if {![string match src/* $fname]} { continue }
    set base [file tail $fname]
    if {![dict exists $by_name $base]} { error "unexpected packaged file $fname" }
    set_property name [relative_path $out [dict get $by_name $base]] $f
  }
}
file delete -force [file join $out src]
set_property name $name $core
set_property version $version $core
set_property display_name $display $core
set_property description "$display, packaged from $rtl/ by ip/package_ip.tcl" $core
set_property supported_families {zynq Production} $core

# Bus interfaces as in V9: only the AXI4-Lite slave, the two streams and their
# clock/reset.  clk_i/rst_ni (legacy) stay plain ports.
foreach plain {clk_i rst_ni CLK_I RST_NI} {
  if {[ipx::get_bus_interfaces -quiet $plain -of_objects $core] ne ""} {
    ipx::remove_bus_interface $plain $core
  }
}
foreach required {s00_axi s_axis m_axis s00_axi_aclk s00_axi_aresetn} {
  if {[ipx::get_bus_interfaces -quiet $required -of_objects $core] eq ""} {
    error "bus interface $required was not inferred"
  }
}
# V9 names the data interfaces in upper case (S00_AXI, S_AXIS, M_AXIS).
foreach {inferred v9name} {s00_axi S00_AXI s_axis S_AXIS m_axis M_AXIS} {
  set bi [ipx::get_bus_interfaces $inferred -of_objects $core]
  set_property name $v9name $bi
  set_property display_name $v9name $bi
}
set mm [ipx::get_memory_maps s00_axi -of_objects $core]
set_property name S00_AXI $mm
set_property display_name S00_AXI $mm
set_property slave_memory_map_ref S00_AXI [ipx::get_bus_interfaces S00_AXI -of_objects $core]
set clkif [ipx::get_bus_interfaces s00_axi_aclk -of_objects $core]
set assoc [ipx::get_bus_parameters -quiet ASSOCIATED_BUSIF -of_objects $clkif]
if {$assoc eq ""} { set assoc [ipx::add_bus_parameter ASSOCIATED_BUSIF $clkif] }
set_property value S00_AXI:S_AXIS:M_AXIS $assoc

# v2: irq_o is a level-sensitive interrupt (rtl/regmap.yaml, "Interrupt").  As
# an interrupt interface with SENSITIVITY LEVEL_HIGH, the hardware handoff
# records the line type on IRQ_F2P, as it does for the AXI DMA interrupts
# (a plain port leaves it NULL there).
if {$rtl eq "rtl"} {
  if {[ipx::get_ports -quiet irq_o -of_objects $core] eq ""} {
    error "the v2 top has no irq_o port"
  }
  set irqif [ipx::add_bus_interface irq_o $core]
  set_property abstraction_type_vlnv xilinx.com:signal:interrupt_rtl:1.0 $irqif
  set_property bus_type_vlnv xilinx.com:signal:interrupt:1.0 $irqif
  set_property interface_mode master $irqif
  set pm [ipx::add_port_map INTERRUPT $irqif]
  set_property physical_name irq_o $pm
  set_property value LEVEL_HIGH [ipx::add_bus_parameter SENSITIVITY $irqif]
}

# Parameter validation: SIMD is a power of two (the legacy XML accepted 0).
proc restrict_list {core param values} {
  set p [ipx::get_user_parameters -quiet $param -of_objects $core]
  if {$p eq ""} { return }
  set_property value_validation_type list $p
  set_property value_validation_list $values $p
}
restrict_list $core SIMD {1 2 4 8 16 32}
restrict_list $core COUNTER_BITS $cb_values
foreach param {SPM_NUM ADDR_WIDTH} {
  set p [ipx::get_user_parameters -quiet $param -of_objects $core]
  if {$p ne ""} {
    set_property value_validation_type range_long $p
    set_property value_validation_range_minimum 1 $p
    set_property value_validation_range_maximum 32 $p
  }
}

ipx::create_xgui_files $core
ipx::update_checksums $core
ipx::check_integrity $core
ipx::save_core $core
close_project
file delete -force $tmp_project

puts "HDC-FLOW: packaged $vlnv from $src_dir into $out"
