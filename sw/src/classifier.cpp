// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
#include "hdc/classifier.hpp"

#include <string>
#include <utility>

#include "hdc/error.hpp"
#include "hdc/ops.hpp"

namespace hdc {

namespace {

std::uint64_t max_count(std::uint32_t cb) { return cb >= 32 ? 0xFFFFFFFFull : (1ull << cb) - 1; }

}  // namespace

TrainResult train_prototypes(const std::vector<Hypervector>& encoded,
                             Span<const std::uint32_t> labels, std::uint32_t classes,
                             std::uint32_t counter_bits) {
  if (encoded.size() != labels.size()) {
    throw Error(Errc::DimensionMismatch, "train_prototypes: " + std::to_string(encoded.size()) +
                                             " samples but " + std::to_string(labels.size()) +
                                             " labels");
  }
  if (encoded.empty() || classes == 0)
    throw Error(Errc::InvalidArgument, "train_prototypes: no samples or no classes");
  TrainResult r;
  r.counts.assign(classes, 0);
  for (std::size_t s = 0; s < labels.size(); ++s) {
    if (labels[s] >= classes) {
      throw Error(Errc::OutOfRange, "train_prototypes: label " + std::to_string(labels[s]) +
                                        " of sample " + std::to_string(s) + " outside [0, " +
                                        std::to_string(classes) + ")");
    }
    ++r.counts[labels[s]];
  }
  for (std::uint32_t c = 0; c < classes; ++c) {
    if (r.counts[c] > max_count(counter_bits)) {
      throw Error(Errc::CounterOverflow,
                  "train_prototypes: class " + std::to_string(c) + " has " +
                      std::to_string(r.counts[c]) + " samples, more than a " +
                      std::to_string(counter_bits) + "-bit CLIP operand holds");
    }
  }
  const std::uint32_t dim = encoded[0].dim();
  std::vector<CounterVector> counters(classes, CounterVector(dim, counter_bits));
  for (std::size_t s = 0; s < encoded.size(); ++s) ref::bundle(counters[labels[s]], encoded[s]);
  for (std::uint32_t c = 0; c < classes; ++c)
    r.prototypes.push_back(ref::clip(counters[c], r.counts[c]));
  return r;
}

Prediction predict_prototypes(const std::vector<Hypervector>& prototypes,
                              const Hypervector& query) {
  const SearchResult s = ref::search(query, prototypes);
  Prediction p;
  p.label = s.index;
  p.distance = s.distance;
  for (const Hypervector& h : prototypes) p.distances.push_back(ref::hamming(query, h));
  return p;
}

std::size_t Evaluation::at(std::uint32_t truth, std::uint32_t predicted) const {
  if (truth >= classes || predicted >= classes) {
    throw Error(Errc::OutOfRange, "Evaluation::at: (" + std::to_string(truth) + ", " +
                                      std::to_string(predicted) + ") outside a " +
                                      std::to_string(classes) + "-class matrix");
  }
  return confusion[static_cast<std::size_t>(truth) * classes + predicted];
}

Classifier::Classifier(Encoder encoder, std::uint32_t classes, Backend& backend)
    : encoder_(std::move(encoder)), classes_(classes), backend_(&backend) {
  if (classes == 0 || classes > 65536) {
    throw Error(Errc::InvalidArgument,
                "Classifier: " + std::to_string(classes) + " classes (need 1 .. 65536)");
  }
  counts_.assign(classes, 0);
  backend_->setup(encoder_, classes_);
}

Classifier Classifier::from_model(const Model& model, Backend& backend) {
  Encoder enc(model.config, Quantizer(model.config.levels, model.quant_lo, model.quant_hi),
              model.base_vectors, model.level_vectors);
  if (model.class_counts.size() != model.prototypes.size()) {
    throw Error(Errc::DimensionMismatch,
                "Classifier::from_model: class counts and prototypes differ in number");
  }
  Classifier c(std::move(enc), model.classes(), backend);
  backend.set_prototypes(model.prototypes);
  c.prototypes_ = model.prototypes;
  c.counts_ = model.class_counts;
  c.finalized_ = true;
  return c;
}

void Classifier::train(const Dataset& data) {
  if (data.features() != encoder_.config().features || data.classes() != classes_) {
    throw Error(
        Errc::DimensionMismatch,
        "Classifier::train: dataset with " + std::to_string(data.features()) + " features and " +
            std::to_string(data.classes()) + " classes, the classifier expects " +
            std::to_string(encoder_.config().features) + " and " + std::to_string(classes_));
  }
  for (std::size_t i = 0; i < data.size(); ++i) add_sample(data.sample(i), data.label(i));
  finalize();
}

void Classifier::add_sample(Span<const double> features, std::uint32_t label) {
  if (finalized_)
    throw Error(Errc::InvalidArgument,
                "Classifier::add_sample: the classifier is already finalized");
  if (label >= classes_) {
    throw Error(Errc::OutOfRange, "Classifier::add_sample: label " + std::to_string(label) +
                                      " outside [0, " + std::to_string(classes_) + ")");
  }
  if (features.size() != encoder_.config().features) {
    throw Error(Errc::DimensionMismatch,
                "Classifier::add_sample: " + std::to_string(features.size()) + " values for " +
                    std::to_string(encoder_.config().features) + " features");
  }
  const std::uint32_t cb = encoder_.config().counter_bits;
  if (counts_[label] + 1ull > max_count(cb)) {
    throw Error(Errc::CounterOverflow, "Classifier::add_sample: class " + std::to_string(label) +
                                           " would have " + std::to_string(counts_[label] + 1ull) +
                                           " samples; COUNTER_BITS=" + std::to_string(cb) +
                                           " holds at most " + std::to_string(max_count(cb)));
  }
  const std::vector<std::uint32_t> levels = encoder_.quantizer()(features);
  backend_->accumulate(levels, label);
  ++counts_[label];
}

void Classifier::finalize() {
  if (finalized_) {
    throw Error(Errc::InvalidArgument,
                "Classifier::finalize: already finalized (a second finalize would clip the "
                "counters again; a "
                "classifier loaded from a model has none)");
  }
  prototypes_ = backend_->finalize(counts_);
  finalized_ = true;
}

Prediction Classifier::predict(Span<const double> features, bool with_distances) {
  if (!finalized_)
    throw Error(Errc::InvalidArgument, "Classifier::predict: call finalize() (or train()) first");
  return backend_->predict(encoder_.quantizer()(features), with_distances);
}

Evaluation Classifier::evaluate(
    const Dataset& data, bool with_distances,
    const std::function<void(std::size_t, const Prediction&)>& on_sample) {
  if (data.classes() != classes_ || data.features() != encoder_.config().features) {
    throw Error(Errc::DimensionMismatch,
                "Classifier::evaluate: dataset shape differs from the classifier");
  }
  Evaluation ev;
  ev.classes = classes_;
  ev.confusion.assign(static_cast<std::size_t>(classes_) * classes_, 0);
  for (std::size_t i = 0; i < data.size(); ++i) {
    const Prediction p = predict(data.sample(i), with_distances);
    if (p.label >= classes_) {
      throw Error(Errc::Internal, "Classifier::evaluate: backend " + backend_->name() +
                                      " predicted class " + std::to_string(p.label) + " of " +
                                      std::to_string(classes_));
    }
    ++ev.samples;
    ev.correct += p.label == data.label(i) ? 1u : 0u;
    ++ev.confusion[static_cast<std::size_t>(data.label(i)) * classes_ + p.label];
    if (on_sample) on_sample(i, p);
  }
  return ev;
}

Model Classifier::to_model(std::uint32_t trained_simd) const {
  if (!finalized_)
    throw Error(Errc::InvalidArgument, "Classifier::to_model: call finalize() (or train()) first");
  Model m;
  m.config = encoder_.config();
  m.quant_lo = encoder_.quantizer().lo();
  m.quant_hi = encoder_.quantizer().hi();
  m.base_vectors = encoder_.base_vectors();
  m.level_vectors = encoder_.level_vectors();
  m.prototypes = prototypes_;
  m.class_counts = counts_;
  m.trained_simd = trained_simd;
  return m;
}

}  // namespace hdc
