// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
/// @file
/// Reference model of the ISA v2 operations (spec section 4), identical to hdcref.ops.
#ifndef HDC_OPS_HPP
#define HDC_OPS_HPP

#include <cstdint>

#include "hdc/hypervector.hpp"
#include "hdc/span.hpp"

namespace hdc {

/// Result of SEARCH: first class at minimum Hamming distance, and that distance.
struct SearchResult {
  std::uint32_t index;
  std::uint32_t distance;
};

/// Reference implementation of the accelerator operations. Every function throws hdc::Error
/// (DimensionMismatch) when its operands have different dimensions or counter widths, and
/// (InvalidArgument) for an empty (default-constructed, dimension 0) operand.
namespace ref {

/// BIND: rd[i] = a[i] XOR b[i].
Hypervector bind(const Hypervector& a, const Hypervector& b);

/// BUNDLE in place: acc.c[i] = (acc.c[i] + hv[i]) mod 2^cb.
/// @return true if at least one counter wrapped (the hardware's sticky OVERFLOW flag).
bool bundle(CounterVector& acc, const Hypervector& hv);

/// CLIP: rd[i] = 1 iff acc.c[i] > floor(n / 2); with n even and a counter equal to n / 2 the bit
/// is 0. @throws hdc::Error (InvalidArgument) if n > acc.max_counter() (n must fit in cb bits).
Hypervector clip(const CounterVector& acc, std::uint32_t n);

/// PERM: cyclic rotation of whole rows of `simd` words, out.row[(r + k) mod R] = in.row[r] with
/// R = dim / (32 simd); k is taken modulo R.
/// @throws hdc::Error (InvalidArgument) unless simd is a power of two in [1, 32] and dim is a
/// multiple of 32 simd.
Hypervector permute(const Hypervector& hv, std::uint32_t k, std::uint32_t simd);

/// Hamming distance (what SIM writes to rd).
std::uint32_t hamming(const Hypervector& a, const Hypervector& b);

/// SEARCH: index of the first class at minimum Hamming distance (strict comparison) and the
/// distance. @throws hdc::Error (InvalidArgument) if `classes` is empty.
SearchResult search(const Hypervector& query, Span<const Hypervector> classes);

}  // namespace ref
}  // namespace hdc

#endif
