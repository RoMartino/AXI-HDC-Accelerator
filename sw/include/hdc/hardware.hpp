// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
/// @file
/// Plain descriptions of the accelerator: identity and configuration (filled by
/// hdc::Accelerator from the ID, VERSION and CONFIG registers) and scratchpad addresses.
#ifndef HDC_HARDWARE_HPP
#define HDC_HARDWARE_HPP

#include <cstdint>
#include <string>

namespace hdc {

/// Semantic version of the hardware (VERSION register) or of a file format.
struct Version {
  std::uint32_t major = 0, minor = 0, patch = 0;
  /// "major.minor.patch".
  std::string to_string() const;
};

/// Identity and configuration of the accelerator.
struct HardwareInfo {
  std::uint32_t magic = 0;  ///< ID register
  Version version;
  std::uint32_t simd = 0;          ///< row width in 32-bit words
  std::uint32_t spm_num = 0;       ///< scratchpad banks
  std::uint32_t counter_bits = 0;  ///< COUNTER_BITS of BUNDLE/CLIP
  std::uint32_t addr_width = 0;    ///< a bank holds 2^addr_width bytes
  bool perf_counters = false;
  /// Bytes of a scratchpad row: 4 * simd.
  std::uint32_t row_bytes() const noexcept { return 4u * simd; }
  /// Bytes of a bank: 2^addr_width.
  std::uint32_t bank_bytes() const noexcept { return addr_width < 32 ? (1u << addr_width) : 0u; }
  /// "HDC accelerator 2.0.0: SIMD=16 SPM_NUM=4 COUNTER_BITS=16 ADDR_WIDTH=16 perf=yes".
  std::string to_string() const;
};

/// Byte address in the scratchpad: bank = address >> ADDR_WIDTH, offset = the low bits.
class SpmAddr {
 public:
  constexpr SpmAddr() noexcept = default;
  constexpr explicit SpmAddr(std::uint32_t byte_address) noexcept : value_(byte_address) {}
  /// @throws hdc::Error (OutOfRange) if offset >= 2^addr_width or the bank does not fit 32 bits.
  static SpmAddr at(std::uint32_t bank, std::uint32_t offset, std::uint32_t addr_width);
  constexpr std::uint32_t value() const noexcept { return value_; }
  std::uint32_t bank(std::uint32_t addr_width) const noexcept;
  std::uint32_t offset(std::uint32_t addr_width) const noexcept;
  /// @throws hdc::Error (OutOfRange) on 32-bit overflow.
  SpmAddr operator+(std::uint32_t bytes) const;
  friend constexpr bool operator==(SpmAddr a, SpmAddr b) noexcept { return a.value_ == b.value_; }
  friend constexpr bool operator!=(SpmAddr a, SpmAddr b) noexcept { return a.value_ != b.value_; }

 private:
  std::uint32_t value_ = 0;
};

}  // namespace hdc

#endif
