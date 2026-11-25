# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
#
# Profile "v2": the v2 RTL (rtl/) on the V9 platform.  Same PS7, clock,
# address map and DMA/FIFO topology as V9 (configs/v9.tcl documents the keys),
# plus:
#   - DMA buffer length register widened to 23 bits (8 MiB per transfer);
#     the driver still splits and validates every transfer;
#   - performance counters enabled;
#   - accelerator interrupt on IRQ_F2P[2] (V9 leaves it unused);
#   - AXI GPIO bit 0 resets the whole stream path (both FIFOs and the
#     accelerator), so that software can drain stale stream data after an
#     aborted transfer (V9 resets the FIFOs only with the system reset).
# ACCEL_IRQ and IP_VLNV must match the ports and packaging of rtl/hdc_accel_top
# (set by package P4; override from make if they change).
set hdc_profile [dict create \
  RTL           rtl \
  SIMD          16 \
  CB            16 \
  AW            16 \
  SPM_NUM       4 \
  PERF          true \
  DMA_LEN_WIDTH 23 \
  ACCEL_IRQ     irq_o \
  FIFO_DEPTH    1024 \
  DMA_BURST     32 \
  FCLK0_MHZ     v9 \
  STREAM_RESET  gpio \
  IP_VLNV       RoMartino:hdc:hdc_accel:2.0 \
]
