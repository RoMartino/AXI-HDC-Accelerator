// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
#include "support/sim_fixtures.hpp"

#include <utility>

namespace hdc::testing {

AcceleratorOptions test_options() {
  AcceleratorOptions o;
  o.timeout = std::chrono::microseconds(2000);
  o.drain_timeout = std::chrono::microseconds(200);
  o.gpio_reset_hold = std::chrono::microseconds(10);
  return o;
}

SimBoard make_sim_board(const sim::SimConfig& config, const AcceleratorOptions& options) {
  auto sys = sim::SimSystem::create(config);
  Accelerator acc = Accelerator::attach(sys->platform(), options);
  return SimBoard{std::move(sys), std::move(acc)};
}

bool no_writes(const std::vector<hw::FakeBus::Access>& trace) {
  for (const hw::FakeBus::Access& a : trace) {
    if (a.write) return false;
  }
  return true;
}

std::size_t accesses(const std::vector<hw::FakeBus::Access>& trace) { return trace.size(); }

V1Platform::V1Platform() {
  accel.poke(0x2C, 16);
  accel.poke(0x30, 4);
}

hw::Platform V1Platform::platform() {
  hw::Platform p;
  p.accel = &accel;
  p.dma = &dma;
  p.gpio = &gpio;
  p.tx = &tx;
  p.rx = &rx;
  p.clock = &clock;
  return p;
}

std::vector<std::uint32_t> random_words(std::mt19937_64& rng, std::size_t n) {
  std::vector<std::uint32_t> w(n);
  for (auto& x : w) x = static_cast<std::uint32_t>(rng());
  return w;
}

}  // namespace hdc::testing
