// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
/// @file
/// Hypervectors and counter blocks with a run-time dimension (spec section 4).
#ifndef HDC_HYPERVECTOR_HPP
#define HDC_HYPERVECTOR_HPP

#include <cstddef>
#include <cstdint>
#include <string>
#include <string_view>
#include <vector>

#include "hdc/span.hpp"

namespace hdc {

/// Binary hypervector of `dim()` dimensions stored in `dim() / 32` little-endian words:
/// bit j of word w is dimension 32 w + j.
class Hypervector {
 public:
  /// Empty hypervector (dim 0).
  Hypervector() = default;
  /// All-zero hypervector. @throws hdc::Error (InvalidArgument) unless dim > 0 and dim % 32 == 0.
  explicit Hypervector(std::uint32_t dim);
  /// @throws hdc::Error (InvalidArgument) for a bad dim, (DimensionMismatch) if
  /// words.size() != dim / 32.
  static Hypervector from_words(std::uint32_t dim, std::vector<std::uint32_t> words);
  /// Parses the hdcvec word list format: 8 hex digits per word, word 0 first, separated by
  /// white space. @throws hdc::Error (InvalidArgument, DimensionMismatch).
  static Hypervector from_hex(std::uint32_t dim, std::string_view hex);

  std::uint32_t dim() const noexcept { return dim_; }
  std::size_t num_words() const noexcept { return words_.size(); }
  std::size_t size_bytes() const noexcept { return words_.size() * 4; }

  /// @throws hdc::Error (OutOfRange) if i >= dim().
  bool bit(std::uint32_t i) const;
  void set_bit(std::uint32_t i, bool value);
  void flip_bit(std::uint32_t i);

  Span<const std::uint32_t> words() const noexcept { return Span<const std::uint32_t>(words_); }
  Span<std::uint32_t> words() noexcept { return Span<std::uint32_t>(words_); }

  /// Number of dimensions set to 1.
  std::uint32_t popcount() const noexcept;
  /// Words as lower-case hex, word 0 first, separated by one space.
  std::string to_hex() const;

  friend bool operator==(const Hypervector& a, const Hypervector& b) noexcept {
    return a.dim_ == b.dim_ && a.words_ == b.words_;
  }
  friend bool operator!=(const Hypervector& a, const Hypervector& b) noexcept { return !(a == b); }

 private:
  std::uint32_t dim_ = 0;
  std::vector<std::uint32_t> words_;
};

/// Block of `dim()` counters of `counter_bits()` bits in the natural layout of ISA v2: the counter
/// of dimension i is in word i / (32 / cb), bit field (i mod (32 / cb)) * cb.
class CounterVector {
 public:
  CounterVector() = default;
  /// All-zero counters. @throws hdc::Error (InvalidArgument) unless dim > 0, dim % 32 == 0 and
  /// counter_bits is 4, 8, 16 or 32.
  CounterVector(std::uint32_t dim, std::uint32_t counter_bits);
  /// @throws hdc::Error (InvalidArgument, DimensionMismatch if words.size() != dim * cb / 32).
  static CounterVector from_words(std::uint32_t dim, std::uint32_t counter_bits,
                                  std::vector<std::uint32_t> words);

  std::uint32_t dim() const noexcept { return dim_; }
  std::uint32_t counter_bits() const noexcept { return cb_; }
  std::size_t num_words() const noexcept { return words_.size(); }
  std::size_t size_bytes() const noexcept { return words_.size() * 4; }
  /// 2^counter_bits - 1.
  std::uint32_t max_counter() const noexcept;

  /// @throws hdc::Error (OutOfRange) if i >= dim().
  std::uint32_t counter(std::uint32_t i) const;
  /// @throws hdc::Error (OutOfRange) if i >= dim(), (InvalidArgument) if value > max_counter().
  void set_counter(std::uint32_t i, std::uint32_t value);
  void clear() noexcept;

  Span<const std::uint32_t> words() const noexcept { return Span<const std::uint32_t>(words_); }
  Span<std::uint32_t> words() noexcept { return Span<std::uint32_t>(words_); }

  friend bool operator==(const CounterVector& a, const CounterVector& b) noexcept {
    return a.dim_ == b.dim_ && a.cb_ == b.cb_ && a.words_ == b.words_;
  }
  friend bool operator!=(const CounterVector& a, const CounterVector& b) noexcept {
    return !(a == b);
  }

 private:
  std::uint32_t dim_ = 0;
  std::uint32_t cb_ = 0;
  std::vector<std::uint32_t> words_;
};

}  // namespace hdc

#endif
