// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
#include "hdc/version.hpp"

namespace hdc {

namespace {
constexpr char kDigit(int v) { return static_cast<char>('0' + v); }
static_assert(kVersionMajor < 10 && kVersionMinor < 10 && kVersionPatch < 10,
              "update version_string()");
constexpr char kVersion[] = {kDigit(kVersionMajor), '.', kDigit(kVersionMinor), '.',
                             kDigit(kVersionPatch), '\0'};
}  // namespace

const char* version_string() noexcept { return kVersion; }

}  // namespace hdc
