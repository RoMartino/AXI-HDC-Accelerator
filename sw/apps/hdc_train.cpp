// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
//
// hdc-train: single-pass training of an HDC classifier on a CSV of datasets/prepare.py, in
// software (ref) or on the accelerator (accel, with --sim or --hw); writes a .hdcm model.
#include <iomanip>
#include <iostream>
#include <memory>

#include "common/cli.hpp"
#include "hdc/classifier.hpp"
#include "hdc/model_file.hpp"

using namespace hdc::app;

namespace {

std::uint32_t payload_crc(const hdc::Model& m) {
  const std::vector<std::uint8_t> b = hdc::ModelFile::serialize(m);
  return static_cast<std::uint32_t>(b[56]) | (static_cast<std::uint32_t>(b[57]) << 8) |
         (static_cast<std::uint32_t>(b[58]) << 16) | (static_cast<std::uint32_t>(b[59]) << 24);
}

}  // namespace

int main(int argc, char** argv) {
  return run_main([&] {
    BackendChoice choice;
    std::string train, model;
    std::uint32_t dim = 1024, levels = 10, counter_bits = 0;
    std::uint64_t seed = 1;
    bool compare = false, json = false;
    ArgParser p(
        "hdc-train",
        "Trains the record-encoding HDC classifier in one pass (uniform quantiser on [0, 1],\n"
        "base and level vectors from Xoshiro128** with --seed, as hdcref) and writes the model.\n"
        "With --compare-backends the training runs on ref and on the accelerator and the class\n"
        "counters and prototypes must be identical (exit 3 at the first difference).");
    add_backend_options(p, choice);
    p.option("train", train, "CSV", "training set (datasets/prepare.py format)");
    p.option("model", model, "FILE", "output model (.hdcm)");
    p.option("dim", dim, "D", "hypervector dimension (default 1024)");
    p.option("levels", levels, "L", "quantisation levels (default 10)");
    p.option("seed", seed, "N", "seed of the base and level vectors (default 1)");
    p.option("counter-bits", counter_bits, "CB",
             "counter width (ref default 16; accel: the hardware's)");
    p.flag("compare-backends", compare, "train on ref and on the accelerator, compare");
    p.flag("json", json, "JSON summary line");
    if (const auto rc = p.parse(argc, argv)) return *rc;
    std::string bad = validate_choice(choice);
    if (bad.empty() && (train.empty() || model.empty())) bad = "--train and --model are required";
    if (bad.empty() && compare && !choice.sim && !choice.hw)
      bad = "--compare-backends needs --sim or --hw";
    if (!bad.empty()) {
      std::cerr << "hdc-train: " << bad << "\n";
      return kExitUsage;
    }
    const hdc::Dataset data = hdc::Dataset::load(train);
    std::unique_ptr<hdc::Accelerator> acc;
    std::uint32_t cb = counter_bits == 0 ? 16u : counter_bits;
    if (choice.accel() || compare) {
      acc = std::make_unique<hdc::Accelerator>(open_accelerator(choice));
      if (counter_bits != 0 && counter_bits != acc->info().counter_bits) {
        std::cerr << "hdc-train: --counter-bits " << counter_bits
                  << " but the accelerator has COUNTER_BITS=" << acc->info().counter_bits << "\n";
        return kExitUsage;
      }
      cb = acc->info().counter_bits;
    }
    const hdc::Encoder enc =
        hdc::Encoder::generate(hdc::EncoderConfig{dim, cb, data.features(), levels, seed},
                               hdc::Quantizer::unit(levels, data.features()));
    hdc::RefBackend ref;
    std::unique_ptr<hdc::AccelBackend> accel;
    if (acc) accel = std::make_unique<hdc::AccelBackend>(*acc);
    hdc::Backend& backend = choice.accel() ? static_cast<hdc::Backend&>(*accel) : ref;

    const double t0 = now_seconds();
    hdc::Classifier c(enc, data.classes(), backend);
    c.train(data);
    const double seconds = now_seconds() - t0;
    const hdc::Model m = c.to_model(choice.accel() ? acc->info().simd : 0u);
    hdc::ModelFile::write(model, m);

    int rc = kExitOk;
    if (compare) {
      hdc::Backend& other = choice.accel() ? static_cast<hdc::Backend&>(ref) : *accel;
      const double t1 = now_seconds();
      hdc::Classifier c2(enc, data.classes(), other);
      c2.train(data);
      const double seconds2 = now_seconds() - t1;
      const std::vector<hdc::CounterVector> a = backend.class_counters(),
                                            b = other.class_counters();
      for (std::size_t k = 0; k < a.size() && rc == kExitOk; ++k) {
        for (std::size_t w = 0; w < a[k].words().size(); ++w) {
          if (a[k].words()[w] != b[k].words()[w]) {
            std::cerr << "hdc-train: class " << k << " counters differ at word " << w << " ("
                      << backend.name() << " " << a[k].words()[w] << ", " << other.name() << " "
                      << b[k].words()[w] << ")\n";
            rc = kExitMismatch;
            break;
          }
        }
      }
      if (rc == kExitOk && c.prototypes() != c2.prototypes()) {
        std::cerr << "hdc-train: prototypes differ between " << backend.name() << " and "
                  << other.name() << "\n";
        rc = kExitMismatch;
      }
      if (!json) {
        std::cout << "compare-backends: " << (rc == kExitOk ? "identical" : "DIFFERENT") << " ("
                  << other.name() << " trained in " << seconds2 << " s)\n";
      }
    }
    const std::vector<std::size_t> hist = data.class_histogram();
    if (json) {
      std::cout << "{\"backend\":\"" << backend.name() << "\",\"target\":\""
                << (choice.accel() ? json_escape(target_name(choice)) : std::string("software"))
                << "\",\"samples\":" << data.size() << ",\"classes\":" << data.classes()
                << ",\"dim\":" << dim << ",\"seconds\":" << seconds << ",\"payload_crc32\":\""
                << std::hex << payload_crc(m) << std::dec << "\",\"compare\":"
                << (compare ? (rc == kExitOk ? "\"identical\"" : "\"different\"") : "null")
                << "}\n";
    } else {
      std::cout << "trained " << data.size() << " samples, " << data.classes()
                << " classes, D=" << dim << " CB=" << cb << " seed=" << seed << " on "
                << backend.name()
                << (choice.accel() ? " (" + target_name(choice) + ")" : std::string()) << " in "
                << std::fixed << std::setprecision(6) << seconds << " s\n"
                << std::defaultfloat;
      for (std::size_t k = 0; k < hist.size(); ++k) {
        std::cout << "  class " << k << ": " << hist[k] << " samples"
                  << (hist[k] == 0 ? " (warning: empty class, zero prototype)" : "") << "\n";
      }
      std::cout << "model " << model << " payload_crc32=" << std::hex << payload_crc(m) << std::dec
                << "\n";
    }
    return rc;
  });
}
