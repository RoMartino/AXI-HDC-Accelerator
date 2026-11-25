// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
// Register-level driver for the V9 HDC accelerator, written for diagnostics:
// nothing happens implicitly. Resets, DMA order and instruction issue style are
// explicit parameters so each diagnostic controls exactly when they happen.
#ifndef V1DIAG_ACCEL_HPP
#define V1DIAG_ACCEL_HPP

#include <stdint.h>

#include <string>

#include "dma.hpp"
#include "hwdefs.hpp"
#include "json.hpp"
#include "platform.hpp"
#include "ref.hpp"

namespace v1diag {

// How an instruction is issued.
enum IssueStyle {
  ISSUE_DRIVER,  // RD, RS1, RS2, INSTR, then INTERRUPT=2, INTERRUPT=1 (hdc_class.cpp)
  ISSUE_BARE     // RD, RS1, RS2, INSTR only
};

// HVMEMLD ordering.
enum LoadOrder {
  LOAD_DRIVER_ORDER,  // MM2S first and completed (data waits in the input FIFO), then HVMEMLD
  LOAD_INSTR_FIRST    // HVMEMLD first, then MM2S
};

// HVMEMSTR ordering.
enum StoreOrder {
  STORE_DRIVER_ORDER,  // HVMEMSTR first, S2MM programmed afterwards (hdc_class.cpp)
  STORE_S2MM_FIRST     // S2MM armed first, then HVMEMSTR (no FIFO dependency)
};

struct Counters {
  unsigned resets, loads, stores, instrs, dma_resets;
  Counters() : resets(0), loads(0), stores(0), instrs(0), dma_resets(0) {}
};

class Accel {
 public:
  Accel(Platform& p, AxiDma& dma, uint32_t settle_us, uint32_t dma_timeout_us)
      : p_(p), dma_(dma), settle_us_(settle_us), dma_timeout_us_(dma_timeout_us), gpio_readback_(-1) {}

  Platform& platform() { return p_; }
  AxiDma& dma() { return dma_; }

  // Reads SIMD / SPM_NUM / GPIO and checks they match V9. Read-only except for
  // the TEST scratch register (written and restored). Fills `out`.
  bool identity_ok(Json& out);

  // GPIO 0 -> 100 us -> 1. The read-back of the output register is verified
  // once it has been seen to work (first pulse decides; see gpio_readback()).
  void reset_pulse();
  const char* gpio_readback() const;  // "ok", "unsupported", "unknown"
  uint32_t gpio_value();
  void set_reg(uint32_t off, uint32_t v) { p_.accel().wr(off, v); }
  uint32_t reg(uint32_t off) { return p_.accel().rd(off); }

  void issue(uint32_t op, uint32_t rd, uint32_t rs1, uint32_t rs2, IssueStyle style);
  void settle() { p_.delay_us(settle_us_); }
  void settle_us(uint32_t us) { p_.delay_us(us); }

  // DMA paths. `words` must be a whole number of 64-byte rows. Throw HwError on
  // DMA timeout or error. tx_off/rx_off are byte offsets in the DDR buffers.
  DmaStatus load(uint32_t spm_addr, const Words& words, LoadOrder order, uint32_t tx_off = 0);
  DmaStatus store(uint32_t spm_addr, uint32_t nbytes, Words& out, StoreOrder order, uint32_t rx_off = 0);
  // Variants that only start the store (no S2MM) / only run the S2MM part.
  void store_issue_only(uint32_t spm_addr, uint32_t nbytes);
  DmaStatus s2mm_collect(uint32_t nbytes, Words& out, uint32_t rx_off, uint32_t timeout_us);

  // The "safe" usage of the driver: reset before and after each transfer.
  void safe_load(uint32_t spm_addr, const Words& words);
  // safe_load + read back + compare. Throws HwError when the data path does
  // not deliver the inputs a diagnostic relies on (verdict: inconclusive).
  void verified_load(uint32_t spm_addr, const Words& words);
  Words safe_store(uint32_t spm_addr, uint32_t nbytes);

  // Stream hygiene. The GPIO reset does NOT reset the two AXI-Stream FIFOs,
  // so leftovers from a previous transfer survive and poison later ones.
  unsigned drain_output(Json& log);  // S2MM until the PL->PS FIFO is empty
  unsigned sync_input(Json& log);    // marker method on the PS->PL FIFO
  // dma reset + accel reset + drain_output + sync_input + accel reset.
  Json clean_slate();

  // TX/RX buffer helpers (32-bit accesses only: the buffers are device memory).
  void tx_write(uint32_t off, const Words& w);
  Words rx_read(uint32_t off, uint32_t nwords);
  void rx_fill(uint32_t off, uint32_t nwords, uint32_t pattern);

  // Timing of back-to-back AXI-Lite writes to the TEST register (ns/write).
  double axi_write_ns(unsigned n);

  const Counters& counters() const { return c_; }
  Json counters_json() const;

 private:
  Platform& p_;
  AxiDma& dma_;
  uint32_t settle_us_;
  uint32_t dma_timeout_us_;
  int gpio_readback_;  // -1 unknown, 1 reads back the output, 0 always reads 0
  Counters c_;
};

// Scratch locations used by the hygiene routines (never used by tests).
const uint32_t SCRATCH_SPM_ADDR = 0x3FFC0u;  // last row of SPM_D
const uint32_t SCRATCH_TX_OFF = 0xF0000u;    // inside the 1 MiB TX window
const uint32_t SCRATCH_RX_OFF = 0xE0000u;    // 64 KiB inside the RX window

}  // namespace v1diag

#endif
