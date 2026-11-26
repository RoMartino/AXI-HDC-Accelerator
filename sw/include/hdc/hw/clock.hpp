// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
/// @file
/// Time source for timeouts: the real monotonic clock and a deterministic fake for tests.
#ifndef HDC_HW_CLOCK_HPP
#define HDC_HW_CLOCK_HPP

#include <chrono>

namespace hdc::hw {

class Clock {
 public:
  Clock() = default;
  Clock(const Clock&) = delete;
  Clock& operator=(const Clock&) = delete;
  Clock(Clock&&) = delete;
  Clock& operator=(Clock&&) = delete;
  virtual ~Clock() = default;
  /// Monotonic time since an arbitrary origin.
  virtual std::chrono::nanoseconds now() = 0;
  virtual void sleep_for(std::chrono::microseconds d) = 0;
};

/// std::chrono::steady_clock.
class SteadyClock final : public Clock {
 public:
  SteadyClock() = default;
  std::chrono::nanoseconds now() override;
  void sleep_for(std::chrono::microseconds d) override;
};

/// Deterministic clock: every now() returns the current time and then advances it by `step`, so
/// polling loops time out after a predictable number of iterations.
class FakeClock final : public Clock {
 public:
  explicit FakeClock(std::chrono::nanoseconds step = std::chrono::microseconds(1)) : step_(step) {}
  std::chrono::nanoseconds now() override;
  void sleep_for(std::chrono::microseconds d) override { advance(d); }
  void advance(std::chrono::nanoseconds d) noexcept { t_ += d; }

 private:
  std::chrono::nanoseconds step_;
  std::chrono::nanoseconds t_{0};
};

}  // namespace hdc::hw

#endif
