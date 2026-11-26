// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
#include <doctest/doctest.h>
#include <sys/stat.h>
#include <unistd.h>

#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <fstream>
#include <string>
#include <vector>

#include "hdc/crc32.hpp"
#include "hdc/model_file.hpp"
#include "support/fixtures.hpp"
#include "support/temp_dir.hpp"

using hdc::Errc;
using hdc::Model;
using hdc::ModelExpectations;
using hdc::ModelFile;
using hdc::testing::capture_error;
using hdc::testing::contains;
using hdc::testing::TempDir;
using hdc::testing::tiny_model;

namespace {

std::uint32_t u32_at(const std::vector<std::uint8_t>& b, std::size_t off) {
  return static_cast<std::uint32_t>(b[off]) | (static_cast<std::uint32_t>(b[off + 1]) << 8) |
         (static_cast<std::uint32_t>(b[off + 2]) << 16) |
         (static_cast<std::uint32_t>(b[off + 3]) << 24);
}

void put_u32(std::vector<std::uint8_t>& b, std::size_t off, std::uint32_t v) {
  for (std::size_t i = 0; i < 4; ++i) b[off + i] = static_cast<std::uint8_t>(v >> (8 * i));
}

void put_u16(std::vector<std::uint8_t>& b, std::size_t off, std::uint16_t v) {
  b[off] = static_cast<std::uint8_t>(v);
  b[off + 1] = static_cast<std::uint8_t>(v >> 8);
}

// Recomputes the header CRC (last 4 bytes of the header) after a test edits the header.
void fix_header_crc(std::vector<std::uint8_t>& b) {
  const std::uint32_t hb = u32_at(b, 12);
  put_u32(b, hb - 4, hdc::crc32(hdc::Span<const std::uint8_t>(b.data(), hb - 4)));
}

hdc::Error read_error(const std::vector<std::uint8_t>& b) {
  return capture_error([&] { (void)ModelFile::deserialize(b, "m.hdcm"); });
}

}  // namespace

TEST_SUITE("model_file") {
  TEST_CASE("model_file_round_trip") {
    const Model m = tiny_model(1024, 16);
    const Model back = ModelFile::deserialize(ModelFile::serialize(m), "mem");
    CHECK(back == m);
    TempDir dir;
    ModelFile::write(dir.file("m.hdcm"), m);
    CHECK(ModelFile::read(dir.file("m.hdcm")) == m);
    Model other = m;
    other.class_counts[0] += 1;
    CHECK_FALSE(other == m);
  }

  TEST_CASE("model_file_golden_bytes") {
    Model m = tiny_model(32, 4);
    REQUIRE(m.config.features == 1);
    REQUIRE(m.config.levels == 2);
    REQUIRE(m.classes() == 1);
    m.config.seed = 0x0102030405060708ull;
    m.trained_simd = 16;
    const std::vector<std::uint8_t> b = ModelFile::serialize(m);
    REQUIRE(b.size() == 100u);  // 64 header + 16 (lo, hi) + 4 * (1 + 2 + 1) words + 4 (counts)
    CHECK(std::memcmp(b.data(), "HDCMODEL", 8) == 0);
    CHECK(b[8] == 1);
    CHECK(b[9] == 0);   // format_major = 1
    CHECK(b[10] == 0);  // format_minor = 0
    CHECK(u32_at(b, 12) == 64u);
    CHECK(u32_at(b, 16) == 32u);  // dim
    CHECK(u32_at(b, 20) == 4u);   // counter_bits
    CHECK(u32_at(b, 24) == 1u);   // features
    CHECK(u32_at(b, 28) == 2u);   // levels
    CHECK(u32_at(b, 32) == 1u);   // classes
    CHECK(u32_at(b, 36) == 16u);  // trained_simd
    CHECK(u32_at(b, 40) == 0x05060708u);
    CHECK(u32_at(b, 44) == 0x01020304u);
    CHECK(b[48] == 1);            // encoding
    CHECK(b[50] == 1);            // quantizer
    CHECK(u32_at(b, 52) == 36u);  // payload_bytes
    CHECK(u32_at(b, 56) == hdc::crc32(hdc::Span<const std::uint8_t>(b.data() + 64, 36)));
    CHECK(u32_at(b, 60) == hdc::crc32(hdc::Span<const std::uint8_t>(b.data(), 60)));
    double lo = -1;
    std::memcpy(&lo, b.data() + 64, 8);
    CHECK(lo == m.quant_lo[0]);
    CHECK(u32_at(b, 80) == m.base_vectors[0].words()[0]);
    CHECK(u32_at(b, 96) == m.class_counts[0]);
  }

  TEST_CASE("model_file_header_crc_covers_header_minus_4") {
    std::vector<std::uint8_t> b = ModelFile::serialize(tiny_model(64, 8));
    b[59] ^= 0x01;  // last byte covered by the header CRC (payload_crc32)
    CHECK(read_error(b).code() == Errc::ChecksumMismatch);
  }

  TEST_CASE("model_file_rejects_bad_magic") {
    std::vector<std::uint8_t> b = ModelFile::serialize(tiny_model(64, 8));
    b[0] = 'X';
    const auto e = read_error(b);
    CHECK(e.code() == Errc::FileFormat);
    CHECK(contains(e.what(), "not an HDC model file"));
    CHECK(read_error(std::vector<std::uint8_t>(10, 0)).code() == Errc::FileFormat);
  }

  TEST_CASE("model_file_rejects_newer_major") {
    std::vector<std::uint8_t> b = ModelFile::serialize(tiny_model(64, 8));
    put_u16(b, 8, 2);
    fix_header_crc(b);
    const auto e = read_error(b);
    CHECK(e.code() == Errc::FileFormat);
    CHECK(contains(e.what(), "2.0"));
  }

  TEST_CASE("model_file_accepts_newer_minor_with_longer_header") {
    const Model m = tiny_model(64, 8);
    std::vector<std::uint8_t> b = ModelFile::serialize(m);
    b.insert(b.begin() + 60, 8, 0xAB);  // 8 bytes of future header fields before the CRC
    put_u16(b, 10, 1);
    put_u32(b, 12, 72);
    fix_header_crc(b);
    CHECK(ModelFile::deserialize(b, "m") == m);
  }

  TEST_CASE("model_file_rejects_header_crc") {
    std::vector<std::uint8_t> b = ModelFile::serialize(tiny_model(64, 8));
    b[20] ^= 0x10;
    const auto e = read_error(b);
    CHECK(e.code() == Errc::ChecksumMismatch);
    CHECK(contains(e.what(), "header"));
  }

  TEST_CASE("model_file_rejects_payload_crc") {
    std::vector<std::uint8_t> b = ModelFile::serialize(tiny_model(64, 8));
    b.back() ^= 0x01;
    const auto e = read_error(b);
    CHECK(e.code() == Errc::ChecksumMismatch);
    CHECK(contains(e.what(), "payload"));
  }

  TEST_CASE("model_file_rejects_truncated_and_trailing_bytes") {
    const std::vector<std::uint8_t> good = ModelFile::serialize(tiny_model(64, 8));
    std::vector<std::uint8_t> shorter(good.begin(), good.end() - 1);
    CHECK(contains(read_error(shorter).what(), "truncated"));
    std::vector<std::uint8_t> longer = good;
    longer.push_back(0);
    CHECK(contains(read_error(longer).what(), "trailing"));
    std::vector<std::uint8_t> header_only(good.begin(), good.begin() + 40);
    CHECK(read_error(header_only).code() == Errc::FileFormat);
  }

  TEST_CASE("model_file_rejects_inconsistent_fields") {
    const std::vector<std::uint8_t> good = ModelFile::serialize(tiny_model(64, 8));
    for (const auto& edit :
         std::vector<std::pair<std::size_t, std::uint32_t>>{{16, 33}, {20, 12}, {32, 0}, {24, 0}}) {
      std::vector<std::uint8_t> b = good;
      put_u32(b, edit.first, edit.second);
      fix_header_crc(b);
      INFO("offset ", edit.first, " = ", edit.second);
      CHECK(read_error(b).code() == Errc::FileFormat);
    }
    std::vector<std::uint8_t> b = good;
    b[48] = 7;  // unknown encoding
    fix_header_crc(b);
    CHECK(contains(read_error(b).what(), "encoding"));
  }

  TEST_CASE("model_file_rejects_quantizer_range_that_overflows") {
    std::vector<std::uint8_t> b = ModelFile::serialize(tiny_model(64, 8));
    const double lo = -1.7e308, hi = 1.7e308;  // finite bounds, infinite hi - lo
    std::memcpy(b.data() + 64, &lo, 8);        // lo[0]
    std::memcpy(b.data() + 64 + 16, &hi, 8);   // hi[0] (2 features: lo[0], lo[1], hi[0], hi[1])
    put_u32(b, 56, hdc::crc32(hdc::Span<const std::uint8_t>(b.data() + 64, b.size() - 64)));
    fix_header_crc(b);
    const auto e = read_error(b);
    CHECK(e.code() == Errc::FileFormat);
    CHECK(contains(e.what(), "range"));
  }

  TEST_CASE("model_file_read_rejects_unusable_header") {
    SUBCASE("a class count that does not fit the CLIP operand") {
      Model m = tiny_model(64, 4);
      std::vector<std::uint8_t> b = ModelFile::serialize(m);
      const std::size_t counts = b.size() - 4 * m.classes();
      put_u32(b, counts, 16);  // 16 samples with 4-bit counters
      put_u32(b, 56, hdc::crc32(hdc::Span<const std::uint8_t>(b.data() + 64, b.size() - 64)));
      fix_header_crc(b);
      const auto e = read_error(b);
      CHECK(e.code() == Errc::FileFormat);
      CHECK(contains(e.what(), "class 0"));
    }
    SUBCASE("more features than the CLIP operand holds") {
      Model m = tiny_model(64, 8);
      while (m.config.features < 16) {  // 16 features with 4-bit counters (max 15)
        m.base_vectors.push_back(m.base_vectors[0]);
        m.quant_lo.push_back(0.0);
        m.quant_hi.push_back(1.0);
        ++m.config.features;
      }
      std::vector<std::uint8_t> b = ModelFile::serialize(m);
      put_u32(b, 20, 4);
      fix_header_crc(b);
      const auto e = read_error(b);
      CHECK(e.code() == Errc::FileFormat);
      CHECK(contains(e.what(), "16 features"));
    }
  }

  TEST_CASE("model_file_serialize_rejects_what_read_rejects") {
    const Model good = tiny_model(64, 4);
    Model m = good;
    m.class_counts[0] = 16;  // > 2^4 - 1
    CHECK(capture_error([&] { (void)ModelFile::serialize(m); }).code() == Errc::InvalidArgument);
    m = good;
    m.quant_lo[0] = -1.7e308;
    m.quant_hi[0] = 1.7e308;
    CHECK(capture_error([&] { (void)ModelFile::serialize(m); }).code() == Errc::InvalidArgument);
    m = good;
    m.quant_hi[0] = std::nan("");
    CHECK(capture_error([&] { (void)ModelFile::serialize(m); }).code() == Errc::InvalidArgument);
    m = good;
    while (m.level_vectors.size() < 34)
      m.level_vectors.push_back(m.level_vectors[0]);  // > dim/2 + 1 = 33
    m.config.levels = 34;
    CHECK(capture_error([&] { (void)ModelFile::serialize(m); }).code() == Errc::InvalidArgument);
    m = good;
    m.config.counter_bits = 4;
    while (m.config.features < 16) {
      m.base_vectors.push_back(m.base_vectors[0]);
      m.quant_lo.push_back(0.0);
      m.quant_hi.push_back(1.0);
      ++m.config.features;
    }
    CHECK(capture_error([&] { (void)ModelFile::serialize(m); }).code() == Errc::InvalidArgument);
  }

  TEST_CASE("model_file_read_caps_the_file_size") {
    TempDir dir;
    const std::string path = dir.file("huge.hdcm");
    {
      std::FILE* f = std::fopen(path.c_str(), "wb");
      REQUIRE(f != nullptr);
      std::fclose(f);
    }
    REQUIRE(::truncate(path.c_str(), static_cast<off_t>(3ull << 30)) == 0);  // sparse 3 GiB
    const auto e = capture_error([&] { (void)ModelFile::read(path); });
    CHECK(e.code() == Errc::FileFormat);
    CHECK(contains(e.what(), "larger than any"));
  }

  TEST_CASE("model_file_rejects_other_config") {
    TempDir tmp;
    const Model m = tiny_model(2048, 8);
    ModelFile::write(tmp.file("m.hdcm"), m);
    const hdc::HardwareInfo hw = hdc::testing::zybo_info();  // SIMD 16, CB 16, AW 16
    const auto e = capture_error([&] {
      hdc::check_model(ModelFile::read(tmp.file("m.hdcm")), ModelExpectations::for_hardware(hw));
    });
    CHECK(e.code() == Errc::ModelMismatch);
    CHECK(contains(e.what(), "counter_bits=8"));
    CHECK(contains(e.what(), "COUNTER_BITS=16"));
    ModelExpectations want;
    want.dim = 1024;
    want.classes = 5;
    const auto e2 = capture_error([&] { hdc::check_model(m, want); });
    CHECK(contains(e2.what(), "dim=2048"));
    CHECK(contains(e2.what(), "expected 1024"));
    CHECK(contains(e2.what(), "classes="));
    CHECK_NOTHROW(hdc::check_model(tiny_model(1024, 16), ModelExpectations::for_hardware(hw)));
  }

  TEST_CASE("model_requires_dim_multiple_of_row") {
    const auto e = capture_error([] {
      hdc::check_model(tiny_model(1056, 16),
                       ModelExpectations::for_hardware(hdc::testing::zybo_info()));
    });
    CHECK(e.code() == Errc::ModelMismatch);
    CHECK(contains(e.what(), "1056"));
    CHECK(contains(e.what(), "64-byte"));
  }

  TEST_CASE("model_file_write_is_atomic") {
    TempDir dir;
    const std::string path = dir.file("m.hdcm");
    ModelFile::write(path, tiny_model(64, 8));
    if (::geteuid() == 0) {
      MESSAGE("running as root: the permission part is skipped");
      return;
    }
    REQUIRE(::chmod(dir.path().c_str(), 0500) == 0);
    const auto e = capture_error([&] { ModelFile::write(path, tiny_model(128, 8)); });
    ::chmod(dir.path().c_str(), 0700);
    CHECK(e.code() == Errc::SystemError);
    CHECK(ModelFile::read(path).config.dim == 64u);  // previous file intact
    CHECK(capture_error([&] { (void)ModelFile::read(dir.file("missing.hdcm")); }).code() ==
          Errc::SystemError);
  }
}
