// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
/// @file
/// Record encoder, as hdcref.encoder: uniform quantiser, base and level vectors, and
/// encode = clip(sum over f of bind(BV[f], LV[q[f]]), N = F).
#ifndef HDC_ENCODER_HPP
#define HDC_ENCODER_HPP

#include <cstdint>
#include <vector>

#include "hdc/hypervector.hpp"
#include "hdc/rng.hpp"
#include "hdc/span.hpp"

namespace hdc {

/// Parameters of an encoder; the base and level vectors come from Xoshiro128ss(seed).
struct EncoderConfig {
  std::uint32_t dim = 1024;
  std::uint32_t counter_bits = 16;
  std::uint32_t features = 0;
  std::uint32_t levels = 10;
  std::uint64_t seed = 1;
};

/// Uniform scalar quantiser with one range per feature (hdcref.encoder.Quantizer):
/// q = floor((x - lo) / (hi - lo) * levels), evaluated in that order in double precision, then
/// saturated to [0, levels - 1]. hi - lo must be finite (otherwise some x would give NaN).
class Quantizer {
 public:
  /// @throws hdc::Error (InvalidArgument) levels == 0, lo/hi empty, of different sizes, not finite
  /// or with hi <= lo for some feature.
  Quantizer(std::uint32_t levels, std::vector<double> lo, std::vector<double> hi);
  /// lo = 0 and hi = 1 for every feature (data normalised to [0, 1], as datasets/prepare.py).
  static Quantizer unit(std::uint32_t levels, std::uint32_t features);

  std::uint32_t levels() const noexcept { return levels_; }
  std::uint32_t features() const noexcept { return static_cast<std::uint32_t>(lo_.size()); }
  const std::vector<double>& lo() const noexcept { return lo_; }
  const std::vector<double>& hi() const noexcept { return hi_; }

  /// @throws hdc::Error (DimensionMismatch) sizes differ from features(), (InvalidArgument) NaN or
  /// infinite input.
  void quantize(Span<const double> x, Span<std::uint32_t> out) const;
  std::vector<std::uint32_t> operator()(Span<const double> x) const;

 private:
  std::uint32_t levels_;
  std::vector<double> lo_, hi_;
};

/// `count` consecutive rng.random_hv(dim) draws (hdcref.encoder.make_base_vectors).
std::vector<Hypervector> make_base_vectors(Xoshiro128ss& rng, std::uint32_t count,
                                           std::uint32_t dim);

/// c_l = (l * (dim / 2)) / (levels - 1): dimensions in which level l differs from level 0;
/// {0} for a single level.
std::vector<std::uint32_t> level_flip_counts(std::uint32_t levels, std::uint32_t dim);

/// Correlated level vectors as hdcref.encoder.make_level_vectors: L[0] = rng.random_hv(dim); if
/// levels > 1, a partial forward Fisher-Yates over [0, dim) for i = 0 .. dim/2 - 1
/// (j = i + rng.next_below(dim - i)) gives distinct dimensions idx[0 .. dim/2); L[l] is L[0] with
/// idx[0 .. c_l) inverted. @throws hdc::Error (InvalidArgument) unless 1 <= levels <= dim/2 + 1.
std::vector<Hypervector> make_level_vectors(Xoshiro128ss& rng, std::uint32_t levels,
                                            std::uint32_t dim);

class Encoder {
 public:
  /// Draws the base vectors, then the level vectors, from Xoshiro128ss(config.seed).
  static Encoder generate(const EncoderConfig& config, Quantizer quantizer);
  /// @throws hdc::Error (InvalidArgument) features outside [1, 2^cb - 1] (the CLIP operand N = F
  /// must fit in cb bits, so the accumulation never wraps) or bad dim/cb/levels;
  /// (DimensionMismatch) vectors or quantiser not matching the configuration.
  Encoder(const EncoderConfig& config, Quantizer quantizer, std::vector<Hypervector> base,
          std::vector<Hypervector> levels);

  /// The checks of the constructor that do not need the vectors (generate() runs them before
  /// drawing any vector). @throws hdc::Error (InvalidArgument, DimensionMismatch).
  static void check_config(const EncoderConfig& config, const Quantizer& quantizer);

  const EncoderConfig& config() const noexcept { return config_; }
  const Quantizer& quantizer() const noexcept { return quantizer_; }
  const std::vector<Hypervector>& base_vectors() const noexcept { return base_; }
  const std::vector<Hypervector>& level_vectors() const noexcept { return levels_; }

  /// encode as hdcref.encoder.encode: from a zero counter block, bundle(acc, bind(BV[f], LV[q[f]]))
  /// for f in order, then clip(acc, F). @throws hdc::Error (DimensionMismatch) levels.size() !=
  /// features, (OutOfRange) a level >= config().levels.
  Hypervector encode(Span<const std::uint32_t> levels) const;
  /// quantizer() then encode().
  Hypervector encode_sample(Span<const double> x) const;

 private:
  EncoderConfig config_;
  Quantizer quantizer_;
  std::vector<Hypervector> base_, levels_;
};

}  // namespace hdc

#endif
