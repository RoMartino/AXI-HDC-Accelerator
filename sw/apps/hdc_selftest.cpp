// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
//
// hdc-selftest: every operation of the accelerator (simulated or real) against hdc::ref.
#include <iostream>
#include <sstream>

#include "common/cli.hpp"
#include "common/selftest.hpp"

using namespace hdc::app;

int main(int argc, char** argv) {
  return run_main([&] {
    BackendChoice choice;
    SelftestOptions o;
    std::string dims, only;
    std::uint64_t seed = 1;
    std::uint32_t cases = 200, stress = 2000;
    bool json = false;
    ArgParser p(
        "hdc-selftest",
        "Checks the accelerator against the software reference: registers, DMA load/store,\n"
        "the six operations, exception codes (against isa::check), rejected instructions,\n"
        "the allowed aliases, stale packets and the stream-path recovery (TLAST_MISMATCH),\n"
        "performance counters, a load/store stress and the memory type of the DMA buffers.\n"
        "Exit 0 when every section passes, 3 at the first difference.");
    add_backend_options(p, choice);
    p.option("seed", seed, "N", "random seed (default 1)");
    p.option("cases", cases, "N", "random cases per operation (default 200)");
    p.option("dims", dims, "D,...", "dimensions (default 1024,4096,16384 where they fit)");
    p.option("only", only, "SECTION,...", "run only these sections");
    p.option("stress", stress, "N", "load/store iterations of stress_load_store (default 2000)");
    p.flag("json", json, "one JSON line per section, then a summary line");
    if (const auto rc = p.parse(argc, argv)) return *rc;
    std::string bad = validate_choice(choice);
    if (bad.empty() && !choice.sim && !choice.hw) bad = "choose --sim or --hw";
    if (!bad.empty()) {
      std::cerr << "hdc-selftest: " << bad << "\n";
      return kExitUsage;
    }
    o.seed = seed;
    o.cases = cases;
    o.stress_iterations = stress;
    std::stringstream ds(dims), os(only);
    for (std::string item; std::getline(ds, item, ',');)
      o.dims.push_back(static_cast<std::uint32_t>(std::stoul(item)));
    for (std::string item; std::getline(os, item, ',');) o.only.push_back(item);
    hdc::Accelerator acc = open_accelerator(choice);
    if (!json) std::cout << acc.info().to_string() << " (" << target_name(choice) << ")\n";
    std::uint32_t failures = 0, total = 0;
    double seconds = 0;
    run_selftest(acc, o, [&](const SectionResult& r) {
      failures += r.failures;
      total += r.cases;
      seconds += r.seconds;
      if (json) {
        std::cout << to_json(r) << std::endl;
      } else {
        std::cout << (r.failures == 0 ? "  ok    " : "  FAIL  ") << r.section << ": " << r.cases
                  << " cases, " << r.failures << " failures (" << r.seconds << " s)";
        if (!r.info.empty()) std::cout << " - " << r.info;
        std::cout << "\n";
        if (r.failures != 0) std::cout << "        first: " << r.first_failure << "\n";
      }
    });
    if (json) {
      std::cout << "{\"summary\":true,\"target\":\"" << json_escape(target_name(choice))
                << "\",\"cases\":" << total << ",\"failures\":" << failures
                << ",\"seconds\":" << seconds << "}" << std::endl;
    } else {
      std::cout << (failures == 0 ? "PASS" : "FAIL") << ": " << total << " cases, " << failures
                << " failures, " << seconds << " s\n";
    }
    return failures == 0 ? kExitOk : kExitMismatch;
  });
}
