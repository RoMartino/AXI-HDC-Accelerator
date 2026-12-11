// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
//
// hdc-info: identity of the accelerator, header of a model file, scratchpad plan of a problem.
#include <iostream>
#include <sstream>

#include "common/cli.hpp"
#include "hdc/crc32.hpp"
#include "hdc/model_file.hpp"
#include "hdc/spm_layout.hpp"

using namespace hdc::app;

int main(int argc, char** argv) {
  return run_main([&] {
    BackendChoice choice;
    std::string model, layout;
    bool json = false;
    ArgParser p(
        "hdc-info",
        "Prints the identity and configuration of the accelerator (--sim or --hw), the header\n"
        "of a model file (--model, no hardware needed) or the scratchpad plan of a problem\n"
        "(--layout F,L,K[,D] with --sim or --hw).");
    add_backend_options(p, choice);
    p.option("model", model, "FILE", "print the header and payload CRC of a .hdcm model");
    p.option("layout", layout, "F,L,K[,D]", "plan features F, levels L, classes K at D (1024)");
    p.flag("json", json, "JSON output");
    if (const auto rc = p.parse(argc, argv)) return *rc;
    if (!model.empty()) {
      const hdc::Model m = hdc::ModelFile::read(model);
      const std::vector<std::uint8_t> bytes = hdc::ModelFile::serialize(m);
      const std::uint32_t crc = static_cast<std::uint32_t>(bytes[56]) |
                                (static_cast<std::uint32_t>(bytes[57]) << 8) |
                                (static_cast<std::uint32_t>(bytes[58]) << 16) |
                                (static_cast<std::uint32_t>(bytes[59]) << 24);
      if (json) {
        std::cout << "{\"model\":\"" << json_escape(model) << "\",\"dim\":" << m.config.dim
                  << ",\"counter_bits\":" << m.config.counter_bits
                  << ",\"features\":" << m.config.features << ",\"levels\":" << m.config.levels
                  << ",\"classes\":" << m.classes() << ",\"seed\":" << m.config.seed
                  << ",\"trained_simd\":" << m.trained_simd << ",\"payload_crc32\":\"" << std::hex
                  << crc << std::dec << "\"}\n";
      } else {
        std::cout << model << ": D=" << m.config.dim << " COUNTER_BITS=" << m.config.counter_bits
                  << " features=" << m.config.features << " levels=" << m.config.levels
                  << " classes=" << m.classes() << " seed=" << m.config.seed
                  << " trained_simd=" << m.trained_simd << "\n";
        std::cout << "payload_crc32=" << std::hex << crc << std::dec << "\n";
      }
      return kExitOk;
    }
    const std::string bad = validate_choice(choice);
    if (!bad.empty() || (!choice.sim && !choice.hw)) {
      std::cerr << "hdc-info: " << (bad.empty() ? "choose --sim, --hw or --model" : bad) << "\n";
      return kExitUsage;
    }
    hdc::Accelerator acc = open_accelerator(choice);
    const hdc::HardwareInfo& hw = acc.info();
    if (json) {
      std::cout << "{\"target\":\"" << json_escape(target_name(choice)) << "\",\"version\":\""
                << hw.version.to_string() << "\",\"simd\":" << hw.simd
                << ",\"spm_num\":" << hw.spm_num << ",\"counter_bits\":" << hw.counter_bits
                << ",\"addr_width\":" << hw.addr_width
                << ",\"perf_counters\":" << (hw.perf_counters ? "true" : "false") << "}\n";
    } else {
      std::cout << hw.to_string() << " (" << target_name(choice) << ")\n";
    }
    if (!layout.empty()) {
      std::vector<std::uint32_t> v;
      std::stringstream ss(layout);
      for (std::string item; std::getline(ss, item, ',');)
        v.push_back(static_cast<std::uint32_t>(std::stoul(item)));
      if (v.size() < 3 || v.size() > 4) {
        std::cerr << "hdc-info: --layout wants F,L,K[,D]\n";
        return kExitUsage;
      }
      hdc::ModelShape shape{v.size() == 4 ? v[3] : 1024u, hw.counter_bits, v[0], v[1], v[2], true};
      const hdc::ModelSpmLayout plan = hdc::ModelSpmLayout::plan(hdc::SpmGeometry::from(hw), shape);
      std::cout << plan.layout().describe();
    }
    return kExitOk;
  });
}
