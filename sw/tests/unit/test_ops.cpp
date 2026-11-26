// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
#include <doctest/doctest.h>

#include <cstdint>
#include <vector>

#include "hdc/ops.hpp"
#include "support/fixtures.hpp"

using hdc::CounterVector;
using hdc::Errc;
using hdc::Hypervector;
using hdc::testing::capture_error;
namespace ref = hdc::ref;

namespace {

// Small deterministic generator local to these tests (the library one is tested in test_rng).
std::uint32_t lcg(std::uint64_t& s) {
  s = s * 6364136223846793005ull + 1442695040888963407ull;
  return static_cast<std::uint32_t>(s >> 32);
}

Hypervector random_hv(std::uint32_t dim, std::uint64_t& s) {
  std::vector<std::uint32_t> w(dim / 32);
  for (auto& x : w) x = lcg(s);
  return Hypervector::from_words(dim, w);
}

Hypervector not_hv(const Hypervector& h) {
  std::vector<std::uint32_t> w(h.words().begin(), h.words().end());
  for (auto& x : w) x = ~x;
  return Hypervector::from_words(h.dim(), w);
}

}  // namespace

TEST_SUITE("ops") {
  TEST_CASE("bind_is_xor_involutive_commutative") {
    std::uint64_t s = 1;
    const Hypervector a = random_hv(256, s), b = random_hv(256, s);
    const Hypervector ab = ref::bind(a, b);
    for (std::size_t w = 0; w < a.num_words(); ++w) {
      CHECK(ab.words()[w] == (a.words()[w] ^ b.words()[w]));
    }
    CHECK(ref::bind(ab, b) == a);
    CHECK(ref::bind(b, a) == ab);
    CHECK(ref::bind(a, Hypervector(256)) == a);
    CHECK(capture_error([&] { (void)ref::bind(a, Hypervector(64)); }).code() ==
          Errc::DimensionMismatch);
  }

  TEST_CASE("clip_of_single_bundle_is_identity") {
    std::uint64_t s = 2;
    for (std::uint32_t cb : {4u, 8u, 16u, 32u}) {
      for (int i = 0; i < 200; ++i) {
        const Hypervector x = random_hv(128, s);
        CounterVector acc(128, cb);
        CHECK_FALSE(ref::bundle(acc, x));
        CHECK(ref::clip(acc, 1) == x);
      }
    }
  }

  TEST_CASE("bundle_counts_in_natural_layout") {
    Hypervector hv(64);
    hv.set_bit(0, true);
    hv.set_bit(1, true);
    hv.set_bit(16, true);
    CounterVector acc(64, 16);
    CHECK_FALSE(ref::bundle(acc, hv));
    CHECK(acc.words()[0] == 0x00010001u);
    CHECK(acc.words()[8] == 0x00000001u);
    for (std::size_t w = 0; w < acc.num_words(); ++w) {
      if (w != 0 && w != 8) CHECK(acc.words()[w] == 0u);
    }
    CHECK(ref::bundle(acc, hv) == false);
    CHECK(acc.counter(16) == 2u);
    CHECK(capture_error([&] { (void)ref::bundle(acc, Hypervector(32)); }).code() ==
          Errc::DimensionMismatch);
  }

  TEST_CASE("bundle_wraps_and_reports_overflow") {
    for (std::uint32_t cb : {4u, 8u, 16u, 32u}) {
      CounterVector acc(32, cb);
      acc.set_counter(5, acc.max_counter());
      acc.set_counter(6, acc.max_counter());
      Hypervector hv(32);
      hv.set_bit(5, true);
      CHECK(ref::bundle(acc, hv));
      CHECK(acc.counter(5) == 0u);
      CHECK(acc.counter(6) == acc.max_counter());
      Hypervector zero(32);
      CHECK_FALSE(ref::bundle(acc, zero));
    }
  }

  TEST_CASE("clip_tie_gives_zero") {
    CounterVector acc(32, 16);
    acc.set_counter(0, 1);
    CHECK_FALSE(ref::clip(acc, 2).bit(0));
    acc.set_counter(0, 2);
    CHECK(ref::clip(acc, 3).bit(0));
    acc.set_counter(0, 1);
    CHECK(ref::clip(acc, 0).bit(0));
    acc.set_counter(0, 0);
    CHECK_FALSE(ref::clip(acc, 0).bit(0));
  }

  TEST_CASE("clip_rejects_n_above_max_counter") {
    const CounterVector acc(32, 4);
    CHECK(ref::clip(acc, 15).popcount() == 0u);
    CHECK(capture_error([&] { (void)ref::clip(acc, 16); }).code() == Errc::InvalidArgument);
    const CounterVector wide(32, 32);
    CHECK(ref::clip(wide, 0xFFFFFFFFu).popcount() == 0u);
  }

  TEST_CASE("clip_majority_of_three") {
    std::uint64_t s = 3;
    const Hypervector a = random_hv(256, s), b = random_hv(256, s), c = random_hv(256, s);
    CounterVector acc(256, 8);
    ref::bundle(acc, a);
    ref::bundle(acc, b);
    ref::bundle(acc, c);
    const Hypervector m = ref::clip(acc, 3);
    for (std::size_t w = 0; w < m.num_words(); ++w) {
      const std::uint32_t x = a.words()[w], y = b.words()[w], z = c.words()[w];
      CHECK(m.words()[w] == ((x & y) | (x & z) | (y & z)));
    }
  }

  TEST_CASE("permute_rows_hand_computed") {
    const Hypervector x = Hypervector::from_words(128, {0xaau, 0xbbu, 0xccu, 0xddu});
    const Hypervector y = ref::permute(x, 1, 1);
    CHECK(y == Hypervector::from_words(128, {0xddu, 0xaau, 0xbbu, 0xccu}));
    const Hypervector rows2 = ref::permute(x, 1, 2);  // rows of two words: [aa bb] [cc dd]
    CHECK(rows2 == Hypervector::from_words(128, {0xccu, 0xddu, 0xaau, 0xbbu}));
  }

  TEST_CASE("permute_k_mod_rows") {
    std::uint64_t s = 4;
    const Hypervector x = random_hv(512, s);
    const std::uint32_t rows = 512 / (32 * 2);
    CHECK(ref::permute(x, rows, 2) == x);
    CHECK(ref::permute(x, rows + 1, 2) == ref::permute(x, 1, 2));
    CHECK(ref::permute(x, 0xFFFFFFFFu, 2) == ref::permute(x, 0xFFFFFFFFu % rows, 2));
    CHECK(ref::permute(x, 0, 2) == x);
  }

  TEST_CASE("permute_composes") {
    std::uint64_t s = 5;
    const Hypervector x = random_hv(1024, s);
    for (std::uint32_t a = 0; a < 5; ++a) {
      for (std::uint32_t b = 0; b < 5; ++b) {
        CHECK(ref::permute(ref::permute(x, a, 4), b, 4) == ref::permute(x, a + b, 4));
      }
    }
  }

  TEST_CASE("permute_granularity") {
    std::uint64_t s = 6;
    const Hypervector x = random_hv(1024, s);
    CHECK(ref::permute(x, 2, 16) == x);
    CHECK(ref::permute(x, 1, 16) != x);
  }

  TEST_CASE("permute_rejects_bad_simd_or_dim") {
    const Hypervector x(256);
    for (std::uint32_t simd : {0u, 3u, 64u}) {
      CHECK(capture_error([&] { (void)ref::permute(x, 1, simd); }).code() == Errc::InvalidArgument);
    }
    const Hypervector odd(96);  // 3 words: not a whole number of rows of 2 words
    CHECK(capture_error([&] { (void)ref::permute(odd, 1, 2); }).code() == Errc::InvalidArgument);
    CHECK(capture_error([&] { (void)ref::permute(x, 1, 16); }).code() == Errc::InvalidArgument);
  }

  TEST_CASE("hamming_counts_bit_31") {
    const Hypervector a = Hypervector::from_words(32, {0x80000000u});
    CHECK(ref::hamming(a, Hypervector(32)) == 1u);
    std::uint64_t s = 7;
    const Hypervector x = random_hv(1024, s);
    CHECK(ref::hamming(x, not_hv(x)) == 1024u);
    CHECK(ref::hamming(x, x) == 0u);
    CHECK(capture_error([&] { (void)ref::hamming(x, a); }).code() == Errc::DimensionMismatch);
  }

  TEST_CASE("search_tie_returns_lowest_index") {
    std::uint64_t s = 8;
    const Hypervector q = random_hv(256, s);
    Hypervector far = not_hv(q);
    Hypervector near1 = q, near2 = q;
    near1.flip_bit(3);
    near2.flip_bit(100);
    const std::vector<Hypervector> classes{far, near1, near2};
    const hdc::SearchResult r = ref::search(q, classes);
    CHECK(r.index == 1u);
    CHECK(r.distance == 1u);
    const std::vector<Hypervector> exact{far, q, q};
    CHECK(ref::search(q, exact).index == 1u);
    CHECK(ref::search(q, exact).distance == 0u);
  }

  TEST_CASE("search_beyond_8192") {
    std::uint64_t s = 9;
    const Hypervector q = random_hv(16384, s);
    Hypervector c0 = q, c1 = q;
    for (std::uint32_t i = 0; i < 9000; ++i) c0.flip_bit(i);
    for (std::uint32_t i = 0; i < 9100; ++i) c1.flip_bit(i);
    const std::vector<Hypervector> classes{c1, c0};
    const hdc::SearchResult r = ref::search(q, classes);
    CHECK(r.index == 1u);
    CHECK(r.distance == 9000u);
    const std::vector<Hypervector> classes2{c0, c1};
    CHECK(ref::search(q, classes2).index == 0u);
  }

  TEST_CASE("ops_reject_empty_operands") {
    const Hypervector empty;
    CounterVector no_counters;
    CHECK(capture_error([&] { (void)ref::bundle(no_counters, empty); }).code() ==
          Errc::InvalidArgument);
    CHECK(capture_error([&] { (void)ref::clip(no_counters, 0); }).code() == Errc::InvalidArgument);
    CHECK(capture_error([&] { (void)ref::permute(empty, 1, 1); }).code() == Errc::InvalidArgument);
    CHECK(capture_error([&] { (void)ref::bind(empty, empty); }).code() == Errc::InvalidArgument);
    CHECK(capture_error([&] { (void)ref::hamming(empty, empty); }).code() == Errc::InvalidArgument);
    const std::vector<Hypervector> classes{empty};
    CHECK(capture_error([&] { (void)ref::search(empty, classes); }).code() ==
          Errc::InvalidArgument);
  }

  TEST_CASE("search_rejects_empty_and_mismatch") {
    const Hypervector q(64);
    const std::vector<Hypervector> none;
    CHECK(capture_error([&] { (void)ref::search(q, none); }).code() == Errc::InvalidArgument);
    const std::vector<Hypervector> bad{Hypervector(64), Hypervector(32)};
    CHECK(capture_error([&] { (void)ref::search(q, bad); }).code() == Errc::DimensionMismatch);
  }
}
