// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
/// @file
/// Single-pass HDC classifier (as hdcref.classifier) over an exchangeable Backend: RefBackend
/// computes in software with hdc::ref; AccelBackend (hardware) gives identical results.
#ifndef HDC_CLASSIFIER_HPP
#define HDC_CLASSIFIER_HPP

#include <cstddef>
#include <cstdint>
#include <functional>
#include <optional>
#include <string>
#include <vector>

#include "hdc/accelerator.hpp"
#include "hdc/dataset.hpp"
#include "hdc/encoder.hpp"
#include "hdc/hypervector.hpp"
#include "hdc/model_file.hpp"
#include "hdc/span.hpp"
#include "hdc/spm_layout.hpp"

namespace hdc {

/// Result of a prediction: the first class at minimum Hamming distance (SEARCH).
struct Prediction {
  std::uint32_t label = 0;
  std::uint32_t distance = 0;
  std::vector<std::uint32_t> distances;  ///< per class; filled only when requested
};

struct TrainResult {
  std::vector<Hypervector> prototypes;
  std::vector<std::uint32_t> counts;
};

/// hdcref.classifier.train: bundles every encoded sample into the counters of its class in sample
/// order, then clips class c with N = counts[c] (a class without samples gets the zero vector).
/// @throws hdc::Error (DimensionMismatch) sizes, (OutOfRange) a label >= classes,
/// (CounterOverflow) a class with 2^cb samples or more, (InvalidArgument) no samples.
TrainResult train_prototypes(const std::vector<Hypervector>& encoded,
                             Span<const std::uint32_t> labels, std::uint32_t classes,
                             std::uint32_t counter_bits);

/// hdcref.classifier.predict: SEARCH over the prototypes, with every distance.
Prediction predict_prototypes(const std::vector<Hypervector>& prototypes, const Hypervector& query);

/// Where encoding, training and prediction run. Backends give identical results.
class Backend {
 public:
  Backend() = default;
  Backend(const Backend&) = delete;
  Backend& operator=(const Backend&) = delete;
  Backend(Backend&&) = delete;
  Backend& operator=(Backend&&) = delete;
  virtual ~Backend() = default;
  /// "ref" or "accel".
  virtual std::string name() const = 0;
  /// Prepares the backend for `encoder` (copied) and `classes`; zeroes the class counters.
  virtual void setup(const Encoder& encoder, std::uint32_t classes) = 0;
  /// Encodes quantised levels (one per feature).
  virtual Hypervector encode(Span<const std::uint32_t> levels) = 0;
  /// Encodes and bundles into the counters of `label`.
  virtual void accumulate(Span<const std::uint32_t> levels, std::uint32_t label) = 0;
  virtual std::vector<CounterVector> class_counters() = 0;
  /// Clips class c with N = counts[c]; installs and returns the prototypes.
  virtual std::vector<Hypervector> finalize(Span<const std::uint32_t> counts) = 0;
  /// Installs prototypes (from a model file) for prediction.
  virtual void set_prototypes(const std::vector<Hypervector>& prototypes) = 0;
  virtual Prediction predict(Span<const std::uint32_t> levels, bool with_distances) = 0;
};

/// Software backend: the reference operations of hdc::ref.
class RefBackend final : public Backend {
 public:
  RefBackend() = default;
  std::string name() const override { return "ref"; }
  void setup(const Encoder& encoder, std::uint32_t classes) override;
  Hypervector encode(Span<const std::uint32_t> levels) override;
  void accumulate(Span<const std::uint32_t> levels, std::uint32_t label) override;
  std::vector<CounterVector> class_counters() override { return counters_; }
  std::vector<Hypervector> finalize(Span<const std::uint32_t> counts) override;
  void set_prototypes(const std::vector<Hypervector>& prototypes) override;
  Prediction predict(Span<const std::uint32_t> levels, bool with_distances) override;

 private:
  const Encoder& encoder() const;
  std::optional<Encoder> encoder_;
  std::vector<CounterVector> counters_;
  std::vector<Hypervector> prototypes_;
};

struct AccelBackendOptions {
  /// After every load of base, level and prototype vectors, store them back and compare.
  bool verify_loads = false;
};

/// Hardware backend: every operation runs on the accelerator, with the instruction sequences of
/// plan D8 on a ModelSpmLayout. Results are identical to RefBackend (tests on hdc::sim, selftest
/// and --compare-backends on the board). The accelerator must outlive the backend.
class AccelBackend final : public Backend {
 public:
  explicit AccelBackend(Accelerator& accelerator, AccelBackendOptions options = {});
  std::string name() const override { return "accel"; }
  /// Plans the scratchpad (training layout; if it does not fit, an inference-only layout without
  /// class counters) before any bus access, then loads base, level and zero vectors.
  /// @throws hdc::Error (ModelMismatch) counter_bits differs from the hardware's COUNTER_BITS,
  /// (LayoutDoesNotFit) the problem does not fit even for inference, (InvalidArgument) the
  /// dimension is not a whole number of rows, and the errors of Accelerator.
  void setup(const Encoder& encoder, std::uint32_t classes) override;
  Hypervector encode(Span<const std::uint32_t> levels) override;
  /// @throws hdc::Error (Unsupported) with an inference-only layout.
  void accumulate(Span<const std::uint32_t> levels, std::uint32_t label) override;
  std::vector<CounterVector> class_counters() override;
  std::vector<Hypervector> finalize(Span<const std::uint32_t> counts) override;
  void set_prototypes(const std::vector<Hypervector>& prototypes) override;
  Prediction predict(Span<const std::uint32_t> levels, bool with_distances) override;
  /// The plan; valid after setup(). @throws hdc::Error (InvalidArgument) before setup().
  const ModelSpmLayout& layout() const;
  /// True if setup() found room for the class counters (training possible).
  bool can_train() const noexcept { return layout_ && layout_->shape().training; }

 private:
  void check_ready(const char* what) const;
  void encode_to_query(Span<const std::uint32_t> levels);
  void load_array(const SpmArray& array, const std::vector<std::uint32_t>& words);
  std::vector<std::uint32_t> store_array(const SpmArray& array);

  Accelerator* acc_;
  AccelBackendOptions options_;
  std::optional<Encoder> encoder_;
  std::optional<ModelSpmLayout> layout_;
  std::uint32_t classes_ = 0;
  std::uint64_t generation_ = 0;
  bool have_prototypes_ = false;
};

/// Accuracy and confusion matrix of an evaluation.
struct Evaluation {
  std::size_t samples = 0, correct = 0;
  std::uint32_t classes = 0;
  std::vector<std::size_t> confusion;  ///< classes x classes, row = true class
  double accuracy() const noexcept {
    return samples == 0 ? 0.0 : static_cast<double>(correct) / static_cast<double>(samples);
  }
  /// @throws hdc::Error (OutOfRange).
  std::size_t at(std::uint32_t truth, std::uint32_t predicted) const;
};

/// Single-pass classifier. The backend must outlive the classifier.
class Classifier {
 public:
  /// Calls backend.setup(). @throws hdc::Error (InvalidArgument) if classes is 0 or > 65536.
  Classifier(Encoder encoder, std::uint32_t classes, Backend& backend);
  /// Classifier ready to predict with the model's encoder and prototypes.
  static Classifier from_model(const Model& model, Backend& backend);

  /// One pass over `data`, then finalize(). @throws hdc::Error (DimensionMismatch) if the dataset
  /// has another number of features or classes, and the errors of add_sample().
  void train(const Dataset& data);
  /// Validates everything first (label, size, class count < 2^CB, values), so a rejected sample
  /// leaves the counters untouched. @throws hdc::Error (OutOfRange, DimensionMismatch,
  /// CounterOverflow, InvalidArgument if already finalized).
  void add_sample(Span<const double> features, std::uint32_t label);
  /// Clips the class counters into the prototypes. @throws hdc::Error (InvalidArgument) if already
  /// finalized (also after from_model()).
  void finalize();
  bool finalized() const noexcept { return finalized_; }
  /// @throws hdc::Error (InvalidArgument) before finalize().
  Prediction predict(Span<const double> features, bool with_distances = false);
  Evaluation evaluate(const Dataset& data, bool with_distances = false,
                      const std::function<void(std::size_t, const Prediction&)>& on_sample = {});
  /// @throws hdc::Error (InvalidArgument) before finalize().
  Model to_model(std::uint32_t trained_simd = 0) const;

  const Encoder& encoder() const noexcept { return encoder_; }
  std::uint32_t classes() const noexcept { return classes_; }
  const std::vector<std::uint32_t>& class_counts() const noexcept { return counts_; }
  const std::vector<Hypervector>& prototypes() const noexcept { return prototypes_; }

 private:
  Encoder encoder_;
  std::uint32_t classes_;
  Backend* backend_;
  std::vector<std::uint32_t> counts_;
  std::vector<Hypervector> prototypes_;
  bool finalized_ = false;
};

}  // namespace hdc

#endif
