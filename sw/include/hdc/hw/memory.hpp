// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
/// @file
/// Physically contiguous memory shared with the AXI DMA (CPU view), and outer-cache maintenance.
#ifndef HDC_HW_MEMORY_HPP
#define HDC_HW_MEMORY_HPP

#include <chrono>
#include <cstddef>
#include <cstdint>
#include <functional>
#include <memory>
#include <string>
#include <utility>
#include <vector>

#include "hdc/hw/clock.hpp"
#include "hdc/hw/register_bus.hpp"
#include "hdc/span.hpp"

namespace hdc::hw {

/// Maintenance of the outer (L2) cache.
class OuterCache {
 public:
  OuterCache() = default;
  OuterCache(const OuterCache&) = delete;
  OuterCache& operator=(const OuterCache&) = delete;
  OuterCache(OuterCache&&) = delete;
  OuterCache& operator=(OuterCache&&) = delete;
  virtual ~OuterCache() = default;
  /// Drains the outer cache's write buffers to memory.
  virtual void sync() = 0;
};

/// L2C-310 (PL310) of the Zynq-7000, Cache Sync register at offset 0x730 (V9 device tree:
/// cache-controller@f8f02000).
class Pl310CacheSync final : public OuterCache {
 public:
  /// @param l2c the controller's register window; @param timeout bound of the completion poll.
  Pl310CacheSync(RegisterBus& l2c, Clock& clock,
                 std::chrono::microseconds timeout = std::chrono::microseconds(1000));
  /// Writes 0 to Cache Sync and polls until it reads 0. @throws hdc::Error (Timeout).
  void sync() override;
  /// Cache ID register (offset 0): part number and RTL release, reported by the selftest probe.
  std::uint32_t cache_id();

 private:
  RegisterBus& l2c_;
  Clock& clock_;
  std::chrono::microseconds timeout_;
};

/// CPU view of a physically contiguous buffer that the DMA reads (TX) or writes (RX).
class MemoryWindow {
 public:
  MemoryWindow() = default;
  MemoryWindow(const MemoryWindow&) = delete;
  MemoryWindow& operator=(const MemoryWindow&) = delete;
  MemoryWindow(MemoryWindow&&) = default;
  MemoryWindow& operator=(MemoryWindow&&) = default;
  virtual ~MemoryWindow() = default;
  virtual std::uint64_t phys_addr() const noexcept = 0;
  virtual std::size_t size() const noexcept = 0;
  /// Stores `words` at `byte_offset` with 32-bit accesses.
  /// @throws hdc::Error (InvalidArgument) unless byte_offset % 4 == 0 and the range fits.
  virtual void write_words(std::size_t byte_offset, Span<const std::uint32_t> words) = 0;
  virtual void read_words(std::size_t byte_offset, Span<std::uint32_t> words) = 0;
  /// Makes the CPU's writes visible to the DMA (before starting MM2S).
  virtual void sync_for_device() = 0;
  /// Makes the DMA's writes visible to the CPU (after S2MM completes).
  virtual void sync_for_cpu() = 0;
  /// CPU address of the mapping for diagnostics (hdc-selftest buffer_mapping probe); 0 for
  /// memory that is not a device mapping.
  virtual std::uintptr_t cpu_address() const noexcept { return 0; }
};

/// MemoryWindow backed by host memory, with a fake physical address (tests and hdc::sim).
class HostMemory final : public MemoryWindow {
 public:
  /// @throws hdc::Error (InvalidArgument) unless size is a positive multiple of 4.
  HostMemory(std::uint64_t fake_phys_addr, std::size_t size);
  std::uint64_t phys_addr() const noexcept override { return phys_; }
  std::size_t size() const noexcept override { return words_.size() * 4; }
  void write_words(std::size_t byte_offset, Span<const std::uint32_t> words) override;
  void read_words(std::size_t byte_offset, Span<std::uint32_t> words) override;
  void sync_for_device() override;
  void sync_for_cpu() override;

  std::uint32_t* raw() noexcept { return words_.data(); }
  std::size_t syncs_for_device() const noexcept { return syncs_device_; }
  std::size_t syncs_for_cpu() const noexcept { return syncs_cpu_; }
  /// Called on every sync with for_device = true (sync_for_device) or false (sync_for_cpu).
  void set_event_hook(std::function<void(bool for_device)> hook) { hook_ = std::move(hook); }

 private:
  std::size_t check(std::size_t byte_offset, std::size_t words) const;
  std::uint64_t phys_;
  std::vector<std::uint32_t> words_;
  std::size_t syncs_device_ = 0, syncs_cpu_ = 0;
  std::function<void(bool)> hook_;
};

/// Buffer mapped from /dev/mem with `O_SYNC` (never cacheable). Accessed only with aligned 32-bit
/// volatile loads and stores, valid for any memory type of the mapping (plan D10, C3).
/// sync_for_device: dsb st, outer-cache sync (if `outer`), dsb sy. sync_for_cpu: dsb sy.
class MmioMemory final : public MemoryWindow {
 public:
  /// @param outer outer-cache maintenance (Pl310CacheSync on the board) or nullptr.
  /// @throws hdc::Error (InvalidArgument, SystemError) as MmioBus.
  MmioMemory(std::uint64_t phys_addr, std::size_t size, OuterCache* outer,
             const std::string& device = "/dev/mem");
  ~MmioMemory() override;
  MmioMemory(MmioMemory&& other) noexcept;
  MmioMemory& operator=(MmioMemory&& other) noexcept;
  MmioMemory(const MmioMemory&) = delete;
  MmioMemory& operator=(const MmioMemory&) = delete;

  std::uint64_t phys_addr() const noexcept override { return phys_; }
  std::size_t size() const noexcept override { return size_; }
  void write_words(std::size_t byte_offset, Span<const std::uint32_t> words) override;
  void read_words(std::size_t byte_offset, Span<std::uint32_t> words) override;
  void sync_for_device() override;
  void sync_for_cpu() override;
  std::uintptr_t cpu_address() const noexcept override;

 private:
  volatile std::uint32_t* at(std::size_t byte_offset, std::size_t words) const;
  std::unique_ptr<detail::Mapping> map_;
  OuterCache* outer_ = nullptr;
  std::uint64_t phys_ = 0;
  std::size_t size_ = 0;
};

}  // namespace hdc::hw

#endif
