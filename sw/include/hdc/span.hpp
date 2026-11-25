// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
/// @file
/// Minimal non-owning view of a contiguous sequence (a subset of C++20 std::span).
#ifndef HDC_SPAN_HPP
#define HDC_SPAN_HPP

#include <array>
#include <cstddef>
#include <string>
#include <type_traits>
#include <vector>

#include "hdc/error.hpp"

namespace hdc {

/// View of `size()` elements of type T starting at `data()`. Does not own the elements.
template <class T>
class Span {
 public:
  using element_type = T;
  using value_type = std::remove_cv_t<T>;

  constexpr Span() noexcept = default;
  constexpr Span(T* data, std::size_t size) noexcept : data_(data), size_(size) {}

  /// View of a vector; Span<const T> also accepts a const vector.
  template <class U, class A,
            class = std::enable_if_t<std::is_convertible<U (*)[], T (*)[]>::value>>
  Span(std::vector<U, A>& v) noexcept  // NOLINT(google-explicit-constructor): view conversion
      : data_(v.data()), size_(v.size()) {}
  template <class U, class A,
            class = std::enable_if_t<std::is_convertible<const U (*)[], T (*)[]>::value>>
  Span(const std::vector<U, A>& v) noexcept  // NOLINT(google-explicit-constructor)
      : data_(v.data()), size_(v.size()) {}
  template <class U, std::size_t N,
            class = std::enable_if_t<std::is_convertible<U (*)[], T (*)[]>::value>>
  Span(std::array<U, N>& a) noexcept  // NOLINT(google-explicit-constructor)
      : data_(a.data()), size_(N) {}
  template <class U, std::size_t N,
            class = std::enable_if_t<std::is_convertible<const U (*)[], T (*)[]>::value>>
  Span(const std::array<U, N>& a) noexcept  // NOLINT(google-explicit-constructor)
      : data_(a.data()), size_(N) {}
  /// Span<T> converts to Span<const T>.
  template <class U, class = std::enable_if_t<std::is_convertible<U (*)[], T (*)[]>::value>>
  constexpr Span(const Span<U>& other) noexcept  // NOLINT(google-explicit-constructor)
      : data_(other.data()), size_(other.size()) {}

  constexpr T* data() const noexcept { return data_; }
  constexpr std::size_t size() const noexcept { return size_; }
  constexpr std::size_t size_bytes() const noexcept { return size_ * sizeof(T); }
  constexpr bool empty() const noexcept { return size_ == 0; }
  constexpr T* begin() const noexcept { return data_; }
  constexpr T* end() const noexcept { return data_ + size_; }
  /// Unchecked element access.
  constexpr T& operator[](std::size_t i) const noexcept { return data_[i]; }

  /// View of `count` elements from `offset`.
  /// @throws hdc::Error (Errc::OutOfRange) if the range leaves the span.
  Span subspan(std::size_t offset, std::size_t count) const {
    if (offset > size_ || count > size_ - offset) {
      throw Error(Errc::OutOfRange, "span: subspan(" + std::to_string(offset) + ", " +
                                        std::to_string(count) + ") of a span of " +
                                        std::to_string(size_) + " elements");
    }
    return Span(data_ + offset, count);
  }

 private:
  T* data_ = nullptr;
  std::size_t size_ = 0;
};

}  // namespace hdc

#endif
