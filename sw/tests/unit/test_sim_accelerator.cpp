// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
//
// The simulated accelerator (plan D4), driven through its registers without the driver.
#include <doctest/doctest.h>

#include <random>
#include <vector>

#include "hdc/error.hpp"
#include "hdc/ops.hpp"
#include "hdc/regmap.hpp"
#include "hdc/sim/sim_system.hpp"
#include "support/fixtures.hpp"
#include "support/sim_fixtures.hpp"

namespace r = hdc::regmap::reg;
using hdc::Hypervector;
using hdc::sim::SimConfig;
using hdc::sim::SimSystem;
using hdc::testing::capture_error;

namespace {

constexpr std::uint32_t kBank = 1u << 16;

std::vector<std::uint32_t> vec(hdc::Span<const std::uint32_t> w) {
  return std::vector<std::uint32_t>(w.begin(), w.end());
}

struct Rig {
  std::shared_ptr<SimSystem> sys;
  hdc::hw::FakeBus& bus;
  explicit Rig(SimConfig c = {}) : sys(SimSystem::create(with_gpio(c))), bus(sys->accel_bus()) {}
  static SimConfig with_gpio(SimConfig c) {
    c.gpio_initial = 1;  // out of reset
    return c;
  }
  hdc::sim::SimAccelerator& sim() { return sys->accelerator(); }
  void regs(std::uint32_t hvsize, std::uint32_t rs1, std::uint32_t rs2, std::uint32_t rd,
            std::uint32_t hvclass = 0) {
    bus.write32(r::hvsize::kOffset, hvsize);
    bus.write32(r::rs1::kOffset, rs1);
    bus.write32(r::rs2::kOffset, rs2);
    bus.write32(r::rd::kOffset, rd);
    bus.write32(r::hvclass::kOffset, hvclass);
  }
  std::uint32_t issue(std::uint32_t op) {
    bus.write32(r::instr::kOffset, op);
    std::uint32_t st = 0;
    for (int i = 0; i < 1000; ++i) {
      st = bus.read32(r::status::kOffset);
      if ((st & 1u) == 0) break;
    }
    return st;
  }
  void w1c() { bus.write32(r::status::kOffset, 0x1E); }
  std::vector<std::uint32_t> words(std::uint32_t addr, std::uint32_t n) {
    auto b = sim().bank(addr >> 16);
    const std::uint32_t w = (addr & 0xFFFF) / 4;
    return std::vector<std::uint32_t>(b.begin() + w, b.begin() + w + n);
  }
  void put(std::uint32_t addr, const std::vector<std::uint32_t>& v) {
    auto b = sim().bank(addr >> 16);
    std::copy(v.begin(), v.end(), b.begin() + (addr & 0xFFFF) / 4);
  }
};

}  // namespace

TEST_SUITE("sim_accelerator") {
  TEST_CASE("sim_executes_each_op_like_ref") {
    Rig g;
    std::mt19937_64 rng(7);
    const std::uint32_t hv = 128, dim = 1024, cb = 16;
    for (int k = 0; k < 200; ++k) {
      const auto pick = [&rng](std::uint32_t n) { return static_cast<std::uint32_t>(rng() % n); };
      const std::uint32_t a = pick(64) * 64, b = kBank + pick(64) * 64;
      const std::uint32_t c = 2 * kBank + pick(30) * 2048, d = 3 * kBank + pick(64) * 64;
      const auto va = hdc::testing::random_words(rng, hv / 4);
      const auto vb = hdc::testing::random_words(rng, hv / 4);
      std::vector<std::uint32_t> counters(hv * cb / 4);
      for (auto& x : counters) x = static_cast<std::uint32_t>(rng() & 0x00070007u);
      g.put(a, va);
      g.put(b, vb);
      g.put(c, counters);
      const Hypervector A = Hypervector::from_words(dim, va), B = Hypervector::from_words(dim, vb);
      // BIND
      g.regs(hv, a, b, d);
      CHECK(g.issue(hdc::regmap::opcode::kBind) == 2u);
      g.w1c();
      CHECK(g.words(d, hv / 4) == vec(hdc::ref::bind(A, B).words()));
      // BUNDLE in place
      hdc::CounterVector acc = hdc::CounterVector::from_words(dim, cb, counters);
      hdc::ref::bundle(acc, B);
      g.regs(hv, c, b, c);
      g.issue(hdc::regmap::opcode::kBundle);
      g.w1c();
      CHECK(g.words(c, hv * cb / 4) == vec(acc.words()));
      // CLIP
      const std::uint32_t n = static_cast<std::uint32_t>(rng() % 20);
      g.regs(hv, c, n, d);
      g.issue(hdc::regmap::opcode::kClip);
      g.w1c();
      const Hypervector cl = hdc::ref::clip(acc, n);
      CHECK(g.words(d, hv / 4) == vec(cl.words()));
      // PERM (any k)
      const std::uint32_t kk = static_cast<std::uint32_t>(rng());
      g.regs(hv, a, kk, d);
      g.issue(hdc::regmap::opcode::kPerm);
      g.w1c();
      const Hypervector p = hdc::ref::permute(A, kk, 16);
      CHECK(g.words(d, hv / 4) == vec(p.words()));
      // SIM: one word
      g.put(d, std::vector<std::uint32_t>(16, 0xDEADBEEFu));
      g.regs(hv, a, b, d);
      g.issue(hdc::regmap::opcode::kSim);
      g.w1c();
      const auto row = g.words(d, 16);
      CHECK(row[0] == hdc::ref::hamming(A, B));
      CHECK(row[1] == 0xDEADBEEFu);
      // SEARCH over 3 classes at b
      std::vector<Hypervector> classes;
      for (std::uint32_t q = 0; q < 3; ++q)
        classes.push_back(Hypervector::from_words(dim, g.words(b + q * hv, hv / 4)));
      const hdc::SearchResult s = hdc::ref::search(A, classes);
      g.regs(hv, a, b, d, 3);
      g.issue(hdc::regmap::opcode::kSearch);
      g.w1c();
      CHECK(g.words(d, 1)[0] == s.index);
      CHECK(g.bus.read32(r::search_idx::kOffset) == s.index);
      CHECK(g.bus.read32(r::search_dist::kOffset) == s.distance);
    }
    CHECK(g.sim().history().size() == 1200);
  }

  TEST_CASE("sim_rejects_instruction_while_busy") {
    Rig g;
    g.sim().faults().busy_polls = 5;
    g.regs(64, 0, kBank, 2 * kBank);
    g.bus.write32(r::instr::kOffset, hdc::regmap::opcode::kBind);
    g.bus.write32(r::instr::kOffset, hdc::regmap::opcode::kSim);  // while busy
    std::uint32_t st = 0;
    for (int i = 0; i < 10; ++i) st = g.bus.read32(r::status::kOffset);
    CHECK(st == (0x2u | 0x10u));  // done | rejected
    CHECK(g.sim().rejected_count() == 1);
    CHECK(g.sim().history().size() == 1);
    CHECK(g.bus.read32(r::instr::kOffset) == hdc::regmap::opcode::kBind);
  }

  TEST_CASE("sim_reports_exception_and_returns_idle") {
    Rig g;
    g.regs(64, 0, 0, 2 * kBank);  // both sources in bank 0
    const std::uint32_t st = g.issue(hdc::regmap::opcode::kBind);
    CHECK(st == 0x4u);  // error only: not busy, not done
    CHECK(g.bus.read32(r::exc_code::kOffset) == hdc::regmap::exc_code::kReadSameScratchpad);
    CHECK(g.bus.read32(r::exc_info::kOffset) == 0x301u);
    // a second exception while error = 1 is not recorded
    g.regs(0, 0, kBank, 2 * kBank);
    g.issue(hdc::regmap::opcode::kBind);
    CHECK(g.bus.read32(r::exc_code::kOffset) == hdc::regmap::exc_code::kReadSameScratchpad);
    // clearing error clears EXC_CODE and EXC_INFO
    g.bus.write32(r::status::kOffset, 0x4u);
    CHECK(g.bus.read32(r::exc_code::kOffset) == 0u);
    CHECK(g.bus.read32(r::exc_info::kOffset) == 0u);
    // an illegal INSTR value: opcode 0 in EXC_INFO, INSTR unchanged
    g.issue(0x3u);
    CHECK(g.bus.read32(r::exc_code::kOffset) == hdc::regmap::exc_code::kIllegalInstruction);
    CHECK(g.bus.read32(r::exc_info::kOffset) == 0x500u);
    CHECK(g.bus.read32(r::instr::kOffset) == hdc::regmap::opcode::kBind);
  }

  TEST_CASE("sim_status_w1c_clears_only_written_bits") {
    Rig g;
    g.sim().faults().reject_next = true;
    g.regs(64, 0, kBank, 2 * kBank);
    g.issue(hdc::regmap::opcode::kBind);  // rejected
    g.issue(hdc::regmap::opcode::kBind);  // done
    CHECK(g.bus.read32(r::status::kOffset) == 0x12u);
    g.bus.write32(r::status::kOffset, 0x2u);
    CHECK(g.bus.read32(r::status::kOffset) == 0x10u);
    g.bus.write32(r::status::kOffset, 0x10u);
    CHECK(g.bus.read32(r::status::kOffset) == 0u);
  }

  TEST_CASE("sim_bundle_sets_sticky_overflow") {
    Rig g(SimConfig{16, 4, 4, 16});
    g.put(kBank, std::vector<std::uint32_t>(16, 0xFFFFFFFFu));  // an all-ones vector
    for (int i = 0; i < 15; ++i) {
      g.regs(64, 0, kBank, 0);
      CHECK(g.issue(hdc::regmap::opcode::kBundle) == 0x2u);
      g.w1c();
    }
    g.regs(64, 0, kBank, 0);
    CHECK(g.issue(hdc::regmap::opcode::kBundle) == (0x2u | 0x8u));  // 16th: wraps to 0
    CHECK(g.words(0, 1)[0] == 0u);
  }

  TEST_CASE("sim_memld_waits_for_stream_and_flags_tlast_mismatch") {
    Rig g;
    hdc::sim::SimAccelerator& s = g.sim();
    g.bus.write32(r::wsize::kOffset, 128);
    g.bus.write32(r::rs1::kOffset, kBank);
    g.bus.write32(r::instr::kOffset, hdc::regmap::opcode::kMemld);
    CHECK((g.bus.read32(r::status::kOffset) & 1u) == 1u);  // waits for data
    std::vector<std::uint32_t> data(32);
    for (std::uint32_t i = 0; i < 32; ++i) data[i] = i + 1;
    s.push(data, true);
    CHECK(g.bus.read32(r::status::kOffset) == 0x2u);
    CHECK(g.words(kBank, 32) == data);
    g.w1c();
    // shorter packet: stops at TLAST, error, the beats received are written
    g.bus.write32(r::instr::kOffset, hdc::regmap::opcode::kMemld);
    s.push(std::vector<std::uint32_t>(16, 7u), true);
    CHECK(g.bus.read32(r::status::kOffset) == 0x4u);
    CHECK(g.bus.read32(r::exc_code::kOffset) == hdc::regmap::exc_code::kTlastMismatch);
    CHECK(g.bus.read32(r::exc_info::kOffset) == 0x940u);  // MEMLD, operand WSIZE
    CHECK(g.words(kBank, 16) == std::vector<std::uint32_t>(16, 7u));
    g.w1c();
    // longer packet: the extra beats stay in the stream
    g.bus.write32(r::instr::kOffset, hdc::regmap::opcode::kMemld);
    s.push(std::vector<std::uint32_t>(48, 9u), true);
    CHECK(g.bus.read32(r::exc_code::kOffset) == hdc::regmap::exc_code::kTlastMismatch);
    CHECK(s.queued_input_words() == 16);
  }

  TEST_CASE("sim_gpio_reset_clears_stream_path_when_configured") {
    Rig g;
    g.sim().push(std::vector<std::uint32_t>(16, 1u), true);  // stale beats, no MEMLD
    CHECK(g.sim().queued_input_words() == 16);
    g.sys->gpio_bus().write32(0, 0);
    CHECK(g.sim().held_in_reset());
    g.regs(64, 0, kBank, 2 * kBank);
    g.issue(hdc::regmap::opcode::kBind);
    CHECK(g.sim().rejected_count() == 1);
    g.sys->gpio_bus().write32(0, 1);
    CHECK(g.sim().queued_input_words() == 0);
  }

  TEST_CASE("sim_gpio_reset_core_only_keeps_queued_beats") {
    SimConfig c;
    c.gpio_resets_stream_path = false;
    Rig g(c);
    g.sim().push(std::vector<std::uint32_t>(16, 1u), true);
    g.sys->gpio_bus().write32(0, 0);
    g.sys->gpio_bus().write32(0, 1);
    CHECK(g.sim().queued_input_words() == 16);
  }

  TEST_CASE("sim_soft_reset_clears_state_keeps_banks") {
    Rig g;
    g.put(0, std::vector<std::uint32_t>(16, 0xA5A5A5A5u));
    g.sim().faults().stuck_busy = true;
    g.regs(64, 0, kBank, 2 * kBank);
    g.bus.write32(r::instr::kOffset, hdc::regmap::opcode::kBind);
    for (int i = 0; i < 100; ++i) CHECK((g.bus.read32(r::status::kOffset) & 1u) == 1u);
    g.bus.write32(r::control::kOffset, 1u);
    CHECK(g.bus.read32(r::status::kOffset) == 0u);
    CHECK(g.words(0, 1)[0] == 0xA5A5A5A5u);
    CHECK(g.bus.read32(r::hvsize::kOffset) == 64u);  // operand registers are kept
  }

  TEST_CASE("sim_perf_counters_follow_formulas_and_clear") {
    Rig g;
    g.regs(128, 0, kBank, 2 * kBank);  // R = 2 rows at SIMD 16
    g.issue(hdc::regmap::opcode::kBind);
    g.w1c();
    CHECK(g.bus.read32(r::perf_bind::kOffset) == 2 + 5);
    g.regs(128, 0, kBank, 2 * kBank, 3);
    g.issue(hdc::regmap::opcode::kSearch);
    g.w1c();
    CHECK(g.bus.read32(r::perf_search::kOffset) == 2 * 3 + 8);
    g.regs(128, 0, 0, 2 * kBank);  // raises: one cycle
    g.issue(hdc::regmap::opcode::kBind);
    g.w1c();
    CHECK(g.bus.read32(r::perf_bind::kOffset) == 2 + 5 + 1);
    g.bus.write32(r::control::kOffset, 8u);
    CHECK(g.bus.read32(r::perf_bind::kOffset) == 0u);
  }

  TEST_CASE("sim_writes_to_read_only_registers_are_errors") {
    Rig g;
    CHECK(capture_error([&] { g.bus.write32(r::config::kOffset, 0); }).code() ==
          hdc::Errc::Internal);
    CHECK(capture_error([&] { g.bus.write32(0x04, 0); }).code() == hdc::Errc::Internal);
    CHECK(g.bus.read32(r::config::kOffset) == 0x90100410u);
    CHECK(g.bus.read32(r::id::kOffset) == 0x48444341u);
  }
}
