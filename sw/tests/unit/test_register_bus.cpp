// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
#include <doctest/doctest.h>

#include <string>
#include <vector>

#include "hdc/hw/register_bus.hpp"
#include "support/fixtures.hpp"

using hdc::Errc;
using hdc::hw::FakeBus;
using hdc::testing::capture_error;

TEST_SUITE("register_bus") {
  TEST_CASE("fake_bus_stores_and_traces") {
    FakeBus bus(0x100);
    CHECK(bus.size() == 0x100u);
    hdc::hw::RegisterBus& r = bus;
    r.write32(0x10, 0xabcd);
    CHECK(r.read32(0x10) == 0xabcdu);
    CHECK(r.read32(0x14) == 0u);
    REQUIRE(bus.trace().size() == 3);
    CHECK(bus.trace()[0].write);
    CHECK(bus.trace()[0].offset == 0x10u);
    CHECK(bus.trace()[0].value == 0xabcdu);
    CHECK_FALSE(bus.trace()[1].write);
    CHECK(bus.trace()[1].value == 0xabcdu);
    bus.clear_trace();
    CHECK(bus.trace().empty());
  }

  TEST_CASE("fake_bus_hooks_override_reads_and_observe_writes") {
    FakeBus bus(0x100);
    int reads = 0;
    bus.on_read(0x04, [&](std::uint32_t, std::uint32_t stored) {
      ++reads;
      return stored + 1u;
    });
    std::vector<std::uint32_t> seen;
    bus.on_write(0x08, [&](std::uint32_t, std::uint32_t value) { seen.push_back(value); });
    bus.write32(0x04, 41);
    CHECK(bus.read32(0x04) == 42u);
    CHECK(reads == 1);
    bus.write32(0x08, 7);
    CHECK(seen == std::vector<std::uint32_t>{7});
    CHECK(bus.peek(0x08) == 7u);
    CHECK(bus.trace().back().value == 7u);
    CHECK(bus.trace()[1].value == 42u);  // the trace records what the read returned
  }

  TEST_CASE("fake_bus_multiple_hooks_run_in_registration_order") {
    FakeBus bus(0x40);
    std::string order;
    bus.on_write(0x0, [&](std::uint32_t, std::uint32_t) { order += "a"; });
    bus.on_write(0x0, [&](std::uint32_t, std::uint32_t) { order += "b"; });
    bus.write32(0x0, 1);
    CHECK(order == "ab");
    bus.on_read(0x0, [](std::uint32_t, std::uint32_t stored) { return stored * 10u; });
    bus.on_read(0x0, [](std::uint32_t, std::uint32_t prev) { return prev + 3u; });
    CHECK(bus.read32(0x0) == 13u);  // chained: (1 * 10) + 3
  }

  TEST_CASE("fake_bus_rejects_unaligned_and_out_of_range") {
    FakeBus bus(0x40);
    CHECK(capture_error([&] { (void)bus.read32(0x2); }).code() == Errc::InvalidArgument);
    CHECK(capture_error([&] { bus.write32(0x40, 1); }).code() == Errc::InvalidArgument);
    CHECK(capture_error([&] { (void)bus.read32(0xFFFFFFFC); }).code() == Errc::InvalidArgument);
    CHECK(bus.trace().empty());
    CHECK(capture_error([] { FakeBus b(6); }).code() == Errc::InvalidArgument);
  }

  TEST_CASE("fake_bus_poke_peek_bypass_trace") {
    FakeBus bus(0x40);
    int calls = 0;
    bus.on_read(0x8, [&](std::uint32_t, std::uint32_t s) {
      ++calls;
      return s;
    });
    bus.on_write(0x8, [&](std::uint32_t, std::uint32_t) { ++calls; });
    bus.poke(0x8, 5);
    CHECK(bus.peek(0x8) == 5u);
    CHECK(calls == 0);
    CHECK(bus.trace().empty());
    CHECK(capture_error([&] { bus.poke(0x41, 1); }).code() == Errc::InvalidArgument);
  }
}
