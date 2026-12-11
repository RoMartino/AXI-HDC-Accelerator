// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
#include <sstream>

#include "hdc/error.hpp"
#include "hdc/hw/barrier.hpp"
#include "hdc/hw/dma.hpp"

namespace hdc::hw {

using namespace axidma;

namespace {

struct Regs {
  std::uint32_t cr, sr, addr, length;
  const char* name;
};

Regs regs_of(DmaChannel ch) {
  return ch == DmaChannel::Mm2s ? Regs{kMm2sDmacr, kMm2sDmasr, kMm2sSa, kMm2sLength, "MM2S"}
                                : Regs{kS2mmDmacr, kS2mmDmasr, kS2mmDa, kS2mmLength, "S2MM"};
}

std::string hex(std::uint64_t v) {
  std::ostringstream os;
  os << "0x" << std::hex << v;
  return os.str();
}

std::string status_text(std::uint32_t sr) {
  return describe_dmasr(sr) + " (DMASR=" + hex(sr) + ")";
}

}  // namespace

std::string describe_dmasr(std::uint32_t dmasr) {
  static const struct {
    std::uint32_t bit;
    const char* name;
  } kBits[] = {{kSrHalted, "Halted"},    {kSrIdle, "Idle"},        {1u << 3, "SGIncld"},
               {kSrIntErr, "DMAIntErr"}, {kSrSlvErr, "DMASlvErr"}, {kSrDecErr, "DMADecErr"},
               {1u << 8, "SGIntErr"},    {1u << 9, "SGSlvErr"},    {1u << 10, "SGDecErr"},
               {kSrIoc, "IOC"},          {kSrDly, "DlyIrq"},       {kSrErrIrq, "ErrIrq"}};
  std::string out;
  for (const auto& b : kBits) {
    if ((dmasr & b.bit) != 0) {
      if (!out.empty()) out += "|";
      out += b.name;
    }
  }
  return out.empty() ? std::string("Running") : out;
}

AxiDma::AxiDma(RegisterBus& regs, Clock& clock, DmaOptions options, LogSink log)
    : regs_(regs), clock_(clock), options_(options), log_(std::move(log)) {}

void AxiDma::reset() {
  regs_.write32(kMm2sDmacr, kCrReset);  // resets the whole engine (both channels)
  const auto deadline = clock_.now() + std::chrono::milliseconds(10);
  while ((regs_.read32(kMm2sDmacr) & kCrReset) != 0 || (regs_.read32(kS2mmDmacr) & kCrReset) != 0) {
    if (clock_.now() > deadline)
      throw Error(Errc::Timeout, "AXI DMA soft reset did not complete within 10 ms");
  }
  channels_ = {};
}

void AxiDma::start(DmaChannel ch, std::uint64_t phys, std::uint32_t bytes) {
  const Regs r = regs_of(ch);
  if (bytes == 0 || bytes > options_.max_transfer_bytes) {
    throw Error(Errc::InvalidArgument, std::string(r.name) + ": transfer length " +
                                           std::to_string(bytes) + " outside [1, " +
                                           std::to_string(options_.max_transfer_bytes) + "]");
  }
  if (phys + bytes > (1ull << 32)) {
    throw Error(Errc::InvalidArgument, std::string(r.name) + ": buffer " + hex(phys) + " + " +
                                           std::to_string(bytes) + " B exceeds 32-bit addressing");
  }
  if (options_.address_alignment != 0 && phys % options_.address_alignment != 0) {
    throw Error(Errc::DmaError, std::string(r.name) + ": buffer address " + hex(phys) + " is not " +
                                    std::to_string(options_.address_alignment) + "-byte aligned");
  }
  Channel& c = channel(ch);
  if (c.in_flight) {
    throw Error(Errc::Internal,
                std::string(r.name) + ": start() while the previous transfer was not waited for");
  }
  std::uint32_t sr = regs_.read32(r.sr);
  if ((sr & kSrErrors) != 0) {
    throw Error(Errc::DmaError, std::string(r.name) + ": channel has latched errors " +
                                    status_text(sr) + "; reset first");
  }
  if ((sr & kSrHalted) != 0) {
    const std::uint32_t cr = (regs_.read32(r.cr) & ~(kCrIrqMask | kCrReset)) | kCrRunStop;
    regs_.write32(r.cr, cr);
    const auto deadline = clock_.now() + std::chrono::milliseconds(1);
    while (((sr = regs_.read32(r.sr)) & kSrHalted) != 0) {
      if (clock_.now() > deadline) {
        throw Error(
            Errc::Timeout,
            std::string(r.name) + ": channel did not leave Halted after RS=1 " + status_text(sr));
      }
    }
  } else if ((sr & kSrIdle) == 0) {
    throw Error(Errc::DmaError,
                std::string(r.name) + ": channel is running but not idle " + status_text(sr));
  }
  regs_.write32(r.sr, kSrIrqs);  // W1C: a stale IOC must not be taken for this transfer
  barrier_full();                // buffer contents before the doorbell
  regs_.write32(r.addr, static_cast<std::uint32_t>(phys));
  regs_.write32(r.length, bytes);  // writing LENGTH starts the transfer
  c.in_flight = true;
  c.requested = bytes;
}

std::uint32_t AxiDma::wait(DmaChannel ch) { return wait_for(ch, options_.timeout); }

std::uint32_t AxiDma::wait_for(DmaChannel ch, std::chrono::microseconds timeout) {
  const Regs r = regs_of(ch);
  Channel& c = channel(ch);
  if (!c.in_flight)
    throw Error(Errc::Internal, std::string(r.name) + ": wait() without a started transfer");
  // The clock is read only after a few polls: short transfers end before, and on the Zynq-7000
  // a clock reading is a system call of about a microsecond (no vDSO for the global timer).
  constexpr unsigned kPollsBeforeClock = 16;
  std::chrono::nanoseconds deadline{0};
  for (unsigned poll = 0;; ++poll) {
    const std::uint32_t sr = regs_.read32(r.sr);
    if ((sr & (kSrErrors | kSrErrIrq)) != 0) {
      c.in_flight = false;
      throw Error(Errc::DmaError, std::string(r.name) + ": transfer of " +
                                      std::to_string(c.requested) +
                                      " B failed: " + status_text(sr));
    }
    if ((sr & kSrIdle) != 0) {
      c.in_flight = false;
      if ((sr & kSrIoc) == 0 && log_) {
        log_(LogLevel::Warning,
             std::string(r.name) + ": channel idle without IOC " + status_text(sr));
      }
      barrier_full();  // DMA completion before the CPU reads the buffer
      return ch == DmaChannel::S2mm ? regs_.read32(r.length) : c.requested;
    }
    if (poll == kPollsBeforeClock) {
      deadline = clock_.now() + timeout;
    } else if (poll > kPollsBeforeClock && clock_.now() > deadline) {
      c.in_flight = false;
      throw Error(Errc::Timeout, std::string(r.name) + ": transfer of " +
                                     std::to_string(c.requested) + " B did not complete within " +
                                     std::to_string(timeout.count()) + " us, " + status_text(sr));
    }
  }
}

std::uint32_t AxiDma::status(DmaChannel ch) { return regs_.read32(regs_of(ch).sr); }

std::vector<DmaChunk> AxiDma::plan(std::uint32_t total_bytes, std::uint32_t granule) const {
  if (granule == 0 || granule > options_.max_transfer_bytes) {
    throw Error(Errc::InvalidArgument, "AxiDma::plan: granule " + std::to_string(granule) +
                                           " outside [1, " +
                                           std::to_string(options_.max_transfer_bytes) + "]");
  }
  const std::uint32_t chunk = (options_.max_transfer_bytes / granule) * granule;
  std::vector<DmaChunk> out;
  std::uint32_t off = 0;
  for (std::uint32_t left = total_bytes; left > 0;) {  // on the remaining count: no wrap near 2^32
    const std::uint32_t n = left < chunk ? left : chunk;
    out.push_back(DmaChunk{off, n});
    off += n;
    left -= n;
  }
  return out;
}

}  // namespace hdc::hw
