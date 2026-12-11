// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
//
// Command-line helpers of the programs (task 6.5.1).
#include <doctest/doctest.h>

#include "common/cli.hpp"
#include "hdc/error.hpp"
#include "support/fixtures.hpp"

using hdc::app::ArgParser;
using hdc::app::BackendChoice;

TEST_SUITE("cli") {
  TEST_CASE("cli_parses_options_and_rejects_unknown") {
    bool flag = false, sim = false;
    std::string name, sim_cfg;
    std::uint32_t n = 0;
    std::uint64_t big = 0;
    ArgParser p("prog", "test");
    p.flag("flag", flag, "a flag");
    p.option("name", name, "S", "a string");
    p.option("n", n, "N", "a number");
    p.option("big", big, "N", "a 64-bit number");
    p.optional_value("sim", sim, sim_cfg, "CFG", "optional value");
    const char* ok[] = {"prog",     "--flag", "--name",     "x",
                        "--n=0x10", "--big",  "5000000000", "--sim=4,4,8,16"};
    CHECK_FALSE(p.parse(8, ok));
    CHECK(flag);
    CHECK(name == "x");
    CHECK(n == 16);
    CHECK(big == 5000000000ull);
    CHECK(sim);
    CHECK(sim_cfg == "4,4,8,16");
    const char* bad[] = {"prog", "--nope"};
    CHECK(*p.parse(2, bad) == 2);
    const char* pos[] = {"prog", "file"};
    CHECK(*p.parse(2, pos) == 2);
  }

  TEST_CASE("cli_help_returns_zero") {
    ArgParser p("prog", "summary");
    const char* help[] = {"prog", "--help"};
    CHECK(*p.parse(2, help) == 0);
    CHECK(hdc::testing::contains(p.usage(), "summary"));
  }

  TEST_CASE("cli_rejects_bad_number") {
    std::uint32_t n = 0;
    ArgParser p("prog", "");
    p.option("n", n, "N", "");
    const char* neg[] = {"prog", "--n", "-1"};
    CHECK(*p.parse(3, neg) == 2);
    const char* text[] = {"prog", "--n", "12abc"};
    CHECK(*p.parse(3, text) == 2);
    const char* wide[] = {"prog", "--n", "4294967296"};
    CHECK(*p.parse(3, wide) == 2);
    const char* missing[] = {"prog", "--n"};
    CHECK(*p.parse(2, missing) == 2);
  }

  TEST_CASE("json_escape_quotes_and_controls") {
    CHECK(hdc::app::json_escape("a\"b\\c\nd\x01") == "a\\\"b\\\\c\\nd\\u0001");
  }

  TEST_CASE("backend_choice_rules") {
    BackendChoice c;
    CHECK_FALSE(c.accel());
    c.sim = true;
    CHECK(c.accel());
    CHECK(hdc::app::validate_choice(c).empty());
    c.hw = true;
    CHECK_FALSE(hdc::app::validate_choice(c).empty());
    BackendChoice d;
    d.backend = "accel";
    CHECK(hdc::testing::contains(hdc::app::validate_choice(d), "--sim or --hw"));
    BackendChoice e;
    e.dma_buffers = "0x3FF00000,0x3FF80000,0x80000";
    const hdc::AcceleratorOptions o = hdc::app::accelerator_options(e);
    CHECK(o.devmem.tx_phys == 0x3FF00000u);
    CHECK(o.devmem.rx_phys == 0x3FF80000u);
    CHECK(o.devmem.buffer_bytes == 0x80000u);
    e.dma_buffers = "0x30000000,0x34000000,0x100000000";  // would be truncated by a 32-bit size_t
    CHECK(hdc::testing::contains(
        hdc::testing::capture_error([&] { (void)hdc::app::accelerator_options(e); }).what(),
        "beyond 32-bit addressing"));
    BackendChoice t;
    t.timeout_us = 9223372036854775808ull;  // 2^63 us: overflowed std::chrono (review finding)
    CHECK(hdc::testing::contains(
        hdc::testing::capture_error([&] { (void)hdc::app::accelerator_options(t); }).what(),
        "--timeout-us 9223372036854775808 outside"));
    t.timeout_us = 0;
    CHECK(hdc::testing::capture_error([&] { (void)hdc::app::accelerator_options(t); }).code() ==
          hdc::Errc::InvalidArgument);
    t.timeout_us = hdc::app::kMaxTimeoutUs;
    CHECK(hdc::app::accelerator_options(t).timeout == std::chrono::hours(1));
    e.dma_buffers = "1";
    CHECK(hdc::testing::capture_error([&] { (void)hdc::app::accelerator_options(e); }).code() ==
          hdc::Errc::InvalidArgument);
    BackendChoice f;
    f.sim = true;
    f.sim_config = "8,4,8,16";
    const hdc::Accelerator acc = hdc::app::open_accelerator(f);
    CHECK(acc.info().simd == 8);
    CHECK(acc.info().counter_bits == 8);
  }
}
