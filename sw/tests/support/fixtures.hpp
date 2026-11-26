// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
//
// Helpers shared by the unit tests (hdc::testing). Not part of the installed library.
#ifndef HDC_TESTS_SUPPORT_FIXTURES_HPP
#define HDC_TESTS_SUPPORT_FIXTURES_HPP

#include <functional>
#include <string_view>

#include "hdc/dataset.hpp"
#include "hdc/error.hpp"
#include "hdc/hardware.hpp"
#include "hdc/model_file.hpp"

namespace hdc::testing {

/// Runs `f` and returns the hdc::Error it throws; fails the current test if it throws nothing
/// (or something else), returning an Error with code Internal in that case.
hdc::Error capture_error(const std::function<void()>& f);

/// True if `part` occurs in `text`.
bool contains(std::string_view text, std::string_view part);

/// Identity of the Zybo configuration: 2.0.0, SIMD 16, SPM_NUM 4, COUNTER_BITS 16, ADDR_WIDTH 16.
hdc::HardwareInfo zybo_info();

/// A valid model with 1 feature, 2 levels, 1 class (dim >= 64: 2 features, 3 levels, 3 classes),
/// generated from fixed seeds.
hdc::Model tiny_model(std::uint32_t dim, std::uint32_t counter_bits);

/// `per_class` samples of each class around a class-specific centre in [0, 1]^features (spread
/// 0.05), in class order; deterministic for a seed.
hdc::Dataset make_clustered(std::uint32_t features, std::uint32_t classes, std::uint32_t per_class,
                            std::uint64_t seed);

}  // namespace hdc::testing

#endif
