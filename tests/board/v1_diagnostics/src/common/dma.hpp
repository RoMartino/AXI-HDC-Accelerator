// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
// AXI DMA 7.1 in direct register mode (no scatter-gather), PG021.
//
// Differences from lib/src/hdc_class.cpp, on purpose:
//  * interrupts stay disabled in DMACR (the V9 IRQ_F2P lines are the DMA
//    interrupts, owned by the kernel xilinx_dma driver, whose handler would
//    acknowledge IOC before user space sees it);
//  * every wait has a timeout and returns the decoded status;
//  * the IRQ status bits are cleared (W1C) before each transfer so a stale IOC
//    from a previous transfer cannot be mistaken for completion.
#ifndef V1DIAG_DMA_HPP
#define V1DIAG_DMA_HPP

#include <stdint.h>

#include <string>

#include "platform.hpp"

namespace v1diag {

struct DmaStatus {
  uint32_t sr;          // raw DMASR
  uint32_t length;      // LENGTH register after completion (S2MM: bytes received)
  uint64_t elapsed_ns;  // from start to completion / timeout
  bool timed_out;
  DmaStatus() : sr(0), length(0), elapsed_ns(0), timed_out(false) {}
  bool ioc() const;
  bool error() const;
  bool ok() const { return !timed_out && ioc() && !error(); }
  std::string describe() const;  // e.g. "IOC|Idle" or "Halted|DMAIntErr|ErrIrq"
};

std::string decode_dmasr(uint32_t sr);

class AxiDma {
 public:
  explicit AxiDma(Platform& p) : p_(p) {
    t_start_[0] = t_start_[1] = 0;
    busy_[0] = busy_[1] = false;
  }
  // Soft reset of the whole AXI DMA (both channels). Throws on timeout.
  void reset();
  void mm2s_start(uint32_t phys, uint32_t len);
  void s2mm_start(uint32_t phys, uint32_t len);
  DmaStatus mm2s_wait(uint32_t timeout_us);
  DmaStatus s2mm_wait(uint32_t timeout_us);
  uint32_t mm2s_sr();
  uint32_t s2mm_sr();

 private:
  void start(uint32_t cr, uint32_t sr, uint32_t addr_reg, uint32_t len_reg, uint32_t phys, uint32_t len);
  DmaStatus wait(uint32_t sr_reg, uint32_t len_reg, uint32_t timeout_us);
  Platform& p_;
  uint64_t t_start_[2];
  bool busy_[2];  // a transfer was started and not yet seen complete/failed
};

}  // namespace v1diag

#endif
