// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
#include <doctest/doctest.h>

#include <cstdint>
#include <numeric>
#include <string>
#include <vector>

#include "hdc/classifier.hpp"
#include "hdc/dataset.hpp"
#include "hdc/model_file.hpp"
#include "support/fixtures.hpp"

using hdc::Classifier;
using hdc::Dataset;
using hdc::Encoder;
using hdc::EncoderConfig;
using hdc::Errc;
using hdc::Hypervector;
using hdc::Quantizer;
using hdc::RefBackend;
using hdc::testing::capture_error;
using hdc::testing::contains;

namespace {

// D = 32, one feature, two levels: encode(q) = BV xor LV[q].
Encoder hand_encoder() {
  const EncoderConfig cfg{32, 16, 1, 2, 0};
  return Encoder(
      cfg, Quantizer::unit(2, 1), {Hypervector::from_words(32, {0x0000FFFFu})},
      {Hypervector::from_words(32, {0x00000000u}), Hypervector::from_words(32, {0x0F0F0F0Fu})});
}

Dataset tiny(const char* name) {
  return Dataset::load(std::string(HDC_TEST_DATA_DIR) + "/" + name);
}

}  // namespace

TEST_SUITE("classifier") {
  TEST_CASE("classifier_hand_problem") {
    RefBackend backend;
    CHECK(backend.name() == "ref");
    Classifier c(hand_encoder(), 2, backend);
    c.add_sample(std::vector<double>{0.0}, 0);  // encoded 0x0000FFFF
    c.add_sample(std::vector<double>{0.9}, 0);  // encoded 0x0F0FF0F0
    c.add_sample(std::vector<double>{0.9}, 1);
    const auto counters = backend.class_counters();
    REQUIRE(counters.size() == 2);
    CHECK(counters[0].counter(0) == 1u);   // bit 0: set in 0x0000FFFF only
    CHECK(counters[0].counter(4) == 2u);   // bit 4: set in both
    CHECK(counters[0].counter(24) == 1u);  // bit 24: set in 0x0F0FF0F0 only
    CHECK(counters[0].counter(31) == 0u);
    CHECK(counters[1].counter(4) == 1u);
    CHECK_FALSE(c.finalized());
    c.finalize();
    CHECK(c.finalized());
    CHECK(c.class_counts() == std::vector<std::uint32_t>{2, 1});
    CHECK(c.prototypes()[0] == Hypervector::from_words(32, {0x0000F0F0u}));
    CHECK(c.prototypes()[1] == Hypervector::from_words(32, {0x0F0FF0F0u}));
    const hdc::Prediction p = c.predict(std::vector<double>{0.0}, true);
    CHECK(p.label == 0u);
    CHECK(p.distance == 8u);
    CHECK(p.distances == std::vector<std::uint32_t>{8, 16});
    CHECK(c.predict(std::vector<double>{0.0}).distances.empty());
  }

  TEST_CASE("classifier_rejects_label_out_of_range_before_update") {
    RefBackend backend;
    Classifier c(hand_encoder(), 2, backend);
    c.add_sample(std::vector<double>{0.0}, 1);
    const auto before = backend.class_counters();
    CHECK(capture_error([&] { c.add_sample(std::vector<double>{0.0}, 2); }).code() ==
          Errc::OutOfRange);
    CHECK(backend.class_counters() == before);
    CHECK(c.class_counts() == std::vector<std::uint32_t>{0, 1});
  }

  TEST_CASE("classifier_rejects_wrong_feature_count") {
    RefBackend backend;
    Classifier c(hand_encoder(), 3, backend);
    CHECK(capture_error([&] { c.add_sample(std::vector<double>{0.0, 0.5}, 0); }).code() ==
          Errc::DimensionMismatch);
    const auto e = capture_error([&] { c.train(tiny("tiny_train.csv")); });  // 4 features
    CHECK(e.code() == Errc::DimensionMismatch);
    CHECK(contains(e.what(), "4 features"));
  }

  TEST_CASE("classifier_rejects_class_count_reaching_2_pow_cb") {
    RefBackend backend;
    const EncoderConfig cfg{64, 4, 1, 2, 3};
    Classifier c(Encoder::generate(cfg, Quantizer::unit(2, 1)), 2, backend);
    for (int i = 0; i < 15; ++i) c.add_sample(std::vector<double>{0.3}, 1);
    const auto before = backend.class_counters();
    const auto e = capture_error([&] { c.add_sample(std::vector<double>{0.3}, 1); });
    CHECK(e.code() == Errc::CounterOverflow);
    CHECK(contains(e.what(), "COUNTER_BITS=4"));
    CHECK(backend.class_counters() == before);
    CHECK(c.class_counts()[1] == 15u);
  }

  TEST_CASE("classifier_empty_class_gives_zero_prototype") {
    RefBackend backend;
    Classifier c(hand_encoder(), 3, backend);
    c.add_sample(std::vector<double>{0.0}, 0);
    c.finalize();
    CHECK(c.prototypes()[2] == Hypervector(32));
    CHECK(c.class_counts()[2] == 0u);
  }

  TEST_CASE("classifier_predict_before_finalize_throws") {
    RefBackend backend;
    Classifier c(hand_encoder(), 2, backend);
    CHECK(capture_error([&] { (void)c.predict(std::vector<double>{0.0}); }).code() ==
          Errc::InvalidArgument);
    CHECK(capture_error([&] { (void)c.to_model(); }).code() == Errc::InvalidArgument);
    c.add_sample(std::vector<double>{0.0}, 0);
    c.finalize();
    CHECK(capture_error([&] { c.add_sample(std::vector<double>{0.0}, 0); }).code() ==
          Errc::InvalidArgument);
    CHECK(capture_error([&] { Classifier bad(hand_encoder(), 0, backend); }).code() ==
          Errc::InvalidArgument);
  }

  TEST_CASE("classifier_model_round_trip") {
    RefBackend b1, b2;
    const Dataset train = tiny("tiny_train.csv");
    Classifier c(Encoder::generate(EncoderConfig{1024, 16, 4, 10, 1}, Quantizer::unit(10, 4)), 3,
                 b1);
    c.train(train);
    const hdc::Model m = c.to_model(16);
    CHECK(m.trained_simd == 16u);
    CHECK(m.class_counts == c.class_counts());
    const hdc::Model back = hdc::ModelFile::deserialize(hdc::ModelFile::serialize(m), "mem");
    Classifier d = Classifier::from_model(back, b2);
    CHECK(d.finalized());
    CHECK(d.prototypes() == c.prototypes());
    const Dataset test = tiny("tiny_test.csv");
    for (std::size_t i = 0; i < test.size(); ++i) {
      const auto p = c.predict(test.sample(i), true);
      const auto q = d.predict(test.sample(i), true);
      CHECK(p.label == q.label);
      CHECK(p.distances == q.distances);
    }
  }

  TEST_CASE("classifier_finalize_twice_is_rejected") {
    RefBackend b1, b2;
    Classifier c(Encoder::generate(EncoderConfig{1024, 16, 4, 10, 1}, Quantizer::unit(10, 4)), 3,
                 b1);
    c.train(tiny("tiny_train.csv"));
    const auto protos = c.prototypes();
    CHECK(capture_error([&] { c.finalize(); }).code() == Errc::InvalidArgument);
    CHECK(c.prototypes() == protos);
    Classifier d = Classifier::from_model(c.to_model(), b2);
    CHECK(capture_error([&] { d.finalize(); }).code() == Errc::InvalidArgument);
    const hdc::Evaluation ev = d.evaluate(tiny("tiny_test.csv"));
    CHECK(ev.accuracy() > 0.8);  // the loaded prototypes are intact
  }

  TEST_CASE("evaluate_rejects_a_label_outside_the_classes") {
    // a backend that misbehaves: evaluate must not index the confusion matrix with its label
    struct BadBackend final : hdc::Backend {
      RefBackend inner;
      std::string name() const override { return "bad"; }
      void setup(const Encoder& e, std::uint32_t k) override { inner.setup(e, k); }
      Hypervector encode(hdc::Span<const std::uint32_t> l) override { return inner.encode(l); }
      void accumulate(hdc::Span<const std::uint32_t> l, std::uint32_t y) override {
        inner.accumulate(l, y);
      }
      std::vector<hdc::CounterVector> class_counters() override { return inner.class_counters(); }
      std::vector<Hypervector> finalize(hdc::Span<const std::uint32_t> n) override {
        return inner.finalize(n);
      }
      void set_prototypes(const std::vector<Hypervector>& p) override { inner.set_prototypes(p); }
      hdc::Prediction predict(hdc::Span<const std::uint32_t> l, bool d) override {
        hdc::Prediction p = inner.predict(l, d);
        p.label = 7;
        return p;
      }
    } backend;
    Classifier c(Encoder::generate(EncoderConfig{1024, 16, 4, 10, 1}, Quantizer::unit(10, 4)), 3,
                 backend);
    c.train(tiny("tiny_train.csv"));
    CHECK(capture_error([&] { (void)c.evaluate(tiny("tiny_test.csv")); }).code() == Errc::Internal);
  }

  TEST_CASE("classifier_learns_synthetic_clusters") {
    const Dataset train = hdc::testing::make_clustered(8, 4, 20, 3);
    const Dataset test = hdc::testing::make_clustered(8, 4, 10, 4);
    CHECK(train.size() == 80u);
    CHECK(train.class_histogram() == std::vector<std::size_t>{20, 20, 20, 20});
    RefBackend backend;
    Classifier c(Encoder::generate(EncoderConfig{1024, 16, 8, 10, 2}, Quantizer::unit(10, 8)), 4,
                 backend);
    c.train(train);
    INFO("synthetic cluster accuracy (sanity check only): ", c.evaluate(test).accuracy());
    CHECK(c.evaluate(test).accuracy() > 0.9);
  }

  TEST_CASE("evaluation_confusion_matrix") {
    RefBackend backend;
    Classifier c(Encoder::generate(EncoderConfig{1024, 16, 4, 10, 1}, Quantizer::unit(10, 4)), 3,
                 backend);
    c.train(tiny("tiny_train.csv"));
    std::size_t seen = 0;
    const hdc::Evaluation ev =
        c.evaluate(tiny("tiny_test.csv"), true, [&](std::size_t, const hdc::Prediction& p) {
          ++seen;
          CHECK(p.distances.size() == 3);
        });
    CHECK(seen == 15u);
    CHECK(ev.samples == 15u);
    CHECK(ev.classes == 3u);
    CHECK(std::accumulate(ev.confusion.begin(), ev.confusion.end(), std::size_t{0}) == 15u);
    CHECK(ev.at(0, 0) + ev.at(1, 1) + ev.at(2, 2) == ev.correct);
    CHECK(ev.accuracy() == doctest::Approx(static_cast<double>(ev.correct) / 15.0));
    CHECK(capture_error([&] { (void)ev.at(3, 0); }).code() == Errc::OutOfRange);
  }

  TEST_CASE("predict_prototypes_tie_returns_first") {
    const Hypervector q = Hypervector::from_words(32, {0x0u});
    const std::vector<Hypervector> protos{Hypervector::from_words(32, {0xFu}),
                                          Hypervector::from_words(32, {0x3u}),
                                          Hypervector::from_words(32, {0xC0u})};
    const hdc::Prediction p = hdc::predict_prototypes(protos, q);
    CHECK(p.label == 1u);
    CHECK(p.distance == 2u);
    CHECK(p.distances == std::vector<std::uint32_t>{4, 2, 2});
  }

  TEST_CASE("train_prototypes_validates") {
    const std::vector<Hypervector> enc{Hypervector(32), Hypervector(32)};
    const std::vector<std::uint32_t> labels{0, 3};
    CHECK(capture_error([&] { (void)hdc::train_prototypes(enc, labels, 3, 16); }).code() ==
          Errc::OutOfRange);
    const std::vector<std::uint32_t> one{0};
    CHECK(capture_error([&] { (void)hdc::train_prototypes(enc, one, 3, 16); }).code() ==
          Errc::DimensionMismatch);
  }

  TEST_CASE("classifier_trains_tiny_fixture") {
    RefBackend backend;
    Classifier c(Encoder::generate(EncoderConfig{1024, 16, 4, 10, 1}, Quantizer::unit(10, 4)), 3,
                 backend);
    c.train(tiny("tiny_train.csv"));
    const hdc::Evaluation ev = c.evaluate(tiny("tiny_test.csv"));
    INFO("tiny fixture accuracy (sanity check only): ", ev.accuracy());
    CHECK(ev.accuracy() > 0.8);
  }
}
