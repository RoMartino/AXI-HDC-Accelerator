// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
#include "hdc/sim/sim_system.hpp"

namespace hdc::sim {

/// RegisterBus seen by the driver: forwards to a FakeBus and records the access as an event.
class SimSystem::Recorder final : public hw::RegisterBus {
 public:
  Recorder(SimSystem& sys, hw::FakeBus& bus, SimEvent::Kind read, SimEvent::Kind write)
      : sys_(sys), bus_(bus), read_(read), write_(write) {}
  std::uint32_t read32(std::uint32_t offset) override {
    const std::uint32_t v = bus_.read32(offset);
    if (sys_.recording_) sys_.events_.push_back(SimEvent{read_, offset, v});
    return v;
  }
  void write32(std::uint32_t offset, std::uint32_t value) override {
    if (sys_.recording_) sys_.events_.push_back(SimEvent{write_, offset, value});
    bus_.write32(offset, value);
  }
  std::uint32_t size() const noexcept override { return bus_.size(); }

 private:
  SimSystem& sys_;
  hw::FakeBus& bus_;
  SimEvent::Kind read_, write_;
};

SimSystem::SimSystem(Token, const SimConfig& config) {
  accel_ = std::make_unique<SimAccelerator>(accel_bus_, config);
  dma_ = std::make_unique<SimDma>(dma_bus_, tx_, rx_, *accel_);
  gpio_bus_.poke(0, config.gpio_initial);
  const bool clear_queues = config.gpio_resets_stream_path;
  gpio_bus_.on_write(0, [this, clear_queues, last = config.gpio_initial & 1u](
                            std::uint32_t, std::uint32_t v) mutable {
    const std::uint32_t bit = v & 1u;
    if (last == 1u && bit == 0u) accel_->reset_core(clear_queues);
    accel_->set_held_in_reset(bit == 0u);
    last = bit;
  });
  tx_.set_event_hook([this](bool for_device) {
    if (recording_) {
      events_.push_back(
          SimEvent{for_device ? SimEvent::Kind::SyncForDevice : SimEvent::Kind::SyncForCpu, 0, 0});
    }
  });
  rx_.set_event_hook([this](bool for_device) {
    if (recording_) {
      events_.push_back(
          SimEvent{for_device ? SimEvent::Kind::SyncForDevice : SimEvent::Kind::SyncForCpu, 1, 0});
    }
  });
  accel_rec_ = std::make_unique<Recorder>(*this, accel_bus_, SimEvent::Kind::AccelRead,
                                          SimEvent::Kind::AccelWrite);
  dma_rec_ = std::make_unique<Recorder>(*this, dma_bus_, SimEvent::Kind::DmaRead,
                                        SimEvent::Kind::DmaWrite);
  gpio_rec_ = std::make_unique<Recorder>(*this, gpio_bus_, SimEvent::Kind::GpioRead,
                                         SimEvent::Kind::GpioWrite);
}

std::shared_ptr<SimSystem> SimSystem::create(const SimConfig& config) {
  return std::make_shared<SimSystem>(Token{}, config);
}

hw::Platform SimSystem::platform() {
  hw::Platform p;
  p.accel = accel_rec_.get();
  p.dma = dma_rec_.get();
  p.gpio = gpio_rec_.get();
  p.tx = &tx_;
  p.rx = &rx_;
  p.clock = &clock_;
  p.owner = shared_from_this();
  return p;
}

void SimSystem::set_recording(bool on) noexcept {
  recording_ = on;
  accel_bus_.set_tracing(on);
  dma_bus_.set_tracing(on);
  gpio_bus_.set_tracing(on);
}

}  // namespace hdc::sim
