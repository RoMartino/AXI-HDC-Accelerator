// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
//
// AccelBackend == RefBackend on the simulator (task 6.4.6, plan D9): class counters, prototypes,
// labels, minimum distances and per-class distances identical on problems shaped like Iris,
// ISOLET and UCI HAR and on every simulated configuration; plus the Iris dataset end to end.
#include <doctest/doctest.h>

#include <algorithm>
#include <fstream>
#include <random>

#include "hdc/classifier.hpp"
#include "hdc/error.hpp"
#include "support/fixtures.hpp"
#include "support/layout_checker.hpp"
#include "support/sim_fixtures.hpp"

using hdc::AccelBackend;
using hdc::Encoder;
using hdc::EncoderConfig;
using hdc::Errc;
using hdc::Quantizer;
using hdc::RefBackend;
using hdc::sim::SimConfig;
using hdc::testing::capture_error;
using hdc::testing::contains;
using hdc::testing::make_sim_board;

namespace {

struct Sample {
  std::vector<std::uint32_t> levels;
  std::uint32_t label;
};

struct Problem {
  Encoder encoder;
  std::uint32_t classes;
  std::vector<Sample> train, test;
};

/// `train_counts[k]` training samples of class k (in an interleaved order), `test_per_class` test
/// samples of every class.
Problem make_problem_counts(std::uint32_t dim, std::uint32_t cb, std::uint32_t features,
                            std::uint32_t levels, const std::vector<std::uint32_t>& train_counts,
                            std::uint32_t test_per_class, std::uint64_t seed) {
  const auto classes = static_cast<std::uint32_t>(train_counts.size());
  Encoder enc = Encoder::generate(EncoderConfig{dim, cb, features, levels, seed},
                                  Quantizer::unit(levels, features));
  std::mt19937_64 rng(seed);
  // every class has a typical level per feature; samples move it by -1, 0 or +1
  std::vector<std::vector<std::uint32_t>> centre(classes, std::vector<std::uint32_t>(features));
  for (auto& c : centre)
    for (auto& v : c) v = static_cast<std::uint32_t>(rng() % levels);
  const auto sample = [&](std::uint32_t k) {
    Sample s{centre[k], k};
    for (auto& v : s.levels) {
      const int d = static_cast<int>(rng() % 3) - 1;
      v = static_cast<std::uint32_t>(
          std::min<int>(static_cast<int>(levels) - 1, std::max(0, static_cast<int>(v) + d)));
    }
    return s;
  };
  Problem p{std::move(enc), classes, {}, {}};
  const std::uint32_t most = *std::max_element(train_counts.begin(), train_counts.end());
  for (std::uint32_t i = 0; i < most; ++i)
    for (std::uint32_t k = 0; k < classes; ++k)
      if (i < train_counts[k]) p.train.push_back(sample(k));
  for (std::uint32_t i = 0; i < test_per_class; ++i)
    for (std::uint32_t k = 0; k < classes; ++k) p.test.push_back(sample(k));
  return p;
}

Problem make_problem(std::uint32_t dim, std::uint32_t cb, std::uint32_t features,
                     std::uint32_t levels, std::uint32_t classes, std::uint32_t train_per_class,
                     std::uint32_t test_per_class, std::uint64_t seed) {
  return make_problem_counts(dim, cb, features, levels,
                             std::vector<std::uint32_t>(classes, train_per_class), test_per_class,
                             seed);
}

struct Outcome {
  std::vector<hdc::CounterVector> counters;
  std::vector<hdc::Hypervector> prototypes, encoded;
  std::vector<hdc::Prediction> predictions;
};

Outcome run(hdc::Backend& be, const Problem& p) {
  Outcome o;
  be.setup(p.encoder, p.classes);
  std::vector<std::uint32_t> counts(p.classes, 0);
  for (const Sample& s : p.train) {
    be.accumulate(s.levels, s.label);
    ++counts[s.label];
  }
  o.counters = be.class_counters();
  o.prototypes = be.finalize(counts);
  for (std::size_t i = 0; i < p.test.size(); ++i) {
    o.predictions.push_back(be.predict(p.test[i].levels, true));
    if (i < 3) o.encoded.push_back(be.encode(p.test[i].levels));
  }
  return o;
}

void check_identical(const Outcome& ref, const Outcome& acc) {
  REQUIRE(ref.counters.size() == acc.counters.size());
  for (std::size_t k = 0; k < ref.counters.size(); ++k)
    CHECK_MESSAGE(ref.counters[k] == acc.counters[k], "class counters " << k);
  CHECK(ref.prototypes == acc.prototypes);
  CHECK(ref.encoded == acc.encoded);
  REQUIRE(ref.predictions.size() == acc.predictions.size());
  for (std::size_t i = 0; i < ref.predictions.size(); ++i) {
    CHECK(ref.predictions[i].label == acc.predictions[i].label);
    CHECK(ref.predictions[i].distance == acc.predictions[i].distance);
    CHECK(ref.predictions[i].distances == acc.predictions[i].distances);
  }
}

}  // namespace

TEST_SUITE("accel_backend") {
  TEST_CASE("accel_backend_matches_ref_iris_shape") {
    const Problem p = make_problem(1024, 16, 4, 10, 3, 20, 10, 1);
    auto b = make_sim_board();
    RefBackend ref;
    AccelBackend acc(b.acc);
    check_identical(run(ref, p), run(acc, p));
    CHECK(acc.can_train());
  }

  TEST_CASE("accel_backend_matches_ref_with_unbalanced_classes") {
    // Different counts per class (and an empty class): finalize must clip class k with its own
    // count, which balanced problems cannot tell apart (review: a surviving mutant).
    const Problem p = make_problem_counts(1024, 16, 6, 10, {1, 9, 0, 15, 4}, 2, 11);
    auto b = make_sim_board();
    RefBackend ref;
    AccelBackend acc(b.acc);
    const Outcome r = run(ref, p), a = run(acc, p);
    check_identical(r, a);
    CHECK(r.prototypes[2].popcount() == 0);  // the empty class gives the zero prototype
    // CB 4: a class with 15 samples is the largest count a 4-bit CLIP operand holds
    const Problem q = make_problem_counts(1024, 4, 7, 10, {15, 2, 7}, 2, 12);
    auto b4 = make_sim_board(SimConfig{16, 4, 4, 16});
    RefBackend ref4;
    AccelBackend acc4(b4.acc);
    check_identical(run(ref4, q), run(acc4, q));
  }

  TEST_CASE("accel_backend_matches_ref_isolet_shape") {
    const Problem p = make_problem(1024, 16, 617, 10, 26, 2, 1, 2);
    auto b = make_sim_board();
    b.sys->set_recording(false);
    RefBackend ref;
    AccelBackend acc(b.acc);
    check_identical(run(ref, p), run(acc, p));
    CHECK(acc.layout().base_vectors().segments.size() == 2);
  }

  TEST_CASE("accel_backend_matches_ref_ucihar_shape") {
    const Problem p = make_problem(1024, 16, 561, 10, 6, 2, 1, 3);
    auto b = make_sim_board();
    b.sys->set_recording(false);
    RefBackend ref;
    AccelBackend acc(b.acc);
    check_identical(run(ref, p), run(acc, p));
  }

  TEST_CASE("accel_backend_matches_ref_all_sim_configs") {
    for (std::uint32_t simd : {4u, 8u, 16u, 32u}) {
      for (std::uint32_t cb : {4u, 8u, 16u}) {
        const Problem p = make_problem(1024, cb, cb == 4 ? 15 : 20, 10, 3, 4, 2, simd * 100 + cb);
        auto b = make_sim_board(SimConfig{simd, 4, cb, 16});
        b.sys->set_recording(false);
        RefBackend ref;
        AccelBackend acc(b.acc);
        INFO("SIMD " << simd << " CB " << cb);
        check_identical(run(ref, p), run(acc, p));
      }
    }
  }

  TEST_CASE("accel_backend_never_aliases_sim_destination") {
    const Problem p = make_problem(1024, 16, 4, 10, 3, 4, 3, 4);
    auto b = make_sim_board();
    AccelBackend acc(b.acc);
    (void)run(acc, p);
    std::size_t sims = 0;
    for (const hdc::isa::Instruction& i : b.sim().history()) {
      if (i.instr != hdc::regmap::opcode::kSim && i.instr != hdc::regmap::opcode::kSearch) continue;
      ++sims;
      const std::uint32_t len_rs2 =
          i.instr == hdc::regmap::opcode::kSearch ? i.regs.hvclass * i.regs.hvsize : i.regs.hvsize;
      CHECK_FALSE((i.regs.rd >= i.regs.rs1 && i.regs.rd < i.regs.rs1 + i.regs.hvsize));
      CHECK_FALSE((i.regs.rd >= i.regs.rs2 && i.regs.rd < i.regs.rs2 + len_rs2));
    }
    CHECK(sims == 9u * 4u);  // 9 test samples: one SEARCH and three SIM each
  }

  TEST_CASE("accel_backend_instructions_pass_independent_check") {
    const Problem p = make_problem(1024, 16, 6, 10, 4, 3, 2, 5);
    auto b = make_sim_board();
    AccelBackend acc(b.acc);
    (void)run(acc, p);
    std::size_t checked = 0;
    for (const hdc::isa::Instruction& i : b.sim().history()) {
      if (i.instr == hdc::regmap::opcode::kMemld || i.instr == hdc::regmap::opcode::kMemstr)
        continue;
      const auto v = hdc::testing::check_instruction(i, acc.layout().layout(), 16);
      CHECK_MESSAGE(v.empty(), hdc::isa::to_string(*hdc::isa::decode_opcode(i.instr))
                                   << ": " << (v.empty() ? "" : v[0]));
      ++checked;
    }
    CHECK(checked > 100);
  }

  TEST_CASE("accel_backend_predict_returns_label_not_distance") {
    const Problem p = make_problem(1024, 16, 4, 10, 3, 10, 5, 6);
    auto b = make_sim_board();
    AccelBackend acc(b.acc);
    const Outcome o = run(acc, p);
    for (const hdc::Prediction& pr : o.predictions) {
      CHECK(pr.label < 3);
      CHECK(pr.distance > 3);
      CHECK(pr.distance == pr.distances[pr.label]);
    }
  }

  TEST_CASE("accel_backend_query_survives_distance_pass") {
    const Problem p = make_problem(1024, 16, 4, 10, 3, 10, 5, 7);
    auto b = make_sim_board();
    AccelBackend acc(b.acc);
    (void)run(acc, p);
    const hdc::Hypervector encoded = acc.encode(p.test[0].levels);
    (void)acc.predict(p.test[0].levels, true);
    std::vector<std::uint32_t> q(32);
    b.acc.store(acc.layout().query().element(0), q);
    CHECK(hdc::Hypervector::from_words(1024, q) == encoded);
  }

  TEST_CASE("accel_backend_setup_fails_before_bus_access_when_layout_does_not_fit") {
    auto b = make_sim_board();
    b.sys->clear_events();
    AccelBackend acc(b.acc);
    const Encoder enc =
        Encoder::generate(EncoderConfig{8192, 16, 617, 10, 1}, Quantizer::unit(10, 617));
    const auto e = capture_error([&] { acc.setup(enc, 26); });
    CHECK(e.code() == Errc::LayoutDoesNotFit);
    CHECK(contains(e.what(), "base_vectors"));
    CHECK(b.sys->events().empty());
  }

  TEST_CASE("accel_backend_rejects_other_counter_bits") {
    auto b = make_sim_board();
    AccelBackend acc(b.acc);
    const Encoder enc = Encoder::generate(EncoderConfig{1024, 8, 4, 10, 1}, Quantizer::unit(10, 4));
    const auto e = capture_error([&] { acc.setup(enc, 3); });
    CHECK(e.code() == Errc::ModelMismatch);
    CHECK(contains(e.what(), "counter_bits=8 but the accelerator has COUNTER_BITS=16"));
  }

  TEST_CASE("accel_backend_uses_inference_layout_when_counters_do_not_fit") {
    // D = 4096 (512 B), CB 16: a counter block is 8 KiB; 26 class counters (208 KiB) do not fit
    // next to 300 base vectors (150 KiB), the inference layout does.
    const Problem p = make_problem(4096, 16, 300, 10, 26, 1, 1, 8);
    auto b = make_sim_board();
    b.sys->set_recording(false);
    RefBackend ref;
    const Outcome r = run(ref, p);
    AccelBackend acc(b.acc);
    acc.setup(p.encoder, p.classes);
    CHECK_FALSE(acc.can_train());
    CHECK(capture_error([&] { acc.accumulate(p.train[0].levels, 0); }).code() == Errc::Unsupported);
    acc.set_prototypes(r.prototypes);
    for (std::size_t i = 0; i < p.test.size(); ++i) {
      const hdc::Prediction pr = acc.predict(p.test[i].levels, true);
      CHECK(pr.label == r.predictions[i].label);
      CHECK(pr.distances == r.predictions[i].distances);
    }
  }

  TEST_CASE("accel_backend_detects_reset") {
    const Problem p = make_problem(1024, 16, 4, 10, 3, 2, 1, 9);
    auto b = make_sim_board();
    AccelBackend acc(b.acc);
    acc.setup(p.encoder, p.classes);
    b.acc.reset();
    const auto e = capture_error([&] { acc.accumulate(p.train[0].levels, 0); });
    CHECK(e.code() == Errc::InvalidArgument);
    CHECK(contains(e.what(), "accelerator was reset"));
    acc.setup(p.encoder, p.classes);
    CHECK_NOTHROW(acc.accumulate(p.train[0].levels, 0));
  }

  TEST_CASE("accel_backend_verify_loads_reads_back") {
    const Problem p = make_problem(1024, 16, 4, 10, 3, 2, 1, 10);
    auto b = make_sim_board();
    AccelBackend acc(b.acc, hdc::AccelBackendOptions{true});
    CHECK_NOTHROW(acc.setup(p.encoder, p.classes));
  }

  TEST_CASE("iris_dataset_accel_on_sim_equals_ref_90_percent") {
    // The board flow of LINUX-report section 4: D = 1024, CB 16, 10 levels, seed 20261203,
    // Quantizer::unit; hdcref gives 90.0 % (27/30).
    const std::string root = std::string(HDC_TEST_DATA_DIR) + "/../../../datasets/iris/";
    if (!std::ifstream(root + "train.csv").good()) {
      MESSAGE("datasets/iris not present: skipped");
      return;
    }
    const hdc::Dataset train = hdc::Dataset::load(root + "train.csv");
    const hdc::Dataset test = hdc::Dataset::load(root + "test.csv");
    const Encoder enc =
        Encoder::generate(EncoderConfig{1024, 16, 4, 10, 20261203}, Quantizer::unit(10, 4));
    RefBackend ref;
    auto b = make_sim_board();
    AccelBackend accb(b.acc);
    hdc::Classifier cr(enc, 3, ref), ca(enc, 3, accb);
    cr.train(train);
    ca.train(train);
    CHECK(cr.prototypes() == ca.prototypes());
    std::vector<hdc::Prediction> pr, pa;
    const hdc::Evaluation er =
        cr.evaluate(test, true, [&](std::size_t, const hdc::Prediction& x) { pr.push_back(x); });
    const hdc::Evaluation ea =
        ca.evaluate(test, true, [&](std::size_t, const hdc::Prediction& x) { pa.push_back(x); });
    CHECK(er.correct == 27);
    CHECK(ea.correct == 27);
    CHECK(er.samples == 30);
    for (std::size_t i = 0; i < pr.size(); ++i) {
      CHECK(pr[i].label == pa[i].label);
      CHECK(pr[i].distances == pa[i].distances);
    }
    // the three test samples hdcref gets wrong: indices 1, 2 and 22
    std::vector<std::size_t> wrong;
    for (std::size_t i = 0; i < pa.size(); ++i)
      if (pa[i].label != test.label(i)) wrong.push_back(i);
    CHECK(wrong == std::vector<std::size_t>{1, 2, 22});
  }
}
