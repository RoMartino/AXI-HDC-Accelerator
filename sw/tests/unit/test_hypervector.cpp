// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
#include <doctest/doctest.h>

#include <cstdint>
#include <vector>

#include "hdc/hypervector.hpp"
#include "support/fixtures.hpp"

using hdc::CounterVector;
using hdc::Errc;
using hdc::Hypervector;
using hdc::testing::capture_error;

TEST_SUITE("hypervector") {
  TEST_CASE("hypervector_rejects_bad_dim") {
    CHECK(capture_error([] { Hypervector h(0); }).code() == Errc::InvalidArgument);
    CHECK(capture_error([] { Hypervector h(33); }).code() == Errc::InvalidArgument);
    const Hypervector ok(64);
    CHECK(ok.dim() == 64);
    CHECK(ok.num_words() == 2);
    CHECK(ok.size_bytes() == 8);
    CHECK(ok.popcount() == 0);
    const Hypervector empty;
    CHECK(empty.dim() == 0);
  }

  TEST_CASE("hypervector_bit_order") {
    Hypervector h(64);
    h.set_bit(33, true);
    CHECK(h.words()[1] == 0x2u);
    CHECK(h.words()[0] == 0u);
    h.set_bit(31, true);
    CHECK(h.words()[0] == 0x80000000u);
    CHECK(h.bit(31));
    CHECK(h.bit(33));
    CHECK_FALSE(h.bit(32));
    h.flip_bit(33);
    CHECK(h.words()[1] == 0u);
    h.set_bit(31, false);
    CHECK(h.popcount() == 0);
  }

  TEST_CASE("hypervector_from_words_checks_size") {
    const Hypervector h = Hypervector::from_words(64, {0xdeadbeefu, 1u});
    CHECK(h.words()[0] == 0xdeadbeefu);
    CHECK(h.popcount() == 25u);
    CHECK(capture_error([] { (void)Hypervector::from_words(64, {1u}); }).code() ==
          Errc::DimensionMismatch);
    CHECK(capture_error([] { (void)Hypervector::from_words(30, {1u}); }).code() ==
          Errc::InvalidArgument);
  }

  TEST_CASE("hypervector_bit_index_out_of_range") {
    Hypervector h(32);
    CHECK(capture_error([&] { (void)h.bit(32); }).code() == Errc::OutOfRange);
    CHECK(capture_error([&] { h.set_bit(32, true); }).code() == Errc::OutOfRange);
    CHECK(capture_error([&] { h.flip_bit(99); }).code() == Errc::OutOfRange);
  }

  TEST_CASE("hypervector_hex_round_trip") {
    const Hypervector h = Hypervector::from_words(64, {0x0000abcdu, 0xffffffffu});
    CHECK(h.to_hex() == "0000abcd ffffffff");
    CHECK(Hypervector::from_hex(64, "0000abcd FFFFFFFF") == h);
    CHECK(capture_error([] { (void)Hypervector::from_hex(64, "0000abcd"); }).code() ==
          Errc::DimensionMismatch);
    CHECK(capture_error([] { (void)Hypervector::from_hex(32, "0000abcx"); }).code() ==
          Errc::InvalidArgument);
    CHECK(capture_error([] { (void)Hypervector::from_hex(32, "abc"); }).code() ==
          Errc::InvalidArgument);
    CHECK(h != Hypervector(64));
  }

  TEST_CASE("counter_vector_rejects_bad_counter_bits") {
    for (std::uint32_t cb : {0u, 3u, 12u, 64u}) {
      CHECK(capture_error([cb] { CounterVector c(64, cb); }).code() == Errc::InvalidArgument);
    }
    CHECK(capture_error([] { CounterVector c(40, 16); }).code() == Errc::InvalidArgument);
    const CounterVector c(64, 16);
    CHECK(c.num_words() == 32);
    CHECK(c.size_bytes() == 128);
    CHECK(c.max_counter() == 0xffffu);
    CHECK(CounterVector(64, 32).max_counter() == 0xffffffffu);
  }

  TEST_CASE("counter_vector_natural_layout") {
    for (std::uint32_t cb : {4u, 8u, 16u, 32u}) {
      const std::uint32_t per_word = 32 / cb;
      for (std::uint32_t i = 0; i < 64; ++i) {
        CounterVector c(64, cb);
        c.set_counter(i, 1);
        for (std::size_t w = 0; w < c.num_words(); ++w) {
          const std::uint32_t expected = (w == i / per_word) ? (1u << ((i % per_word) * cb)) : 0u;
          CHECK(c.words()[w] == expected);
        }
        CHECK(c.counter(i) == 1u);
      }
    }
  }

  TEST_CASE("counter_vector_set_counter_rejects_value_above_max") {
    CounterVector c(32, 4);
    c.set_counter(3, 15);
    CHECK(c.counter(3) == 15u);
    CHECK(capture_error([&] { c.set_counter(3, 16); }).code() == Errc::InvalidArgument);
    CHECK(capture_error([&] { c.set_counter(32, 1); }).code() == Errc::OutOfRange);
    CHECK(capture_error([&] { (void)c.counter(32); }).code() == Errc::OutOfRange);
    c.clear();
    CHECK(c.counter(3) == 0u);
    CHECK(capture_error([] { (void)CounterVector::from_words(32, 16, {1u}); }).code() ==
          Errc::DimensionMismatch);
    const CounterVector d = CounterVector::from_words(32, 16, std::vector<std::uint32_t>(16, 0));
    CHECK(d == CounterVector(32, 16));
    CHECK(d != CounterVector(32, 8));
  }
}
