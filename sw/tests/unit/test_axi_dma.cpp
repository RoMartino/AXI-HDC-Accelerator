// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
#include <doctest/doctest.h>

#include <chrono>
#include <cstdint>
#include <string>
#include <vector>

#include "hdc/hw/dma.hpp"
#include "hdc/hw/memory.hpp"
#include "hdc/hw/register_bus.hpp"
#include "hdc/sim/sim_dma.hpp"
#include "support/fixtures.hpp"

using hdc::Errc;
using hdc::hw::AxiDma;
using hdc::hw::DmaChannel;
using hdc::hw::FakeBus;
using hdc::testing::capture_error;
using hdc::testing::contains;
namespace axidma = hdc::hw::axidma;

namespace {

// Short timeout: a timing-out wait records about 100 DMASR reads, not 10^6.
hdc::hw::DmaOptions short_timeout() {
  hdc::hw::DmaOptions o;
  o.timeout = std::chrono::microseconds(100);
  return o;
}

struct Rig {
  FakeBus regs{0x1000};
  hdc::hw::HostMemory tx{0x30000000, 1u << 20};
  hdc::hw::HostMemory rx{0x34000000, 1u << 20};
  hdc::sim::LoopbackStream stream;
  hdc::sim::SimDma sim{regs, tx, rx, stream};
  hdc::hw::FakeClock clock;
  std::vector<std::string> log;
  AxiDma dma{regs, clock, short_timeout(),
             [this](hdc::LogLevel, std::string_view text) { log.emplace_back(text); }};
};

std::vector<FakeBus::Access> writes_of(const FakeBus& bus) {
  std::vector<FakeBus::Access> out;
  for (const auto& a : bus.trace()) {
    if (a.write) out.push_back(a);
  }
  return out;
}

}  // namespace

TEST_SUITE("axi_dma") {
  TEST_CASE("dma_reset_leaves_channels_halted_with_irqs_off") {
    Rig r;
    r.dma.reset();
    CHECK((r.dma.status(DmaChannel::Mm2s) & axidma::kSrHalted) != 0);
    CHECK((r.dma.status(DmaChannel::S2mm) & axidma::kSrHalted) != 0);
    CHECK((r.regs.peek(axidma::kMm2sDmacr) & (axidma::kCrRunStop | axidma::kCrIrqMask)) == 0);
    CHECK((r.regs.peek(axidma::kS2mmDmacr) & (axidma::kCrRunStop | axidma::kCrIrqMask)) == 0);
  }

  TEST_CASE("dma_start_sets_run_when_halted") {
    Rig r;
    r.dma.reset();
    r.tx.raw()[0] = 0x12345678u;
    r.dma.start(DmaChannel::Mm2s, 0x30000000, 64);
    const std::uint32_t cr = r.regs.peek(axidma::kMm2sDmacr);
    CHECK((cr & axidma::kCrRunStop) != 0);
    CHECK((cr & axidma::kCrIrqMask) == 0);  // interrupts stay off: IRQ_F2P belongs to the kernel
    CHECK(r.dma.wait(DmaChannel::Mm2s) == 64u);
  }

  TEST_CASE("dma_start_validates_before_any_write") {
    Rig r;
    r.dma.reset();
    r.regs.clear_trace();
    CHECK(capture_error([&] { r.dma.start(DmaChannel::Mm2s, 0x30000000, 0); }).code() ==
          Errc::InvalidArgument);
    CHECK(capture_error([&] { r.dma.start(DmaChannel::Mm2s, 0x30000000, 0x10000); }).code() ==
          Errc::InvalidArgument);
    CHECK(capture_error([&] { r.dma.start(DmaChannel::S2mm, 0xFFFFFFC0, 0x80); }).code() ==
          Errc::InvalidArgument);
    CHECK(r.regs.trace().empty());
  }

  TEST_CASE("dma_start_rejects_misaligned_address") {
    Rig r;
    r.dma.reset();
    r.regs.clear_trace();
    const auto e = capture_error([&] { r.dma.start(DmaChannel::Mm2s, 0x30000020, 64); });
    CHECK(e.code() == Errc::DmaError);
    CHECK(contains(e.what(), "aligned"));
    CHECK(r.regs.trace().empty());
  }

  TEST_CASE("dma_start_refuses_latched_error") {
    Rig r;
    r.dma.reset();
    r.sim.faults(DmaChannel::Mm2s).error_bits = axidma::kSrSlvErr;
    r.dma.start(DmaChannel::Mm2s, 0x30000000, 64);
    CHECK(capture_error([&] { (void)r.dma.wait(DmaChannel::Mm2s); }).code() == Errc::DmaError);
    r.sim.faults(DmaChannel::Mm2s).error_bits = 0;
    const auto e = capture_error([&] { r.dma.start(DmaChannel::Mm2s, 0x30000000, 64); });
    CHECK(e.code() == Errc::DmaError);
    CHECK(contains(e.what(), "reset first"));
    r.dma.reset();
    r.dma.start(DmaChannel::Mm2s, 0x30000000, 64);
    CHECK(r.dma.wait(DmaChannel::Mm2s) == 64u);
  }

  TEST_CASE("dma_start_twice_without_wait_is_internal") {
    Rig r;
    r.dma.reset();
    r.dma.start(DmaChannel::Mm2s, 0x30000000, 64);
    CHECK(capture_error([&] { r.dma.start(DmaChannel::Mm2s, 0x30000000, 64); }).code() ==
          Errc::Internal);
    CHECK(capture_error([&] { (void)r.dma.wait(DmaChannel::S2mm); }).code() == Errc::Internal);
  }

  TEST_CASE("dma_start_on_running_non_idle_channel_is_dma_error") {
    Rig r;
    r.dma.reset();
    r.sim.faults(DmaChannel::Mm2s).never_complete = true;
    r.dma.start(DmaChannel::Mm2s, 0x30000000, 64);
    CHECK(capture_error([&] { (void)r.dma.wait(DmaChannel::Mm2s); }).code() == Errc::Timeout);
    const auto e = capture_error([&] { r.dma.start(DmaChannel::Mm2s, 0x30000000, 64); });
    CHECK(e.code() == Errc::DmaError);
    CHECK(contains(e.what(), "not idle"));
  }

  TEST_CASE("dma_start_writes_length_last") {
    Rig r;
    r.dma.reset();
    r.dma.start(DmaChannel::Mm2s, 0x30000000, 64);  // first start: leaves Halted
    (void)r.dma.wait(DmaChannel::Mm2s);
    r.regs.clear_trace();
    r.dma.start(DmaChannel::Mm2s, 0x30000040, 128);
    const auto w = writes_of(r.regs);
    REQUIRE(w.size() == 3);
    CHECK(w[0].offset == axidma::kMm2sDmasr);
    CHECK(w[0].value == (axidma::kSrIoc | axidma::kSrDly | axidma::kSrErrIrq));
    CHECK(w[1].offset == axidma::kMm2sSa);
    CHECK(w[1].value == 0x30000040u);
    CHECK(w[2].offset == axidma::kMm2sLength);
    CHECK(w[2].value == 128u);
  }

  TEST_CASE("dma_wait_completes_on_idle") {
    Rig r;
    r.dma.reset();
    r.sim.faults(DmaChannel::Mm2s).complete_after_polls = 5;
    r.dma.start(DmaChannel::Mm2s, 0x30000000, 64);
    r.regs.clear_trace();
    CHECK(r.dma.wait(DmaChannel::Mm2s) == 64u);
    int sr_reads = 0;
    for (const auto& a : r.regs.trace())
      sr_reads += (!a.write && a.offset == axidma::kMm2sDmasr) ? 1 : 0;
    CHECK(sr_reads >= 5);
    CHECK(r.log.empty());
  }

  TEST_CASE("dma_wait_warns_when_idle_without_ioc") {
    Rig r;
    r.dma.reset();
    r.sim.faults(DmaChannel::Mm2s).omit_ioc = true;
    r.dma.start(DmaChannel::Mm2s, 0x30000000, 64);
    CHECK(r.dma.wait(DmaChannel::Mm2s) == 64u);
    REQUIRE(r.log.size() == 1);
    CHECK(contains(r.log[0], "IOC"));
  }

  TEST_CASE("dma_wait_returns_s2mm_length") {
    Rig r;
    r.dma.reset();
    const std::vector<std::uint32_t> packet(16, 0xabcdu);  // 64 B, shorter than the 256 B buffer
    r.stream.push(packet, true);
    r.dma.start(DmaChannel::S2mm, 0x34000000, 256);
    CHECK(r.dma.wait(DmaChannel::S2mm) == 64u);
    CHECK(r.rx.raw()[15] == 0xabcdu);
    CHECK(r.rx.raw()[16] == 0u);
    r.stream.push(packet, true);
    r.sim.faults(DmaChannel::S2mm).s2mm_bytes =
        32;  // injected LENGTH read back (for the driver tests)
    r.dma.start(DmaChannel::S2mm, 0x34000000, 256);
    CHECK(r.dma.wait(DmaChannel::S2mm) == 32u);
  }

  TEST_CASE("dma_start_times_out_if_channel_stays_halted") {
    Rig r;
    r.dma.reset();
    r.sim.faults(DmaChannel::Mm2s).stuck_halted = true;
    const auto e = capture_error([&] { r.dma.start(DmaChannel::Mm2s, 0x30000000, 64); });
    CHECK(e.code() == Errc::Timeout);
    CHECK(contains(e.what(), "Halted"));
  }

  TEST_CASE("dma_s2mm_packet_longer_than_buffer_is_internal_error") {
    Rig r;
    r.dma.reset();
    r.stream.push(std::vector<std::uint32_t>(128, 1u), true);  // 512 B into a 256 B buffer
    r.dma.start(DmaChannel::S2mm, 0x34000000, 256);
    const auto e = capture_error([&] { (void)r.dma.wait(DmaChannel::S2mm); });
    CHECK(e.code() == Errc::DmaError);
    CHECK(contains(e.what(), "DMAIntErr"));
  }

  TEST_CASE("dma_address_outside_buffers_is_decode_error") {
    Rig r;
    r.dma.reset();
    r.dma.start(DmaChannel::Mm2s, 0x20000000, 64);
    const auto e = capture_error([&] { (void)r.dma.wait(DmaChannel::Mm2s); });
    CHECK(e.code() == Errc::DmaError);
    CHECK(contains(e.what(), "DMADecErr"));
    r.dma.reset();
    r.dma.start(DmaChannel::S2mm, 0x3FFFFFC0, 64);
    r.stream.push(std::vector<std::uint32_t>(16, 1u), true);
    CHECK(contains(capture_error([&] { (void)r.dma.wait(DmaChannel::S2mm); }).what(), "DMADecErr"));
  }

  TEST_CASE("dma_timeouts_are_short_polls") {
    Rig r;
    r.dma.reset();
    r.sim.faults(DmaChannel::Mm2s).never_complete = true;
    r.dma.start(DmaChannel::Mm2s, 0x30000000, 64);
    r.regs.clear_trace();
    CHECK(capture_error([&] { (void)r.dma.wait(DmaChannel::Mm2s); }).code() == Errc::Timeout);
    CHECK(r.regs.trace().size() < 200u);
  }

  TEST_CASE("dma_plan_handles_totals_near_2_pow_32") {
    Rig r;
    const auto chunks = r.dma.plan(0xFFFFFFFFu, 64);
    std::uint64_t covered = 0;
    for (const auto& c : chunks) {
      CHECK(c.offset == covered);
      covered += c.bytes;
    }
    CHECK(covered == 0xFFFFFFFFull);
    CHECK(chunks.size() == (0xFFFFFFFFull + 65471) / 65472);
    CHECK(chunks.back().bytes == 0xFFFFFFFFull % 65472);
  }

  TEST_CASE("dma_wait_times_out_with_decoded_status") {
    Rig r;
    r.dma.reset();
    r.sim.faults(DmaChannel::Mm2s).never_complete = true;
    r.dma.start(DmaChannel::Mm2s, 0x30000000, 64);
    const auto e = capture_error([&] { (void)r.dma.wait(DmaChannel::Mm2s); });
    CHECK(e.code() == Errc::Timeout);
    CHECK(contains(e.what(), "MM2S"));
    CHECK(contains(e.what(), "Running"));
  }

  TEST_CASE("dma_wait_raises_on_error_bits") {
    Rig r;
    r.dma.reset();
    r.sim.faults(DmaChannel::S2mm).error_bits = axidma::kSrSlvErr;
    r.dma.start(DmaChannel::S2mm, 0x34000000, 64);
    const auto e = capture_error([&] { (void)r.dma.wait(DmaChannel::S2mm); });
    CHECK(e.code() == Errc::DmaError);
    CHECK(contains(e.what(), "DMASlvErr"));
    CHECK(contains(e.what(), "S2MM"));
  }

  TEST_CASE("dma_plan_splits_at_max_rounded_to_granule") {
    Rig r;
    const auto chunks = r.dma.plan(78976, 64);
    REQUIRE(chunks.size() == 2);
    CHECK(chunks[0].offset == 0u);
    CHECK(chunks[0].bytes == 65472u);
    CHECK(chunks[1].offset == 65472u);
    CHECK(chunks[1].bytes == 13504u);
    CHECK(r.dma.plan(64, 64).size() == 1);
    CHECK(r.dma.plan(0, 64).empty());
    CHECK(hdc::hw::describe_dmasr(0) == "Running");
    CHECK(hdc::hw::describe_dmasr(axidma::kSrIdle | axidma::kSrIoc) == "Idle|IOC");
    CHECK(hdc::hw::describe_dmasr(axidma::kSrHalted | axidma::kSrSlvErr | axidma::kSrErrIrq) ==
          "Halted|DMASlvErr|ErrIrq");
  }

  TEST_CASE("dma_plan_rejects_granule_above_max") {
    Rig r;
    CHECK(capture_error([&] { (void)r.dma.plan(1u << 20, 0x20000); }).code() ==
          Errc::InvalidArgument);
    CHECK(capture_error([&] { (void)r.dma.plan(64, 0); }).code() == Errc::InvalidArgument);
  }

  TEST_CASE("dma_loopback_round_trip") {
    Rig r;
    r.dma.reset();
    std::vector<std::uint32_t> data(4096);
    for (std::size_t i = 0; i < data.size(); ++i)
      data[i] = static_cast<std::uint32_t>(i * 2654435761u);
    r.tx.write_words(0, data);
    for (const auto& c : r.dma.plan(4096 * 4, 64)) {
      r.dma.start(DmaChannel::Mm2s, 0x30000000 + c.offset, c.bytes);
      CHECK(r.dma.wait(DmaChannel::Mm2s) == c.bytes);
      r.dma.start(DmaChannel::S2mm, 0x34000000 + c.offset, c.bytes);
      CHECK(r.dma.wait(DmaChannel::S2mm) == c.bytes);
    }
    std::vector<std::uint32_t> back(4096);
    r.rx.read_words(0, back);
    CHECK(back == data);
    CHECK(r.sim.transfers(DmaChannel::Mm2s) == 1u);
  }
}
