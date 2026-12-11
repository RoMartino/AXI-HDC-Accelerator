// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
/// @file
/// The hardware an Accelerator drives: register windows, DMA buffers and a clock.
#ifndef HDC_HW_PLATFORM_HPP
#define HDC_HW_PLATFORM_HPP

#include <cstddef>
#include <cstdint>
#include <memory>
#include <string>

#include "hdc/hw/clock.hpp"
#include "hdc/hw/memory.hpp"
#include "hdc/hw/register_bus.hpp"

namespace hdc::hw {

/// Non-owning views of the platform objects; `owner` keeps them alive.
struct Platform {
  RegisterBus* accel = nullptr;  ///< accelerator AXI-Lite registers
  RegisterBus* dma = nullptr;    ///< AXI DMA registers
  RegisterBus* gpio = nullptr;  ///< AXI GPIO: bit 0 of channel 1 resets the stream path (0 = reset)
  MemoryWindow* tx = nullptr;   ///< MM2S source buffer
  MemoryWindow* rx = nullptr;   ///< S2MM destination buffer
  Clock* clock = nullptr;
  std::shared_ptr<void> owner;
};

/// Addresses of the V9 / v2 Zybo design and the files the board platform uses.
struct DevMemConfig {
  std::uint64_t accel_phys = 0x40000000;
  std::uint32_t accel_bytes = 0x1000;
  std::uint64_t dma_phys = 0x40400000;
  std::uint32_t dma_bytes = 0x1000;
  std::uint64_t gpio_phys = 0x41200000;
  std::uint32_t gpio_bytes = 0x1000;
  std::uint64_t l2c_phys = 0xF8F02000;  ///< L2C-310; l2c_bytes = 0 disables the L2 sync
  std::uint32_t l2c_bytes = 0x1000;
  /// DMA buffers: the 128 MiB reserved-memory region of the Zybo device tree
  /// (buffer@0x30000000, no-map), which Linux never hands out.
  std::uint64_t tx_phys = 0x30000000;
  std::uint64_t rx_phys = 0x34000000;
  std::size_t buffer_bytes = 4u << 20;
  /// Refuse DMA buffers that overlap "System RAM" in `iomem_path` (pages the kernel may give to
  /// any process); "" = no check. An unreadable file, or one with every range at 0 (read without
  /// CAP_SYS_ADMIN), skips the check.
  std::string iomem_path = "/proc/iomem";
  bool allow_system_ram_buffers = false;
  std::string device = "/dev/mem";
  /// Exclusive flock taken by open_devmem_platform (and by docs/tutorial/hdc_tutorial.py): one
  /// user of the accelerator at a time. Opened without following symbolic links; it must be a
  /// regular file owned by the caller. "" = no lock.
  std::string lock_path = "/run/lock/hdc-accelerator.lock";
  std::string fpga_state_path = "/sys/class/fpga_manager/fpga0/state";  ///< "" = no check
};

/// Opens the board platform: (1) if `fpga_state_path` exists it must read "operating" (an
/// unprogrammed PL hangs the bus), (2) the DMA buffers must not overlap each other nor (unless
/// allowed) "System RAM" in `iomem_path`, (3) exclusive flock on `lock_path`, (4) the mappings.
/// No register is accessed.
/// @throws hdc::Error (WrongBitstream) PL not programmed, (InvalidArgument) buffers overlapping
/// each other or kernel RAM, (Busy) lock held by another process, (SystemError) open/mmap/flock
/// failures.
Platform open_devmem_platform(const DevMemConfig& config);

}  // namespace hdc::hw

#endif
