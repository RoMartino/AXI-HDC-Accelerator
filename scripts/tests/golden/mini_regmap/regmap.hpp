// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
//
// GENERATED FILE - DO NOT EDIT. Source: scripts/tests/data/mini_regmap.yaml.
// Written by scripts/gen_regmap.py: change the YAML and run
// `python3 scripts/gen_regmap.py`; `--check` verifies this file.
/// @file
/// AXI4-Lite register map of the AXI-HDC-Accelerator, hardware version 1.2.3.
///
/// Byte offsets, fields, reset values and enumerations of every register; the meaning of
/// each one is documented in docs/register-map.md. Registers are in hdc::regmap::reg::<name>
/// (kOffset, kReset, one Field per bit field), enumerations in hdc::regmap::<enum>.
#ifndef HDC_REGMAP_HPP
#define HDC_REGMAP_HPP

#include <array>
#include <cstddef>
#include <cstdint>

namespace hdc::regmap {

/// Hardware version described by this map.
inline constexpr std::uint32_t kVersionMajor = 1u;
inline constexpr std::uint32_t kVersionMinor = 2u;
inline constexpr std::uint32_t kVersionPatch = 3u;
/// Bytes of the map: the registers are the words at offsets 0 .. kMapBytes - 4.
inline constexpr std::uint32_t kMapBytes = 0x20u;
inline constexpr std::uint32_t kNumWords = 8u;
/// Address bits the slave decodes; offsets from kMapBytes up answer SLVERR.
inline constexpr std::uint32_t kDecodeBits = 8u;
/// Window of the registers added in v2 (free in v1).
inline constexpr std::uint32_t kNewFirstOffset = 0x10u;
inline constexpr std::uint32_t kNewLastOffset = 0x18u;

/// A bit field of a register.
struct Field {
  /// Position of the least significant bit.
  std::uint32_t lsb = 0;
  /// Number of bits.
  std::uint32_t width = 0;

  /// Mask of the field in a register word.
  constexpr std::uint32_t mask() const noexcept {
    return (width >= 32u ? 0xFFFFFFFFu : ((1u << width) - 1u)) << lsb;
  }
  /// Value of the field in a register word.
  constexpr std::uint32_t get(std::uint32_t word) const noexcept { return (word & mask()) >> lsb; }
  /// The field set to value, other bits 0 (bits of value beyond the width are dropped).
  constexpr std::uint32_t put(std::uint32_t value) const noexcept {
    return (value << lsb) & mask();
  }
  /// True if value fits the field.
  constexpr bool fits(std::uint32_t value) const noexcept {
    return width >= 32u || value < (1u << width);
  }
};

/// A named value of an enumeration.
struct EnumEntry {
  std::uint32_t value = 0;
  const char* name = nullptr;
  /// Defined by v1, never raised by v2.
  bool retired = false;
};

/// Name of value in entries, or nullptr if no entry has that value.
template <std::size_t N>
constexpr const char* name_of(const std::array<EnumEntry, N>& entries,
                              std::uint32_t value) noexcept {
  for (const EnumEntry& entry : entries) {
    if (entry.value == value) {
      return entry.name;
    }
  }
  return nullptr;
}

/// One 32-bit word of the map (registers, reserved registers and unused words).
struct RegisterInfo {
  std::uint32_t offset = 0;
  /// Register name; "RESERVED" for an unused word.
  const char* name = nullptr;
  /// Reserved word: reads 0, a write answers SLVERR.
  bool reserved = false;
  /// Value after reset; bits that report a generic read as 0 here.
  std::uint32_t reset = 0;
  /// Bits that report a generic.
  std::uint32_t generic_mask = 0;
  /// Bits of each access type (docs/register-map.md, "Access types").
  std::uint32_t rw_mask = 0;
  std::uint32_t ro_mask = 0;
  std::uint32_t w1c_mask = 0;
  std::uint32_t w1p_mask = 0;
  std::uint32_t cmd_mask = 0;
  /// Bits a soft reset sets back to their reset value.
  std::uint32_t soft_reset_mask = 0;
};

/// Values of the RTL generics that read-only fields report.
struct Generics {
  /// LANES: Number of lanes.
  std::uint32_t lanes = 0;
  /// FAST: The fast path is built.
  bool fast = false;
};

/// Enumeration op (4 bits). Operations.
namespace op {
/// ADD: Adds.
inline constexpr std::uint32_t kAdd = 0x01u;
/// COPY: Copies.
inline constexpr std::uint32_t kCopy = 0x04u;
/// Every value with its name, in the order of the YAML.
// clang-format off
inline constexpr std::array<EnumEntry, 2> kEntries{{
    {0x01u, "ADD", false},
    {0x04u, "COPY", false},
}};
// clang-format on
}  // namespace op

/// Enumeration err (8 bits). Error codes.
namespace err {
/// NONE: No error.
inline constexpr std::uint32_t kNone = 0x00u;
/// OLD (retired): Old code.
inline constexpr std::uint32_t kOld = 0x07u;
/// BAD_OP: Unknown operation.
inline constexpr std::uint32_t kBadOp = 0x10u;
/// BAD_SIZE: Size out of range.
inline constexpr std::uint32_t kBadSize = 0x11u;
/// Every value with its name, in the order of the YAML.
// clang-format off
inline constexpr std::array<EnumEntry, 4> kEntries{{
    {0x00u, "NONE", false},
    {0x07u, "OLD", true},
    {0x10u, "BAD_OP", false},
    {0x11u, "BAD_SIZE", false},
}};
// clang-format on
/// Order of the checks: the first failing one gives the code.
// clang-format off
inline constexpr std::array<std::uint32_t, 2> kPriority{{
    kBadOp,
    kBadSize,
}};
// clang-format on
}  // namespace err

/// Enumeration which (3 bits). Operand index.
namespace which {
/// SIZE: SIZE.
inline constexpr std::uint32_t kSize = 0x00u;
/// ADDR: ADDR.
inline constexpr std::uint32_t kAddr = 0x01u;
/// Every value with its name, in the order of the YAML.
// clang-format off
inline constexpr std::array<EnumEntry, 2> kEntries{{
    {0x00u, "SIZE", false},
    {0x01u, "ADDR", false},
}};
// clang-format on
}  // namespace which

/// Registers, one namespace each.
namespace reg {

/// 0x00 SIZE (v1). Size in bytes.
namespace size {
inline constexpr std::uint32_t kOffset = 0x00u;
/// Value after reset.
inline constexpr std::uint32_t kReset = 0x00000040u;
/// [15:0] rw: Bytes.
inline constexpr Field kBytes{0u, 16u};
}  // namespace size

/// 0x04 ADDR (v1). Address.
namespace addr {
inline constexpr std::uint32_t kOffset = 0x04u;
/// Value after reset.
inline constexpr std::uint32_t kReset = 0x00000000u;
/// [31:2] rw: Word address.
inline constexpr Field kAddress{2u, 30u};
}  // namespace addr

/// 0x08 CMD (v1). Command.
namespace cmd {
inline constexpr std::uint32_t kOffset = 0x08u;
/// Value after reset.
inline constexpr std::uint32_t kReset = 0x00000000u;
/// [3:0] cmd: Operation to start.
inline constexpr Field kOp{0u, 4u};
}  // namespace cmd

/// 0x10 VERSION (v2). Version.
namespace version {
inline constexpr std::uint32_t kOffset = 0x10u;
/// Value after reset.
inline constexpr std::uint32_t kReset = 0x00010203u;
/// [7:0] ro: Patch.
inline constexpr Field kPatch{0u, 8u};
inline constexpr std::uint32_t kPatchValue = 0x03u;
/// [15:8] ro: Minor.
inline constexpr Field kMinor{8u, 8u};
inline constexpr std::uint32_t kMinorValue = 0x02u;
/// [23:16] ro: Major.
inline constexpr Field kMajor{16u, 8u};
inline constexpr std::uint32_t kMajorValue = 0x01u;
}  // namespace version

/// 0x14 STATE (v2). State and errors.
namespace state {
inline constexpr std::uint32_t kOffset = 0x14u;
/// Value after reset (bits that report a generic read as 0 here).
inline constexpr std::uint32_t kReset = 0x00000000u;
/// [0] ro: Busy.
inline constexpr Field kBusy{0u, 1u};
/// [1] w1c: An error happened.
inline constexpr Field kFail{1u, 1u};
/// [2] w1p: Starts something.
inline constexpr Field kGo{2u, 1u};
/// [15:8] ro: Error code.
inline constexpr Field kCode{8u, 8u};
/// [27:24] ro: Lanes.
inline constexpr Field kLanes{24u, 4u};
/// [31] ro: Fast path.
inline constexpr Field kFast{31u, 1u};
/// STATE word for the given generic values.
constexpr std::uint32_t pack(const Generics& generics) noexcept {
  std::uint32_t word = kReset;
  word |= kLanes.put(generics.lanes);
  word |= kFast.put(generics.fast ? 1u : 0u);
  return word;
}
}  // namespace state

/// 0x1C SCRATCH (v1). Scratch.
namespace scratch {
inline constexpr std::uint32_t kOffset = 0x1Cu;
/// Value after reset.
inline constexpr std::uint32_t kReset = 0x0000CAFEu;
/// [31:0] rw: Any value.
inline constexpr Field kValue{0u, 32u};
}  // namespace scratch
}  // namespace reg

/// Every word of the map in offset order, reserved and unused words included.
// clang-format off
inline constexpr std::array<RegisterInfo, 8> kRegisters{{
    // offset name                reserved reset        generic      rw           ro           w1c          w1p          cmd          soft_reset
    {0x00u, "SIZE",               false,   0x00000040u, 0x00000000u, 0x0000FFFFu, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u},
    {0x04u, "ADDR",               false,   0x00000000u, 0x00000000u, 0xFFFFFFFCu, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u},
    {0x08u, "CMD",                false,   0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x0000000Fu, 0x0000000Fu},
    {0x0Cu, "OLDREG",             true,    0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u},
    {0x10u, "VERSION",            false,   0x00010203u, 0x00000000u, 0x00000000u, 0x00FFFFFFu, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u},
    {0x14u, "STATE",              false,   0x00000000u, 0x8F000000u, 0x00000000u, 0x8F00FF01u, 0x00000002u, 0x00000004u, 0x00000000u, 0x0000FF03u},
    {0x18u, "RESERVED",           true,    0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u},
    {0x1Cu, "SCRATCH",            false,   0x0000CAFEu, 0x00000000u, 0xFFFFFFFFu, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u},
}};
// clang-format on

/// Description of the word at a byte offset (a multiple of 4 below kMapBytes), e.g.
/// info(reg::status::kOffset).w1c_mask.
constexpr const RegisterInfo& info(std::uint32_t offset) noexcept {
  return kRegisters[offset / 4u];
}

}  // namespace hdc::regmap

#endif  // HDC_REGMAP_HPP
