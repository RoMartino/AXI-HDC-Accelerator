// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
#include "hdc/ops.hpp"

#include <string>
#include <utility>
#include <vector>

#include "hdc/error.hpp"

namespace hdc::ref {

namespace {

void check_not_empty(std::uint32_t dim, const char* what) {
  if (dim == 0)
    throw Error(Errc::InvalidArgument, std::string(what) + ": empty operand (dimension 0)");
}

void check_same_dim(std::uint32_t a, std::uint32_t b, const char* what) {
  check_not_empty(a, what);
  check_not_empty(b, what);
  if (a != b) {
    throw Error(Errc::DimensionMismatch, std::string(what) + ": dimensions " + std::to_string(a) +
                                             " and " + std::to_string(b) + " differ");
  }
}

std::uint32_t popcount32(std::uint32_t w) {
  return static_cast<std::uint32_t>(__builtin_popcount(w));
}

}  // namespace

Hypervector bind(const Hypervector& a, const Hypervector& b) {
  check_same_dim(a.dim(), b.dim(), "bind");
  std::vector<std::uint32_t> out(a.num_words());
  for (std::size_t w = 0; w < out.size(); ++w) out[w] = a.words()[w] ^ b.words()[w];
  return Hypervector::from_words(a.dim(), std::move(out));
}

bool bundle(CounterVector& acc, const Hypervector& hv) {
  check_same_dim(acc.dim(), hv.dim(), "bundle");
  const std::uint32_t cb = acc.counter_bits();
  const std::uint32_t per_word = 32 / cb;
  const std::uint32_t max = acc.max_counter();
  const Span<const std::uint32_t> bits = hv.words();
  Span<std::uint32_t> words = acc.words();
  bool overflow = false;
  for (std::size_t w = 0; w < bits.size(); ++w) {
    std::uint32_t x = bits[w];
    while (x != 0) {  // visit the dimensions set to 1
      const auto b = static_cast<std::uint32_t>(__builtin_ctz(x));
      x &= x - 1u;
      const std::uint32_t i = static_cast<std::uint32_t>(w) * 32u + b;
      std::uint32_t& word = words[i / per_word];
      const std::uint32_t shift = (i % per_word) * cb;
      const std::uint32_t value = (word >> shift) & max;
      overflow = overflow || value == max;
      word = (word & ~(max << shift)) | (((value + 1u) & max) << shift);  // mod 2^cb
    }
  }
  return overflow;
}

Hypervector clip(const CounterVector& acc, std::uint32_t n) {
  check_not_empty(acc.dim(), "clip");
  if (n > acc.max_counter()) {
    throw Error(Errc::InvalidArgument, "clip: n = " + std::to_string(n) + " does not fit in " +
                                           std::to_string(acc.counter_bits()) + " bits");
  }
  const std::uint32_t threshold = n / 2;
  const std::uint32_t cb = acc.counter_bits();
  const std::uint32_t per_word = 32 / cb;
  const std::uint32_t max = acc.max_counter();
  const Span<const std::uint32_t> counters = acc.words();
  std::vector<std::uint32_t> words(acc.dim() / 32, 0);
  for (std::size_t cw = 0; cw < counters.size(); ++cw) {
    const std::uint32_t word = counters[cw];
    for (std::uint32_t f = 0; f < per_word; ++f) {
      if (((word >> (f * cb)) & max) > threshold) {
        const std::size_t i = cw * per_word + f;
        words[i / 32] |= 1u << (i % 32);
      }
    }
  }
  return Hypervector::from_words(acc.dim(), std::move(words));
}

Hypervector permute(const Hypervector& hv, std::uint32_t k, std::uint32_t simd) {
  check_not_empty(hv.dim(), "permute");
  if (simd == 0 || simd > 32 || (simd & (simd - 1)) != 0) {
    throw Error(Errc::InvalidArgument,
                "permute: simd " + std::to_string(simd) + " is not a power of two in [1, 32]");
  }
  if (hv.num_words() % simd != 0) {
    throw Error(Errc::InvalidArgument, "permute: dimension " + std::to_string(hv.dim()) +
                                           " is not a whole number of rows of " +
                                           std::to_string(32 * simd) + " bits");
  }
  const std::size_t rows = hv.num_words() / simd;
  const std::size_t shift = k % rows;
  std::vector<std::uint32_t> out(hv.num_words());
  for (std::size_t r = 0; r < rows; ++r) {
    const std::size_t dst = (r + shift) % rows;
    for (std::size_t w = 0; w < simd; ++w) out[dst * simd + w] = hv.words()[r * simd + w];
  }
  return Hypervector::from_words(hv.dim(), std::move(out));
}

std::uint32_t hamming(const Hypervector& a, const Hypervector& b) {
  check_same_dim(a.dim(), b.dim(), "hamming");
  std::uint32_t d = 0;
  for (std::size_t w = 0; w < a.num_words(); ++w) d += popcount32(a.words()[w] ^ b.words()[w]);
  return d;
}

SearchResult search(const Hypervector& query, Span<const Hypervector> classes) {
  if (classes.empty()) throw Error(Errc::InvalidArgument, "search: no classes");
  check_not_empty(query.dim(), "search");
  SearchResult best{0, 0};
  for (std::size_t c = 0; c < classes.size(); ++c) {
    const std::uint32_t d = hamming(query, classes[c]);
    if (c == 0 || d < best.distance) best = SearchResult{static_cast<std::uint32_t>(c), d};
  }
  return best;
}

}  // namespace hdc::ref
