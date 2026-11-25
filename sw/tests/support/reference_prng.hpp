// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
//
// Oracle for the generator tests: the reference implementations of SplitMix64 and
// xoshiro128** 1.1 by D. Blackman and S. Vigna (https://prng.di.unimi.it/, public domain, CC0),
// transcribed literally from splitmix64.c and xoshiro128starstar.c; only the global state was
// moved into a struct so that several generators can coexist.
#ifndef HDC_TESTS_SUPPORT_REFERENCE_PRNG_HPP
#define HDC_TESTS_SUPPORT_REFERENCE_PRNG_HPP

#include <cstdint>

namespace hdc::testing::reference {

struct SplitMix64 {
  std::uint64_t x; /* The state can be seeded with any value. */
  std::uint64_t next() {
    std::uint64_t z = (x += 0x9e3779b97f4a7c15);
    z = (z ^ (z >> 30)) * 0xbf58476d1ce4e5b9;
    z = (z ^ (z >> 27)) * 0x94d049bb133111eb;
    return z ^ (z >> 31);
  }
};

struct Xoshiro128StarStar {
  std::uint32_t s[4];
  static inline std::uint32_t rotl(const std::uint32_t x, int k) {
    return (x << k) | (x >> (32 - k));
  }
  std::uint32_t next() {
    const std::uint32_t result = rotl(s[1] * 5, 7) * 9;
    const std::uint32_t t = s[1] << 9;
    s[2] ^= s[0];
    s[3] ^= s[1];
    s[1] ^= s[2];
    s[0] ^= s[3];
    s[2] ^= t;
    s[3] = rotl(s[3], 11);
    return result;
  }
};

}  // namespace hdc::testing::reference

#endif
