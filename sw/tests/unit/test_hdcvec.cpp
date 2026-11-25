// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
#include <doctest/doctest.h>

#include <string>

#include "hdc/crc32.hpp"
#include "support/fixtures.hpp"
#include "support/hdcvec.hpp"

using hdc::Errc;
using hdc::testing::capture_error;
using hdc::testing::contains;
using hdc::testing::parse_hdcvec;

namespace {

const char* const kMinimal =
    "hdcvec 1\n"
    "config d=64 simd=1 cb=4 layout=v2 seed=1\n"
    "case c1 op=bind\n"
    "in a 0000ffff 12345678\n"
    "in b ffff0000 12345678\n"
    "out rd ffffffff 00000000\n"
    "end\n";

std::string with_line(const std::string& replace_from, const std::string& replace_to) {
  std::string s = kMinimal;
  s.replace(s.find(replace_from), replace_from.size(), replace_to);
  return s;
}

}  // namespace

TEST_SUITE("hdcvec") {
  TEST_CASE("crc32_check_value") {
    const std::string text = "123456789";
    const hdc::Span<const std::uint8_t> bytes(reinterpret_cast<const std::uint8_t*>(text.data()),
                                              text.size());
    CHECK(hdc::crc32(bytes) == 0xCBF43926u);
    CHECK(hdc::crc32(hdc::Span<const std::uint8_t>()) == 0u);
  }

  TEST_CASE("crc32_incremental") {
    const std::string text = "123456789";
    const auto* p = reinterpret_cast<const std::uint8_t*>(text.data());
    const std::uint32_t first = hdc::crc32(hdc::Span<const std::uint8_t>(p, 4));
    CHECK(hdc::crc32(hdc::Span<const std::uint8_t>(p + 4, 5), first) == 0xCBF43926u);
  }

  TEST_CASE("hdcvec_parses_handmade_file") {
    const auto f =
        hdc::testing::read_hdcvec(std::string(HDC_TEST_DATA_DIR) + "/handmade_v2.hdcvec");
    CHECK(f.version == 1);
    CHECK(f.config.d == 64);
    CHECK(f.config.simd == 1);
    CHECK(f.config.cb == 4);
    CHECK(f.config.layout == "v2");
    CHECK(f.config.seed == 1);
    REQUIRE(f.cases.size() == 9);
    CHECK(f.cases[0].id == "bind-1");
    CHECK(f.cases[0].op == "bind");
    CHECK(f.cases[0].in.at("a") == std::vector<std::uint32_t>{0x0000ffffu, 0x12345678u});
    CHECK(f.cases[1].out_int.at("overflow") == 1u);
    CHECK(f.cases[3].params.at("n") == 2u);
    CHECK(f.cases[8].out_int.at("index") == 1u);
  }

  TEST_CASE("hdcvec_parses_bulk_and_seed_parameters") {
    const auto f = parse_hdcvec(
        "hdcvec 1\nconfig d=1024 simd=16 cb=16 layout=v2 seed=18446744073709551615\n"
        "case bulk-d1024 op=bind bulk=1 seed=18446744073709551615 count=10000 d=1024\n"
        "out crc32 int 4294967295\nend\n",
        "mem");
    CHECK(f.config.seed == 18446744073709551615ull);
    CHECK(f.cases[0].params.at("seed") == 18446744073709551615ull);
    CHECK(f.cases[0].params.at("count") == 10000u);
    CHECK(f.cases[0].out_int.at("crc32") == 4294967295u);
    CHECK(capture_error([] {
            (void)parse_hdcvec(
                "hdcvec 1\nconfig d=64 simd=1 cb=4 layout=v2 seed=1\n"
                "case c op=bind count=4294967296\nend\n",
                "mem");
          }).code() == Errc::FileFormat);
  }

  TEST_CASE("hdcvec_rejects_bad_word") {
    const auto e =
        capture_error([] { (void)parse_hdcvec(with_line("12345678\n", "1234567x\n"), "m"); });
    CHECK(e.code() == Errc::FileFormat);
    CHECK(contains(e.what(), "m:4:"));
    CHECK(capture_error([] { (void)parse_hdcvec(with_line("0000ffff", "ffff"), "m"); }).code() ==
          Errc::FileFormat);
  }

  TEST_CASE("hdcvec_rejects_missing_end") {
    const auto e = capture_error([] { (void)parse_hdcvec(with_line("end\n", ""), "m"); });
    CHECK(e.code() == Errc::FileFormat);
    CHECK(contains(e.what(), "inside case"));
  }

  TEST_CASE("hdcvec_rejects_unknown_version") {
    CHECK(capture_error([] {
            (void)parse_hdcvec(with_line("hdcvec 1", "hdcvec 2"), "m");
          }).code() == Errc::FileFormat);
    CHECK(capture_error([] { (void)parse_hdcvec(with_line("hdcvec 1\n", ""), "m"); }).code() ==
          Errc::FileFormat);
  }

  TEST_CASE("hdcvec_rejects_grammar_violations") {
    const char* bad[][2] = {
        {"layout=v2", "layout=v3"},
        {"simd=1", "simd=3"},
        {"cb=4", "cb=12"},
        {"d=64", "d=65"},
        {" seed=1", ""},
        {"op=bind", "op=frobnicate"},
        {"op=bind", "op=bind k=1 k=2"},
        {"op=bind", "op=bind z=3"},
        {"case c1", "case c$1"},
        {"in a ", "in 9a "},
        {"out rd", "out rd int"},
        {"end\n", "fin\n"},
        {"op=bind", "op=bind n=-1"},
        {"in b ffff0000", "in a ffff0000"},
    };
    for (const auto& b : bad) {
      INFO(b[0], " -> ", b[1]);
      CHECK(capture_error([&] { (void)parse_hdcvec(with_line(b[0], b[1]), "m"); }).code() ==
            Errc::FileFormat);
    }
    CHECK(capture_error([] {
            const std::string m = kMinimal;
            (void)parse_hdcvec(m + m.substr(m.find("case")), "m");
          }).code() == Errc::FileFormat);  // duplicate case id
    std::string non_ascii = kMinimal;
    non_ascii += "# caf\xc3\xa9\n";
    CHECK(capture_error([&] { (void)parse_hdcvec(non_ascii, "m"); }).code() == Errc::FileFormat);
  }

  TEST_CASE("hdcvec_tolerates_comments_and_trailing_whitespace") {
    std::string s = "# leading comment\n\n";
    for (char c : std::string(kMinimal)) {
      if (c == '\n') s += " \t\r";
      s += c;
    }
    s += "   # indented comment\n";
    const auto f = parse_hdcvec(s, "m");
    REQUIRE(f.cases.size() == 1);
    CHECK(f.cases[0].out.at("rd") == std::vector<std::uint32_t>{0xffffffffu, 0u});
  }

  TEST_CASE("hdcvec_decodes_float64_pairs") {
    // 0.5 = 0x3FE0000000000000: low word first
    CHECK(hdc::testing::word_pair_to_double(0x00000000u, 0x3FE00000u) == 0.5);
    CHECK(hdc::testing::word_pair_to_double(0x9999999Au, 0x3FB99999u) == 0.1);
  }
}
