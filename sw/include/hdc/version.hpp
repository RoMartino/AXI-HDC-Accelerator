// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
/// @file
/// Library version and the accelerator hardware generation it drives.
#ifndef HDC_VERSION_HPP
#define HDC_VERSION_HPP

#include <cstdint>

namespace hdc {

inline constexpr int kVersionMajor = 2;  ///< Library major version.
inline constexpr int kVersionMinor = 0;  ///< Library minor version.
inline constexpr int kVersionPatch = 0;  ///< Library patch version.

/// Major version of the accelerator (ID/VERSION registers) this library supports.
inline constexpr std::uint32_t kSupportedHardwareMajor = 2;

/// Library version as "major.minor.patch", e.g. "2.0.0".
const char* version_string() noexcept;

}  // namespace hdc

#endif
