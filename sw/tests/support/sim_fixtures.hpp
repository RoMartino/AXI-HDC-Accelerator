// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
//
// Simulated boards for the driver tests (hdc::testing).
#ifndef HDC_TESTS_SUPPORT_SIM_FIXTURES_HPP
#define HDC_TESTS_SUPPORT_SIM_FIXTURES_HPP

#include <cstdint>
#include <memory>
#include <random>
#include <vector>

#include "hdc/accelerator.hpp"
#include "hdc/hw/memory.hpp"
#include "hdc/hw/register_bus.hpp"
#include "hdc/sim/sim_system.hpp"

namespace hdc::testing {

/// Options for tests: short timeouts (the FakeClock advances 1 us per reading).
AcceleratorOptions test_options();

/// A simulated board with an Accelerator attached (reset_on_open by default).
struct SimBoard {
  std::shared_ptr<sim::SimSystem> sys;
  Accelerator acc;
  sim::SimAccelerator& sim() { return sys->accelerator(); }
};
SimBoard make_sim_board(const sim::SimConfig& config = {},
                        const AcceleratorOptions& options = test_options());

/// True if the trace holds no write.
bool no_writes(const std::vector<hw::FakeBus::Access>& trace);
/// Number of accesses (reads or writes) in the trace.
std::size_t accesses(const std::vector<hw::FakeBus::Access>& trace);

/// A v1 (V9) register file: SIMD = 16 at 0x2C, SPM_NUM = 4 at 0x30, everything else 0.
struct V1Platform {
  hw::FakeBus accel{0x1000}, dma{0x1000}, gpio{0x1000};
  hw::HostMemory tx{0x30000000, 1u << 16}, rx{0x34000000, 1u << 16};
  hw::FakeClock clock;
  V1Platform();
  hw::Platform platform();
};

std::vector<std::uint32_t> random_words(std::mt19937_64& rng, std::size_t n);

}  // namespace hdc::testing

#endif
