// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
/// @file
/// Labelled samples in the CSV format written by datasets/prepare.py (plan D6):
///
///     # features=<n> classes=<k>
///     <label>,<x0>,...,<x{n-1}>
///
/// Labels are 0-based integers in [0, k); features are decimal numbers in [0, 1] (min-max
/// normalised on the training split). CRLF and empty lines at the end are accepted; anything else
/// that deviates is rejected with file, line and field.
#ifndef HDC_DATASET_HPP
#define HDC_DATASET_HPP

#include <cstddef>
#include <cstdint>
#include <istream>
#include <string>
#include <vector>

#include "hdc/span.hpp"

namespace hdc {

class Dataset {
 public:
  /// Empty dataset. @throws hdc::Error (InvalidArgument) unless 1 <= features <= 1048576 and
  /// 1 <= classes <= 65536.
  Dataset(std::uint32_t features, std::uint32_t classes);
  /// @throws hdc::Error (SystemError) the file cannot be opened, (FileFormat) "<path>:<line>: ...".
  static Dataset load(const std::string& path);
  /// @throws hdc::Error (FileFormat) "<source>:<line>[: field <j>]: <reason>" (field 1 = label).
  static Dataset parse(std::istream& in, const std::string& source);

  /// @throws hdc::Error (OutOfRange) label >= classes(), (DimensionMismatch) wrong number of
  /// features, (InvalidArgument) a value that is not finite or outside [0, 1].
  void add(std::uint32_t label, Span<const double> features);

  std::uint32_t features() const noexcept { return features_; }
  std::uint32_t classes() const noexcept { return classes_; }
  std::size_t size() const noexcept { return labels_.size(); }
  bool empty() const noexcept { return labels_.empty(); }
  /// @throws hdc::Error (OutOfRange) if i >= size().
  Span<const double> sample(std::size_t i) const;
  std::uint32_t label(std::size_t i) const;
  /// Number of samples of every class.
  std::vector<std::size_t> class_histogram() const;

 private:
  std::uint32_t features_;
  std::uint32_t classes_;
  std::vector<double> values_;  ///< row-major, features() per sample
  std::vector<std::uint32_t> labels_;
};

}  // namespace hdc

#endif
