// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
//
// AccelBackend: the encoder and the classifier on the accelerator (plan D8). Every instruction
// goes through Accelerator, hence through isa::check and the STATUS protocol.
#include <algorithm>
#include <optional>
#include <string>
#include <vector>

#include "hdc/classifier.hpp"
#include "hdc/error.hpp"

namespace hdc {

AccelBackend::AccelBackend(Accelerator& accelerator, AccelBackendOptions options)
    : acc_(&accelerator), options_(options) {}

const ModelSpmLayout& AccelBackend::layout() const {
  if (!layout_) throw Error(Errc::InvalidArgument, "AccelBackend: setup() was not called");
  return *layout_;
}

void AccelBackend::check_ready(const char* what) const {
  if (!encoder_ || !layout_) {
    throw Error(Errc::InvalidArgument,
                std::string("AccelBackend::") + what + ": setup() was not called");
  }
  if (acc_->generation() != generation_) {
    throw Error(Errc::InvalidArgument,
                std::string("AccelBackend::") + what +
                    ": the accelerator was reset (scratchpad contents lost); call setup() again");
  }
}

void AccelBackend::load_array(const SpmArray& array, const std::vector<std::uint32_t>& words) {
  const std::size_t per = array.element_bytes / 4u;
  for (const SpmSegment& s : array.segments) {
    const Span<const std::uint32_t> part =
        Span<const std::uint32_t>(words).subspan(s.first * per, s.count * per);
    acc_->load(s.base, part);
    if (options_.verify_loads) {
      std::vector<std::uint32_t> back(part.size());
      acc_->store(s.base, back);
      if (!std::equal(back.begin(), back.end(), part.begin())) {
        throw Error(Errc::DmaError, "AccelBackend: " + array.name + " elements [" +
                                        std::to_string(s.first) + ", " +
                                        std::to_string(s.first + s.count) +
                                        ") read back differ from what was loaded");
      }
    }
  }
}

std::vector<std::uint32_t> AccelBackend::store_array(const SpmArray& array) {
  const std::size_t per = array.element_bytes / 4u;
  std::vector<std::uint32_t> words(per * array.count);
  for (const SpmSegment& s : array.segments)
    acc_->store(s.base, Span<std::uint32_t>(words).subspan(s.first * per, s.count * per));
  return words;
}

namespace {

std::vector<std::uint32_t> concat(const std::vector<Hypervector>& hvs) {
  std::vector<std::uint32_t> out;
  for (const Hypervector& h : hvs) out.insert(out.end(), h.words().begin(), h.words().end());
  return out;
}

}  // namespace

void AccelBackend::setup(const Encoder& encoder, std::uint32_t classes) {
  const EncoderConfig& c = encoder.config();
  const HardwareInfo& hw = acc_->info();
  if (c.counter_bits != hw.counter_bits) {
    throw Error(Errc::ModelMismatch,
                "AccelBackend: counter_bits=" + std::to_string(c.counter_bits) +
                    " but the accelerator has COUNTER_BITS=" + std::to_string(hw.counter_bits));
  }
  // Plan first: a problem that does not fit fails before any bus access (Review Focus 4).
  const SpmGeometry geometry = SpmGeometry::from(hw);
  ModelShape shape{c.dim, c.counter_bits, c.features, c.levels, classes, true};
  std::optional<ModelSpmLayout> plan;
  try {
    plan = ModelSpmLayout::plan(geometry, shape);
  } catch (const Error& e) {
    if (e.code() != Errc::LayoutDoesNotFit) throw;
    shape.training = false;  // prediction only: no class counters
    try {
      plan = ModelSpmLayout::plan(geometry, shape);
    } catch (const Error& e2) {
      if (e2.code() != Errc::LayoutDoesNotFit) throw;
      throw Error(Errc::LayoutDoesNotFit,
                  std::string(e.what()) + " (an inference-only layout does not fit either)");
    }
  }
  encoder_.reset();
  layout_.reset();
  have_prototypes_ = false;
  acc_->set_dimension(c.dim);
  load_array(plan->base_vectors(), concat(encoder.base_vectors()));
  load_array(plan->level_vectors(), concat(encoder.level_vectors()));
  const std::size_t cv_words = static_cast<std::size_t>(c.dim) * c.counter_bits / 32u;
  load_array(plan->zero_counters(), std::vector<std::uint32_t>(cv_words, 0u));
  if (shape.training) {
    load_array(plan->class_counters(), std::vector<std::uint32_t>(cv_words * classes, 0u));
  }
  encoder_.emplace(encoder);
  layout_ = std::move(plan);
  classes_ = classes;
  generation_ = acc_->generation();
}

void AccelBackend::encode_to_query(Span<const std::uint32_t> levels) {
  const EncoderConfig& c = encoder_->config();
  if (levels.size() != c.features) {
    throw Error(Errc::DimensionMismatch, "AccelBackend::encode: " + std::to_string(levels.size()) +
                                             " levels for " + std::to_string(c.features) +
                                             " features");
  }
  for (std::size_t f = 0; f < levels.size(); ++f) {
    if (levels[f] >= c.levels) {
      throw Error(Errc::OutOfRange, "AccelBackend::encode: level " + std::to_string(levels[f]) +
                                        " of feature " + std::to_string(f) + " outside [0, " +
                                        std::to_string(c.levels) + ")");
    }
  }
  const ModelSpmLayout& l = *layout_;
  const SpmAddr tmp = l.bind_tmp().element(0);
  const SpmAddr acc = l.accumulator().element(0);
  // hdcref.encoder.encode: acc = 0; acc = bundle(acc, bind(BV[f], LV[q_f])) for f in order.
  for (std::uint32_t f = 0; f < c.features; ++f) {
    acc_->bind(tmp, l.base_vectors().element(f), l.level_vectors().element(levels[f]));
    const SpmAddr from = f == 0 ? l.zero_counters().element(0) : acc;
    if (acc_->bundle(acc, from, tmp)) {
      throw Error(Errc::CounterOverflow,
                  "AccelBackend::encode: STATUS.overflow after feature " + std::to_string(f));
    }
  }
  acc_->clip(l.query().element(0), acc, c.features);
}

Hypervector AccelBackend::encode(Span<const std::uint32_t> levels) {
  check_ready("encode");
  encode_to_query(levels);
  std::vector<std::uint32_t> words(encoder_->config().dim / 32u);
  acc_->store(layout_->query().element(0), words);
  return Hypervector::from_words(encoder_->config().dim, std::move(words));
}

void AccelBackend::accumulate(Span<const std::uint32_t> levels, std::uint32_t label) {
  check_ready("accumulate");
  if (!layout_->shape().training) {
    throw Error(Errc::Unsupported,
                "AccelBackend::accumulate: the class counters do not fit next to the model in the "
                "scratchpad (inference-only layout)");
  }
  if (label >= classes_) {
    throw Error(Errc::OutOfRange, "AccelBackend::accumulate: label " + std::to_string(label) +
                                      " outside [0, " + std::to_string(classes_) + ")");
  }
  encode_to_query(levels);
  const SpmAddr counters = layout_->class_counters().element(label);
  if (acc_->bundle(counters, counters, layout_->query().element(0))) {
    throw Error(Errc::CounterOverflow, "AccelBackend::accumulate: a counter of class " +
                                           std::to_string(label) + " wrapped");
  }
}

std::vector<CounterVector> AccelBackend::class_counters() {
  check_ready("class_counters");
  const EncoderConfig& c = encoder_->config();
  std::vector<CounterVector> out;
  if (!layout_->shape().training) {
    out.assign(classes_, CounterVector(c.dim, c.counter_bits));
    return out;
  }
  const std::vector<std::uint32_t> words = store_array(layout_->class_counters());
  const std::size_t per = static_cast<std::size_t>(c.dim) * c.counter_bits / 32u;
  for (std::uint32_t k = 0; k < classes_; ++k) {
    out.push_back(CounterVector::from_words(
        c.dim, c.counter_bits,
        std::vector<std::uint32_t>(words.begin() + static_cast<std::ptrdiff_t>(k * per),
                                   words.begin() + static_cast<std::ptrdiff_t>((k + 1) * per))));
  }
  return out;
}

std::vector<Hypervector> AccelBackend::finalize(Span<const std::uint32_t> counts) {
  check_ready("finalize");
  if (counts.size() != classes_) {
    throw Error(Errc::DimensionMismatch,
                "AccelBackend::finalize: " + std::to_string(counts.size()) + " counts for " +
                    std::to_string(classes_) + " classes");
  }
  if (!layout_->shape().training) {
    throw Error(Errc::Unsupported, "AccelBackend::finalize: inference-only layout");
  }
  for (std::uint32_t k = 0; k < classes_; ++k) {
    acc_->clip(layout_->prototypes().element(k), layout_->class_counters().element(k), counts[k]);
  }
  have_prototypes_ = true;
  const std::uint32_t dim = encoder_->config().dim;
  const std::vector<std::uint32_t> words = store_array(layout_->prototypes());
  std::vector<Hypervector> out;
  const std::size_t per = dim / 32u;
  for (std::uint32_t k = 0; k < classes_; ++k) {
    out.push_back(Hypervector::from_words(
        dim,
        std::vector<std::uint32_t>(words.begin() + static_cast<std::ptrdiff_t>(k * per),
                                   words.begin() + static_cast<std::ptrdiff_t>((k + 1) * per))));
  }
  return out;
}

void AccelBackend::set_prototypes(const std::vector<Hypervector>& prototypes) {
  check_ready("set_prototypes");
  if (prototypes.size() != classes_) {
    throw Error(Errc::DimensionMismatch,
                "AccelBackend::set_prototypes: " + std::to_string(prototypes.size()) +
                    " prototypes for " + std::to_string(classes_) + " classes");
  }
  for (const Hypervector& h : prototypes) {
    if (h.dim() != encoder_->config().dim)
      throw Error(Errc::DimensionMismatch, "AccelBackend::set_prototypes: wrong dimension");
  }
  load_array(layout_->prototypes(), concat(prototypes));
  have_prototypes_ = true;
}

Prediction AccelBackend::predict(Span<const std::uint32_t> levels, bool with_distances) {
  check_ready("predict");
  if (!have_prototypes_)
    throw Error(Errc::InvalidArgument, "AccelBackend::predict: no prototypes installed");
  encode_to_query(levels);
  const ModelSpmLayout& l = *layout_;
  const SpmAddr query = l.query().element(0);
  // SEARCH writes its index to a separate row: the query is never overwritten (audit C3).
  const SearchResult s =
      acc_->search(l.search_result().element(0), query, l.prototypes().element(0), classes_);
  Prediction p;
  p.label = s.index;
  p.distance = s.distance;
  if (with_distances) {
    for (std::uint32_t k = 0; k < classes_; ++k)
      acc_->similarity(l.distances().element(k), query, l.prototypes().element(k));
    const std::vector<std::uint32_t> rows = store_array(l.distances());
    const std::size_t per = l.distances().element_bytes / 4u;
    for (std::uint32_t k = 0; k < classes_; ++k) p.distances.push_back(rows[k * per]);
  }
  return p;
}

}  // namespace hdc
