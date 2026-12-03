// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
/// @file
/// Specified pseudo-random generator: xoshiro128** 1.1 seeded with SplitMix64, bit-identical to
/// hdcref.rng (python/hdcref/rng.py). Replaces rand() of the v1 library (audit B.H2).
#ifndef HDC_RNG_HPP
#define HDC_RNG_HPP

#include <array>
#include <cstdint>

#include "hdc/hypervector.hpp"

namespace hdc {

/// SplitMix64 (Vigna), used only to expand a 64-bit seed.
class SplitMix64 {
 public:
  explicit SplitMix64(std::uint64_t seed) noexcept : x_(seed) {}
  /// Advances the state and returns the next 64-bit output.
  std::uint64_t next_u64() noexcept;

 private:
  std::uint64_t x_;
};

/// xoshiro128** 1.1. Satisfies UniformRandomBitGenerator.
class Xoshiro128ss {
 public:
  using result_type = std::uint32_t;

  /// Seeds as hdcref: a, b = the first two SplitMix64(seed) outputs;
  /// s = {lo32(a), hi32(a), lo32(b), hi32(b)}.
  explicit Xoshiro128ss(std::uint64_t seed) noexcept;
  /// Generator with an explicit state. @throws hdc::Error (InvalidArgument) if all zero.
  static Xoshiro128ss from_state(std::array<std::uint32_t, 4> state);

  /// Advances the state and returns the next 32-bit output.
  std::uint32_t next_u32() noexcept;
  std::uint32_t operator()() noexcept { return next_u32(); }
  static constexpr std::uint32_t min() noexcept { return 0; }
  static constexpr std::uint32_t max() noexcept { return 0xFFFFFFFFu; }

  /// Uniform integer in [0, n), 1 <= n <= 2^32, by rejection as hdcref: limit = 2^32 - (2^32 mod
  /// n); draws until x < limit; returns x mod n. @throws hdc::Error (InvalidArgument) for a bad n.
  std::uint32_t next_below(std::uint64_t n);

  /// Random hypervector: dim / 32 consecutive next_u32() outputs, word 0 first.
  /// @throws hdc::Error (InvalidArgument) unless dim is a positive multiple of 32.
  Hypervector random_hv(std::uint32_t dim);

  std::array<std::uint32_t, 4> state() const noexcept { return s_; }

 private:
  Xoshiro128ss() = default;
  std::array<std::uint32_t, 4> s_{};
};

}  // namespace hdc

#endif
