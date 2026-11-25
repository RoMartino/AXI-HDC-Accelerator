// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
#include "hdc/hw/clock.hpp"

#include <thread>

namespace hdc::hw {

std::chrono::nanoseconds SteadyClock::now() {
  return std::chrono::duration_cast<std::chrono::nanoseconds>(
      std::chrono::steady_clock::now().time_since_epoch());
}

void SteadyClock::sleep_for(std::chrono::microseconds d) { std::this_thread::sleep_for(d); }

std::chrono::nanoseconds FakeClock::now() {
  const std::chrono::nanoseconds t = t_;
  t_ += step_;
  return t;
}

}  // namespace hdc::hw
