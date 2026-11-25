// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
// V9 hardware definitions (ZYNQ_HDC_HW_ACCL_V9.xsa, design_1.hwh).
//
// Every number here was checked against the hardware handoff of the deployed
// bitstream, not against automation/BD_*.tcl (which differs from V9: e.g. the
// TCL has 512-deep stream FIFOs and busy/load_store_busy on IRQ_F2P, while V9
// has 1024-deep FIFOs and the AXI DMA interrupts on IRQ_F2P).
#ifndef V1DIAG_HWDEFS_HPP
#define V1DIAG_HWDEFS_HPP

#include <stdint.h>

namespace v9 {

// ---------------------------------------------------------------- address map
const uint32_t ACCEL_PHYS = 0x40000000u;  // HDC accelerator AXI-Lite (4 KiB)
const uint32_t DMA_PHYS = 0x40400000u;    // AXI DMA 7.1, direct register mode
const uint32_t GPIO_PHYS = 0x41200000u;   // AXI GPIO, 1-bit output -> rst_ni
const uint32_t SLCR_PHYS = 0xF8000000u;   // Zynq SLCR (read-only use: clocks)
const uint32_t L2C_PHYS = 0xF8F02000u;    // L2C-310 (use: Cache Sync register only)
const uint32_t L2C_CACHE_SYNC = 0x730u;   // write 0 = drain buffers; bit 0 = busy
const uint32_t TX_PHYS = 0x30000000u;     // MM2S source buffer (reserved DDR)
const uint32_t RX_PHYS = 0x34000000u;     // S2MM destination buffer (reserved DDR)

const uint32_t REG_WINDOW = 0x1000u;      // we map one page per register block
const uint32_t BUF_WINDOW = 0x100000u;    // 1 MiB of each DDR buffer is enough

// ------------------------------------------------- accelerator register file
const uint32_t R_HVSIZE = 0x00;
const uint32_t R_HVTYPE = 0x04;
const uint32_t R_RS1 = 0x08;
const uint32_t R_RS2 = 0x0C;
const uint32_t R_RD = 0x10;
const uint32_t R_INSTR = 0x14;      // write: one-cycle pulse; read: always 0
const uint32_t R_HVCLASS = 0x18;
const uint32_t R_HDC_REQ = 0x1C;
const uint32_t R_RSIZE = 0x20;      // HVMEMSTR byte count (low 16 bits used)
const uint32_t R_WSIZE = 0x24;      // HVMEMLD byte count (low 16 bits used)
const uint32_t R_INTERRUPT = 0x28;  // bit1 clears the done FSM (done not wired)
const uint32_t R_SIMD = 0x2C;       // read-only generic
const uint32_t R_SPM_NUM = 0x30;    // read-only generic
const uint32_t R_TEST = 0x7C;       // scratch register

// one-hot opcodes (HDC_PKG.vhd)
const uint32_t OP_BIND = 0x01;
const uint32_t OP_BUNDLE = 0x02;
const uint32_t OP_CLIP = 0x04;
const uint32_t OP_PERM = 0x08;
const uint32_t OP_SIM = 0x10;
const uint32_t OP_SEARCH = 0x20;
const uint32_t OP_MEMLD = 0x40;
const uint32_t OP_MEMSTR = 0x80;

// generics of the V9 instance
const uint32_t SIMD = 16;
const uint32_t SPM_NUM = 4;
const uint32_t COUNTER_BITS = 16;
const uint32_t ROW_BYTES = SIMD * 4;          // 64 B per SPM row / stream beat
const uint32_t ROW_WORDS = SIMD;              // 16 words
const uint32_t SPM_BYTES = 0x10000u;          // ADDR_WIDTH = 16
const uint32_t SPM_ROWS = SPM_BYTES / ROW_BYTES;  // 1024
const uint32_t FIFO_BEATS = 1024;             // axis_data_fifo FIFO_DEPTH (V9)
const uint32_t MAX_XFER_BYTES = 0xFFC0u;      // 1023 beats: fits 16-bit lengths

// default HV geometry used by lib/ (config.hpp)
const uint32_t HV_BYTES = 128;                // 1024 bits
const uint32_t HV_WORDS = HV_BYTES / 4;
const uint32_t PL_FCLK0_HZ_EXPECTED = 90909090u;  // 1000 MHz IO PLL / 11
const uint32_t CONFIG_HPP_FREQUENCY = 110000000u; // lib/inc/config.hpp

enum Spm { SPM_A = 0, SPM_B = 1, SPM_C = 2, SPM_D = 3 };
inline uint32_t spm(Spm s, uint32_t off) { return (static_cast<uint32_t>(s) << 16) | (off & 0xFFFFu); }

// ------------------------------------------------------- AXI DMA (PG021 v7.1)
const uint32_t MM2S_DMACR = 0x00;
const uint32_t MM2S_DMASR = 0x04;
const uint32_t MM2S_SA = 0x18;
const uint32_t MM2S_LENGTH = 0x28;
const uint32_t S2MM_DMACR = 0x30;
const uint32_t S2MM_DMASR = 0x34;
const uint32_t S2MM_DA = 0x48;
const uint32_t S2MM_LENGTH = 0x58;

const uint32_t DMACR_RS = 1u << 0;
const uint32_t DMACR_RESET = 1u << 2;
const uint32_t DMACR_IRQ_MASK = 7u << 12;     // IOC / Dly / Err enables

const uint32_t DMASR_HALTED = 1u << 0;
const uint32_t DMASR_IDLE = 1u << 1;
const uint32_t DMASR_SGINCLD = 1u << 3;
const uint32_t DMASR_INTERR = 1u << 4;
const uint32_t DMASR_SLVERR = 1u << 5;
const uint32_t DMASR_DECERR = 1u << 6;
const uint32_t DMASR_IOC = 1u << 12;
const uint32_t DMASR_DLY = 1u << 13;
const uint32_t DMASR_ERRIRQ = 1u << 14;
const uint32_t DMASR_ERR_MASK = DMASR_INTERR | DMASR_SLVERR | DMASR_DECERR;
const uint32_t DMASR_IRQ_MASK = DMASR_IOC | DMASR_DLY | DMASR_ERRIRQ;
const uint32_t DMA_MAX_LEN = 0xFFFFu;         // c_sg_length_width = 16

// ------------------------------------------------------------------ AXI GPIO
const uint32_t GPIO_DATA = 0x00;              // bit 0 drives rst_ni (1 = run)

// ------------------------------------------- SLCR clock registers (read only)
const uint32_t SLCR_ARM_PLL_CTRL = 0x100;
const uint32_t SLCR_DDR_PLL_CTRL = 0x104;
const uint32_t SLCR_IO_PLL_CTRL = 0x108;
const uint32_t SLCR_PLL_STATUS = 0x10C;
const uint32_t SLCR_ARM_CLK_CTRL = 0x120;
const uint32_t SLCR_FPGA0_CLK_CTRL = 0x170;
const uint32_t SLCR_FPGA1_CLK_CTRL = 0x180;
const uint32_t SLCR_FPGA2_CLK_CTRL = 0x190;
const uint32_t SLCR_FPGA3_CLK_CTRL = 0x1A0;
const uint32_t PS_CLK_HZ_ZYBO = 33333333u;    // device tree ps-clk-frequency

// Offsets that the SLCR region is allowed to read; anything else is refused.
inline bool slcr_offset_allowed(uint32_t off) {
  switch (off) {
    case SLCR_ARM_PLL_CTRL: case SLCR_DDR_PLL_CTRL: case SLCR_IO_PLL_CTRL:
    case SLCR_PLL_STATUS: case SLCR_ARM_CLK_CTRL: case SLCR_FPGA0_CLK_CTRL:
    case SLCR_FPGA1_CLK_CTRL: case SLCR_FPGA2_CLK_CTRL: case SLCR_FPGA3_CLK_CTRL:
      return true;
    default:
      return false;
  }
}

}  // namespace v9

#endif
