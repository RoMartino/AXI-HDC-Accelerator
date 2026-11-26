// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
#include "hdc/hypervector.hpp"

#include <string>
#include <utility>

#include "hdc/error.hpp"

namespace hdc {

namespace {

void check_dim(std::uint32_t dim, const char* what) {
  if (dim == 0 || dim % 32 != 0) {
    throw Error(Errc::InvalidArgument, std::string(what) + ": dimension " + std::to_string(dim) +
                                           " is not a positive multiple of 32");
  }
}

void check_index(std::uint32_t i, std::uint32_t dim, const char* what) {
  if (i >= dim) {
    throw Error(Errc::OutOfRange, std::string(what) + ": index " + std::to_string(i) +
                                      " outside [0, " + std::to_string(dim) + ")");
  }
}

int hex_digit(char c) {
  if (c >= '0' && c <= '9') return c - '0';
  if (c >= 'a' && c <= 'f') return c - 'a' + 10;
  if (c >= 'A' && c <= 'F') return c - 'A' + 10;
  return -1;
}

bool is_space(char c) { return c == ' ' || c == '\t' || c == '\n' || c == '\r'; }

}  // namespace

Hypervector::Hypervector(std::uint32_t dim) : dim_(dim) {
  check_dim(dim, "Hypervector");
  words_.assign(dim / 32, 0);
}

Hypervector Hypervector::from_words(std::uint32_t dim, std::vector<std::uint32_t> words) {
  check_dim(dim, "Hypervector");
  if (words.size() != dim / 32) {
    throw Error(Errc::DimensionMismatch, "Hypervector: " + std::to_string(words.size()) +
                                             " words given for dimension " + std::to_string(dim) +
                                             " (" + std::to_string(dim / 32) + " needed)");
  }
  Hypervector h;
  h.dim_ = dim;
  h.words_ = std::move(words);
  return h;
}

Hypervector Hypervector::from_hex(std::uint32_t dim, std::string_view hex) {
  check_dim(dim, "Hypervector");
  std::vector<std::uint32_t> words;
  std::size_t pos = 0;
  while (pos < hex.size()) {
    if (is_space(hex[pos])) {
      ++pos;
      continue;
    }
    std::size_t end = pos;
    while (end < hex.size() && !is_space(hex[end])) ++end;
    const std::string_view token = hex.substr(pos, end - pos);
    if (token.size() != 8) {
      throw Error(Errc::InvalidArgument,
                  "Hypervector: word '" + std::string(token) + "' is not 8 hex digits");
    }
    std::uint32_t value = 0;
    for (char c : token) {
      const int d = hex_digit(c);
      if (d < 0) {
        throw Error(Errc::InvalidArgument,
                    "Hypervector: word '" + std::string(token) + "' is not hexadecimal");
      }
      value = (value << 4) | static_cast<std::uint32_t>(d);
    }
    words.push_back(value);
    pos = end;
  }
  return from_words(dim, std::move(words));
}

bool Hypervector::bit(std::uint32_t i) const {
  check_index(i, dim_, "Hypervector::bit");
  return ((words_[i / 32] >> (i % 32)) & 1u) != 0;
}

void Hypervector::set_bit(std::uint32_t i, bool value) {
  check_index(i, dim_, "Hypervector::set_bit");
  const std::uint32_t mask = 1u << (i % 32);
  if (value) {
    words_[i / 32] |= mask;
  } else {
    words_[i / 32] &= ~mask;
  }
}

void Hypervector::flip_bit(std::uint32_t i) {
  check_index(i, dim_, "Hypervector::flip_bit");
  words_[i / 32] ^= 1u << (i % 32);
}

std::uint32_t Hypervector::popcount() const noexcept {
  std::uint32_t n = 0;
  for (std::uint32_t w : words_) n += static_cast<std::uint32_t>(__builtin_popcount(w));
  return n;
}

std::string Hypervector::to_hex() const {
  static const char kDigits[] = "0123456789abcdef";
  std::string out;
  out.reserve(words_.size() * 9);
  for (std::size_t w = 0; w < words_.size(); ++w) {
    if (w != 0) out.push_back(' ');
    for (int shift = 28; shift >= 0; shift -= 4) {
      out.push_back(kDigits[(words_[w] >> static_cast<unsigned>(shift)) & 0xFu]);
    }
  }
  return out;
}

namespace {

void check_counter_bits(std::uint32_t cb) {
  if (cb != 4 && cb != 8 && cb != 16 && cb != 32) {
    throw Error(Errc::InvalidArgument,
                "CounterVector: counter_bits " + std::to_string(cb) + " is not 4, 8, 16 or 32");
  }
}

}  // namespace

CounterVector::CounterVector(std::uint32_t dim, std::uint32_t counter_bits)
    : dim_(dim), cb_(counter_bits) {
  check_dim(dim, "CounterVector");
  check_counter_bits(counter_bits);
  words_.assign(static_cast<std::size_t>(dim) * counter_bits / 32, 0);
}

CounterVector CounterVector::from_words(std::uint32_t dim, std::uint32_t counter_bits,
                                        std::vector<std::uint32_t> words) {
  CounterVector c(dim, counter_bits);
  if (words.size() != c.words_.size()) {
    throw Error(Errc::DimensionMismatch,
                "CounterVector: " + std::to_string(words.size()) + " words given for " +
                    std::to_string(dim) + " counters of " + std::to_string(counter_bits) +
                    " bits (" + std::to_string(c.words_.size()) + " needed)");
  }
  c.words_ = std::move(words);
  return c;
}

std::uint32_t CounterVector::max_counter() const noexcept {
  return cb_ >= 32 ? 0xFFFFFFFFu : ((1u << cb_) - 1u);
}

std::uint32_t CounterVector::counter(std::uint32_t i) const {
  check_index(i, dim_, "CounterVector::counter");
  const std::uint32_t per_word = 32 / cb_;
  const std::uint32_t shift = (i % per_word) * cb_;
  return (words_[i / per_word] >> shift) & max_counter();
}

void CounterVector::set_counter(std::uint32_t i, std::uint32_t value) {
  check_index(i, dim_, "CounterVector::set_counter");
  if (value > max_counter()) {
    throw Error(Errc::InvalidArgument, "CounterVector::set_counter: value " +
                                           std::to_string(value) + " does not fit in " +
                                           std::to_string(cb_) + " bits");
  }
  const std::uint32_t per_word = 32 / cb_;
  const std::uint32_t shift = (i % per_word) * cb_;
  std::uint32_t& word = words_[i / per_word];
  word = (word & ~(max_counter() << shift)) | (value << shift);
}

void CounterVector::clear() noexcept {
  for (std::uint32_t& w : words_) w = 0;
}

}  // namespace hdc
