// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
/// @file
/// 32-bit register access: the RegisterBus interface and its implementations (FakeBus for tests
/// and simulation; MmioBus for /dev/mem).
#ifndef HDC_HW_REGISTER_BUS_HPP
#define HDC_HW_REGISTER_BUS_HPP

#include <cstdint>
#include <functional>
#include <map>
#include <memory>
#include <string>
#include <vector>

namespace hdc::hw {

/// A window of 32-bit registers addressed by byte offset.
class RegisterBus {
 public:
  RegisterBus() = default;
  RegisterBus(const RegisterBus&) = delete;
  RegisterBus& operator=(const RegisterBus&) = delete;
  RegisterBus(RegisterBus&&) = default;
  RegisterBus& operator=(RegisterBus&&) = default;
  virtual ~RegisterBus() = default;
  /// @throws hdc::Error (InvalidArgument) unless offset % 4 == 0 and offset < size().
  virtual std::uint32_t read32(std::uint32_t offset) = 0;
  /// @throws hdc::Error (InvalidArgument) unless offset % 4 == 0 and offset < size().
  virtual void write32(std::uint32_t offset, std::uint32_t value) = 0;
  /// Size of the window in bytes.
  virtual std::uint32_t size() const noexcept = 0;
};

/// Register file in memory with access trace and per-offset hooks; the device side of the
/// simulated accelerator and DMA (hdc::sim) is built on it.
class FakeBus final : public RegisterBus {
 public:
  /// One access, as seen by the bus user (for reads: the value returned).
  struct Access {
    bool write;
    std::uint32_t offset;
    std::uint32_t value;
  };
  /// Called on read32; receives the stored value (or the previous hook's result) and returns the
  /// value to deliver. Several hooks on one offset are chained in registration order.
  using ReadHook = std::function<std::uint32_t(std::uint32_t offset, std::uint32_t stored)>;
  /// Called on write32 after the value is stored; several hooks run in registration order.
  using WriteHook = std::function<void(std::uint32_t offset, std::uint32_t value)>;

  /// @throws hdc::Error (InvalidArgument) unless size is a positive multiple of 4.
  explicit FakeBus(std::uint32_t size);

  std::uint32_t read32(std::uint32_t offset) override;
  void write32(std::uint32_t offset, std::uint32_t value) override;
  std::uint32_t size() const noexcept override {
    return static_cast<std::uint32_t>(regs_.size() * 4);
  }

  void on_read(std::uint32_t offset, ReadHook hook);
  void on_write(std::uint32_t offset, WriteHook hook);
  /// Back door: set or get the stored value without hooks or trace.
  void poke(std::uint32_t offset, std::uint32_t value);
  std::uint32_t peek(std::uint32_t offset) const;

  const std::vector<Access>& trace() const noexcept { return trace_; }
  void clear_trace() noexcept { trace_.clear(); }
  /// Turns the access trace on (default) or off; long simulated runs turn it off to bound memory.
  void set_tracing(bool on) noexcept { tracing_ = on; }

 private:
  std::size_t index(std::uint32_t offset) const;
  std::vector<std::uint32_t> regs_;
  std::map<std::uint32_t, std::vector<ReadHook>> read_hooks_;
  std::map<std::uint32_t, std::vector<WriteHook>> write_hooks_;
  std::vector<Access> trace_;
  bool tracing_ = true;
};

namespace detail {
class Mapping;  // RAII mmap of /dev/mem (src/hw/mapping.hpp)
}

/// Registers mapped from /dev/mem (or another device or file) with RAII: the mapping and the
/// file descriptor are released by the destructor. Not copyable; movable.
class MmioBus final : public RegisterBus {
 public:
  /// Maps `size` bytes at physical address `phys_addr`, which must be 4-byte aligned (the mapping
  /// is extended to whole pages). @throws hdc::Error (InvalidArgument) for a misaligned address or
  /// a size that is 0 or not a multiple of 4, (SystemError) if open or mmap fail (the message names
  /// device, address and errno). A moved-from MmioBus has size 0.
  MmioBus(std::uint64_t phys_addr, std::uint32_t size, const std::string& device = "/dev/mem");
  ~MmioBus() override;
  MmioBus(MmioBus&& other) noexcept;
  MmioBus& operator=(MmioBus&& other) noexcept;
  MmioBus(const MmioBus&) = delete;
  MmioBus& operator=(const MmioBus&) = delete;

  std::uint32_t read32(std::uint32_t offset) override;
  void write32(std::uint32_t offset, std::uint32_t value) override;
  std::uint32_t size() const noexcept override { return size_; }
  std::uint64_t phys_addr() const noexcept { return phys_; }

 private:
  volatile std::uint32_t* reg(std::uint32_t offset) const;
  std::unique_ptr<detail::Mapping> map_;
  std::uint64_t phys_ = 0;
  std::uint32_t size_ = 0;
};

}  // namespace hdc::hw

#endif
