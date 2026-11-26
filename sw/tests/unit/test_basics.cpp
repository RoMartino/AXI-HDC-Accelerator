// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
#include <doctest/doctest.h>

#include <array>
#include <cerrno>
#include <cstring>
#include <set>
#include <string>
#include <vector>

#include "hdc/error.hpp"
#include "hdc/log.hpp"
#include "hdc/span.hpp"
#include "hdc/version.hpp"
#include "support/fixtures.hpp"

using hdc::Errc;
using hdc::Error;
using hdc::testing::capture_error;
using hdc::testing::contains;

TEST_SUITE("basics") {
  TEST_CASE("error_carries_code_message_and_hw_code") {
    const Error e(Errc::HardwareException, "x", 0x103);
    CHECK(e.code() == Errc::HardwareException);
    CHECK(std::string(e.what()) == "x");
    CHECK(e.hw_code() == 0x103u);
    CHECK(e.sys_errno() == 0);
    const Error plain(Errc::InvalidArgument, "y");
    CHECK(plain.hw_code() == 0u);
  }

  TEST_CASE("error_system_formats_errno") {
    const Error e = Error::system("open /dev/mem", EACCES);
    CHECK(e.code() == Errc::SystemError);
    CHECK(e.sys_errno() == EACCES);
    CHECK(contains(e.what(), "open /dev/mem"));
    CHECK(contains(e.what(), std::strerror(EACCES)));
  }

  TEST_CASE("errc_to_string_is_unique_for_every_value") {
    std::set<std::string> names;
    const int first = static_cast<int>(Errc::InvalidArgument);
    const int last = static_cast<int>(Errc::Internal);
    for (int v = first; v <= last; ++v) {
      const std::string name = hdc::to_string(static_cast<Errc>(v));
      CHECK(name != "unknown");
      names.insert(name);
    }
    CHECK(names.size() == static_cast<std::size_t>(last - first + 1));
    CHECK(std::string(hdc::to_string(Errc::ConfigMismatch)) == "ConfigMismatch");
    CHECK(last - first + 1 == 19);
  }

  TEST_CASE("span_from_vector_and_array") {
    std::vector<std::uint32_t> v{1, 2, 3};
    const hdc::Span<std::uint32_t> s(v);
    CHECK(s.size() == 3);
    CHECK(s.size_bytes() == 12);
    CHECK(s[1] == 2);
    s[1] = 7;
    CHECK(v[1] == 7);
    const std::vector<std::uint32_t>& cv = v;
    const hdc::Span<const std::uint32_t> cs(cv);
    CHECK(cs.data() == v.data());
    std::array<std::uint32_t, 2> a{{4, 5}};
    const hdc::Span<std::uint32_t> as(a);
    CHECK(as.size() == 2);
    std::uint32_t sum = 0;
    for (std::uint32_t x : as) sum += x;
    CHECK(sum == 9);
    const hdc::Span<const std::uint32_t> empty;
    CHECK(empty.empty());
  }

  TEST_CASE("span_subspan_rejects_out_of_range") {
    std::vector<std::uint32_t> v{1, 2, 3, 4};
    const hdc::Span<std::uint32_t> s(v);
    const auto sub = s.subspan(1, 2);
    CHECK(sub.size() == 2);
    CHECK(sub[0] == 2);
    CHECK(s.subspan(4, 0).empty());
    CHECK(capture_error([&] { (void)s.subspan(3, 2); }).code() == Errc::OutOfRange);
    CHECK(capture_error([&] { (void)s.subspan(5, 0); }).code() == Errc::OutOfRange);
  }

  TEST_CASE("version_matches_cmake_project") {
    CHECK(std::string(hdc::version_string()) == HDC_PROJECT_VERSION);
    CHECK(std::string(hdc::version_string()) == std::to_string(hdc::kVersionMajor) + "." +
                                                    std::to_string(hdc::kVersionMinor) + "." +
                                                    std::to_string(hdc::kVersionPatch));
  }

  TEST_CASE("version_string_is_2_0_0") {
    CHECK(std::string(hdc::version_string()) == "2.0.0");
    CHECK(hdc::kVersionMajor == 2);
    CHECK(hdc::kSupportedHardwareMajor == 2u);
  }

  TEST_CASE("log_sink_receives_level_and_text") {
    std::string got;
    hdc::LogLevel level = hdc::LogLevel::Debug;
    const hdc::LogSink sink = [&](hdc::LogLevel l, std::string_view text) {
      level = l;
      got = std::string(text);
    };
    sink(hdc::LogLevel::Warning, "w");
    CHECK(level == hdc::LogLevel::Warning);
    CHECK(got == "w");
  }
}
