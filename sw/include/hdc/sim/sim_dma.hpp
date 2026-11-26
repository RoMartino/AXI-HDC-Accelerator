// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
/// @file
/// Simulated AXI DMA (direct register mode) behind a FakeBus, moving data between HostMemory
/// buffers and an AXI-Stream port. Transfers, latencies and faults are deterministic.
#ifndef HDC_SIM_SIM_DMA_HPP
#define HDC_SIM_SIM_DMA_HPP

#include <array>
#include <cstdint>
#include <deque>
#include <optional>
#include <vector>

#include "hdc/hw/dma.hpp"
#include "hdc/hw/memory.hpp"
#include "hdc/hw/register_bus.hpp"
#include "hdc/span.hpp"

namespace hdc::sim {

/// Device side of the AXI-Stream links.
class StreamPort {
 public:
  StreamPort() = default;
  StreamPort(const StreamPort&) = delete;
  StreamPort& operator=(const StreamPort&) = delete;
  StreamPort(StreamPort&&) = delete;
  StreamPort& operator=(StreamPort&&) = delete;
  virtual ~StreamPort() = default;
  /// MM2S -> device: one packet (or its tail when `last`).
  virtual void push(Span<const std::uint32_t> words, bool last) = 0;
  /// Device -> S2MM: copies up to out.size() available words; `last` is set when they end a
  /// packet. @return words copied (0 if nothing is available yet).
  virtual std::size_t pull(Span<std::uint32_t> out, bool& last) = 0;
};

/// FIFO of packets: pull returns what push stored (tests of the DMA alone).
class LoopbackStream final : public StreamPort {
 public:
  void push(Span<const std::uint32_t> words, bool last) override;
  std::size_t pull(Span<std::uint32_t> out, bool& last) override;

 private:
  std::deque<std::vector<std::uint32_t>> packets_;
  bool open_packet_ = false;
  std::size_t read_pos_ = 0;
};

/// Faults of one channel.
struct DmaFaults {
  std::uint32_t complete_after_polls = 0;   ///< DMASR reads before completion
  bool never_complete = false;              ///< the transfer hangs
  std::uint32_t error_bits = 0;             ///< DMASR error bits raised by the next transfers
  std::optional<std::uint32_t> s2mm_bytes;  ///< LENGTH read back after S2MM (short packet)
  bool omit_ioc = false;                    ///< completion sets Idle without IOC
  bool stuck_halted = false;                ///< RS = 1 does not take the channel out of Halted
};

class SimDma {
 public:
  /// Installs the register model on `regs` (offsets of hdc::hw::axidma). MM2S reads `tx`, S2MM
  /// writes `rx`; an address outside them raises DMADecErr.
  SimDma(hw::FakeBus& regs, hw::HostMemory& tx, hw::HostMemory& rx, StreamPort& stream);
  SimDma(const SimDma&) = delete;
  SimDma& operator=(const SimDma&) = delete;
  SimDma(SimDma&&) = delete;
  SimDma& operator=(SimDma&&) = delete;
  ~SimDma() = default;

  DmaFaults& faults(hw::DmaChannel ch) noexcept { return state(ch).faults; }
  std::size_t transfers(hw::DmaChannel ch) const noexcept {
    return channels_[ch == hw::DmaChannel::Mm2s ? 0 : 1].transfers;
  }

 private:
  struct Channel {
    std::uint32_t cr = 0;
    std::uint32_t sr = hw::axidma::kSrHalted;
    std::uint32_t length_readback = 0;
    bool busy = false;
    std::uint32_t polls_left = 0;
    std::uint32_t bytes = 0;
    std::uint32_t addr = 0;
    std::vector<std::uint32_t> received;
    bool packet_done = false;
    std::size_t transfers = 0;
    DmaFaults faults;
  };
  Channel& state(hw::DmaChannel ch) noexcept {
    return channels_[ch == hw::DmaChannel::Mm2s ? 0 : 1];
  }
  void reset_all();
  void write_cr(hw::DmaChannel ch, std::uint32_t value);
  void start(hw::DmaChannel ch, std::uint32_t bytes);
  std::uint32_t read_sr(hw::DmaChannel ch);
  void finish(Channel& c, bool ok_ioc);
  void fail(Channel& c, std::uint32_t bits);

  hw::FakeBus& regs_;
  hw::HostMemory& tx_;
  hw::HostMemory& rx_;
  StreamPort& stream_;
  std::array<Channel, 2> channels_{};
};

}  // namespace hdc::sim

#endif
