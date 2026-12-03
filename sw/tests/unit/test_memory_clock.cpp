// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
#include <doctest/doctest.h>

#include <chrono>
#include <cstdint>
#include <limits>
#include <vector>

#include "hdc/hw/barrier.hpp"
#include "hdc/hw/clock.hpp"
#include "hdc/hw/memory.hpp"
#include "hdc/hw/register_bus.hpp"
#include "support/fixtures.hpp"

using hdc::Errc;
using hdc::hw::FakeBus;
using hdc::hw::FakeClock;
using hdc::hw::HostMemory;
using hdc::testing::capture_error;
using hdc::testing::contains;
using std::chrono::microseconds;
using std::chrono::nanoseconds;

TEST_SUITE("memory_clock") {
  TEST_CASE("host_memory_word_round_trip") {
    HostMemory m(0x30000000, 64);
    CHECK(m.phys_addr() == 0x30000000u);
    CHECK(m.size() == 64u);
    const std::vector<std::uint32_t> in{1, 2, 3};
    m.write_words(8, in);
    CHECK(m.raw()[2] == 1u);
    CHECK(m.raw()[4] == 3u);
    std::vector<std::uint32_t> out(3);
    m.read_words(8, out);
    CHECK(out == in);
    m.write_words(60, std::vector<std::uint32_t>{9});
    CHECK(m.raw()[15] == 9u);
  }

  TEST_CASE("host_memory_rejects_unaligned_or_out_of_range") {
    HostMemory m(0, 64);
    std::vector<std::uint32_t> w(2);
    CHECK(capture_error([&] { m.write_words(2, w); }).code() == Errc::InvalidArgument);
    CHECK(capture_error([&] { m.read_words(60, w); }).code() == Errc::InvalidArgument);
    CHECK(capture_error([&] {
            m.read_words(std::numeric_limits<std::size_t>::max() - 15, w);
          }).code() == Errc::InvalidArgument);
    CHECK(capture_error([] { HostMemory bad(0, 6); }).code() == Errc::InvalidArgument);
  }

  TEST_CASE("host_memory_counts_syncs") {
    HostMemory m(0, 16);
    std::vector<bool> events;
    m.set_event_hook([&](bool for_device) { events.push_back(for_device); });
    hdc::hw::MemoryWindow& w = m;
    w.sync_for_device();
    w.sync_for_cpu();
    w.sync_for_device();
    CHECK(m.syncs_for_device() == 2u);
    CHECK(m.syncs_for_cpu() == 1u);
    CHECK(events == std::vector<bool>{true, false, true});
  }

  TEST_CASE("pl310_sync_writes_cache_sync_and_polls") {
    FakeBus l2c(0x1000);
    FakeClock clock;
    int reads = 0;
    l2c.on_read(0x730, [&](std::uint32_t, std::uint32_t) { return ++reads < 3 ? 1u : 0u; });
    hdc::hw::Pl310CacheSync sync(l2c, clock);
    sync.sync();
    REQUIRE(l2c.trace().size() == 4);
    CHECK(l2c.trace()[0].write);
    CHECK(l2c.trace()[0].offset == 0x730u);
    CHECK(l2c.trace()[0].value == 0u);
    CHECK(reads == 3);
    l2c.poke(0x000, 0x410000C8u);
    CHECK(sync.cache_id() == 0x410000C8u);
  }

  TEST_CASE("pl310_sync_times_out_when_stuck") {
    FakeBus l2c(0x1000);
    FakeClock clock(microseconds(10));
    l2c.on_read(0x730, [](std::uint32_t, std::uint32_t) { return 1u; });
    hdc::hw::Pl310CacheSync sync(l2c, clock, microseconds(1000));
    const auto e = capture_error([&] { sync.sync(); });
    CHECK(e.code() == Errc::Timeout);
    CHECK(contains(e.what(), "L2 cache sync"));
  }

  TEST_CASE("fake_clock_advances_per_call") {
    FakeClock clock(microseconds(2));
    hdc::hw::Clock& c = clock;
    const nanoseconds t0 = c.now();
    const nanoseconds t1 = c.now();
    CHECK(t1 - t0 == microseconds(2));
    c.sleep_for(microseconds(100));
    CHECK(c.now() - t1 == microseconds(102));
    clock.advance(nanoseconds(5));
    CHECK(clock.now() > t1);
  }

  TEST_CASE("steady_clock_is_monotonic") {
    hdc::hw::SteadyClock clock;
    const nanoseconds a = clock.now();
    clock.sleep_for(microseconds(50));
    const nanoseconds b = clock.now();
    CHECK(b - a >= microseconds(50));
    hdc::hw::barrier_store();
    hdc::hw::barrier_full();
  }
}
