// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
/// @file
/// CRC-32 of zlib (IEEE 802.3, reflected polynomial 0xEDB88320): crc32("123456789") = 0xCBF43926.
#ifndef HDC_CRC32_HPP
#define HDC_CRC32_HPP

#include <cstdint>

#include "hdc/span.hpp"

namespace hdc {

/// CRC-32 of `bytes`, continuing from `crc` (the result of a previous call; 0 to start), with the
/// same semantics as Python's zlib.crc32(data, crc).
std::uint32_t crc32(Span<const std::uint8_t> bytes, std::uint32_t crc = 0) noexcept;

}  // namespace hdc

#endif
