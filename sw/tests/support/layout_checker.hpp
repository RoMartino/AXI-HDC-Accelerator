// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
//
// Checks of scratchpad layouts written independently of the planner (src/spm_layout.cpp).
#ifndef HDC_TESTS_SUPPORT_LAYOUT_CHECKER_HPP
#define HDC_TESTS_SUPPORT_LAYOUT_CHECKER_HPP

#include <cstdint>
#include <optional>
#include <string>
#include <utility>
#include <vector>

#include "hdc/spm_layout.hpp"

namespace hdc::testing {

/// Violations of the layout rules (empty = valid): row alignment, every segment inside one bank,
/// disjoint regions, separations respected, every element placed exactly once.
std::vector<std::string> check_layout(const SpmLayout& layout);

/// True if the two bank lists share no bank.
bool disjoint(const std::vector<std::uint32_t>& a, const std::vector<std::uint32_t>& b);

/// Exhaustive search for small instances: the first assignment of element counts to banks that
/// satisfies capacity and separations (non-splittable arrays in one bank), described as
/// "name: n0 n1 ...; ...", or nullopt if none exists.
std::optional<std::string> brute_force_fits(
    const SpmGeometry& geometry, const std::vector<SpmRequest>& requests,
    const std::vector<std::pair<std::string, std::string>>& separate);

}  // namespace hdc::testing

#endif
