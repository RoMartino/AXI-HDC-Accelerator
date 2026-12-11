// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
//
// The engine of hdc-selftest (task 6.5.2): every operation of the accelerator against hdc::ref,
// the exception codes of the hardware against isa::check, the register contract and the DMA path.
// It runs in-process, so the tests drive it on hdc::sim and the program on the board.
#ifndef HDC_APPS_COMMON_SELFTEST_HPP
#define HDC_APPS_COMMON_SELFTEST_HPP

#include <cstdint>
#include <functional>
#include <string>
#include <vector>

#include "hdc/accelerator.hpp"

namespace hdc::app {

struct SelftestOptions {
  std::uint64_t seed = 1;
  std::uint32_t cases = 200;        ///< random cases per operation section
  std::vector<std::uint32_t> dims;  ///< empty: 1024, 4096 and 16384 (those that fit)
  std::vector<std::string> only;    ///< empty: every section
  std::uint32_t stress_iterations = 2000;
};

struct SectionResult {
  std::string section;
  std::uint32_t cases = 0, failures = 0;
  std::string first_failure;  ///< empty when failures == 0
  std::string info;           ///< free text of the sections that only report
  double seconds = 0;
};

/// Names of the sections, in the order they run.
const std::vector<std::string>& selftest_sections();

/// Runs the sections (or the `only` ones); `on_section` is called after each one.
/// @throws hdc::Error (InvalidArgument) for an unknown section name or no usable dimension.
std::vector<SectionResult> run_selftest(
    Accelerator& accelerator, const SelftestOptions& options,
    const std::function<void(const SectionResult&)>& on_section = {});

/// {"section":"bind","cases":200,"failures":0,"first_failure":null,"info":null,"seconds":0.1}
std::string to_json(const SectionResult& result);

}  // namespace hdc::app

#endif
