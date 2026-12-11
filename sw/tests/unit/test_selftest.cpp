// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
//
// The hdc-selftest engine on the simulator (task 6.5.2): it passes on a correct accelerator and
// detects a wrong result and a wrong exception code.
#include <doctest/doctest.h>

#include "common/selftest.hpp"
#include "hdc/regmap.hpp"
#include "support/fixtures.hpp"
#include "support/sim_fixtures.hpp"

using hdc::app::SectionResult;
using hdc::app::SelftestOptions;

namespace {

hdc::testing::SimBoard board(std::uint32_t simd = 16, std::uint32_t cb = 16,
                             std::uint32_t aw = 16) {
  hdc::sim::SimConfig c{simd, 4, cb, aw};
  c.busy_polls = 1;  // the rejected section needs an instruction still busy after INSTR
  return hdc::testing::make_sim_board(c);
}

const SectionResult& section(const std::vector<SectionResult>& all, const std::string& name) {
  for (const SectionResult& s : all)
    if (s.section == name) return s;
  FAIL("no section " << name);
  return all.front();
}

}  // namespace

TEST_SUITE("selftest") {
  TEST_CASE("selftest_passes_on_sim") {
    for (const auto& cfg : {std::array<std::uint32_t, 3>{16, 16, 16}, {4, 8, 16}, {32, 16, 20}}) {
      auto b = board(cfg[0], cfg[1], cfg[2]);
      b.sys->set_recording(false);
      SelftestOptions o;
      o.cases = 20;
      o.stress_iterations = 50;
      const auto all = hdc::app::run_selftest(b.acc, o);
      CHECK(all.size() == hdc::app::selftest_sections().size());
      for (const SectionResult& s : all) {
        CHECK_MESSAGE(s.failures == 0,
                      "SIMD " << cfg[0] << " " << s.section << ": " << s.first_failure);
        if (s.section != "buffer_mapping") CHECK(s.cases > 0);
      }
    }
  }

  TEST_CASE("selftest_detects_wrong_result") {
    auto b = board();
    b.sim().faults().after_execute = [&b](const hdc::isa::Instruction& i) {
      if (i.instr == hdc::regmap::opcode::kBind) {  // flip one result bit in the bank
        auto bank = b.sim().bank(i.regs.rd >> 16);
        bank[(i.regs.rd & 0xFFFF) / 4] ^= 1u;
      }
    };
    SelftestOptions o;
    o.cases = 10;
    o.only = {"bind", "permute"};
    const auto all = hdc::app::run_selftest(b.acc, o);
    CHECK(section(all, "bind").failures == 10);
    CHECK(hdc::testing::contains(section(all, "bind").first_failure, "ref::bind"));
    CHECK(section(all, "permute").failures == 0);
  }

  TEST_CASE("selftest_detects_wrong_exception_code") {
    auto b = board();
    // the first instruction with a legal opcode reports ILLEGAL_ADDRESS whatever it is: here the
    // valid BIND that follows the first case, which must end with done
    b.sim().faults().force_exception = 0x101u;
    SelftestOptions o;
    o.only = {"exceptions"};
    const auto all = hdc::app::run_selftest(b.acc, o);
    CHECK(section(all, "exceptions").failures >= 1);
    CHECK(hdc::testing::contains(section(all, "exceptions").first_failure, "STATUS 0x4"));
  }

  TEST_CASE("selftest_rejected_and_perm_raw_pass_on_sim") {
    auto b = board();
    SelftestOptions o;
    o.only = {"perm_raw", "rejected"};
    const auto all = hdc::app::run_selftest(b.acc, o);
    CHECK(section(all, "perm_raw").failures == 0);
    CHECK(section(all, "rejected").failures == 0);
    CHECK(b.sim().rejected_count() == 1);
  }

  TEST_CASE("selftest_buffer_mapping_reports_host_memory") {
    auto b = board();
    SelftestOptions o;
    o.only = {"buffer_mapping"};
    const auto all = hdc::app::run_selftest(b.acc, o);
    CHECK(section(all, "buffer_mapping").info == "host memory (simulated buffers)");
    CHECK(hdc::app::to_json(all[0]).find("\"section\":\"buffer_mapping\"") == 1);
  }

  TEST_CASE("selftest_rejects_unknown_section") {
    auto b = board();
    SelftestOptions o;
    o.only = {"nope"};
    CHECK(hdc::testing::capture_error([&] { (void)hdc::app::run_selftest(b.acc, o); }).code() ==
          hdc::Errc::InvalidArgument);
  }
}
