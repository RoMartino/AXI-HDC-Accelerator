// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
#include "hdc/rng.hpp"

#include <string>
#include <utility>
#include <vector>

#include "hdc/error.hpp"

namespace hdc {

namespace {

std::uint32_t rotl(std::uint32_t x, unsigned k) { return (x << k) | (x >> (32u - k)); }

}  // namespace

std::uint64_t SplitMix64::next_u64() noexcept {
  x_ += 0x9E3779B97F4A7C15ull;
  std::uint64_t z = x_;
  z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ull;
  z = (z ^ (z >> 27)) * 0x94D049BB133111EBull;
  return z ^ (z >> 31);
}

Xoshiro128ss::Xoshiro128ss(std::uint64_t seed) noexcept {
  SplitMix64 sm(seed);
  const std::uint64_t a = sm.next_u64();
  const std::uint64_t b = sm.next_u64();
  s_ = {static_cast<std::uint32_t>(a), static_cast<std::uint32_t>(a >> 32),
        static_cast<std::uint32_t>(b), static_cast<std::uint32_t>(b >> 32)};
}

Xoshiro128ss Xoshiro128ss::from_state(std::array<std::uint32_t, 4> state) {
  if (state[0] == 0 && state[1] == 0 && state[2] == 0 && state[3] == 0) {
    throw Error(Errc::InvalidArgument, "Xoshiro128ss: the state must not be all zero");
  }
  Xoshiro128ss g;
  g.s_ = state;
  return g;
}

std::uint32_t Xoshiro128ss::next_u32() noexcept {
  const std::uint32_t result = rotl(s_[1] * 5u, 7) * 9u;
  const std::uint32_t t = s_[1] << 9;
  s_[2] ^= s_[0];
  s_[3] ^= s_[1];
  s_[1] ^= s_[2];
  s_[0] ^= s_[3];
  s_[2] ^= t;
  s_[3] = rotl(s_[3], 11);
  return result;
}

std::uint32_t Xoshiro128ss::next_below(std::uint64_t n) {
  constexpr std::uint64_t kRange = 1ull << 32;
  if (n == 0 || n > kRange) {
    throw Error(Errc::InvalidArgument,
                "Xoshiro128ss::next_below: n = " + std::to_string(n) + " outside [1, 2^32]");
  }
  const std::uint64_t limit = kRange - (kRange % n);
  std::uint64_t x = next_u32();
  while (x >= limit) x = next_u32();
  return static_cast<std::uint32_t>(x % n);
}

Hypervector Xoshiro128ss::random_hv(std::uint32_t dim) {
  if (dim == 0 || dim % 32 != 0) {
    throw Error(Errc::InvalidArgument, "Xoshiro128ss::random_hv: dimension " + std::to_string(dim) +
                                           " is not a positive multiple of 32");
  }
  std::vector<std::uint32_t> words(dim / 32);
  for (std::uint32_t& w : words) w = next_u32();
  return Hypervector::from_words(dim, std::move(words));
}

}  // namespace hdc
