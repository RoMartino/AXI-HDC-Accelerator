// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
#include <doctest/doctest.h>

#include <cmath>
#include <cstdint>
#include <limits>
#include <vector>

#include "hdc/encoder.hpp"
#include "hdc/ops.hpp"
#include "hdc/rng.hpp"
#include "support/fixtures.hpp"

using hdc::EncoderConfig;
using hdc::Errc;
using hdc::Hypervector;
using hdc::Quantizer;
using hdc::Xoshiro128ss;
using hdc::testing::capture_error;
using hdc::testing::contains;

TEST_SUITE("encoder") {
  TEST_CASE("quantizer_uniform_bins") {
    const Quantizer q = Quantizer::unit(10, 1);
    CHECK(q.levels() == 10u);
    CHECK(q.features() == 1u);
    const double xs[] = {0.0, 0.0999, 0.1, 0.95, 1.0, -0.5, 1.5};
    const std::uint32_t want[] = {0, 0, 1, 9, 9, 0, 9};
    for (std::size_t i = 0; i < 7; ++i) {
      const std::vector<double> x{xs[i]};
      CHECK(q(x)[0] == want[i]);
    }
    const Quantizer two(4, {0.0, -1.0}, {1.0, 1.0});
    std::vector<std::uint32_t> out(2);
    two.quantize(std::vector<double>{0.5, 0.0}, out);
    CHECK(out == std::vector<std::uint32_t>{2, 2});
  }

  TEST_CASE("quantizer_evaluates_in_hdcref_order") {
    // hdcref: floor((x - lo) / (hi - lo) * L). Search inputs near the bin edges where the other
    // association floor((x - lo) * L / (hi - lo)) gives a different level, and check that the
    // quantiser follows hdcref on each of them.
    const double ranges[][2] = {{0.1, 0.7},   {0.0, 0.3}, {-1.0, 0.9},
                                {0.05, 0.95}, {0.2, 0.9}, {-0.5, 0.5}};
    int found = 0;
    for (const auto& r : ranges) {
      const double lo = r[0], hi = r[1];
      for (std::uint32_t levels : {3u, 7u, 10u, 13u, 26u}) {
        const Quantizer q(levels, {lo}, {hi});
        for (std::uint32_t k = 1; k < levels; ++k) {
          const double edge = lo + (hi - lo) * k / levels;
          for (int step = -8; step <= 8; ++step) {
            double x = edge;
            for (int u = 0; u < (step < 0 ? -step : step); ++u)
              x = std::nextafter(x, step < 0 ? -2.0 : 2.0);
            const double a = std::floor((x - lo) / (hi - lo) * levels);
            const double b = std::floor((x - lo) * levels / (hi - lo));
            const double clamped = a < 0 ? 0 : (a > levels - 1 ? levels - 1 : a);
            CHECK(q(std::vector<double>{x})[0] == static_cast<std::uint32_t>(clamped));
            if (a != b) ++found;
          }
        }
      }
    }
    INFO("inputs where the association matters: ", found);
    CHECK(found >= 5);
  }

  TEST_CASE("quantizer_rejects_bounds_with_infinite_range") {
    // hi - lo overflows to +inf: hdcref would produce NaN levels; the range must be finite
    const auto e = capture_error([] { Quantizer q(4, {-1.7e308}, {1.7e308}); });
    CHECK(e.code() == Errc::InvalidArgument);
    CHECK(contains(e.what(), "range"));
    CHECK_NOTHROW(Quantizer(4, {-0.8e308}, {0.8e308}));
  }

  TEST_CASE("encoder_generate_validates_before_drawing_vectors") {
    // 2^31 features with 4-bit counters: rejected before trying to allocate 2^31 base vectors
    const auto e = capture_error([] {
      (void)hdc::Encoder::generate(EncoderConfig{1024, 4, 1u << 31, 10, 1}, Quantizer::unit(10, 1));
    });
    CHECK(e.code() == Errc::InvalidArgument);
    CHECK(contains(e.what(), "features"));
  }

  TEST_CASE("quantizer_rejects_bad_bounds_and_nan") {
    CHECK(capture_error([] { Quantizer q(0, {0.0}, {1.0}); }).code() == Errc::InvalidArgument);
    CHECK(capture_error([] { Quantizer q(4, {0.0}, {0.0}); }).code() == Errc::InvalidArgument);
    CHECK(capture_error([] { Quantizer q(4, {0.0, 0.0}, {1.0}); }).code() == Errc::InvalidArgument);
    CHECK(capture_error([] { Quantizer q(4, {}, {}); }).code() == Errc::InvalidArgument);
    const double inf = std::numeric_limits<double>::infinity();
    CHECK(capture_error([&] { Quantizer q(4, {0.0}, {inf}); }).code() == Errc::InvalidArgument);
    const Quantizer q = Quantizer::unit(4, 2);
    std::vector<std::uint32_t> out(2);
    CHECK(capture_error([&] { q.quantize(std::vector<double>{0.1, std::nan("")}, out); }).code() ==
          Errc::InvalidArgument);
    CHECK(capture_error([&] { q.quantize(std::vector<double>{0.1}, out); }).code() ==
          Errc::DimensionMismatch);
  }

  TEST_CASE("level_flip_counts_match_formula") {
    CHECK(hdc::level_flip_counts(1, 1024) == std::vector<std::uint32_t>{0});
    CHECK(hdc::level_flip_counts(2, 1024) == std::vector<std::uint32_t>{0, 512});
    CHECK(hdc::level_flip_counts(4, 64) == std::vector<std::uint32_t>{0, 10, 21, 32});
  }

  TEST_CASE("level_vectors_single_level_draws_only_l0") {
    Xoshiro128ss g(9), h(9);
    const auto lv = hdc::make_level_vectors(g, 1, 256);
    REQUIRE(lv.size() == 1);
    CHECK(lv[0] == h.random_hv(256));
    CHECK(g.state() == h.state());
    CHECK(capture_error([&] { (void)hdc::make_level_vectors(g, 130, 256); }).code() ==
          Errc::InvalidArgument);
    CHECK(capture_error([&] { (void)hdc::make_level_vectors(g, 0, 256); }).code() ==
          Errc::InvalidArgument);
  }

  TEST_CASE("level_vectors_first_last_distance_is_half_d") {
    for (std::uint32_t d : {512u, 1024u, 2048u}) {
      for (std::uint32_t levels : {2u, 10u, 26u}) {
        Xoshiro128ss g(d + levels);
        const auto lv = hdc::make_level_vectors(g, levels, d);
        CHECK(hdc::ref::hamming(lv.front(), lv.back()) == d / 2);
      }
    }
  }

  TEST_CASE("level_vectors_distance_is_flip_count_difference") {
    Xoshiro128ss g(31);
    const auto lv = hdc::make_level_vectors(g, 10, 1024);
    const auto c = hdc::level_flip_counts(10, 1024);
    for (std::size_t a = 0; a < lv.size(); ++a) {
      for (std::size_t b = 0; b < lv.size(); ++b) {
        CHECK(hdc::ref::hamming(lv[a], lv[b]) == (c[a] > c[b] ? c[a] - c[b] : c[b] - c[a]));
      }
    }
  }

  TEST_CASE("encoder_generation_is_deterministic") {
    const EncoderConfig cfg{1024, 16, 20, 10, 77};
    const auto a = hdc::Encoder::generate(cfg, Quantizer::unit(10, 20));
    const auto b = hdc::Encoder::generate(cfg, Quantizer::unit(10, 20));
    CHECK(a.base_vectors() == b.base_vectors());
    CHECK(a.level_vectors() == b.level_vectors());
    Xoshiro128ss g(77);
    const auto bv = hdc::make_base_vectors(g, 20, 1024);
    const auto lv = hdc::make_level_vectors(g, 10, 1024);
    CHECK(a.base_vectors() == bv);  // base vectors first, then level vectors, from one generator
    CHECK(a.level_vectors() == lv);
    const auto c =
        hdc::Encoder::generate(EncoderConfig{1024, 16, 20, 10, 78}, Quantizer::unit(10, 20));
    CHECK(c.base_vectors() != a.base_vectors());
  }

  TEST_CASE("encoder_rejects_features_needing_wider_counters") {
    const auto e = capture_error([] {
      (void)hdc::Encoder::generate(EncoderConfig{1024, 4, 617, 10, 1}, Quantizer::unit(10, 617));
    });
    CHECK(e.code() == Errc::InvalidArgument);
    CHECK(contains(e.what(), "617 features"));
    CHECK(contains(e.what(), "4-bit"));
    CHECK_NOTHROW(
        (void)hdc::Encoder::generate(EncoderConfig{256, 4, 15, 2, 1}, Quantizer::unit(2, 15)));
    CHECK(capture_error([] {
            (void)hdc::Encoder::generate(EncoderConfig{1024, 16, 4, 10, 1}, Quantizer::unit(10, 5));
          }).code() == Errc::DimensionMismatch);
    CHECK(capture_error([] {
            (void)hdc::Encoder::generate(EncoderConfig{1024, 16, 4, 10, 1}, Quantizer::unit(9, 4));
          }).code() == Errc::DimensionMismatch);
    const auto enc = hdc::Encoder::generate(EncoderConfig{256, 16, 3, 4, 1}, Quantizer::unit(4, 3));
    CHECK(capture_error([&] { (void)enc.encode(std::vector<std::uint32_t>{0, 4, 1}); }).code() ==
          Errc::OutOfRange);
    CHECK(capture_error([&] { (void)enc.encode(std::vector<std::uint32_t>{0, 1}); }).code() ==
          Errc::DimensionMismatch);
  }

  TEST_CASE("encode_equals_definition") {
    const EncoderConfig cfg{1024, 16, 30, 8, 5};
    const auto enc = hdc::Encoder::generate(cfg, Quantizer::unit(8, 30));
    Xoshiro128ss g(6);
    for (int s = 0; s < 200; ++s) {
      std::vector<std::uint32_t> q(30);
      for (auto& v : q) v = g.next_below(8);
      hdc::CounterVector acc(1024, 16);
      for (std::size_t f = 0; f < q.size(); ++f) {
        hdc::ref::bundle(acc, hdc::ref::bind(enc.base_vectors()[f], enc.level_vectors()[q[f]]));
      }
      CHECK(enc.encode(q) == hdc::ref::clip(acc, 30));
    }
    std::vector<double> x(30, 0.55);
    std::vector<std::uint32_t> q(30, 4);
    CHECK(enc.encode_sample(x) == enc.encode(q));
  }
}
