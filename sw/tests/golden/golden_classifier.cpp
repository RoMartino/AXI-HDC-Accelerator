// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
//
// Golden handlers of plan task 6.4.5: train and predict (hdcref.classifier).
#include <cstdint>
#include <string>
#include <vector>

#include "golden/golden.hpp"
#include "hdc/classifier.hpp"

namespace hdc::testing {

namespace {

std::vector<std::uint32_t> flatten(const std::vector<Hypervector>& hvs) {
  std::vector<std::uint32_t> out;
  for (const Hypervector& h : hvs) out.insert(out.end(), h.words().begin(), h.words().end());
  return out;
}

std::string plain_train(const HdcvecFile& f, const HdcvecCase& c) {
  const std::vector<std::uint32_t>& labels = words_of(c, c.in, "labels");
  const auto encoded = hvs_of(words_of(c, c.in, "encoded"), f.config.d, labels.size());
  const auto classes = static_cast<std::uint32_t>(c.params.at("classes"));
  const TrainResult r = train_prototypes(encoded, labels, classes, f.config.cb);
  return compare_words("prototypes", flatten(r.prototypes), words_of(c, c.out, "prototypes")) +
         compare_words("counts", r.counts, words_of(c, c.out, "counts"));
}

std::string plain_predict(const HdcvecFile& f, const HdcvecCase& c) {
  const auto classes = static_cast<std::uint32_t>(c.params.at("classes"));
  const auto protos = hvs_of(words_of(c, c.in, "prototypes"), f.config.d, classes);
  const Prediction p =
      predict_prototypes(protos, Hypervector::from_words(f.config.d, words_of(c, c.in, "query")));
  return compare_int("class", p.label, c.out_int.at("class")) +
         compare_words("distances", p.distances, words_of(c, c.out, "distances"));
}

const bool kRegistered = register_golden("train", {plain_train, nullptr}) &&
                         register_golden("predict", {plain_predict, nullptr});

}  // namespace

}  // namespace hdc::testing
