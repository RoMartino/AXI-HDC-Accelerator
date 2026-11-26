// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
#include <doctest/doctest.h>

#include <array>
#include <cstdint>

#include "hdc/rng.hpp"
#include "support/fixtures.hpp"
#include "support/reference_prng.hpp"

using hdc::Errc;
using hdc::SplitMix64;
using hdc::Xoshiro128ss;
using hdc::testing::capture_error;
namespace oracle = hdc::testing::reference;

namespace {

// The hdcref seeding (python/hdcref/rng.py): a, b = two SplitMix64 outputs;
// s = {lo32(a), hi32(a), lo32(b), hi32(b)}.
oracle::Xoshiro128StarStar seeded_oracle(std::uint64_t seed) {
  oracle::SplitMix64 sm{seed};
  const std::uint64_t a = sm.next(), b = sm.next();
  return oracle::Xoshiro128StarStar{
      {static_cast<std::uint32_t>(a), static_cast<std::uint32_t>(a >> 32),
       static_cast<std::uint32_t>(b), static_cast<std::uint32_t>(b >> 32)}};
}

}  // namespace

TEST_SUITE("rng") {
  TEST_CASE("splitmix64_matches_reference_c") {
    CHECK(SplitMix64(0).next_u64() == 0xe220a8397b1dcdafull);
    for (std::uint64_t seed : {0ull, 12345ull, 0xffffffffffffffffull}) {
      SplitMix64 mine(seed);
      oracle::SplitMix64 ref{seed};
      for (int i = 0; i < 1000; ++i) CHECK(mine.next_u64() == ref.next());
    }
  }

  TEST_CASE("xoshiro_matches_reference_c") {
    Xoshiro128ss mine = Xoshiro128ss::from_state({{1, 2, 3, 4}});
    oracle::Xoshiro128StarStar ref{{1, 2, 3, 4}};
    CHECK(mine.next_u32() == 11520u);  // rotl(2 * 5, 7) * 9
    (void)ref.next();
    for (int i = 0; i < 1000; ++i) CHECK(mine.next_u32() == ref.next());
    for (std::uint64_t seed : {0ull, 1ull, 12345ull}) {
      Xoshiro128ss g(seed);
      oracle::Xoshiro128StarStar o = seeded_oracle(seed);
      CHECK(g.state() == std::array<std::uint32_t, 4>{{o.s[0], o.s[1], o.s[2], o.s[3]}});
      for (int i = 0; i < 1000; ++i) CHECK(g() == o.next());
    }
  }

  TEST_CASE("xoshiro_rejects_all_zero_state") {
    CHECK(capture_error([] { (void)Xoshiro128ss::from_state({{0, 0, 0, 0}}); }).code() ==
          Errc::InvalidArgument);
    CHECK(Xoshiro128ss::min() == 0u);
    CHECK(Xoshiro128ss::max() == 0xffffffffu);
  }

  TEST_CASE("random_hv_uses_consecutive_words") {
    Xoshiro128ss a(77), b(77);
    const hdc::Hypervector h = a.random_hv(64);
    CHECK(h.dim() == 64);
    CHECK(h.words()[0] == b.next_u32());
    CHECK(h.words()[1] == b.next_u32());
    CHECK(a.state() == b.state());
    CHECK(capture_error([&] { (void)a.random_hv(40); }).code() == Errc::InvalidArgument);
  }

  TEST_CASE("random_hv_bit31_not_constant") {
    Xoshiro128ss g(2026);
    const hdc::Hypervector h = g.random_hv(32 * 10000);
    int high = 0;
    for (std::uint32_t w : h.words()) high += (w >> 31) != 0 ? 1 : 0;
    CHECK(high > 4500);
    CHECK(high < 5500);
  }

  TEST_CASE("next_below_rejects_zero_and_above_2_pow_32") {
    Xoshiro128ss g(1);
    CHECK(capture_error([&] { (void)g.next_below(0); }).code() == Errc::InvalidArgument);
    CHECK(capture_error([&] { (void)g.next_below((1ull << 32) + 1); }).code() ==
          Errc::InvalidArgument);
    Xoshiro128ss h(1);
    const std::uint32_t x = h.next_u32();
    CHECK(g.next_below(1ull << 32) == x);  // limit = 2^32: never rejects, x mod 2^32 = x
    for (int i = 0; i < 1000; ++i) CHECK(g.next_below(7) < 7u);
  }

  TEST_CASE("next_below_rejection_consumes_extra_draws") {
    const std::uint64_t n = (1ull << 31) + 1;  // limit = 2^32 - (2^32 mod n) = 2^31 + 1
    std::uint64_t seed = 0;
    for (;; ++seed) {
      oracle::Xoshiro128StarStar o = seeded_oracle(seed);
      if (o.next() >= n) break;  // the first draw will be rejected
    }
    oracle::Xoshiro128StarStar o = seeded_oracle(seed);
    (void)o.next();
    std::uint32_t second = o.next();
    while (second >= n) second = o.next();
    Xoshiro128ss g(seed);
    CHECK(g.next_below(n) == second % n);
    CHECK(g.state() == std::array<std::uint32_t, 4>{{o.s[0], o.s[1], o.s[2], o.s[3]}});
  }
}
