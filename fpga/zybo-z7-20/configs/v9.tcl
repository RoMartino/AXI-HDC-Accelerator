# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
#
# Profile "v9": the deployed V9 hardware, the reference the checks of every build compare
# against (each key that differs from it needs a file in expected/). Values from
# petalinux/hw/ZYNQ_HDC_HW_ACCL_V9.xsa (design_1.hwh). RTL hdl records that V9 was built from the
# v1 RTL, which left the tree in v2.0.0 (tag v1.0.0): the Makefile always builds RTL=rtl, so a
# build with PROFILE=v9 is the V9 platform around the v2 RTL (difference RTL, expected/rtl.txt).
# Any key can be overridden from make (KEY=VALUE); SIMD, CB, AW and RTL always
# come from the Makefile.
#
#   RTL            hdl (V9) | rtl  RTL tree packaged by ip/package_ip.tcl (builds: rtl only)
#   SIMD CB AW     accelerator generics SIMD, COUNTER_BITS, ADDR_WIDTH
#   SPM_NUM        number of scratchpad banks (generic SPM_NUM)
#   PERF           generic PERFORMANCE_COUNTER (true | false)
#   DMA_LEN_WIDTH  AXI DMA c_sg_length_width (buffer length register bits)
#   ACCEL_IRQ      accelerator output pin wired to IRQ_F2P[2], or "none"
#   FIFO_DEPTH     depth of the two AXI-Stream FIFOs (words of SIMD*32 bits)
#   DMA_BURST      AXI DMA MM2S/S2MM maximum burst length (beats)
#   FCLK0_MHZ      "v9" (keep the V9 PS7 clock request) or a frequency in MHz
#   IP_VLNV        VLNV of the packaged accelerator IP
#   STREAM_RESET   system: the stream FIFOs follow the system reset only and
#                  GPIO bit 0 resets the accelerator core (V9);
#                  gpio: GPIO bit 0, ANDed with the system reset, resets both
#                  FIFOs and the accelerator (v2)
set hdc_profile [dict create \
  RTL           hdl \
  SIMD          16 \
  CB            16 \
  AW            16 \
  SPM_NUM       4 \
  PERF          false \
  DMA_LEN_WIDTH 16 \
  ACCEL_IRQ     none \
  FIFO_DEPTH    1024 \
  DMA_BURST     32 \
  FCLK0_MHZ     v9 \
  STREAM_RESET  system \
  IP_VLNV       user.org:user:HDC_HW_Accelerator_v1_0_wrapper:1.0 \
]
