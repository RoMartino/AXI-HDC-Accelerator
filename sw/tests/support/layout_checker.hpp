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

#include "hdc/isa.hpp"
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

/// Checks an instruction of a model layout independently of isa::check: every address operand is
/// the start of an element of a layout array, the two sources of BIND/BUNDLE/SIM/SEARCH lie in
/// different banks, and RD never overlaps a source except BUNDLE in place (rd == rs1). Returns the
/// violations (empty = valid).
std::vector<std::string> check_instruction(const isa::Instruction& instruction,
                                           const SpmLayout& layout, std::uint32_t counter_bits);

}  // namespace hdc::testing

#endif
