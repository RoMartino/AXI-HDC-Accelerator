// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
//
// Accelerator operations (task 6.3.5, Review Focus 1-2): results against hdc::ref, STATUS
// polling, rejected instructions, timeouts, exception translation (EXC_CODE/EXC_INFO read before
// the W1C), checks before any bus access, register cache, performance counters, reset.
#include <doctest/doctest.h>

#include <random>

#include "hdc/accelerator.hpp"
#include "hdc/error.hpp"
#include "hdc/ops.hpp"
#include "hdc/regmap.hpp"
#include "support/fixtures.hpp"
#include "support/sim_fixtures.hpp"

namespace r = hdc::regmap::reg;
using hdc::Errc;
using hdc::Hypervector;
using hdc::SpmAddr;
using hdc::sim::SimConfig;
using hdc::testing::capture_error;
using hdc::testing::contains;
using hdc::testing::make_sim_board;

namespace {

constexpr std::uint32_t kBank = 1u << 16;
const SpmAddr A(0), B(kBank), C(2 * kBank), Dd(3 * kBank);

Hypervector fetch(hdc::Accelerator& acc, SpmAddr at, std::uint32_t dim) {
  std::vector<std::uint32_t> w(dim / 32);
  acc.store(at, w);
  return Hypervector::from_words(dim, w);
}

Hypervector put_random(hdc::Accelerator& acc, SpmAddr at, std::uint32_t dim, std::mt19937_64& rng) {
  const auto w = hdc::testing::random_words(rng, dim / 32);
  acc.load(at, w);
  return Hypervector::from_words(dim, w);
}

std::size_t count(const std::vector<hdc::hw::FakeBus::Access>& t, bool write, std::uint32_t off) {
  std::size_t n = 0;
  for (const auto& a : t) n += (a.write == write && a.offset == off) ? 1u : 0u;
  return n;
}

}  // namespace

TEST_SUITE("accelerator_ops") {
  TEST_CASE("each_op_matches_ref_on_sim") {
    auto b = make_sim_board();
    std::mt19937_64 rng(11);
    for (std::uint32_t dim : {512u, 1024u, 4096u}) {
      b.acc.set_dimension(dim);
      const Hypervector x = put_random(b.acc, A, dim, rng);
      const Hypervector y = put_random(b.acc, B, dim, rng);
      b.acc.bind(C, A, B);
      CHECK(fetch(b.acc, C, dim) == hdc::ref::bind(x, y));
      // BUNDLE three vectors from zero counters, then CLIP
      const std::uint32_t cwords = dim * 16 / 32;
      b.acc.load(Dd, std::vector<std::uint32_t>(cwords, 0u));
      hdc::CounterVector acc(dim, 16);
      for (const Hypervector* h : {&x, &x, &y}) {
        b.acc.load(B, h->words());
        CHECK_FALSE(b.acc.bundle(Dd, Dd, B));
        hdc::ref::bundle(acc, *h);
      }
      std::vector<std::uint32_t> cw(cwords);
      b.acc.store(Dd, cw);
      CHECK(hdc::CounterVector::from_words(dim, 16, cw) == acc);
      b.acc.clip(C, Dd, 3);
      CHECK(fetch(b.acc, C, dim) == hdc::ref::clip(acc, 3));
      b.acc.permute(C, A, 5);
      CHECK(fetch(b.acc, C, dim) == hdc::ref::permute(x, 5, 16));
      b.acc.load(B, y.words());
      b.acc.similarity(C, A, B);
      CHECK(b.acc.read_word(C) == hdc::ref::hamming(x, y));
    }
  }

  TEST_CASE("bundle_returns_overflow_and_clears_flag") {
    auto b = make_sim_board(SimConfig{16, 4, 4, 16});
    b.acc.set_dimension(512);
    b.acc.load(A, std::vector<std::uint32_t>(512 * 4 / 32, 0u));
    b.acc.load(B, std::vector<std::uint32_t>(16, 0xFFFFFFFFu));
    for (int i = 0; i < 15; ++i) CHECK_FALSE(b.acc.bundle(A, A, B));
    CHECK(b.acc.bundle(A, A, B));
    CHECK_FALSE(b.acc.status().overflow);  // the driver cleared the flag it reported
    CHECK_FALSE(b.acc.bundle(A, A, B));
  }

  TEST_CASE("search_returns_index_and_distance_from_registers") {
    auto b = make_sim_board();
    std::mt19937_64 rng(12);
    b.acc.set_dimension(1024);
    std::vector<Hypervector> classes;
    std::vector<std::uint32_t> all;
    for (int k = 0; k < 5; ++k) {
      classes.push_back(Hypervector::from_words(1024, hdc::testing::random_words(rng, 32)));
      all.insert(all.end(), classes.back().words().begin(), classes.back().words().end());
    }
    b.acc.load(B, all);
    Hypervector q = classes[3];
    for (std::uint32_t i = 0; i < 100; ++i) q.flip_bit(i * 7);
    b.acc.load(A, q.words());
    const hdc::SearchResult s = b.acc.search(C, A, B, 5);
    const hdc::SearchResult want = hdc::ref::search(q, classes);
    CHECK(s.index == 3);
    CHECK(s.index == want.index);
    CHECK(s.distance == want.distance);
    CHECK(b.acc.read_word(C) == 3u);
    // ties: the first class wins; and a search right after another starts from scratch
    b.acc.load(B, std::vector<std::uint32_t>(64, 0u));  // classes 0 and 1 equal
    const hdc::SearchResult t = b.acc.search(C, A, B, 2);
    CHECK(t.index == 0);
    CHECK(t.distance == q.popcount());
  }

  TEST_CASE("search_programs_class_count") {
    auto b = make_sim_board();
    b.acc.set_dimension(1024);
    b.acc.load(A, std::vector<std::uint32_t>(32, 0u));
    b.acc.load(B, std::vector<std::uint32_t>(32 * 26, 0u));
    b.sys->clear_events();
    b.acc.search(C, A, B, 26);
    CHECK(b.sim().history().back().regs.hvclass == 26u);
  }

  TEST_CASE("permute_writes_k_mod_rows_to_rs2") {
    auto b = make_sim_board();
    b.acc.set_dimension(1024);  // R = 2 rows at SIMD 16
    b.acc.load(A, std::vector<std::uint32_t>(32, 1u));
    b.acc.permute(C, A, 2 + 3);
    CHECK(b.sim().history().back().regs.rs2 == 1u);
    b.acc.permute(C, A, 0xFFFFFFFFu);
    CHECK(b.sim().history().back().regs.rs2 == 1u);
  }

  TEST_CASE("accelerator_waits_while_fakebus_reports_busy") {
    auto b = make_sim_board();
    std::mt19937_64 rng(13);
    b.acc.set_dimension(1024);
    const Hypervector x = put_random(b.acc, A, 1024, rng), y = put_random(b.acc, B, 1024, rng);
    b.sim().faults().busy_polls = 50;
    b.sys->accel_bus().clear_trace();
    b.acc.bind(C, A, B);
    const auto& t = b.sys->accel_bus().trace();
    CHECK(count(t, false, r::status::kOffset) >= 51);
    CHECK(count(t, true, r::instr::kOffset) == 1);
    b.sim().faults().busy_polls = 0;
    CHECK(fetch(b.acc, C, 1024) == hdc::ref::bind(x, y));
  }

  TEST_CASE("back_to_back_ops_never_issue_while_busy") {
    auto b = make_sim_board();
    b.sys->set_recording(false);
    std::mt19937_64 rng(14);
    b.acc.set_dimension(1024);
    put_random(b.acc, A, 1024, rng);
    put_random(b.acc, B, 1024, rng);
    b.acc.load(Dd, std::vector<std::uint32_t>(512, 0u));
    b.sys->accel_bus().set_tracing(true);
    b.sys->accel_bus().clear_trace();
    for (int i = 0; i < 1000; ++i) {
      b.sim().faults().busy_polls = static_cast<std::uint32_t>(rng() % 8);
      switch (rng() % 4) {
        case 0:
          b.acc.bind(C, A, B);
          break;
        case 1:
          b.acc.similarity(C, A, B);
          break;
        case 2:
          b.acc.permute(C, A, static_cast<std::uint32_t>(rng()));
          break;
        default:
          b.acc.search(C, A, B, 1);
          break;
      }
    }
    // between two INSTR writes there is always a STATUS read with busy = 0 and done = 1
    bool seen_done = true;
    std::size_t instr_writes = 0;
    for (const auto& a : b.sys->accel_bus().trace()) {
      if (a.write && a.offset == r::instr::kOffset) {
        CHECK(seen_done);
        seen_done = false;
        ++instr_writes;
      } else if (!a.write && a.offset == r::status::kOffset && (a.value & 3u) == 2u) {
        seen_done = true;
      }
    }
    CHECK(instr_writes == 1000);
    CHECK(b.sim().rejected_count() == 0);
  }

  TEST_CASE("op_raises_instruction_rejected") {
    auto b = make_sim_board();
    b.acc.set_dimension(1024);
    b.sim().faults().reject_next = true;
    const auto e = capture_error([&] { b.acc.bind(C, A, B); });
    CHECK(e.code() == Errc::InstructionRejected);
    CHECK(contains(e.what(), "BIND"));
    CHECK_NOTHROW(b.acc.bind(C, A, B));
  }

  TEST_CASE("op_times_out_when_busy_forever") {
    auto b = make_sim_board();
    b.acc.set_dimension(1024);
    b.sim().faults().stuck_busy = true;
    const auto e = capture_error([&] { b.acc.bind(C, A, B); });
    CHECK(e.code() == Errc::Timeout);
    CHECK(contains(e.what(), "BIND"));
    CHECK(contains(e.what(), "STATUS=0x1"));
    CHECK(contains(e.what(), "soft-reset"));
    CHECK(b.acc.generation() == 1);
    CHECK_NOTHROW(b.acc.bind(C, A, B));  // the core is usable again
  }

  TEST_CASE("op_translates_hardware_exception") {
    auto b = make_sim_board();
    b.acc.set_dimension(1024);
    for (std::uint32_t code : {0x100u, 0x101u, 0x102u, 0x103u, 0x104u, 0x105u, 0x106u}) {
      b.sim().faults().force_exception = code;
      b.sys->clear_events();
      const auto e = capture_error([&] { b.acc.bind(C, A, B); });
      CHECK(e.code() == Errc::HardwareException);
      CHECK(e.hw_code() == code);
      CHECK(contains(e.what(), hdc::isa::describe_exception(code)));
      CHECK(contains(e.what(), "instruction BIND, operand RS1"));
      // EXC_CODE and EXC_INFO are read before the W1C of error (clearing it clears them)
      const auto& ev = b.sys->events();
      std::size_t code_read = ev.size(), info_read = ev.size(), w1c = ev.size();
      for (std::size_t i = 0; i < ev.size(); ++i) {
        if (ev[i].kind == hdc::sim::SimEvent::Kind::AccelRead &&
            ev[i].offset == r::exc_code::kOffset)
          code_read = std::min(code_read, i);
        if (ev[i].kind == hdc::sim::SimEvent::Kind::AccelRead &&
            ev[i].offset == r::exc_info::kOffset)
          info_read = std::min(info_read, i);
        if (ev[i].kind == hdc::sim::SimEvent::Kind::AccelWrite &&
            ev[i].offset == r::status::kOffset && (ev[i].value & 4u) != 0)
          w1c = std::min(w1c, i);
      }
      CHECK(code_read < w1c);
      CHECK(info_read < w1c);
      CHECK(w1c < ev.size());
    }
  }

  TEST_CASE("op_recovers_after_exception_without_reset") {
    auto b = make_sim_board();
    b.acc.set_dimension(1024);
    b.sim().faults().force_exception = 0x103u;
    b.sys->clear_events();
    CHECK(capture_error([&] { b.acc.bind(C, A, B); }).code() == Errc::HardwareException);
    CHECK_NOTHROW(b.acc.bind(C, A, B));
    for (const auto& e : b.sys->events()) {
      CHECK_FALSE(
          (e.kind == hdc::sim::SimEvent::Kind::AccelWrite && e.offset == r::control::kOffset));
      CHECK(e.kind != hdc::sim::SimEvent::Kind::GpioWrite);
    }
    CHECK(b.acc.generation() == 0);
  }

  TEST_CASE("ops_validate_before_bus_access") {
    auto b = make_sim_board();
    b.acc.set_dimension(1024);
    b.sys->clear_events();
    struct Case {
      const char* what;
      std::function<void()> f;
      std::uint32_t code;
    };
    const Case cases[] = {
        {"unaligned", [&] { b.acc.bind(C, SpmAddr(16), B); }, 0x101},
        {"bank >= SPM_NUM", [&] { b.acc.bind(SpmAddr(4 * kBank), A, B); }, 0x101},
        {"footprint out of bank", [&] { b.acc.bind(C, SpmAddr(kBank - 64), B); }, 0x102},
        {"same bank sources", [&] { b.acc.bind(C, A, SpmAddr(1024)); }, 0x103},
        {"partial overlap", [&] { b.acc.bind(SpmAddr(64), A, B); }, 0x104},
        {"PERM in place", [&] { b.acc.permute(A, A, 1); }, 0x104},
        {"CLIP N >= 2^CB", [&] { b.acc.clip(C, A, 0x10000); }, 0x105},
        {"SEARCH 0 classes", [&] { b.acc.search(C, A, B, 0); }, 0x105},
    };
    for (const Case& c : cases) {
      const auto e = capture_error(c.f);
      CHECK_MESSAGE(e.code() == Errc::InvalidArgument, c.what);
      CHECK_MESSAGE(e.hw_code() == c.code, c.what);
      CHECK(contains(e.what(), "the hardware would raise"));
    }
    CHECK(b.sys->events().empty());
    auto fresh = make_sim_board();
    fresh.sys->clear_events();
    const auto e = capture_error([&] { fresh.acc.bind(C, A, B); });  // no dimension yet
    CHECK(e.code() == Errc::InvalidArgument);
    CHECK(contains(e.what(), "set_dimension"));
    CHECK(fresh.sys->events().empty());
  }

  TEST_CASE("set_dimension_rejects_non_row_multiple_and_zero") {
    auto b = make_sim_board();
    for (std::uint32_t d : {0u, 1056u, 100u, 8u * 65536u + 512u}) {
      const auto e = capture_error([&] { b.acc.set_dimension(d); });
      CHECK(e.code() == Errc::InvalidArgument);
      CHECK(e.hw_code() == 0x100u);
    }
    CHECK(b.acc.dimension() == 0);
    b.acc.set_dimension(8u * 65536u);  // a whole bank
    CHECK(b.acc.dimension() == 8u * 65536u);
  }

  TEST_CASE("register_cache_skips_unchanged_writes") {
    auto b = make_sim_board();
    b.acc.set_dimension(1024);
    b.acc.load(Dd, std::vector<std::uint32_t>(512, 0u));
    b.acc.bundle(Dd, Dd, A);
    b.sys->accel_bus().clear_trace();
    b.acc.bundle(Dd, Dd, A);
    std::size_t writes = 0;
    for (const auto& a : b.sys->accel_bus().trace()) {
      if (a.write && a.offset != r::status::kOffset) {
        ++writes;
        CHECK(a.offset == r::instr::kOffset);
      }
    }
    CHECK(writes == 1);
  }

  TEST_CASE("register_cache_invalidated_after_reset_and_exception") {
    auto b = make_sim_board();
    b.acc.set_dimension(1024);
    b.acc.bind(C, A, B);
    b.acc.reset();
    b.sys->accel_bus().clear_trace();
    b.acc.bind(C, A, B);
    CHECK(count(b.sys->accel_bus().trace(), true, r::hvsize::kOffset) == 1);
    b.sim().faults().force_exception = 0x101u;
    CHECK(capture_error([&] { b.acc.bind(C, A, B); }).code() == Errc::HardwareException);
    b.sys->accel_bus().clear_trace();
    b.acc.bind(C, A, B);
    CHECK(count(b.sys->accel_bus().trace(), true, r::rs1::kOffset) == 1);
  }

  TEST_CASE("validate_false_lets_hardware_raise") {
    hdc::AcceleratorOptions o = hdc::testing::test_options();
    o.validate = false;
    auto b = make_sim_board({}, o);
    b.acc.set_dimension(1024);
    const auto e = capture_error([&] { b.acc.bind(C, A, SpmAddr(1024)); });
    CHECK(e.code() == Errc::HardwareException);
    CHECK(e.hw_code() == 0x103u);
    CHECK(contains(e.what(), "READ_SAME_SCRATCHPAD"));
    CHECK(contains(e.what(), "operand RS2"));
  }

  TEST_CASE("execute_raw_reports_without_throwing") {
    auto b = make_sim_board();
    hdc::isa::Registers g;
    g.hvsize = 128;
    g.rs1 = 0;
    g.rs2 = 0;  // same bank
    g.rd = 2 * kBank;
    const auto bad = b.acc.execute_raw(hdc::regmap::opcode::kBind, g);
    CHECK(bad.status.error);
    CHECK(bad.status.exception_code == 0x103u);
    CHECK(bad.status.exception_info == 0x301u);
    CHECK(bad.perf_delta == 1);
    g.rs2 = kBank;
    const auto ok = b.acc.execute_raw(hdc::regmap::opcode::kBind, g);
    CHECK(ok.status.done);
    CHECK(ok.perf_delta == 2 + 5);
    const auto ill = b.acc.execute_raw(0x3u, g);
    CHECK(ill.status.exception_code == 0x2u);
    CHECK(ill.perf_delta == 0);
    CHECK_FALSE(b.acc.status().error);
  }

  TEST_CASE("perf_counters_absent_throws_unsupported") {
    SimConfig c;
    c.perf_counters = false;
    auto b = make_sim_board(c);
    CHECK(capture_error([&] { (void)b.acc.perf_counters(); }).code() == Errc::Unsupported);
  }

  TEST_CASE("perf_counters_read_six_values") {
    auto b = make_sim_board();
    b.acc.set_dimension(1024);  // R = 2
    b.acc.clear_perf_counters();
    b.acc.load(Dd, std::vector<std::uint32_t>(512, 0u));
    b.acc.bind(C, A, B);
    b.acc.bundle(Dd, Dd, A);
    b.acc.clip(C, Dd, 1);
    b.acc.permute(C, A, 1);
    b.acc.similarity(C, A, B);
    b.acc.search(C, A, B, 3);
    const hdc::PerfCounters p = b.acc.perf_counters();
    CHECK(p.bind == 2 + 5);
    CHECK(p.bundle == 2 * 16 + 5);
    CHECK(p.clip == 2 * 16 + 5);
    CHECK(p.permute == 2 + 4);
    CHECK(p.similarity == 2 + 7);
    CHECK(p.search == 2 * 3 + 8);
  }

  TEST_CASE("reset_increments_generation_and_keeps_dimension") {
    auto b = make_sim_board();
    b.acc.set_dimension(2048);
    b.acc.load(A, std::vector<std::uint32_t>(64, 7u));
    b.acc.reset();
    CHECK(b.acc.generation() == 1);
    CHECK(b.acc.dimension() == 2048);
    std::vector<std::uint32_t> back(64);
    b.acc.store(A, back);
    CHECK(back == std::vector<std::uint32_t>(64, 7u));  // a soft reset keeps the banks
    b.acc.recover_stream_path();
    CHECK(b.acc.generation() == 2);
  }
}
