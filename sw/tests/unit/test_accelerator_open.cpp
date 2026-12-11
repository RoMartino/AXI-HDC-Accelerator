// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
//
// Accelerator::open/attach (task 6.3.3, Review Focus 5): identity read before any write, v1 and
// foreign bitstreams, configuration checks, and the start-up sequence learned on the board.
#include <doctest/doctest.h>

#include <functional>

#include "hdc/accelerator.hpp"
#include "hdc/error.hpp"
#include "hdc/hw/dma.hpp"
#include "hdc/regmap.hpp"
#include "support/fixtures.hpp"
#include "support/sim_fixtures.hpp"

namespace r = hdc::regmap::reg;
using hdc::Accelerator;
using hdc::Errc;
using hdc::sim::SimConfig;
using hdc::sim::SimEvent;
using hdc::sim::SimSystem;
using hdc::testing::capture_error;
using hdc::testing::contains;
using hdc::testing::no_writes;

namespace {

/// Index of the first event at or after `from` that satisfies `p`, or events.size().
std::size_t find(const std::vector<SimEvent>& ev, std::size_t from,
                 const std::function<bool(const SimEvent&)>& p) {
  for (std::size_t i = from; i < ev.size(); ++i) {
    if (p(ev[i])) return i;
  }
  return ev.size();
}

bool is(const SimEvent& e, SimEvent::Kind k, std::uint32_t offset, std::uint32_t value) {
  return e.kind == k && e.offset == offset && e.value == value;
}

}  // namespace

TEST_SUITE("accelerator_open") {
  TEST_CASE("open_rejects_v1_bitstream") {
    hdc::testing::V1Platform v1;
    const auto e = capture_error([&] { (void)Accelerator::attach(v1.platform()); });
    CHECK(e.code() == Errc::WrongBitstream);
    CHECK(contains(e.what(), "v1"));
    CHECK(contains(e.what(), "SIMD=16"));
    CHECK(no_writes(v1.accel.trace()));
    CHECK(no_writes(v1.gpio.trace()));
    CHECK(v1.dma.trace().empty());
  }

  TEST_CASE("open_rejects_foreign_identity") {
    hdc::testing::V1Platform p;
    p.accel.poke(0x4C, 0x12345678u);
    const auto e = capture_error([&] { (void)Accelerator::attach(p.platform()); });
    CHECK(e.code() == Errc::WrongBitstream);
    CHECK(contains(e.what(), "0x12345678"));
  }

  TEST_CASE("open_rejects_config_mismatch") {
    auto sys = SimSystem::create(SimConfig{8, 4, 16, 16});
    hdc::AcceleratorOptions o = hdc::testing::test_options();
    o.expect.simd = 16;
    o.expect.counter_bits = 8;
    const auto e = capture_error([&] { (void)Accelerator::attach(sys->platform(), o); });
    CHECK(e.code() == Errc::ConfigMismatch);
    CHECK(contains(e.what(), "SIMD=8, expected 16"));
    CHECK(contains(e.what(), "COUNTER_BITS=16, expected 8"));
    CHECK(no_writes(sys->accel_bus().trace()));
    CHECK(no_writes(sys->gpio_bus().trace()));
  }

  TEST_CASE("open_rejects_unsupported_major_version") {
    SimConfig c;
    c.version_major = 3;
    auto sys = SimSystem::create(c);
    const auto e = capture_error([&] { (void)Accelerator::attach(sys->platform()); });
    CHECK(e.code() == Errc::UnsupportedVersion);
    CHECK(contains(e.what(), "3.0.0"));
  }

  TEST_CASE("open_rejects_implausible_config") {
    auto sys = SimSystem::create(SimConfig{12, 4, 16, 16});
    const auto e = capture_error([&] { (void)Accelerator::attach(sys->platform()); });
    CHECK(e.code() == Errc::WrongBitstream);
    CHECK(contains(e.what(), "SIMD=12"));
    CHECK(contains(e.what(), "power of 2"));
    // CONFIG.simd must equal the SIMD register (a 0x2C read of another design)
    auto sys2 = SimSystem::create();
    sys2->accel_bus().on_read(r::simd::kOffset, [](std::uint32_t, std::uint32_t) { return 8u; });
    const auto e2 = capture_error([&] { (void)Accelerator::attach(sys2->platform()); });
    CHECK(e2.code() == Errc::WrongBitstream);
    CHECK(contains(e2.what(), "CONFIG.simd differs from SIMD=8"));
  }

  TEST_CASE("open_reads_identity_before_any_write") {
    auto sys = SimSystem::create();
    (void)Accelerator::attach(sys->platform(), hdc::testing::test_options());
    const std::vector<SimEvent>& ev = sys->events();
    const std::size_t first_write = find(ev, 0, [](const SimEvent& e) {
      return e.kind == SimEvent::Kind::AccelWrite || e.kind == SimEvent::Kind::DmaWrite ||
             e.kind == SimEvent::Kind::GpioWrite;
    });
    REQUIRE(first_write < ev.size());
    for (std::uint32_t off : {r::id::kOffset, r::version::kOffset, r::config::kOffset,
                              r::simd::kOffset, r::spm_num::kOffset}) {
      CHECK(find(ev, 0, [off](const SimEvent& e) {
              return e.kind == SimEvent::Kind::AccelRead && e.offset == off;
            }) < first_write);
    }
  }

  TEST_CASE("open_recovers_stream_path_in_board_order") {
    // The order the Linux campaign proved (LINUX-report, hdc_tutorial.py prepara()): DMA reset,
    // GPIO bit 0 low, GPIO bit 0 high, DMA reset, then soft reset of the core and W1C.
    auto sys = SimSystem::create();  // GPIO at 0 as Linux leaves it: core held in reset
    CHECK(sys->accelerator().held_in_reset());
    Accelerator acc = Accelerator::attach(sys->platform(), hdc::testing::test_options());
    const std::vector<SimEvent>& ev = sys->events();
    using K = SimEvent::Kind;
    const std::size_t dma1 = find(ev, 0, [](const SimEvent& e) {
      return is(e, K::DmaWrite, hdc::hw::axidma::kMm2sDmacr, hdc::hw::axidma::kCrReset);
    });
    const std::size_t low =
        find(ev, dma1, [](const SimEvent& e) { return is(e, K::GpioWrite, 0, 0); });
    const std::size_t high =
        find(ev, low, [](const SimEvent& e) { return is(e, K::GpioWrite, 0, 1); });
    const std::size_t dma2 = find(ev, high, [](const SimEvent& e) {
      return is(e, K::DmaWrite, hdc::hw::axidma::kMm2sDmacr, hdc::hw::axidma::kCrReset);
    });
    const std::size_t soft = find(
        ev, dma2, [](const SimEvent& e) { return is(e, K::AccelWrite, r::control::kOffset, 1u); });
    const std::size_t w1c = find(ev, soft, [](const SimEvent& e) {
      return is(e, K::AccelWrite, r::status::kOffset, 0x1Eu);
    });
    CHECK(dma1 < low);
    CHECK(low < high);
    CHECK(high < dma2);
    CHECK(dma2 < soft);
    CHECK(soft < w1c);
    CHECK(w1c < ev.size());
    CHECK_FALSE(sys->accelerator().held_in_reset());
    CHECK(acc.generation() == 0);
    // the DMA ends halted with its interrupt enables off
    CHECK((sys->dma_bus().read32(hdc::hw::axidma::kMm2sDmasr) & hdc::hw::axidma::kSrHalted) != 0);
    CHECK((sys->dma_bus().read32(hdc::hw::axidma::kMm2sDmacr) & hdc::hw::axidma::kCrIrqMask) == 0);
    // and the core accepts instructions
    acc.set_dimension(1024);
    CHECK_NOTHROW(acc.bind(hdc::SpmAddr(0x20000), hdc::SpmAddr(0), hdc::SpmAddr(0x10000)));
  }

  TEST_CASE("open_without_reset_only_clears_flags") {
    SimConfig c;
    c.gpio_initial = 1;
    auto sys = SimSystem::create(c);
    hdc::AcceleratorOptions o = hdc::testing::test_options();
    o.reset_on_open = false;
    Accelerator acc = Accelerator::attach(sys->platform(), o);
    CHECK(sys->gpio_bus().trace().empty());
    CHECK(sys->dma_bus().trace().empty());
    CHECK(acc.info().to_string() ==
          "HDC accelerator 2.0.0: SIMD=16 SPM_NUM=4 COUNTER_BITS=16 ADDR_WIDTH=16 perf=yes");
  }

  TEST_CASE("attach_rejects_waits_that_would_overflow") {
    auto sys = SimSystem::create();
    hdc::AcceleratorOptions o = hdc::testing::test_options();
    o.timeout = std::chrono::hours(2);
    const auto e = capture_error([&] { (void)Accelerator::attach(sys->platform(), o); });
    CHECK(e.code() == Errc::InvalidArgument);
    CHECK(contains(e.what(), "timeout of 7200000000 us"));
    o = hdc::testing::test_options();
    o.drain_timeout = std::chrono::microseconds(0);
    CHECK(capture_error([&] { (void)Accelerator::attach(sys->platform(), o); }).code() ==
          Errc::InvalidArgument);
    CHECK(no_writes(sys->accel_bus().trace()));
  }

  TEST_CASE("open_missing_device_reports_path") {
    hdc::AcceleratorOptions o;
    o.devmem.device = "/nonexistent/devmem";
    o.devmem.fpga_state_path = "";
    o.devmem.iomem_path = "";
    o.devmem.lock_path = "";
    const auto e = capture_error([&] { (void)Accelerator::open(o); });
    CHECK(e.code() == Errc::SystemError);
    CHECK(contains(e.what(), "/nonexistent/devmem"));
  }
}
