# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
#
# Parametric block design of the HDC accelerator system on the Zybo Z7-20.
#
# The topology, IP configuration and address map reproduce the deployed V9
# hardware export (petalinux/hw/ZYNQ_HDC_HW_ACCL_V9.xsa, design_1.hwh), so that
# a new bitstream works with the V9 FSBL, U-Boot, device tree and kernel:
#
#   PS7 M_AXI_GP0 -> ps7_0_axi_periph -> M00 axi_gpio_0      0x41200000 / 64K
#                                        M01 accelerator     0x40000000 / 4K
#                                        M02 axi_dma_0 (lite) 0x40400000 / 64K
#   axi_dma_0 MM2S -> AXI_STREAM_PS_TO_PL -> accelerator s_axis
#   accelerator m_axis -> AXI_STREAM_PL_TO_PS -> axi_dma_0 S2MM
#   axi_dma_0 M_AXI_MM2S/S2MM -> axi_mem_intercon -> S_AXI_HP0..3
#     (HP0 0x00000000, HP1 0x10000000, HP3 0x20000000, HP2 0x30000000; 256 MiB)
#   IRQ_F2P[0] = mm2s_introut, IRQ_F2P[1] = s2mm_introut, IRQ_F2P[2] = optional
#     accelerator interrupt (ACCEL_IRQ, not present in V9)
#   axi_gpio_0 gpio_io_o[0] -> accelerator rst_ni and external port rst_status_0
#     (STREAM_RESET=system, V9); with STREAM_RESET=gpio (v2) it resets the whole
#     stream path: both FIFOs and the accelerator core (rst_ni), through
#     stream_rst_and (gpio_io_o[0] AND peripheral_aresetn)
#   The accelerator IP must have the interfaces S00_AXI, S_AXIS, M_AXIS and the
#   ports of its RTL tree (error otherwise):
#     RTL=hdl  clk_i, s00_axi_aclk, s00_axi_aresetn, rst_ni (legacy wrapper,
#              two clock inputs, both on FCLK_CLK0)
#     RTL=rtl  s00_axi_aclk (the only clock), s00_axi_aresetn, rst_ni; no clk_i.
#              Outputs: irq_o (level, ACCEL_IRQ of profile v2), busy_o and
#              load_store_busy_o (unconnected, like the legacy done/busy ports)
#   Single clock FCLK_CLK0 (90.909 MHz), single reset rst_ps7_0_50M.
#
# Entry point: hdc_create_bd <design name> <configuration dict>
# (keys documented in configs/v9.tcl).

source [file join [file dirname [info script]] ps7_v9.tcl]

proc hdc_bd_pin {path} {
  set p [get_bd_pins -quiet $path]
  if {$p eq ""} { error "block design pin $path does not exist" }
  return $p
}

proc hdc_create_bd {name cfg} {
  foreach key {RTL SIMD CB AW SPM_NUM PERF DMA_LEN_WIDTH ACCEL_IRQ FIFO_DEPTH DMA_BURST
               FCLK0_MHZ IP_VLNV STREAM_RESET} {
    set $key [dict get $cfg $key]
  }
  # Clock inputs of the accelerator, all driven by FCLK_CLK0.
  switch -- $RTL {
    hdl     { set hdc_clocks {s00_axi_aclk clk_i} }
    rtl     { set hdc_clocks {s00_axi_aclk} }
    default { error "RTL must be hdl or rtl (got $RTL)" }
  }
  if {$SIMD < 1 || $SIMD > 32 || ($SIMD & ($SIMD - 1)) != 0} {
    error "SIMD must be a power of two in 1..32 (got $SIMD)"
  }
  if {$DMA_LEN_WIDTH < 8 || $DMA_LEN_WIDTH > 26} {
    error "DMA_LEN_WIDTH must be in 8..26 (got $DMA_LEN_WIDTH)"
  }
  if {$STREAM_RESET ni {system gpio}} {
    error "STREAM_RESET must be system or gpio (got $STREAM_RESET)"
  }
  # The stream is SIMD 32-bit words wide; the DMA needs at least 32 bits.
  set stream_bits  [expr {$SIMD * 32}]
  set stream_bytes [expr {$SIMD * 4}]

  create_bd_design $name
  current_bd_design $name

  # ---- External ports -------------------------------------------------------
  create_bd_intf_port -mode Master -vlnv xilinx.com:interface:ddrx_rtl:1.0 DDR
  create_bd_intf_port -mode Master \
    -vlnv xilinx.com:display_processing_system7:fixedio_rtl:1.0 FIXED_IO
  create_bd_port -dir O -from 0 -to 0 rst_status_0

  # ---- Processing system: configuration identical to V9 ---------------------
  set ps [create_bd_cell -type ip -vlnv xilinx.com:ip:processing_system7:5.5 \
            processing_system7_0]
  set_property -dict [ps7_v9_config] $ps
  if {$FCLK0_MHZ ne "v9"} {
    # A FCLK0 other than V9's: the PS7 and its ps7_init change (only FCLK0, see
    # expected/fclk0_mhz.txt); the V9 FSBL of BOOT.BIN still programs 90.909 MHz.
    # Vivado picks the divisors: 100 MHz = IO PLL / 5 / 2 (FPGA0_CLK_CTRL
    # 0x00200500).  Forcing 10 x 1 needs PCW_OVERRIDE_BASIC_CLOCK, which also
    # rewrites the DDR controller timings of ps7_init: not done (the JTAG bench
    # sets 0x00100A00 itself, docs/hardware-build.md).
    set_property CONFIG.PCW_FPGA0_PERIPHERAL_FREQMHZ $FCLK0_MHZ $ps
  }

  # ---- Accelerator ----------------------------------------------------------
  set hdc [create_bd_cell -type ip -vlnv $IP_VLNV HDC_HW_Accelerator_v_0]
  # The accelerator must expose the ports and interfaces of its RTL tree: no
  # silent fallback for a different port set.
  foreach pin [concat $hdc_clocks {rst_ni s00_axi_aresetn}] { hdc_bd_pin $hdc/$pin }
  if {$RTL eq "rtl" && [get_bd_pins -quiet $hdc/clk_i] ne ""} {
    error "IP $IP_VLNV has a clk_i port: the v2 top (RTL=rtl) has the single clock s00_axi_aclk"
  }
  foreach busif {S00_AXI S_AXIS M_AXIS} {
    if {[get_bd_intf_pins -quiet $hdc/$busif] eq ""} {
      error "IP $IP_VLNV has no interface $busif"
    }
  }
  set generics [list SPM_NUM $SPM_NUM ADDR_WIDTH $AW SIMD $SIMD \
                     COUNTER_BITS $CB PERFORMANCE_COUNTER $PERF]
  foreach {k v} $generics {
    if {[lsearch -exact [list_property $hdc] CONFIG.$k] < 0} {
      error "IP $IP_VLNV has no parameter $k"
    }
  }
  set cfg_list {}
  foreach {k v} $generics { lappend cfg_list CONFIG.$k $v }
  set_property -dict $cfg_list $hdc

  # ---- Stream FIFOs ---------------------------------------------------------
  foreach fifo {AXI_STREAM_PL_TO_PS AXI_STREAM_PS_TO_PL} {
    set f [create_bd_cell -type ip -vlnv xilinx.com:ip:axis_data_fifo:2.0 $fifo]
    set_property -dict [list \
      CONFIG.TDATA_NUM_BYTES $stream_bytes \
      CONFIG.FIFO_DEPTH $FIFO_DEPTH \
      CONFIG.FIFO_MEMORY_TYPE {auto} \
      CONFIG.HAS_TLAST {1} \
      CONFIG.HAS_TKEEP {0} \
      CONFIG.HAS_TSTRB {0} \
      CONFIG.HAS_AEMPTY {0} \
      CONFIG.HAS_AFULL {0} \
      CONFIG.HAS_PROG_EMPTY {0} \
      CONFIG.HAS_PROG_FULL {0} \
      CONFIG.HAS_RD_DATA_COUNT {0} \
      CONFIG.HAS_WR_DATA_COUNT {0} \
      CONFIG.IS_ACLK_ASYNC {0} \
    ] $f
    if {$FIFO_DEPTH >= 512} {
      # V9 records these thresholds although the programmable flags are
      # disabled (unused); they can only be set while the flags are enabled.
      set_property -dict [list CONFIG.HAS_PROG_EMPTY {1} CONFIG.HAS_PROG_FULL {1}] $f
      set_property -dict [list CONFIG.PROG_EMPTY_THRESH {251} CONFIG.PROG_FULL_THRESH {16}] $f
      set_property -dict [list CONFIG.HAS_PROG_EMPTY {0} CONFIG.HAS_PROG_FULL {0}] $f
    }
  }

  # ---- AXI DMA, direct register mode ---------------------------------------
  set dma [create_bd_cell -type ip -vlnv xilinx.com:ip:axi_dma:7.1 axi_dma_0]
  set_property -dict [list \
    CONFIG.c_include_sg {0} \
    CONFIG.c_sg_length_width $DMA_LEN_WIDTH \
    CONFIG.c_sg_include_stscntrl_strm {0} \
    CONFIG.c_micro_dma {0} \
    CONFIG.c_include_mm2s {1} \
    CONFIG.c_include_s2mm {1} \
    CONFIG.c_m_axi_mm2s_data_width $stream_bits \
    CONFIG.c_m_axis_mm2s_tdata_width $stream_bits \
    CONFIG.c_m_axi_s2mm_data_width $stream_bits \
    CONFIG.c_s_axis_s2mm_tdata_width $stream_bits \
    CONFIG.c_mm2s_burst_size $DMA_BURST \
    CONFIG.c_s2mm_burst_size $DMA_BURST \
  ] $dma

  # ---- AXI GPIO: 1-bit output, drives the accelerator reset (V9) -----------
  set gpio [create_bd_cell -type ip -vlnv xilinx.com:ip:axi_gpio:2.0 axi_gpio_0]
  # Channel 2 is disabled, but V9 records these channel-2 values: they can only
  # be set while the GPIO is dual.
  set_property CONFIG.C_IS_DUAL {1} $gpio
  set_property -dict [list CONFIG.C_ALL_OUTPUTS_2 {1} CONFIG.C_DOUT_DEFAULT_2 {0xFFFFFFFF}] $gpio
  set_property -dict [list \
    CONFIG.USE_BOARD_FLOW {true} \
    CONFIG.GPIO_BOARD_INTERFACE {Custom} \
    CONFIG.C_GPIO_WIDTH {1} \
    CONFIG.C_ALL_INPUTS {0} \
    CONFIG.C_ALL_OUTPUTS {1} \
    CONFIG.C_DOUT_DEFAULT {0x0000FFFF} \
    CONFIG.C_IS_DUAL {0} \
    CONFIG.C_GPIO2_WIDTH {32} \
  ] $gpio

  # ---- Interconnects, reset, interrupt concatenation ------------------------
  set periph [create_bd_cell -type ip -vlnv xilinx.com:ip:axi_interconnect:2.1 \
                ps7_0_axi_periph]
  set_property CONFIG.NUM_MI {3} $periph
  set memic [create_bd_cell -type ip -vlnv xilinx.com:ip:axi_interconnect:2.1 \
               axi_mem_intercon]
  set_property -dict [list CONFIG.NUM_SI {2} CONFIG.NUM_MI {4}] $memic
  set rst [create_bd_cell -type ip -vlnv xilinx.com:ip:proc_sys_reset:5.0 rst_ps7_0_50M]
  set irq [create_bd_cell -type ip -vlnv xilinx.com:ip:xlconcat:2.1 xlconcat_0]
  set num_irq [expr {$ACCEL_IRQ eq "none" ? 2 : 3}]
  set_property CONFIG.NUM_PORTS $num_irq $irq

  # ---- Interface connections ------------------------------------------------
  connect_bd_intf_net [get_bd_intf_ports DDR] [get_bd_intf_pins $ps/DDR]
  connect_bd_intf_net [get_bd_intf_ports FIXED_IO] [get_bd_intf_pins $ps/FIXED_IO]
  connect_bd_intf_net [get_bd_intf_pins $ps/M_AXI_GP0] [get_bd_intf_pins $periph/S00_AXI]
  connect_bd_intf_net [get_bd_intf_pins $periph/M00_AXI] [get_bd_intf_pins $gpio/S_AXI]
  connect_bd_intf_net [get_bd_intf_pins $periph/M01_AXI] [get_bd_intf_pins $hdc/S00_AXI]
  connect_bd_intf_net [get_bd_intf_pins $periph/M02_AXI] [get_bd_intf_pins $dma/S_AXI_LITE]
  connect_bd_intf_net [get_bd_intf_pins $dma/M_AXIS_MM2S] \
                      [get_bd_intf_pins AXI_STREAM_PS_TO_PL/S_AXIS]
  connect_bd_intf_net [get_bd_intf_pins AXI_STREAM_PS_TO_PL/M_AXIS] \
                      [get_bd_intf_pins $hdc/S_AXIS]
  connect_bd_intf_net [get_bd_intf_pins $hdc/M_AXIS] \
                      [get_bd_intf_pins AXI_STREAM_PL_TO_PS/S_AXIS]
  connect_bd_intf_net [get_bd_intf_pins AXI_STREAM_PL_TO_PS/M_AXIS] \
                      [get_bd_intf_pins $dma/S_AXIS_S2MM]
  connect_bd_intf_net [get_bd_intf_pins $dma/M_AXI_MM2S] [get_bd_intf_pins $memic/S00_AXI]
  connect_bd_intf_net [get_bd_intf_pins $dma/M_AXI_S2MM] [get_bd_intf_pins $memic/S01_AXI]
  foreach i {0 1 2 3} {
    connect_bd_intf_net [get_bd_intf_pins $memic/M0${i}_AXI] \
                        [get_bd_intf_pins $ps/S_AXI_HP${i}]
  }

  # ---- Clock: everything on FCLK_CLK0 ---------------------------------------
  set clk_pins [list $ps/M_AXI_GP0_ACLK $ps/S_AXI_HP0_ACLK $ps/S_AXI_HP1_ACLK \
    $ps/S_AXI_HP2_ACLK $ps/S_AXI_HP3_ACLK \
    $periph/ACLK $periph/S00_ACLK $periph/M00_ACLK $periph/M01_ACLK $periph/M02_ACLK \
    $memic/ACLK $memic/S00_ACLK $memic/S01_ACLK \
    $memic/M00_ACLK $memic/M01_ACLK $memic/M02_ACLK $memic/M03_ACLK \
    $rst/slowest_sync_clk $gpio/s_axi_aclk \
    $dma/s_axi_lite_aclk $dma/m_axi_mm2s_aclk $dma/m_axi_s2mm_aclk \
    AXI_STREAM_PS_TO_PL/s_axis_aclk AXI_STREAM_PL_TO_PS/s_axis_aclk]
  foreach p $hdc_clocks { lappend clk_pins $hdc/$p }
  set clk_objs {}
  foreach p $clk_pins { lappend clk_objs [hdc_bd_pin $p] }
  connect_bd_net [hdc_bd_pin $ps/FCLK_CLK0] {*}$clk_objs

  # ---- Resets ---------------------------------------------------------------
  connect_bd_net [hdc_bd_pin $ps/FCLK_RESET0_N] [hdc_bd_pin $rst/ext_reset_in]
  set rst_pins [list $periph/ARESETN $periph/S00_ARESETN $periph/M00_ARESETN \
    $periph/M01_ARESETN $periph/M02_ARESETN \
    $memic/ARESETN $memic/S00_ARESETN $memic/S01_ARESETN \
    $memic/M00_ARESETN $memic/M01_ARESETN $memic/M02_ARESETN $memic/M03_ARESETN \
    $gpio/s_axi_aresetn $dma/axi_resetn]
  set stream_pins [list AXI_STREAM_PS_TO_PL/s_axis_aresetn AXI_STREAM_PL_TO_PS/s_axis_aresetn]
  # The AXI-Lite slave of the accelerator always follows the system reset, like
  # its interconnect port (ps7_0_axi_periph/M01_ARESETN); its core reset rst_ni
  # comes from GPIO bit 0.
  lappend rst_pins $hdc/s00_axi_aresetn
  set gpio_targets [list rst_status_0]
  if {$STREAM_RESET eq "system"} {
    # V9: the FIFOs follow the system reset only; GPIO bit 0 is the
    # accelerator's software reset (also exported on rst_status_0).
    lappend rst_pins {*}$stream_pins
    lappend gpio_targets $hdc/rst_ni
  } else {
    # v2: GPIO bit 0 low (or the system reset) resets both FIFOs and the
    # accelerator, so that software can drain stale stream data after an
    # aborted transfer.
    set sand [create_bd_cell -type ip -vlnv xilinx.com:ip:util_vector_logic:2.0 stream_rst_and]
    set_property -dict [list CONFIG.C_OPERATION {and} CONFIG.C_SIZE {1}] $sand
    lappend rst_pins $sand/Op1
    lappend gpio_targets $sand/Op2
    set stream_targets [concat $stream_pins [list $hdc/rst_ni]]
    set objs {}
    foreach p $stream_targets { lappend objs [hdc_bd_pin $p] }
    connect_bd_net [hdc_bd_pin $sand/Res] {*}$objs
  }
  set rst_objs {}
  foreach p $rst_pins { lappend rst_objs [hdc_bd_pin $p] }
  connect_bd_net [hdc_bd_pin $rst/peripheral_aresetn] {*}$rst_objs
  set objs [list [get_bd_ports rst_status_0]]
  foreach p [lrange $gpio_targets 1 end] { lappend objs [hdc_bd_pin $p] }
  connect_bd_net [hdc_bd_pin $gpio/gpio_io_o] {*}$objs

  # ---- Interrupts -----------------------------------------------------------
  connect_bd_net [hdc_bd_pin $dma/mm2s_introut] [hdc_bd_pin $irq/In0]
  connect_bd_net [hdc_bd_pin $dma/s2mm_introut] [hdc_bd_pin $irq/In1]
  if {$ACCEL_IRQ ne "none"} {
    connect_bd_net [hdc_bd_pin $hdc/$ACCEL_IRQ] [hdc_bd_pin $irq/In2]
  }
  connect_bd_net [hdc_bd_pin $irq/dout] [hdc_bd_pin $ps/IRQ_F2P]

  # ---- Address map (identical to V9) ----------------------------------------
  set gp0 [get_bd_addr_spaces $ps/Data]
  assign_bd_address -offset 0x40000000 -range 0x00001000 -target_address_space $gp0 \
    [get_bd_addr_segs $hdc/S00_AXI/reg0] -force
  assign_bd_address -offset 0x40400000 -range 0x00010000 -target_address_space $gp0 \
    [get_bd_addr_segs $dma/S_AXI_LITE/Reg] -force
  assign_bd_address -offset 0x41200000 -range 0x00010000 -target_address_space $gp0 \
    [get_bd_addr_segs $gpio/S_AXI/Reg] -force
  set hp_windows {HP0 0x00000000 HP1 0x10000000 HP3 0x20000000 HP2 0x30000000}
  foreach space {Data_MM2S Data_S2MM} {
    foreach {hp base} $hp_windows {
      assign_bd_address -offset $base -range 0x10000000 \
        -target_address_space [get_bd_addr_spaces $dma/$space] \
        [get_bd_addr_segs $ps/S_AXI_${hp}/${hp}_DDR_LOWOCM] -force
    }
  }

  validate_bd_design
  save_bd_design
}
