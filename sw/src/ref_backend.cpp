// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
#include <string>

#include "hdc/classifier.hpp"
#include "hdc/error.hpp"
#include "hdc/ops.hpp"

namespace hdc {

const Encoder& RefBackend::encoder() const {
  if (!encoder_) throw Error(Errc::InvalidArgument, "RefBackend: setup() was not called");
  return *encoder_;
}

void RefBackend::setup(const Encoder& encoder, std::uint32_t classes) {
  encoder_.emplace(encoder);
  counters_.assign(classes, CounterVector(encoder.config().dim, encoder.config().counter_bits));
  prototypes_.clear();
}

Hypervector RefBackend::encode(Span<const std::uint32_t> levels) {
  return encoder().encode(levels);
}

void RefBackend::accumulate(Span<const std::uint32_t> levels, std::uint32_t label) {
  if (label >= counters_.size()) {
    throw Error(Errc::OutOfRange, "RefBackend::accumulate: label " + std::to_string(label) +
                                      " outside [0, " + std::to_string(counters_.size()) + ")");
  }
  const Hypervector hv = encoder().encode(levels);
  CounterVector next = counters_[label];
  if (ref::bundle(next, hv)) {
    throw Error(Errc::CounterOverflow,
                "RefBackend::accumulate: a counter of class " + std::to_string(label) + " wrapped");
  }
  counters_[label] = std::move(next);
}

std::vector<Hypervector> RefBackend::finalize(Span<const std::uint32_t> counts) {
  if (counts.size() != counters_.size()) {
    throw Error(Errc::DimensionMismatch, "RefBackend::finalize: " + std::to_string(counts.size()) +
                                             " counts for " + std::to_string(counters_.size()) +
                                             " classes");
  }
  prototypes_.clear();
  for (std::size_t c = 0; c < counters_.size(); ++c)
    prototypes_.push_back(ref::clip(counters_[c], counts[c]));
  return prototypes_;
}

void RefBackend::set_prototypes(const std::vector<Hypervector>& prototypes) {
  if (prototypes.size() != counters_.size()) {
    throw Error(Errc::DimensionMismatch,
                "RefBackend::set_prototypes: " + std::to_string(prototypes.size()) +
                    " prototypes for " + std::to_string(counters_.size()) + " classes");
  }
  for (const Hypervector& h : prototypes) {
    if (h.dim() != encoder().config().dim)
      throw Error(Errc::DimensionMismatch, "RefBackend::set_prototypes: wrong dimension");
  }
  prototypes_ = prototypes;
}

Prediction RefBackend::predict(Span<const std::uint32_t> levels, bool with_distances) {
  if (prototypes_.empty())
    throw Error(Errc::InvalidArgument, "RefBackend::predict: no prototypes installed");
  Prediction p = predict_prototypes(prototypes_, encoder().encode(levels));
  if (!with_distances) p.distances.clear();
  return p;
}

}  // namespace hdc
