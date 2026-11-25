// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
#include "dma.hpp"

#include <sstream>

#include "hwdefs.hpp"

namespace v1diag {

using namespace v9;

bool DmaStatus::ioc() const { return (sr & DMASR_IOC) != 0; }
bool DmaStatus::error() const { return (sr & (DMASR_ERR_MASK | DMASR_ERRIRQ)) != 0; }

std::string decode_dmasr(uint32_t sr) {
  static const struct {
    uint32_t bit;
    const char* name;
  } bits[] = {{DMASR_HALTED, "Halted"}, {DMASR_IDLE, "Idle"},       {DMASR_SGINCLD, "SGIncld"},
              {DMASR_INTERR, "DMAIntErr"}, {DMASR_SLVERR, "DMASlvErr"}, {DMASR_DECERR, "DMADecErr"},
              {1u << 8, "SGIntErr"},    {1u << 9, "SGSlvErr"},     {1u << 10, "SGDecErr"},
              {DMASR_IOC, "IOC"},       {DMASR_DLY, "DlyIrq"},     {DMASR_ERRIRQ, "ErrIrq"}};
  std::string out;
  for (size_t i = 0; i < sizeof(bits) / sizeof(bits[0]); ++i) {
    if (sr & bits[i].bit) {
      if (!out.empty()) out += "|";
      out += bits[i].name;
    }
  }
  return out.empty() ? std::string("Running") : out;
}

std::string DmaStatus::describe() const {
  std::ostringstream os;
  os << decode_dmasr(sr) << " (sr=0x" << std::hex << sr << std::dec << ", length=" << length
     << ", " << elapsed_ns / 1000 << " us" << (timed_out ? ", TIMEOUT" : "") << ")";
  return os.str();
}

void AxiDma::reset() {
  Region& r = p_.dma();
  r.wr(MM2S_DMACR, DMACR_RESET);  // resets the whole engine (both channels)
  busy_[0] = busy_[1] = false;
  uint64_t deadline = p_.now_ns() + 10000000ull;  // 10 ms
  while ((r.rd(MM2S_DMACR) & DMACR_RESET) || (r.rd(S2MM_DMACR) & DMACR_RESET)) {
    if (p_.now_ns() > deadline) throw HwError("AXI DMA soft reset did not complete within 10 ms");
    p_.delay_us(1);
  }
}

void AxiDma::start(uint32_t cr, uint32_t sr, uint32_t addr_reg, uint32_t len_reg, uint32_t phys,
                   uint32_t len) {
  if (len == 0 || len > DMA_MAX_LEN) {
    std::ostringstream os;
    os << "DMA length " << len << " outside 1.." << DMA_MAX_LEN;
    throw HwError(os.str());
  }
  bool tx = (cr == MM2S_DMACR);
  uint32_t base = tx ? TX_PHYS : RX_PHYS;
  if (phys < base || phys - base > BUF_WINDOW - len) throw HwError("DMA buffer outside the reserved window");
  if (busy_[tx ? 0 : 1])
    throw HwError(std::string(tx ? "MM2S" : "S2MM") + " started while the previous transfer is still pending");
  Region& r = p_.dma();
  uint32_t status = r.rd(sr);
  if (status & DMASR_ERR_MASK) throw HwError("DMA channel has latched errors (" + decode_dmasr(status) + "); reset first");
  uint32_t ctrl = (r.rd(cr) & ~(DMACR_IRQ_MASK | DMACR_RESET)) | DMACR_RS;  // IRQs stay off
  r.wr(cr, ctrl);
  uint64_t deadline = p_.now_ns() + 1000000ull;  // 1 ms to leave Halted
  while (r.rd(sr) & DMASR_HALTED) {
    if (p_.now_ns() > deadline) throw HwError(std::string(tx ? "MM2S" : "S2MM") + " did not leave Halted after RS=1");
  }
  r.wr(sr, DMASR_IRQ_MASK);  // W1C stale IOC/Dly/Err interrupt flags
  r.wr(addr_reg, phys);
  // Every CPU write to the DDR buffers (TX data, RX sentinel) must have reached
  // memory before the engine starts: dsb sy + L2C-310 Cache Sync + dsb sy.
  p_.doorbell_barrier();
  t_start_[tx ? 0 : 1] = p_.now_ns();
  busy_[tx ? 0 : 1] = true;
  r.wr(len_reg, len);  // writing LENGTH starts the transfer
}

void AxiDma::mm2s_start(uint32_t phys, uint32_t len) { start(MM2S_DMACR, MM2S_DMASR, MM2S_SA, MM2S_LENGTH, phys, len); }
void AxiDma::s2mm_start(uint32_t phys, uint32_t len) { start(S2MM_DMACR, S2MM_DMASR, S2MM_DA, S2MM_LENGTH, phys, len); }

DmaStatus AxiDma::wait(uint32_t sr_reg, uint32_t len_reg, uint32_t timeout_us) {
  Region& r = p_.dma();
  DmaStatus st;
  int ch = sr_reg == MM2S_DMASR ? 0 : 1;
  uint64_t t0 = t_start_[ch];
  uint64_t deadline = p_.now_ns() + static_cast<uint64_t>(timeout_us) * 1000ull;
  for (;;) {
    st.sr = r.rd(sr_reg);
    if ((st.sr & DMASR_IOC) || (st.sr & (DMASR_ERR_MASK | DMASR_ERRIRQ))) break;
    if (p_.now_ns() > deadline) {
      st.timed_out = true;
      break;
    }
  }
  if (!st.timed_out) busy_[ch] = false;  // completed or failed: the channel is free
  st.elapsed_ns = p_.now_ns() - t0;
  st.length = r.rd(len_reg);
  __sync_synchronize();
  return st;
}

uint32_t AxiDma::mm2s_sr() { return p_.dma().rd(MM2S_DMASR); }
uint32_t AxiDma::s2mm_sr() { return p_.dma().rd(S2MM_DMASR); }

DmaStatus AxiDma::mm2s_wait(uint32_t timeout_us) { return wait(MM2S_DMASR, MM2S_LENGTH, timeout_us); }
DmaStatus AxiDma::s2mm_wait(uint32_t timeout_us) { return wait(S2MM_DMASR, S2MM_LENGTH, timeout_us); }

}  // namespace v1diag
