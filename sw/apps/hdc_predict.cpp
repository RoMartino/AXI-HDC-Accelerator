// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
//
// hdc-predict: accuracy and confusion matrix of a model on a test CSV, in software or on the
// accelerator; optional per-sample output and backend comparison.
#include <fstream>
#include <iomanip>
#include <iostream>
#include <memory>

#include "common/cli.hpp"
#include "hdc/classifier.hpp"
#include "hdc/error.hpp"
#include "hdc/model_file.hpp"

using namespace hdc::app;

int main(int argc, char** argv) {
  return run_main([&] {
    BackendChoice choice;
    std::string model_path, test, output;
    bool distances = false, compare = false, json = false;
    ArgParser p(
        "hdc-predict",
        "Classifies a test CSV with a model: accuracy and confusion matrix. --output writes\n"
        "index,label,predicted,distance[,d0..d{K-1}] per sample. --compare-backends runs ref and\n"
        "the accelerator and compares every label and distance (exit 3 at the first difference).");
    add_backend_options(p, choice);
    p.option("model", model_path, "FILE", "model (.hdcm) written by hdc-train");
    p.option("test", test, "CSV", "test set (datasets/prepare.py format)");
    p.flag("distances", distances, "also compute the distance to every class (SIM)");
    p.option("output", output, "CSV", "per-sample results");
    p.flag("compare-backends", compare, "predict on ref and on the accelerator, compare");
    p.flag("json", json, "JSON summary line");
    if (const auto rc = p.parse(argc, argv)) return *rc;
    std::string bad = validate_choice(choice);
    if (bad.empty() && (model_path.empty() || test.empty()))
      bad = "--model and --test are required";
    if (bad.empty() && compare && !choice.sim && !choice.hw)
      bad = "--compare-backends needs --sim or --hw";
    if (!bad.empty()) {
      std::cerr << "hdc-predict: " << bad << "\n";
      return kExitUsage;
    }
    const hdc::Model model = hdc::ModelFile::read(model_path);
    const hdc::Dataset data = hdc::Dataset::load(test);
    std::unique_ptr<hdc::Accelerator> acc;
    if (choice.accel() || compare) {
      acc = std::make_unique<hdc::Accelerator>(open_accelerator(choice));
      hdc::check_model(model, hdc::ModelExpectations::for_hardware(acc->info()));
    }
    hdc::RefBackend ref;
    std::unique_ptr<hdc::AccelBackend> accel;
    if (acc) accel = std::make_unique<hdc::AccelBackend>(*acc);
    hdc::Backend& backend = choice.accel() ? static_cast<hdc::Backend&>(*accel) : ref;
    const bool with_d = distances || compare;

    std::vector<hdc::Prediction> preds;
    const double t0 = now_seconds();
    hdc::Classifier c = hdc::Classifier::from_model(model, backend);
    const double t_setup = now_seconds() - t0;
    const double t1 = now_seconds();
    const hdc::Evaluation ev = c.evaluate(
        data, with_d, [&](std::size_t, const hdc::Prediction& pr) { preds.push_back(pr); });
    const double seconds = now_seconds() - t1;

    int rc = kExitOk;
    if (compare) {
      hdc::Backend& other = choice.accel() ? static_cast<hdc::Backend&>(ref) : *accel;
      hdc::Classifier c2 = hdc::Classifier::from_model(model, other);
      std::size_t i = 0;
      c2.evaluate(data, true, [&](std::size_t, const hdc::Prediction& pr) {
        const hdc::Prediction& a = preds[i];
        if (rc == kExitOk &&
            (a.label != pr.label || a.distance != pr.distance || a.distances != pr.distances)) {
          std::cerr << "hdc-predict: sample " << i << " differs: " << backend.name() << " label "
                    << a.label << " distance " << a.distance << ", " << other.name() << " label "
                    << pr.label << " distance " << pr.distance << "\n";
          rc = kExitMismatch;
        }
        ++i;
      });
    }
    if (!output.empty()) {
      std::ofstream out(output);
      if (!out) throw hdc::Error::system("cannot write " + output, errno);
      out << "index,label,predicted,distance";
      if (with_d)
        for (std::uint32_t k = 0; k < c.classes(); ++k) out << ",d" << k;
      out << "\n";
      for (std::size_t i = 0; i < preds.size(); ++i) {
        out << i << "," << data.label(i) << "," << preds[i].label << "," << preds[i].distance;
        for (std::uint32_t d : preds[i].distances) out << "," << d;
        out << "\n";
      }
    }
    const double per_sample_us =
        data.size() == 0 ? 0.0 : 1e6 * seconds / static_cast<double>(data.size());
    if (json) {
      std::cout << "{\"backend\":\"" << backend.name() << "\",\"target\":\""
                << (choice.accel() ? json_escape(target_name(choice)) : std::string("software"))
                << "\",\"samples\":" << ev.samples << ",\"correct\":" << ev.correct
                << ",\"accuracy\":" << ev.accuracy() << ",\"setup_seconds\":" << t_setup
                << ",\"seconds\":" << seconds << ",\"us_per_sample\":" << per_sample_us
                << ",\"compare\":"
                << (compare ? (rc == kExitOk ? "\"identical\"" : "\"different\"") : "null")
                << "}\n";
    } else {
      std::cout << "accuracy " << std::fixed << std::setprecision(1) << 100.0 * ev.accuracy()
                << " % (" << ev.correct << "/" << ev.samples << ") on " << backend.name()
                << (choice.accel() ? " (" + target_name(choice) + ")" : std::string())
                << std::setprecision(6) << "; setup " << t_setup << " s, prediction " << seconds
                << " s (" << std::setprecision(1) << per_sample_us << " us/sample)\n"
                << std::defaultfloat;
      std::cout << "confusion (row = true class):\n";
      for (std::uint32_t t = 0; t < ev.classes; ++t) {
        std::cout << "  " << t << ":";
        for (std::uint32_t q = 0; q < ev.classes; ++q)
          std::cout << " " << std::setw(5) << ev.at(t, q);
        std::cout << "\n";
      }
      if (compare)
        std::cout << "compare-backends: " << (rc == kExitOk ? "identical" : "DIFFERENT") << "\n";
    }
    return rc;
  });
}
