// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
/// @file
/// Trained model and its versioned binary file (.hdcm, format 1.0, little-endian, plan D5).
#ifndef HDC_MODEL_FILE_HPP
#define HDC_MODEL_FILE_HPP

#include <cstdint>
#include <optional>
#include <string>
#include <vector>

#include "hdc/encoder.hpp"
#include "hdc/hardware.hpp"
#include "hdc/hypervector.hpp"
#include "hdc/span.hpp"

namespace hdc {

/// Everything needed to predict with (and reproduce) a trained classifier.
struct Model {
  EncoderConfig config;
  std::vector<double> quant_lo, quant_hi;  ///< quantiser ranges, one per feature
  std::vector<Hypervector> base_vectors, level_vectors, prototypes;
  std::vector<std::uint32_t> class_counts;  ///< training samples per class
  std::uint32_t trained_simd = 0;           ///< SIMD of the accelerator used; 0 = software
  std::uint32_t classes() const noexcept { return static_cast<std::uint32_t>(prototypes.size()); }
  friend bool operator==(const Model& a, const Model& b) noexcept;
  friend bool operator!=(const Model& a, const Model& b) noexcept { return !(a == b); }
};

/// What a model must satisfy to be used. Unset fields are not checked.
struct ModelExpectations {
  std::optional<std::uint32_t> dim, counter_bits, features, levels, classes;
  std::uint32_t row_bytes = 0;   ///< dim / 8 must be a multiple (0 = no constraint)
  std::uint32_t bank_bytes = 0;  ///< dim / 8 must fit a bank (0 = no constraint)
  bool hardware = false;         ///< counter_bits/row/bank come from an accelerator (messages)
  /// counter_bits = COUNTER_BITS of the accelerator, rows of 4 * SIMD bytes, bank of 2^ADDR_WIDTH.
  static ModelExpectations for_hardware(const HardwareInfo& info);
};

/// @throws hdc::Error (ModelMismatch) listing every difference, e.g.
/// "counter_bits=8 but the accelerator has COUNTER_BITS=16".
void check_model(const Model& model, const ModelExpectations& expected);

/// Reader and writer of the .hdcm format 1.0 (plan D5): 64-byte header with two CRC-32 (zlib),
/// then lo, hi (float64), base vectors, level vectors, prototypes (u32 words), class counts (u32).
class ModelFile {
 public:
  static constexpr std::uint16_t kFormatMajor = 1;
  static constexpr std::uint16_t kFormatMinor = 0;
  /// @throws hdc::Error (InvalidArgument) for an inconsistent model.
  static std::vector<std::uint8_t> serialize(const Model& model);
  /// @throws hdc::Error (FileFormat) bad magic, other major version, inconsistent fields, truncated
  /// or trailing data; (ChecksumMismatch) header or payload CRC.
  static Model deserialize(Span<const std::uint8_t> bytes, const std::string& source);
  /// Writes atomically (temporary file in the same directory, then rename).
  /// @throws hdc::Error (InvalidArgument, SystemError).
  static void write(const std::string& path, const Model& model);
  /// @throws hdc::Error (SystemError) and the errors of deserialize().
  static Model read(const std::string& path);
};

}  // namespace hdc

#endif
