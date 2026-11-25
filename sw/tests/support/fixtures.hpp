// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
//
// Helpers shared by the unit tests (hdc::testing). Not part of the installed library.
#ifndef HDC_TESTS_SUPPORT_FIXTURES_HPP
#define HDC_TESTS_SUPPORT_FIXTURES_HPP

#include <functional>
#include <string_view>

#include "hdc/error.hpp"

namespace hdc::testing {

/// Runs `f` and returns the hdc::Error it throws; fails the current test if it throws nothing
/// (or something else), returning an Error with code Internal in that case.
hdc::Error capture_error(const std::function<void()>& f);

/// True if `part` occurs in `text`.
bool contains(std::string_view text, std::string_view part);

}  // namespace hdc::testing

#endif
