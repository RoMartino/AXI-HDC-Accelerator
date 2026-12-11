// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
/// @file
/// A whole simulated board (plan D4): accelerator, AXI DMA and GPIO registers on FakeBus windows,
/// TX/RX buffers in host memory and a deterministic clock, assembled into an hw::Platform that
/// hdc::Accelerator::attach() drives exactly as the /dev/mem platform. Used by the tests and by
/// the programs with --sim.
#ifndef HDC_SIM_SIM_SYSTEM_HPP
#define HDC_SIM_SIM_SYSTEM_HPP

#include <cstdint>
#include <memory>
#include <vector>

#include "hdc/hw/clock.hpp"
#include "hdc/hw/memory.hpp"
#include "hdc/hw/platform.hpp"
#include "hdc/hw/register_bus.hpp"
#include "hdc/sim/sim_accelerator.hpp"
#include "hdc/sim/sim_dma.hpp"

namespace hdc::sim {

/// One access or buffer synchronisation, in the order the driver made them across all objects.
struct SimEvent {
  enum class Kind {
    AccelRead,
    AccelWrite,
    DmaRead,
    DmaWrite,
    GpioRead,
    GpioWrite,
    SyncForDevice,  ///< offset 0 = TX buffer, 1 = RX buffer
    SyncForCpu
  };
  Kind kind;
  std::uint32_t offset;
  std::uint32_t value;
};

class SimSystem : public std::enable_shared_from_this<SimSystem> {
 public:
  /// Fake physical addresses of the buffers (the board defaults) and their size.
  static constexpr std::uint64_t kTxPhys = 0x30000000, kRxPhys = 0x34000000;
  static constexpr std::size_t kBufferBytes = 4u << 20;

  static std::shared_ptr<SimSystem> create(const SimConfig& config = {});
  /// The platform; it keeps this system alive.
  hw::Platform platform();

  SimAccelerator& accelerator() noexcept { return *accel_; }
  SimDma& dma() noexcept { return *dma_; }
  hw::FakeBus& accel_bus() noexcept { return accel_bus_; }
  hw::FakeBus& dma_bus() noexcept { return dma_bus_; }
  hw::FakeBus& gpio_bus() noexcept { return gpio_bus_; }
  hw::HostMemory& tx() noexcept { return tx_; }
  hw::HostMemory& rx() noexcept { return rx_; }
  hw::FakeClock& clock() noexcept { return clock_; }
  const std::vector<SimEvent>& events() const noexcept { return events_; }
  void clear_events() noexcept { events_.clear(); }
  /// Events and bus traces on (default) or off: long runs (programs with --sim) turn them off.
  void set_recording(bool on) noexcept;

  struct Token {};  // make_shared needs a public constructor; Token keeps it private in practice
  SimSystem(Token, const SimConfig& config);

 private:
  class Recorder;
  hw::FakeBus accel_bus_{0x1000}, dma_bus_{0x1000}, gpio_bus_{0x1000};
  hw::HostMemory tx_{kTxPhys, kBufferBytes}, rx_{kRxPhys, kBufferBytes};
  hw::FakeClock clock_;
  std::unique_ptr<SimAccelerator> accel_;
  std::unique_ptr<SimDma> dma_;
  std::vector<SimEvent> events_;
  bool recording_ = true;
  std::unique_ptr<Recorder> accel_rec_, dma_rec_, gpio_rec_;
};

}  // namespace hdc::sim

#endif
