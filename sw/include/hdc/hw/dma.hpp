// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
/// @file
/// AXI DMA (PG021) in direct register mode, driven by polling with timeouts (plan D10, I3).
#ifndef HDC_HW_DMA_HPP
#define HDC_HW_DMA_HPP

#include <array>
#include <chrono>
#include <cstdint>
#include <string>
#include <vector>

#include "hdc/hw/clock.hpp"
#include "hdc/hw/register_bus.hpp"
#include "hdc/log.hpp"

namespace hdc::hw {

/// Register offsets and bits of the AXI DMA (PG021, direct register mode).
namespace axidma {
inline constexpr std::uint32_t kMm2sDmacr = 0x00, kMm2sDmasr = 0x04, kMm2sSa = 0x18,
                               kMm2sLength = 0x28, kS2mmDmacr = 0x30, kS2mmDmasr = 0x34,
                               kS2mmDa = 0x48, kS2mmLength = 0x58;
inline constexpr std::uint32_t kCrRunStop = 1u << 0, kCrReset = 1u << 2, kCrIrqMask = 7u << 12;
inline constexpr std::uint32_t kSrHalted = 1u << 0, kSrIdle = 1u << 1, kSrIntErr = 1u << 4,
                               kSrSlvErr = 1u << 5, kSrDecErr = 1u << 6, kSrIoc = 1u << 12,
                               kSrDly = 1u << 13, kSrErrIrq = 1u << 14;
inline constexpr std::uint32_t kSrErrors = kSrIntErr | kSrSlvErr | kSrDecErr;
inline constexpr std::uint32_t kSrIrqs = kSrIoc | kSrDly | kSrErrIrq;
}  // namespace axidma

enum class DmaChannel { Mm2s, S2mm };

struct DmaOptions {
  /// Largest LENGTH accepted; V9 has 16-bit lengths (0xFFFF), the v2 block design 23 bits.
  std::uint32_t max_transfer_bytes = 0xFFFF;
  /// Required alignment of the buffer address (no data realignment engine; 512-bit stream).
  std::uint32_t address_alignment = 64;
  /// Bound of one transfer (wait()).
  std::chrono::microseconds timeout{1000000};
};

/// A piece of a transfer split by AxiDma::plan.
struct DmaChunk {
  std::uint32_t offset;
  std::uint32_t bytes;
};

/// Names of the bits set in a DMASR value, e.g. "Idle|IOC"; "Running" if none.
std::string describe_dmasr(std::uint32_t dmasr);

/// Driver of one AXI DMA. Interrupt enables are always kept off (the V9 IRQ_F2P lines belong to
/// the kernel's xilinx_dma driver); completion is detected by polling DMASR.
class AxiDma {
 public:
  AxiDma(RegisterBus& regs, Clock& clock, DmaOptions options = {}, LogSink log = {});

  /// Soft reset of the whole engine; both channels end halted. @throws hdc::Error (Timeout) if
  /// the reset bit does not clear within 10 ms.
  void reset();
  /// Starts a transfer of `bytes` at physical address `phys`, as XAxiDma_SimpleTransfer: a
  /// halted channel is set running first; a running channel must be idle.
  /// @throws hdc::Error (InvalidArgument) bytes outside [1, max] or phys + bytes > 2^32;
  /// (DmaError) misaligned phys, latched error bits, channel running but not idle;
  /// (Internal) previous transfer on the channel not waited for; (Timeout) channel stays halted.
  void start(DmaChannel ch, std::uint64_t phys, std::uint32_t bytes);
  /// Waits for the transfer started on `ch` (Idle or an error bit; IOC is only a confirmation:
  /// Idle without IOC logs a warning). @return bytes moved (S2MM: the LENGTH read back).
  /// @throws hdc::Error (Timeout, DmaError, Internal if nothing was started).
  std::uint32_t wait(DmaChannel ch);
  /// As wait() with an explicit timeout (used for draining stale stream data).
  std::uint32_t wait_for(DmaChannel ch, std::chrono::microseconds timeout);
  /// Raw DMASR of the channel.
  std::uint32_t status(DmaChannel ch);
  /// Splits `total_bytes` into chunks of at most max_transfer_bytes rounded down to `granule`.
  /// @throws hdc::Error (InvalidArgument) if granule is 0 or larger than max_transfer_bytes.
  std::vector<DmaChunk> plan(std::uint32_t total_bytes, std::uint32_t granule) const;
  const DmaOptions& options() const noexcept { return options_; }

 private:
  struct Channel {
    bool in_flight = false;
    std::uint32_t requested = 0;
  };
  Channel& channel(DmaChannel ch) { return channels_[ch == DmaChannel::Mm2s ? 0 : 1]; }

  RegisterBus& regs_;
  Clock& clock_;
  DmaOptions options_;
  LogSink log_;
  std::array<Channel, 2> channels_{};
};

}  // namespace hdc::hw

#endif
