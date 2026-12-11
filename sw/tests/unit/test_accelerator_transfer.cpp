// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
//
// Accelerator::load/store (task 6.3.4): DMA chunks, checks before the bus, buffer
// synchronisation, failures and the recovery of the stream path.
#include <doctest/doctest.h>

#include <functional>
#include <random>

#include "hdc/accelerator.hpp"
#include "hdc/error.hpp"
#include "hdc/hw/dma.hpp"
#include "hdc/regmap.hpp"
#include "support/fixtures.hpp"
#include "support/sim_fixtures.hpp"

namespace r = hdc::regmap::reg;
namespace ax = hdc::hw::axidma;
using hdc::Errc;
using hdc::SpmAddr;
using hdc::hw::DmaChannel;
using hdc::sim::SimConfig;
using hdc::sim::SimEvent;
using hdc::testing::capture_error;
using hdc::testing::contains;
using hdc::testing::make_sim_board;

namespace {

constexpr std::uint32_t kBank = 1u << 16;

std::size_t find(const std::vector<SimEvent>& ev, std::size_t from,
                 const std::function<bool(const SimEvent&)>& p) {
  for (std::size_t i = from; i < ev.size(); ++i) {
    if (p(ev[i])) return i;
  }
  return ev.size();
}

std::vector<std::uint32_t> written(const std::vector<SimEvent>& ev, std::uint32_t offset) {
  std::vector<std::uint32_t> out;
  for (const SimEvent& e : ev) {
    if (e.kind == SimEvent::Kind::AccelWrite && e.offset == offset) out.push_back(e.value);
  }
  return out;
}

}  // namespace

TEST_SUITE("accelerator_transfer") {
  TEST_CASE("load_store_round_trip_single_row") {
    auto b = make_sim_board();
    std::mt19937_64 rng(1);
    const auto data = hdc::testing::random_words(rng, 16);
    b.acc.load(SpmAddr(kBank + 640), data);
    std::vector<std::uint32_t> back(16);
    b.acc.store(SpmAddr(kBank + 640), back);
    CHECK(back == data);
    CHECK(b.acc.read_word(SpmAddr(kBank + 640)) == data[0]);
  }

  TEST_CASE("load_store_random_sizes_and_banks") {
    auto b = make_sim_board();
    std::mt19937_64 rng(2);
    for (int i = 0; i < 40; ++i) {
      const std::uint32_t rows = 1 + static_cast<std::uint32_t>(rng() % 1024);
      const std::uint32_t bank = static_cast<std::uint32_t>(rng() % 4);
      const std::uint32_t off = static_cast<std::uint32_t>(rng() % (1024 - rows + 1)) * 64;
      const auto data = hdc::testing::random_words(rng, rows * 16);
      b.acc.load(SpmAddr(bank * kBank + off), data);
      std::vector<std::uint32_t> back(data.size());
      b.acc.store(SpmAddr(bank * kBank + off), back);
      REQUIRE(back == data);
    }
  }

  TEST_CASE("load_store_full_bank_is_chunked") {
    auto b = make_sim_board();
    std::mt19937_64 rng(3);
    const auto data = hdc::testing::random_words(rng, kBank / 4);
    b.sys->clear_events();
    b.acc.load(SpmAddr(2 * kBank), data);
    CHECK(written(b.sys->events(), r::wsize::kOffset) == std::vector<std::uint32_t>{65472, 64});
    CHECK(written(b.sys->events(), r::rs1::kOffset) ==
          std::vector<std::uint32_t>{2 * kBank, 2 * kBank + 65472});
    std::vector<std::uint32_t> back(data.size());
    b.acc.store(SpmAddr(2 * kBank), back);
    CHECK(back == data);
    hdc::AcceleratorOptions o = hdc::testing::test_options();
    o.max_dma_transfer_bytes = 0x7FFFFF;  // the 23-bit length of the v2 block design
    auto big = make_sim_board({}, o);
    big.sys->clear_events();
    big.acc.load(SpmAddr(0), data);
    CHECK(written(big.sys->events(), r::wsize::kOffset) == std::vector<std::uint32_t>{65536});
  }

  TEST_CASE("load_rejects_size_not_multiple_of_row") {
    auto b = make_sim_board();
    b.sys->clear_events();
    const auto e = capture_error([&] { b.acc.load(SpmAddr(0), std::vector<std::uint32_t>(20)); });
    CHECK(e.code() == Errc::InvalidArgument);
    CHECK(e.hw_code() == hdc::regmap::exc_code::kIllegalVectorSize);
    const auto e0 = capture_error([&] { b.acc.load(SpmAddr(0), std::vector<std::uint32_t>()); });
    CHECK(e0.hw_code() == hdc::regmap::exc_code::kIllegalVectorSize);
    CHECK(b.sys->events().empty());
  }

  TEST_CASE("load_rejects_crossing_bank_end") {
    auto b = make_sim_board();
    b.sys->clear_events();
    std::vector<std::uint32_t> two_rows(32);
    const auto e = capture_error([&] { b.acc.load(SpmAddr(kBank - 64), two_rows); });
    CHECK(e.code() == Errc::InvalidArgument);
    CHECK(e.hw_code() == hdc::regmap::exc_code::kScratchpadOverflow);
    CHECK(contains(e.what(), "MEMLD"));
    const auto e2 = capture_error([&] { b.acc.store(SpmAddr(4 * kBank), two_rows); });
    CHECK(e2.hw_code() == hdc::regmap::exc_code::kIllegalAddress);
    CHECK(b.sys->events().empty());
  }

  TEST_CASE("load_chunks_keep_dma_alignment") {
    auto b = make_sim_board(SimConfig{4, 4, 16, 16});  // rows of 16 B, DMA alignment 64 B
    std::mt19937_64 rng(4);
    const auto data = hdc::testing::random_words(rng, kBank / 4);
    b.sys->clear_events();
    b.acc.load(SpmAddr(0), data);
    for (const SimEvent& e : b.sys->events()) {
      if (e.kind == SimEvent::Kind::DmaWrite && e.offset == ax::kMm2sSa) CHECK(e.value % 64 == 0);
    }
    CHECK(written(b.sys->events(), r::wsize::kOffset) == std::vector<std::uint32_t>{65472, 64});
    std::vector<std::uint32_t> back(data.size());
    b.acc.store(SpmAddr(0), back);
    CHECK(back == data);
  }

  TEST_CASE("load_syncs_for_device_before_doorbell") {
    auto b = make_sim_board();
    b.sys->clear_events();
    b.acc.load(SpmAddr(0), std::vector<std::uint32_t>(16, 5u));
    const auto& ev = b.sys->events();
    const std::size_t sync = find(ev, 0, [](const SimEvent& e) {
      return e.kind == SimEvent::Kind::SyncForDevice && e.offset == 0;
    });
    const std::size_t memld = find(ev, 0, [](const SimEvent& e) {
      return e.kind == SimEvent::Kind::AccelWrite && e.offset == r::instr::kOffset &&
             e.value == hdc::regmap::opcode::kMemld;
    });
    const std::size_t doorbell = find(ev, 0, [](const SimEvent& e) {
      return e.kind == SimEvent::Kind::DmaWrite && e.offset == ax::kMm2sLength;
    });
    CHECK(sync < doorbell);
    CHECK(memld < doorbell);  // the order of the tutorial: MEMLD first, then the DMA
    CHECK(doorbell < ev.size());
  }

  TEST_CASE("store_arms_s2mm_before_memstr_and_syncs_for_cpu_before_reading") {
    auto b = make_sim_board();
    b.acc.load(SpmAddr(0), std::vector<std::uint32_t>(16, 6u));
    b.sys->clear_events();
    std::vector<std::uint32_t> back(16);
    b.acc.store(SpmAddr(0), back);
    const auto& ev = b.sys->events();
    const std::size_t arm = find(ev, 0, [](const SimEvent& e) {
      return e.kind == SimEvent::Kind::DmaWrite && e.offset == ax::kS2mmLength;
    });
    const std::size_t memstr = find(ev, 0, [](const SimEvent& e) {
      return e.kind == SimEvent::Kind::AccelWrite && e.offset == r::instr::kOffset &&
             e.value == hdc::regmap::opcode::kMemstr;
    });
    const std::size_t sync = find(ev, 0, [](const SimEvent& e) {
      return e.kind == SimEvent::Kind::SyncForCpu && e.offset == 1;
    });
    CHECK(arm < memstr);
    CHECK(memstr < sync);
    CHECK(sync < ev.size());
    CHECK(back == std::vector<std::uint32_t>(16, 6u));
  }

  TEST_CASE("store_rejects_short_s2mm_transfer") {
    auto b = make_sim_board();
    b.sys->dma().faults(DmaChannel::S2mm).s2mm_bytes = 32;
    std::vector<std::uint32_t> back(16);
    const auto e = capture_error([&] { b.acc.store(SpmAddr(0), back); });
    CHECK(e.code() == Errc::DmaError);
    CHECK(contains(e.what(), "S2MM received 32 B, expected 64 B"));
    CHECK(contains(e.what(), "stream path recovered"));
    CHECK(b.acc.generation() == 1);
    b.sys->dma().faults(DmaChannel::S2mm).s2mm_bytes.reset();
    b.acc.load(SpmAddr(0), std::vector<std::uint32_t>(16, 9u));
    b.acc.store(SpmAddr(0), back);
    CHECK(back == std::vector<std::uint32_t>(16, 9u));
  }

  TEST_CASE("load_dma_timeout_recovers_whole_stream_path") {
    auto b = make_sim_board();
    b.sys->dma().faults(DmaChannel::Mm2s).never_complete = true;
    b.sys->clear_events();
    const auto e =
        capture_error([&] { b.acc.load(SpmAddr(0), std::vector<std::uint32_t>(16, 1u)); });
    CHECK(e.code() == Errc::Timeout);
    CHECK(contains(e.what(), "MEMLD"));
    const auto& ev = b.sys->events();
    using K = SimEvent::Kind;
    const std::size_t dma1 = find(ev, 0, [](const SimEvent& x) {
      return x.kind == K::DmaWrite && x.offset == ax::kMm2sDmacr && x.value == ax::kCrReset;
    });
    const std::size_t low =
        find(ev, dma1, [](const SimEvent& x) { return x.kind == K::GpioWrite && x.value == 0; });
    const std::size_t high =
        find(ev, low, [](const SimEvent& x) { return x.kind == K::GpioWrite && x.value == 1; });
    const std::size_t dma2 = find(ev, high, [](const SimEvent& x) {
      return x.kind == K::DmaWrite && x.offset == ax::kMm2sDmacr && x.value == ax::kCrReset;
    });
    CHECK(dma1 < low);
    CHECK(high < dma2);
    CHECK(dma2 < ev.size());
    CHECK(b.acc.generation() == 1);
    b.sys->dma().faults(DmaChannel::Mm2s).never_complete = false;
    b.acc.load(SpmAddr(0), std::vector<std::uint32_t>(16, 2u));
    std::vector<std::uint32_t> back(16);
    b.acc.store(SpmAddr(0), back);
    CHECK(back == std::vector<std::uint32_t>(16, 2u));
  }

  TEST_CASE("stale_output_core_only_recovery_drains_s2mm") {
    SimConfig c;
    c.gpio_resets_stream_path = false;
    hdc::AcceleratorOptions o = hdc::testing::test_options();
    o.gpio_resets_stream_path = false;
    auto b = make_sim_board(c, o);
    b.acc.load(SpmAddr(0), std::vector<std::uint32_t>(32, 3u));
    // A MEMSTR of two rows that nobody receives: its beats wait in the output FIFO.
    hdc::hw::RegisterBus& regs = b.acc.unsafe_registers();
    regs.write32(r::rsize::kOffset, 128);
    regs.write32(r::rs1::kOffset, 0);
    regs.write32(r::instr::kOffset, hdc::regmap::opcode::kMemstr);
    std::vector<std::uint32_t> back(16);
    b.sys->clear_events();
    const auto e = capture_error([&] { b.acc.store(SpmAddr(0), back); });
    CHECK(e.code() == Errc::DmaError);  // S2MM got a packet longer than its buffer
    CHECK(contains(e.what(), "stream path recovered"));
    std::size_t drains = 0;
    for (const SimEvent& x : b.sys->events()) {
      if (x.kind == SimEvent::Kind::DmaWrite && x.offset == ax::kS2mmLength && x.value >= 0xFF00)
        ++drains;
    }
    CHECK(drains == 1);  // a core-only GPIO reset does not empty the FIFO: the driver drains it
    CHECK(b.sim().queued_output_words() == 0);
    b.acc.store(SpmAddr(0), back);
    CHECK(back == std::vector<std::uint32_t>(16, 3u));
  }

  TEST_CASE("memld_tlast_mismatch_is_reported_and_recovered") {
    auto b = make_sim_board();
    // stale beats in the input FIFO (as after an aborted transfer on a core-only design)
    b.sim().push(std::vector<std::uint32_t>(16, 0xBADu), false);
    const auto e =
        capture_error([&] { b.acc.load(SpmAddr(0), std::vector<std::uint32_t>(16, 4u)); });
    CHECK(e.code() == Errc::HardwareException);
    CHECK(e.hw_code() == hdc::regmap::exc_code::kTlastMismatch);
    CHECK(contains(e.what(), "TLAST_MISMATCH"));
    CHECK(contains(e.what(), "operand WSIZE"));
    CHECK(b.sim().queued_input_words() == 0);  // the GPIO reset emptied the FIFO
    b.acc.load(SpmAddr(0), std::vector<std::uint32_t>(16, 4u));
    std::vector<std::uint32_t> back(16);
    b.acc.store(SpmAddr(0), back);
    CHECK(back == std::vector<std::uint32_t>(16, 4u));
  }

  TEST_CASE("memld_detects_a_stale_complete_packet_before_starting_the_dma") {
    // 16 beats with TLAST waiting in the input FIFO (an earlier aborted transfer): without the
    // check the MEMLD takes them, ends with done, and the new packet stays for the next MEMLD.
    auto b = make_sim_board();
    b.sim().push(std::vector<std::uint32_t>(16, 0xBADu), true);
    b.sys->clear_events();
    const auto e =
        capture_error([&] { b.acc.load(SpmAddr(0), std::vector<std::uint32_t>(16, 4u)); });
    CHECK(e.code() == Errc::DmaError);
    CHECK(contains(e.what(), "stale data in the input stream"));
    CHECK(contains(e.what(), "stream path recovered"));
    for (const SimEvent& x : b.sys->events()) {  // the DMA was never started
      CHECK_FALSE((x.kind == SimEvent::Kind::DmaWrite && x.offset == ax::kMm2sLength));
    }
    CHECK(b.acc.generation() == 1);
    CHECK(b.sim().queued_input_words() == 0);
    std::vector<std::uint32_t> back(16);
    b.acc.load(SpmAddr(0), std::vector<std::uint32_t>(16, 4u));
    b.acc.store(SpmAddr(0), back);
    CHECK(back == std::vector<std::uint32_t>(16, 4u));
    b.acc.load(SpmAddr(64), std::vector<std::uint32_t>(16, 7u));
    b.acc.store(SpmAddr(64), back);
    CHECK(back == std::vector<std::uint32_t>(16, 7u));
  }

  TEST_CASE("memld_long_packet_after_the_dma_started_is_recovered") {
    // Half a row of stale beats without TLAST: the MEMLD is still busy when the DMA starts, then
    // takes 8 stale and 8 new words and ends without TLAST (a longer packet): TLAST_MISMATCH
    // after the DMA, recovery, and the 8 words left in the FIFO are gone.
    auto b = make_sim_board();
    b.sim().push(std::vector<std::uint32_t>(8, 0xBADu), false);
    const auto e =
        capture_error([&] { b.acc.load(SpmAddr(0), std::vector<std::uint32_t>(16, 5u)); });
    CHECK(e.code() == Errc::HardwareException);
    CHECK(e.hw_code() == hdc::regmap::exc_code::kTlastMismatch);
    CHECK(contains(e.what(), "stream path recovered"));
    CHECK(b.sim().history().back().instr == hdc::regmap::opcode::kMemld);
    CHECK(b.sys->dma().transfers(DmaChannel::Mm2s) == 1);  // the DMA did start
    CHECK(b.acc.generation() == 1);
    CHECK(b.sim().queued_input_words() == 0);
    std::vector<std::uint32_t> back(16);
    b.acc.load(SpmAddr(0), std::vector<std::uint32_t>(16, 6u));
    b.acc.store(SpmAddr(0), back);
    CHECK(back == std::vector<std::uint32_t>(16, 6u));
  }

  TEST_CASE("attach_rejects_dma_buffers_smaller_than_a_granule_or_partial_rows") {
    // A 32-byte TX buffer once made load() loop forever on zero-byte pieces (review finding).
    auto sys = hdc::sim::SimSystem::create();
    hdc::hw::Platform p = sys->platform();
    hdc::hw::HostMemory small(0x30000000, 32);
    p.tx = &small;
    const auto e =
        capture_error([&] { (void)hdc::Accelerator::attach(p, hdc::testing::test_options()); });
    CHECK(e.code() == Errc::InvalidArgument);
    CHECK(contains(e.what(), "TX DMA buffer of 32 B"));
    hdc::hw::HostMemory partial(0x34000000, 4096 + 16);  // not a whole number of 64-byte rows
    p = sys->platform();
    p.rx = &partial;
    CHECK(contains(capture_error([&] {
                     (void)hdc::Accelerator::attach(p, hdc::testing::test_options());
                   }).what(),
                   "RX DMA buffer of 4112 B"));
  }

  TEST_CASE("one_granule_buffers_split_a_transfer_into_pieces") {
    auto sys = hdc::sim::SimSystem::create();
    hdc::hw::Platform p = sys->platform();
    hdc::hw::HostMemory tx(hdc::sim::SimSystem::kTxPhys, 64), rx(hdc::sim::SimSystem::kRxPhys, 64);
    p.tx = &tx;
    p.rx = &rx;
    // the simulated DMA moves data through the system's own buffers, not these: check only that the
    // transfer is cut into 64-byte pieces and ends
    hdc::Accelerator acc = hdc::Accelerator::attach(p, hdc::testing::test_options());
    sys->clear_events();
    acc.load(SpmAddr(0), std::vector<std::uint32_t>(64, 1u));  // 256 B in 4 pieces
    const std::vector<std::uint32_t> pieces{0, 64, 128, 192};
    CHECK(written(sys->events(), r::wsize::kOffset) == std::vector<std::uint32_t>{64});  // cached
    CHECK(written(sys->events(), r::rs1::kOffset) == pieces);
    sys->clear_events();
    std::vector<std::uint32_t> back(64);
    acc.store(SpmAddr(0), back);
    CHECK(written(sys->events(), r::rs1::kOffset) == pieces);
  }

  TEST_CASE("store_copies_only_requested_bytes") {
    auto b = make_sim_board();
    std::mt19937_64 rng(5);
    const auto data = hdc::testing::random_words(rng, 64);
    b.acc.load(SpmAddr(0), data);
    std::vector<std::uint32_t> big(80, 0xCAFEF00Du);
    b.acc.store(SpmAddr(64), hdc::Span<std::uint32_t>(big).subspan(0, 16));
    CHECK(std::equal(big.begin(), big.begin() + 16, data.begin() + 16));
    for (std::size_t i = 16; i < big.size(); ++i) CHECK(big[i] == 0xCAFEF00Du);
  }

  TEST_CASE("load_larger_than_the_buffer_is_split") {
    hdc::AcceleratorOptions o = hdc::testing::test_options();
    auto b = make_sim_board(SimConfig{16, 4, 16, 20}, o);  // banks of 1 MiB
    std::mt19937_64 rng(6);
    const auto data = hdc::testing::random_words(rng, (1u << 20) / 4);  // 1 MiB < 4 MiB buffer
    b.acc.load(SpmAddr(1u << 20), data);
    std::vector<std::uint32_t> back(data.size());
    b.acc.store(SpmAddr(1u << 20), back);
    CHECK(back == data);
  }
}
