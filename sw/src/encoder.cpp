// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
#include "hdc/encoder.hpp"

#include <cmath>
#include <numeric>
#include <string>
#include <utility>

#include "hdc/error.hpp"
#include "hdc/ops.hpp"

namespace hdc {

Quantizer::Quantizer(std::uint32_t levels, std::vector<double> lo, std::vector<double> hi)
    : levels_(levels), lo_(std::move(lo)), hi_(std::move(hi)) {
  if (levels_ == 0) throw Error(Errc::InvalidArgument, "Quantizer: levels must be >= 1");
  if (lo_.empty() || lo_.size() != hi_.size()) {
    throw Error(Errc::InvalidArgument, "Quantizer: lo and hi must have the same non-zero length (" +
                                           std::to_string(lo_.size()) + " and " +
                                           std::to_string(hi_.size()) + ")");
  }
  for (std::size_t f = 0; f < lo_.size(); ++f) {
    if (!std::isfinite(lo_[f]) || !std::isfinite(hi_[f]) || !(hi_[f] > lo_[f])) {
      throw Error(Errc::InvalidArgument,
                  "Quantizer: feature " + std::to_string(f) + " needs finite bounds with hi > lo");
    }
    if (!std::isfinite(hi_[f] - lo_[f])) {  // the level would be NaN for some x
      throw Error(Errc::InvalidArgument,
                  "Quantizer: feature " + std::to_string(f) + ": the range hi - lo overflows");
    }
  }
}

Quantizer Quantizer::unit(std::uint32_t levels, std::uint32_t features) {
  return Quantizer(levels, std::vector<double>(features, 0.0), std::vector<double>(features, 1.0));
}

void Quantizer::quantize(Span<const double> x, Span<std::uint32_t> out) const {
  if (x.size() != lo_.size() || out.size() != lo_.size()) {
    throw Error(Errc::DimensionMismatch, "Quantizer: " + std::to_string(x.size()) + " values for " +
                                             std::to_string(lo_.size()) + " features");
  }
  const double top = static_cast<double>(levels_ - 1);
  for (std::size_t f = 0; f < x.size(); ++f) {
    if (!std::isfinite(x[f])) {
      throw Error(Errc::InvalidArgument,
                  "Quantizer: feature " + std::to_string(f) + " is NaN or infinite");
    }
    const double q = std::floor((x[f] - lo_[f]) / (hi_[f] - lo_[f]) * static_cast<double>(levels_));
    out[f] = q <= 0.0 ? 0u : q >= top ? levels_ - 1 : static_cast<std::uint32_t>(q);
  }
}

std::vector<std::uint32_t> Quantizer::operator()(Span<const double> x) const {
  std::vector<std::uint32_t> out(lo_.size());
  quantize(x, out);
  return out;
}

std::vector<Hypervector> make_base_vectors(Xoshiro128ss& rng, std::uint32_t count,
                                           std::uint32_t dim) {
  std::vector<Hypervector> out;
  out.reserve(count);
  for (std::uint32_t i = 0; i < count; ++i) out.push_back(rng.random_hv(dim));
  return out;
}

std::vector<std::uint32_t> level_flip_counts(std::uint32_t levels, std::uint32_t dim) {
  if (levels <= 1) return {0};
  const std::uint64_t m = dim / 2;
  std::vector<std::uint32_t> out(levels);
  for (std::uint32_t l = 0; l < levels; ++l)
    out[l] = static_cast<std::uint32_t>((l * m) / (levels - 1));
  return out;
}

std::vector<Hypervector> make_level_vectors(Xoshiro128ss& rng, std::uint32_t levels,
                                            std::uint32_t dim) {
  if (levels == 0 || levels > dim / 2 + 1) {
    throw Error(Errc::InvalidArgument, "make_level_vectors: levels " + std::to_string(levels) +
                                           " outside [1, " + std::to_string(dim / 2 + 1) +
                                           "] for dimension " + std::to_string(dim));
  }
  const Hypervector first = rng.random_hv(dim);
  std::vector<Hypervector> out{first};
  if (levels == 1) return out;
  const std::uint32_t m = dim / 2;
  std::vector<std::uint32_t> idx(dim);
  std::iota(idx.begin(), idx.end(), 0u);
  for (std::uint32_t i = 0; i < m; ++i) {
    const std::uint32_t j = i + rng.next_below(dim - i);
    std::swap(idx[i], idx[j]);
  }
  const std::vector<std::uint32_t> counts = level_flip_counts(levels, dim);
  for (std::uint32_t l = 1; l < levels; ++l) {
    Hypervector h = first;
    for (std::uint32_t k = 0; k < counts[l]; ++k) h.flip_bit(idx[k]);
    out.push_back(std::move(h));
  }
  return out;
}

void Encoder::check_config(const EncoderConfig& config, const Quantizer& quantizer) {
  if (config.dim == 0 || config.dim % 32 != 0) {
    throw Error(Errc::InvalidArgument, "Encoder: dimension " + std::to_string(config.dim) +
                                           " is not a positive multiple of 32");
  }
  const std::uint32_t cb = config.counter_bits;
  if (cb != 4 && cb != 8 && cb != 16 && cb != 32) {
    throw Error(Errc::InvalidArgument,
                "Encoder: counter_bits " + std::to_string(cb) + " is not 4, 8, 16 or 32");
  }
  const std::uint64_t max_n = cb >= 32 ? 0xFFFFFFFFull : (1ull << cb) - 1;
  if (config.features == 0 || config.features > max_n) {
    throw Error(Errc::InvalidArgument, "Encoder: " + std::to_string(config.features) +
                                           " features do not fit in a " + std::to_string(cb) +
                                           "-bit CLIP operand (need 1 <= F <= 2^CB - 1)");
  }
  if (config.levels == 0 || config.levels > config.dim / 2 + 1) {
    throw Error(Errc::InvalidArgument, "Encoder: " + std::to_string(config.levels) +
                                           " levels for dimension " + std::to_string(config.dim));
  }
  if (quantizer.features() != config.features || quantizer.levels() != config.levels) {
    throw Error(Errc::DimensionMismatch,
                "Encoder: quantiser has " + std::to_string(quantizer.features()) +
                    " features and " + std::to_string(quantizer.levels()) +
                    " levels, the configuration " + std::to_string(config.features) + " and " +
                    std::to_string(config.levels));
  }
}

Encoder Encoder::generate(const EncoderConfig& config, Quantizer quantizer) {
  check_config(config, quantizer);  // before drawing (and allocating) any vector
  Xoshiro128ss rng(config.seed);
  std::vector<Hypervector> base = make_base_vectors(rng, config.features, config.dim);
  std::vector<Hypervector> lv = make_level_vectors(rng, config.levels, config.dim);
  return Encoder(config, std::move(quantizer), std::move(base), std::move(lv));
}

Encoder::Encoder(const EncoderConfig& config, Quantizer quantizer, std::vector<Hypervector> base,
                 std::vector<Hypervector> levels)
    : config_(config),
      quantizer_(std::move(quantizer)),
      base_(std::move(base)),
      levels_(std::move(levels)) {
  check_config(config_, quantizer_);
  if (base_.size() != config_.features || levels_.size() != config_.levels) {
    throw Error(Errc::DimensionMismatch, "Encoder: " + std::to_string(base_.size()) + " base and " +
                                             std::to_string(levels_.size()) +
                                             " level vectors for " +
                                             std::to_string(config_.features) + " features and " +
                                             std::to_string(config_.levels) + " levels");
  }
  for (const Hypervector& h : base_) {
    if (h.dim() != config_.dim)
      throw Error(Errc::DimensionMismatch, "Encoder: base vector of the wrong dimension");
  }
  for (const Hypervector& h : levels_) {
    if (h.dim() != config_.dim)
      throw Error(Errc::DimensionMismatch, "Encoder: level vector of the wrong dimension");
  }
}

Hypervector Encoder::encode(Span<const std::uint32_t> levels) const {
  if (levels.size() != config_.features) {
    throw Error(Errc::DimensionMismatch, "Encoder::encode: " + std::to_string(levels.size()) +
                                             " levels for " + std::to_string(config_.features) +
                                             " features");
  }
  CounterVector acc(config_.dim, config_.counter_bits);
  for (std::size_t f = 0; f < levels.size(); ++f) {
    if (levels[f] >= config_.levels) {
      throw Error(Errc::OutOfRange, "Encoder::encode: level " + std::to_string(levels[f]) +
                                        " of feature " + std::to_string(f) + " outside [0, " +
                                        std::to_string(config_.levels) + ")");
    }
    ref::bundle(acc, ref::bind(base_[f], levels_[levels[f]]));
  }
  return ref::clip(acc, config_.features);
}

Hypervector Encoder::encode_sample(Span<const double> x) const { return encode(quantizer_(x)); }

}  // namespace hdc
