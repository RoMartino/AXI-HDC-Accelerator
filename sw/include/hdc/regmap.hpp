// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
//
// GENERATED FILE - DO NOT EDIT. Source: rtl/regmap.yaml.
// Written by scripts/gen_regmap.py: change the YAML and run
// `python3 scripts/gen_regmap.py`; `--check` verifies this file.
/// @file
/// AXI4-Lite register map of the AXI-HDC-Accelerator, hardware version 2.0.0.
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
inline constexpr std::uint32_t kVersionMajor = 2u;
inline constexpr std::uint32_t kVersionMinor = 0u;
inline constexpr std::uint32_t kVersionPatch = 0u;
/// Bytes of the map: the registers are the words at offsets 0 .. kMapBytes - 4.
inline constexpr std::uint32_t kMapBytes = 0x80u;
inline constexpr std::uint32_t kNumWords = 32u;
/// Address bits the slave decodes; offsets from kMapBytes up answer SLVERR.
inline constexpr std::uint32_t kDecodeBits = 12u;
/// Window of the registers added in v2 (free in v1).
inline constexpr std::uint32_t kNewFirstOffset = 0x4Cu;
inline constexpr std::uint32_t kNewLastOffset = 0x78u;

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
  /// SIMD: Row width of the scratchpad in 32-bit words (lanes); a row is 4*SIMD bytes.
  std::uint32_t simd = 0;
  /// SPM_NUM: Number of scratchpad banks.
  std::uint32_t spm_num = 0;
  /// COUNTER_BITS: Bits of each BUNDLE/CLIP counter.
  std::uint32_t counter_bits = 0;
  /// ADDR_WIDTH: Byte-address bits of a bank; a bank holds 2^ADDR_WIDTH bytes.
  std::uint32_t addr_width = 0;
  /// PERF_COUNTERS: The performance counters (PERF_*) are implemented.
  bool perf_counters = false;
};

/// Enumeration opcode (8 bits). Values written to INSTR. Every opcode is a single bit; any other
/// value raises ILLEGAL_INSTRUCTION. `uses` lists the registers the instruction reads (captured
/// when it is accepted) and the role of each one: RS2 is an address for BIND, BUNDLE, SIM and
/// SEARCH and a scalar for CLIP and PERM.
namespace opcode {
/// BIND: Hypervector RD = RS1 XOR RS2, dimension by dimension.
inline constexpr std::uint32_t kBind = 0x01u;
/// BUNDLE: Counter block RD = counter block RS1 + hypervector RS2: every counter adds its bit,
/// modulo 2^COUNTER_BITS; a counter that wraps sets STATUS.overflow.
inline constexpr std::uint32_t kBundle = 0x02u;
/// CLIP: Hypervector RD: bit i is 1 if and only if counter i of the block RS1 is greater than
/// floor(N/2), with N = RS2 (number of accumulated hypervectors).
inline constexpr std::uint32_t kClip = 0x04u;
/// PERM: Hypervector RD = RS1 rotated by k = RS2 whole rows (4*SIMD bytes), k taken modulo the
/// number of rows.
inline constexpr std::uint32_t kPerm = 0x08u;
/// SIM: One 32-bit word at RD = Hamming distance between the hypervectors RS1 and RS2; the rest of
/// the row at RD is not written.
inline constexpr std::uint32_t kSim = 0x10u;
/// SEARCH: Among HVCLASS consecutive hypervectors starting at RS2, the first one at minimum Hamming
/// distance from RS1: its index is written as one 32-bit word at RD and in SEARCH_IDX, the distance
/// in SEARCH_DIST.
inline constexpr std::uint32_t kSearch = 0x20u;
/// MEMLD: Writes WSIZE bytes taken from the input AXI-Stream to the scratchpad at RS1.
inline constexpr std::uint32_t kMemld = 0x40u;
/// MEMSTR: Sends RSIZE bytes read from the scratchpad at RS1 on the output AXI-Stream, with TLAST
/// on the last beat.
inline constexpr std::uint32_t kMemstr = 0x80u;
/// Every value with its name, in the order of the YAML.
// clang-format off
inline constexpr std::array<EnumEntry, 8> kEntries{{
    {0x01u, "BIND", false},
    {0x02u, "BUNDLE", false},
    {0x04u, "CLIP", false},
    {0x08u, "PERM", false},
    {0x10u, "SIM", false},
    {0x20u, "SEARCH", false},
    {0x40u, "MEMLD", false},
    {0x80u, "MEMSTR", false},
}};
// clang-format on
}  // namespace opcode

/// Enumeration exc_code (16 bits). Exception codes read in EXC_CODE. The checks run when an
/// instruction is accepted, in the order of `priority` (operands in the order RS1, RS2, RD); the
/// first failing check gives the code. TLAST_MISMATCH is raised at the end of a MEMLD. Retired
/// codes were defined by v1 and are never raised by v2; their values are not reused.
namespace exc_code {
/// NONE: No exception since STATUS.error was last cleared.
inline constexpr std::uint32_t kNone = 0x0000u;
/// ILLEGAL_INSTRUCTION: The value written to INSTR is not one of the eight opcodes (zero, more than
/// one bit set, or a bit above bit 7).
inline constexpr std::uint32_t kIllegalInstruction = 0x0002u;
/// LOAD_MISALIGNED (retired): Defined by v1 (copied from a RISC-V core), never raised by v1 or v2.
inline constexpr std::uint32_t kLoadMisaligned = 0x0004u;
/// LOAD_ERROR (retired): Defined by v1 (copied from a RISC-V core), never raised by v1 or v2.
inline constexpr std::uint32_t kLoadError = 0x0005u;
/// STORE_MISALIGNED (retired): Defined by v1 (copied from a RISC-V core), never raised by v1 or v2.
inline constexpr std::uint32_t kStoreMisaligned = 0x0006u;
/// STORE_ERROR (retired): Defined by v1 (copied from a RISC-V core), never raised by v1 or v2.
inline constexpr std::uint32_t kStoreError = 0x0007u;
/// ECALL (retired): Defined by v1 (copied from a RISC-V core), never raised by v1 or v2.
inline constexpr std::uint32_t kEcall = 0x000Bu;
/// ILLEGAL_VECTOR_SIZE: The size operand is zero, not a multiple of the row (4*SIMD bytes) or
/// larger than a bank (2^ADDR_WIDTH bytes): HVSIZE for BIND, BUNDLE, CLIP, PERM, SIM and SEARCH,
/// WSIZE for MEMLD, RSIZE for MEMSTR.
inline constexpr std::uint32_t kIllegalVectorSize = 0x0100u;
/// ILLEGAL_ADDRESS: An address operand selects a bank that does not exist (address >> ADDR_WIDTH >=
/// SPM_NUM) or its offset in the bank is not a multiple of the row.
inline constexpr std::uint32_t kIllegalAddress = 0x0101u;
/// SCRATCHPAD_OVERFLOW: The footprint of an operand goes beyond the end of its bank.
inline constexpr std::uint32_t kScratchpadOverflow = 0x0102u;
/// READ_SAME_SCRATCHPAD: The two sources of BIND, BUNDLE, SIM or SEARCH are in the same bank (a
/// bank has one read port).
inline constexpr std::uint32_t kReadSameScratchpad = 0x0103u;
/// WRITE_SAME_SCRATCHPAD: The footprint of RD overlaps a source in a way that is not allowed.
inline constexpr std::uint32_t kWriteSameScratchpad = 0x0104u;
/// ILLEGAL_OPERAND: A scalar operand is out of range: CLIP with N = RS2 >= 2^COUNTER_BITS (v1
/// truncated the threshold), SEARCH with HVCLASS = 0.
inline constexpr std::uint32_t kIllegalOperand = 0x0105u;
/// TLAST_MISMATCH: MEMLD: TLAST of the input stream did not come with the last beat declared by
/// WSIZE.
inline constexpr std::uint32_t kTlastMismatch = 0x0106u;
/// SPM_A_OVERFLOW_RS1 (retired): v1 overflow code for RS1 (in v1 raised for every bank >= 1).
inline constexpr std::uint32_t kSpmAOverflowRs1 = 0x0110u;
/// SPM_A_OVERFLOW_RS2 (retired): v1 overflow code for RS2 (in v1 raised for every bank >= 1).
inline constexpr std::uint32_t kSpmAOverflowRs2 = 0x0111u;
/// SPM_A_OVERFLOW_RD (retired): v1 overflow code for RD (in v1 raised for every bank >= 1).
inline constexpr std::uint32_t kSpmAOverflowRd = 0x0112u;
/// SPM_B_OVERFLOW_RS1 (retired): Defined by v1, never raised (inverted bank ladder).
inline constexpr std::uint32_t kSpmBOverflowRs1 = 0x0120u;
/// SPM_B_OVERFLOW_RS2 (retired): Defined by v1, never raised (inverted bank ladder).
inline constexpr std::uint32_t kSpmBOverflowRs2 = 0x0121u;
/// SPM_B_OVERFLOW_RD (retired): Defined by v1, never raised (inverted bank ladder).
inline constexpr std::uint32_t kSpmBOverflowRd = 0x0122u;
/// SPM_C_OVERFLOW_RS1 (retired): Defined by v1, never raised (inverted bank ladder).
inline constexpr std::uint32_t kSpmCOverflowRs1 = 0x0130u;
/// SPM_C_OVERFLOW_RS2 (retired): Defined by v1, never raised (inverted bank ladder).
inline constexpr std::uint32_t kSpmCOverflowRs2 = 0x0131u;
/// SPM_C_OVERFLOW_RD (retired): Defined by v1, never raised (inverted bank ladder).
inline constexpr std::uint32_t kSpmCOverflowRd = 0x0132u;
/// SPM_D_OVERFLOW_RS1 (retired): Defined by v1, never raised (inverted bank ladder).
inline constexpr std::uint32_t kSpmDOverflowRs1 = 0x0140u;
/// SPM_D_OVERFLOW_RS2 (retired): Defined by v1, never raised (inverted bank ladder).
inline constexpr std::uint32_t kSpmDOverflowRs2 = 0x0141u;
/// SPM_D_OVERFLOW_RD (retired): Defined by v1, never raised (inverted bank ladder).
inline constexpr std::uint32_t kSpmDOverflowRd = 0x0142u;
/// Every value with its name, in the order of the YAML.
// clang-format off
inline constexpr std::array<EnumEntry, 26> kEntries{{
    {0x0000u, "NONE", false},
    {0x0002u, "ILLEGAL_INSTRUCTION", false},
    {0x0004u, "LOAD_MISALIGNED", true},
    {0x0005u, "LOAD_ERROR", true},
    {0x0006u, "STORE_MISALIGNED", true},
    {0x0007u, "STORE_ERROR", true},
    {0x000Bu, "ECALL", true},
    {0x0100u, "ILLEGAL_VECTOR_SIZE", false},
    {0x0101u, "ILLEGAL_ADDRESS", false},
    {0x0102u, "SCRATCHPAD_OVERFLOW", false},
    {0x0103u, "READ_SAME_SCRATCHPAD", false},
    {0x0104u, "WRITE_SAME_SCRATCHPAD", false},
    {0x0105u, "ILLEGAL_OPERAND", false},
    {0x0106u, "TLAST_MISMATCH", false},
    {0x0110u, "SPM_A_OVERFLOW_RS1", true},
    {0x0111u, "SPM_A_OVERFLOW_RS2", true},
    {0x0112u, "SPM_A_OVERFLOW_RD", true},
    {0x0120u, "SPM_B_OVERFLOW_RS1", true},
    {0x0121u, "SPM_B_OVERFLOW_RS2", true},
    {0x0122u, "SPM_B_OVERFLOW_RD", true},
    {0x0130u, "SPM_C_OVERFLOW_RS1", true},
    {0x0131u, "SPM_C_OVERFLOW_RS2", true},
    {0x0132u, "SPM_C_OVERFLOW_RD", true},
    {0x0140u, "SPM_D_OVERFLOW_RS1", true},
    {0x0141u, "SPM_D_OVERFLOW_RS2", true},
    {0x0142u, "SPM_D_OVERFLOW_RD", true},
}};
// clang-format on
/// Order of the checks: the first failing one gives the code.
// clang-format off
inline constexpr std::array<std::uint32_t, 7> kPriority{{
    kIllegalInstruction,
    kIllegalVectorSize,
    kIllegalAddress,
    kScratchpadOverflow,
    kIllegalOperand,
    kReadSameScratchpad,
    kWriteSameScratchpad,
}};
// clang-format on
}  // namespace exc_code

/// Enumeration exc_operand (4 bits). Operand that failed the check, read in EXC_INFO.operand: the
/// word index (offset / 4) of the register that holds it. READ_SAME_SCRATCHPAD reports RS2,
/// WRITE_SAME_SCRATCHPAD reports RD.
namespace exc_operand {
/// HVSIZE: HVSIZE (offset 0x00).
inline constexpr std::uint32_t kHvsize = 0x00u;
/// RS1: RS1 (offset 0x08).
inline constexpr std::uint32_t kRs1 = 0x02u;
/// RS2: RS2 (offset 0x0C).
inline constexpr std::uint32_t kRs2 = 0x03u;
/// RD: RD (offset 0x10).
inline constexpr std::uint32_t kRd = 0x04u;
/// INSTR: INSTR (offset 0x14).
inline constexpr std::uint32_t kInstr = 0x05u;
/// HVCLASS: HVCLASS (offset 0x18).
inline constexpr std::uint32_t kHvclass = 0x06u;
/// RSIZE: RSIZE (offset 0x20).
inline constexpr std::uint32_t kRsize = 0x08u;
/// WSIZE: WSIZE (offset 0x24).
inline constexpr std::uint32_t kWsize = 0x09u;
/// Every value with its name, in the order of the YAML.
// clang-format off
inline constexpr std::array<EnumEntry, 8> kEntries{{
    {0x00u, "HVSIZE", false},
    {0x02u, "RS1", false},
    {0x03u, "RS2", false},
    {0x04u, "RD", false},
    {0x05u, "INSTR", false},
    {0x06u, "HVCLASS", false},
    {0x08u, "RSIZE", false},
    {0x09u, "WSIZE", false},
}};
// clang-format on
}  // namespace exc_operand

/// Registers, one namespace each.
namespace reg {

/// 0x00 HVSIZE (v1). Size of one hypervector in bytes (D/8) for BIND, BUNDLE, CLIP, PERM, SIM and
/// SEARCH. Legal values are positive multiples of the row (4*SIMD bytes) up to the bank size; a
/// BUNDLE or CLIP counter block takes HVSIZE*COUNTER_BITS bytes.
namespace hvsize {
inline constexpr std::uint32_t kOffset = 0x00u;
/// Value after reset.
inline constexpr std::uint32_t kReset = 0x00000000u;
/// [31:0] rw: Hypervector size in bytes.
inline constexpr Field kBytes{0u, 32u};
}  // namespace hvsize

/// 0x08 RS1 (v1). First source operand: byte address in the scratchpad (bank = address >>
/// ADDR_WIDTH, offset = the low ADDR_WIDTH bits). Also the scratchpad address of MEMLD and MEMSTR.
namespace rs1 {
inline constexpr std::uint32_t kOffset = 0x08u;
/// Value after reset.
inline constexpr std::uint32_t kReset = 0x00000000u;
/// [31:0] rw: Byte address; the offset must be a multiple of the row.
inline constexpr Field kAddress{0u, 32u};
}  // namespace rs1

/// 0x0C RS2 (v1). Second source operand: a byte address (BIND, BUNDLE, SIM; SEARCH: first of the
/// HVCLASS classes) or a scalar: N, the number of accumulated hypervectors, for CLIP; k, the
/// rotation in rows, for PERM (any value, taken modulo the number of rows).
namespace rs2 {
inline constexpr std::uint32_t kOffset = 0x0Cu;
/// Value after reset.
inline constexpr std::uint32_t kReset = 0x00000000u;
/// [31:0] rw: Byte address or scalar operand.
inline constexpr Field kValue{0u, 32u};
}  // namespace rs2

/// 0x10 RD (v1). Destination operand, a byte address in the scratchpad.
namespace rd {
inline constexpr std::uint32_t kOffset = 0x10u;
/// Value after reset.
inline constexpr std::uint32_t kReset = 0x00000000u;
/// [31:0] rw: Byte address; the offset must be a multiple of the row.
inline constexpr Field kAddress{0u, 32u};
}  // namespace rd

/// 0x14 INSTR (v1). Writing a value issues an instruction. If the core is busy the write is
/// rejected: STATUS.rejected is set and nothing else changes (the instruction never runs, neither
/// now nor later). Otherwise the instruction is accepted: the core captures HVSIZE, RS1, RS2, RD,
/// HVCLASS, RSIZE and WSIZE (later writes to them do not affect it), checks the operands and either
/// runs it (STATUS.busy until STATUS.done) or raises an exception (STATUS.error, EXC_CODE,
/// EXC_INFO) and stays idle. Reading returns the last accepted opcode: a write that is rejected or
/// that raises ILLEGAL_INSTRUCTION does not change it.
namespace instr {
inline constexpr std::uint32_t kOffset = 0x14u;
/// Value after reset.
inline constexpr std::uint32_t kReset = 0x00000000u;
/// [31:0] cmd: Opcode to issue; reads the last accepted opcode, always one of the eight or 0 (after
/// reset).
inline constexpr Field kOpcode{0u, 32u};
}  // namespace instr

/// 0x18 HVCLASS (v1). Number of classes of SEARCH: HVCLASS consecutive hypervectors of HVSIZE bytes
/// starting at RS2.
namespace hvclass {
inline constexpr std::uint32_t kOffset = 0x18u;
/// Value after reset.
inline constexpr std::uint32_t kReset = 0x00000000u;
/// [31:0] rw: Number of classes, at least 1.
inline constexpr Field kCount{0u, 32u};
}  // namespace hvclass

/// 0x20 RSIZE (v1). Number of bytes MEMSTR reads from the scratchpad and sends on the output
/// stream. A positive multiple of the row.
namespace rsize {
inline constexpr std::uint32_t kOffset = 0x20u;
/// Value after reset.
inline constexpr std::uint32_t kReset = 0x00000000u;
/// [31:0] rw: Bytes to send.
inline constexpr Field kBytes{0u, 32u};
}  // namespace rsize

/// 0x24 WSIZE (v1). Number of bytes MEMLD takes from the input stream and writes to the scratchpad.
/// A positive multiple of the row.
namespace wsize {
inline constexpr std::uint32_t kOffset = 0x24u;
/// Value after reset.
inline constexpr std::uint32_t kReset = 0x00000000u;
/// [31:0] rw: Bytes to receive.
inline constexpr Field kBytes{0u, 32u};
}  // namespace wsize

/// 0x2C SIMD (v1). Value of the SIMD generic (also in CONFIG.simd).
namespace simd {
inline constexpr std::uint32_t kOffset = 0x2Cu;
/// Value after reset (bits that report a generic read as 0 here).
inline constexpr std::uint32_t kReset = 0x00000000u;
/// [31:0] ro: Row width in 32-bit words.
inline constexpr Field kValue{0u, 32u};
/// SIMD word for the given generic values.
constexpr std::uint32_t pack(const Generics& generics) noexcept {
  std::uint32_t word = kReset;
  word |= kValue.put(generics.simd);
  return word;
}
}  // namespace simd

/// 0x30 SPM_NUM (v1). Value of the SPM_NUM generic (also in CONFIG.spm_num).
namespace spm_num {
inline constexpr std::uint32_t kOffset = 0x30u;
/// Value after reset (bits that report a generic read as 0 here).
inline constexpr std::uint32_t kReset = 0x00000000u;
/// [31:0] ro: Number of scratchpad banks.
inline constexpr Field kValue{0u, 32u};
/// SPM_NUM word for the given generic values.
constexpr std::uint32_t pack(const Generics& generics) noexcept {
  std::uint32_t word = kReset;
  word |= kValue.put(generics.spm_num);
  return word;
}
}  // namespace spm_num

/// 0x34 PERF_BUNDLE (v1). Performance counter: clock cycles with STATUS.busy = 1 spent on
/// instructions of this type (including those that end with an exception) since the last reset or
/// CONTROL.perf_clear, modulo 2^32. Not cleared by a soft reset. Reads 0 when CONFIG.perf_counters
/// is 0.
namespace perf_bundle {
inline constexpr std::uint32_t kOffset = 0x34u;
/// Value after reset.
inline constexpr std::uint32_t kReset = 0x00000000u;
/// [31:0] ro: Busy cycles, modulo 2^32.
inline constexpr Field kCycles{0u, 32u};
}  // namespace perf_bundle

/// 0x38 PERF_BIND (v1). Performance counter: clock cycles with STATUS.busy = 1 spent on
/// instructions of this type (including those that end with an exception) since the last reset or
/// CONTROL.perf_clear, modulo 2^32. Not cleared by a soft reset. Reads 0 when CONFIG.perf_counters
/// is 0.
namespace perf_bind {
inline constexpr std::uint32_t kOffset = 0x38u;
/// Value after reset.
inline constexpr std::uint32_t kReset = 0x00000000u;
/// [31:0] ro: Busy cycles, modulo 2^32.
inline constexpr Field kCycles{0u, 32u};
}  // namespace perf_bind

/// 0x3C PERF_SIM (v1). Performance counter: clock cycles with STATUS.busy = 1 spent on instructions
/// of this type (including those that end with an exception) since the last reset or
/// CONTROL.perf_clear, modulo 2^32. Not cleared by a soft reset. Reads 0 when CONFIG.perf_counters
/// is 0.
namespace perf_sim {
inline constexpr std::uint32_t kOffset = 0x3Cu;
/// Value after reset.
inline constexpr std::uint32_t kReset = 0x00000000u;
/// [31:0] ro: Busy cycles, modulo 2^32.
inline constexpr Field kCycles{0u, 32u};
}  // namespace perf_sim

/// 0x40 PERF_CLIP (v1). Performance counter: clock cycles with STATUS.busy = 1 spent on
/// instructions of this type (including those that end with an exception) since the last reset or
/// CONTROL.perf_clear, modulo 2^32. Not cleared by a soft reset. Reads 0 when CONFIG.perf_counters
/// is 0.
namespace perf_clip {
inline constexpr std::uint32_t kOffset = 0x40u;
/// Value after reset.
inline constexpr std::uint32_t kReset = 0x00000000u;
/// [31:0] ro: Busy cycles, modulo 2^32.
inline constexpr Field kCycles{0u, 32u};
}  // namespace perf_clip

/// 0x44 PERF_PERM (v1). Performance counter: clock cycles with STATUS.busy = 1 spent on
/// instructions of this type (including those that end with an exception) since the last reset or
/// CONTROL.perf_clear, modulo 2^32. Not cleared by a soft reset. Reads 0 when CONFIG.perf_counters
/// is 0.
namespace perf_perm {
inline constexpr std::uint32_t kOffset = 0x44u;
/// Value after reset.
inline constexpr std::uint32_t kReset = 0x00000000u;
/// [31:0] ro: Busy cycles, modulo 2^32.
inline constexpr Field kCycles{0u, 32u};
}  // namespace perf_perm

/// 0x48 PERF_SEARCH (v1). Performance counter: clock cycles with STATUS.busy = 1 spent on
/// instructions of this type (including those that end with an exception) since the last reset or
/// CONTROL.perf_clear, modulo 2^32. Not cleared by a soft reset. Reads 0 when CONFIG.perf_counters
/// is 0.
namespace perf_search {
inline constexpr std::uint32_t kOffset = 0x48u;
/// Value after reset.
inline constexpr std::uint32_t kReset = 0x00000000u;
/// [31:0] ro: Busy cycles, modulo 2^32.
inline constexpr Field kCycles{0u, 32u};
}  // namespace perf_search

/// 0x4C ID (v2). Identification: reads 0x48444341 ("HDCA"). On v1 hardware this word is a scratch
/// register that reads 0 after reset.
namespace id {
inline constexpr std::uint32_t kOffset = 0x4Cu;
/// Value after reset.
inline constexpr std::uint32_t kReset = 0x48444341u;
/// [31:0] ro: Magic number "HDCA".
inline constexpr Field kMagic{0u, 32u};
inline constexpr std::uint32_t kMagicValue = 0x48444341u;
}  // namespace id

/// 0x50 VERSION (v2). Hardware version (semantic versioning).
namespace version {
inline constexpr std::uint32_t kOffset = 0x50u;
/// Value after reset.
inline constexpr std::uint32_t kReset = 0x00020000u;
/// [7:0] ro: Patch version.
inline constexpr Field kPatch{0u, 8u};
inline constexpr std::uint32_t kPatchValue = 0x00u;
/// [15:8] ro: Minor version.
inline constexpr Field kMinor{8u, 8u};
inline constexpr std::uint32_t kMinorValue = 0x00u;
/// [23:16] ro: Major version; software rejects a major it does not know.
inline constexpr Field kMajor{16u, 8u};
inline constexpr std::uint32_t kMajorValue = 0x02u;
}  // namespace version

/// 0x54 CONFIG (v2). Values of the generics the accelerator was built with.
namespace config {
inline constexpr std::uint32_t kOffset = 0x54u;
/// Value after reset (bits that report a generic read as 0 here).
inline constexpr std::uint32_t kReset = 0x00000000u;
/// [7:0] ro: SIMD, row width in 32-bit words (equal to the SIMD register).
inline constexpr Field kSimd{0u, 8u};
/// [15:8] ro: SPM_NUM, number of banks (equal to the SPM_NUM register).
inline constexpr Field kSpmNum{8u, 8u};
/// [23:16] ro: COUNTER_BITS, bits per BUNDLE/CLIP counter.
inline constexpr Field kCounterBits{16u, 8u};
/// [29:24] ro: ADDR_WIDTH, a bank holds 2^ADDR_WIDTH bytes.
inline constexpr Field kAddrWidth{24u, 6u};
/// [31] ro: 1 if the PERF_* counters are implemented.
inline constexpr Field kPerfCounters{31u, 1u};
/// CONFIG word for the given generic values.
constexpr std::uint32_t pack(const Generics& generics) noexcept {
  std::uint32_t word = kReset;
  word |= kSimd.put(generics.simd);
  word |= kSpmNum.put(generics.spm_num);
  word |= kCounterBits.put(generics.counter_bits);
  word |= kAddrWidth.put(generics.addr_width);
  word |= kPerfCounters.put(generics.perf_counters ? 1u : 0u);
  return word;
}
}  // namespace config

/// 0x58 STATUS (v2). State of the core. busy is live; the other bits are sticky flags: set by the
/// hardware, cleared only by writing 1 to them (writing back the value read clears exactly the
/// flags seen), by a soft reset or by the hardware reset. Issuing an instruction does not clear
/// them. When the hardware sets a flag in the same cycle as a write clears it, the flag stays set
/// (for error, EXC_CODE and EXC_INFO then describe the new exception).
namespace status {
inline constexpr std::uint32_t kOffset = 0x58u;
/// Value after reset.
inline constexpr std::uint32_t kReset = 0x00000000u;
/// [0] ro: 1 from the acceptance of an instruction until it ends (done or error). A MEMLD stays
/// busy while it waits for stream data, a MEMSTR while the stream applies backpressure.
inline constexpr Field kBusy{0u, 1u};
/// [1] w1c: An instruction completed without exception.
inline constexpr Field kDone{1u, 1u};
/// [2] w1c: An instruction raised an exception (EXC_CODE, EXC_INFO). The instruction had no effect
/// (except a MEMLD ended by TLAST_MISMATCH, which wrote the beats it received) and is discarded: it
/// never runs later. The core is idle and accepts the next instruction without a reset. Read
/// EXC_CODE and EXC_INFO before clearing this flag: clearing it clears them too. While it is 1, a
/// further exception is not recorded in EXC_CODE and EXC_INFO (they keep the first one).
inline constexpr Field kError{2u, 1u};
/// [3] w1c: A BUNDLE wrapped at least one counter (the wrap modulo 2^COUNTER_BITS is the defined
/// result).
inline constexpr Field kOverflow{3u, 1u};
/// [4] w1c: INSTR was written while busy, or while the core was held in reset (rst_ni low, the two
/// cycles of its release, the cycle after a soft reset). That write was discarded and the
/// instruction not accepted (no done or error follows); a running instruction is not affected.
inline constexpr Field kRejected{4u, 1u};
}  // namespace status

/// 0x5C CONTROL (v2). Soft reset, interrupt enables and clear of the performance counters.
namespace control {
inline constexpr std::uint32_t kOffset = 0x5Cu;
/// Value after reset.
inline constexpr std::uint32_t kReset = 0x00000000u;
/// [0] w1p: Writing 1 resets the core: it aborts the running instruction, including a MEMLD or
/// MEMSTR in the middle of a packet, and clears the fields marked "clear" in the soft reset column.
/// Operand registers, CONTROL, TEST, the performance counters and the scratchpad keep their
/// contents. Reads 0.
inline constexpr Field kSoftReset{0u, 1u};
/// [1] rw: The interrupt output is high while STATUS.done = 1.
inline constexpr Field kIrqEnDone{1u, 1u};
/// [2] rw: The interrupt output is high while STATUS.error = 1.
inline constexpr Field kIrqEnError{2u, 1u};
/// [3] w1p: Writing 1 clears the PERF_* counters. Reads 0.
inline constexpr Field kPerfClear{3u, 1u};
}  // namespace control

/// 0x60 EXC_CODE (v2). Code of the first exception raised since STATUS.error was last cleared; 0
/// (NONE) while STATUS.error = 0. Captured when STATUS.error goes from 0 to 1, or when an exception
/// comes in the same cycle as the write that clears STATUS.error (the flag then stays 1 and
/// EXC_CODE and EXC_INFO describe the new exception); an exception while STATUS.error is already 1
/// is not recorded. Invariant: EXC_CODE != 0 if and only if STATUS.error = 1. Software reads
/// EXC_CODE and EXC_INFO before it clears STATUS.error.
namespace exc_code {
inline constexpr std::uint32_t kOffset = 0x60u;
/// Value after reset.
inline constexpr std::uint32_t kReset = 0x00000000u;
/// [15:0] ro: Exception code.
inline constexpr Field kCode{0u, 16u};
}  // namespace exc_code

/// 0x64 SEARCH_DIST (v2). Minimum Hamming distance found by the last SEARCH that completed. Written
/// with SEARCH_IDX when the SEARCH ends with done; unchanged by a SEARCH that raises an exception.
namespace search_dist {
inline constexpr std::uint32_t kOffset = 0x64u;
/// Value after reset.
inline constexpr std::uint32_t kReset = 0x00000000u;
/// [31:0] ro: Distance in bits.
inline constexpr Field kDistance{0u, 32u};
}  // namespace search_dist

/// 0x68 SEARCH_IDX (v2). Index of the class found by the last SEARCH that completed (the same value
/// it wrote at RD).
namespace search_idx {
inline constexpr std::uint32_t kOffset = 0x68u;
/// Value after reset.
inline constexpr std::uint32_t kReset = 0x00000000u;
/// [31:0] ro: Class index, 0 for the class at RS2.
inline constexpr Field kIndex{0u, 32u};
}  // namespace search_idx

/// 0x6C EXC_INFO (v2). Which instruction and which operand raised the exception reported in
/// EXC_CODE; captured and cleared together with EXC_CODE, 0 while STATUS.error = 0.
namespace exc_info {
inline constexpr std::uint32_t kOffset = 0x6Cu;
/// Value after reset.
inline constexpr std::uint32_t kReset = 0x00000000u;
/// [7:0] ro: Opcode of the instruction; 0 for ILLEGAL_INSTRUCTION (an illegal value is never shown
/// as an opcode).
inline constexpr Field kOpcode{0u, 8u};
/// [11:8] ro: Operand whose check failed, as the word index of its register.
inline constexpr Field kOperand{8u, 4u};
}  // namespace exc_info

/// 0x7C TEST (v1). Scratch register for bus tests; no effect on the accelerator.
namespace test {
inline constexpr std::uint32_t kOffset = 0x7Cu;
/// Value after reset.
inline constexpr std::uint32_t kReset = 0x00000000u;
/// [31:0] rw: Any value.
inline constexpr Field kValue{0u, 32u};
}  // namespace test
}  // namespace reg

/// Every word of the map in offset order, reserved and unused words included.
// clang-format off
inline constexpr std::array<RegisterInfo, 32> kRegisters{{
    // offset name                reserved reset        generic      rw           ro           w1c          w1p          cmd          soft_reset
    {0x00u, "HVSIZE",             false,   0x00000000u, 0x00000000u, 0xFFFFFFFFu, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u},
    {0x04u, "HVTYPE",             true,    0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u},
    {0x08u, "RS1",                false,   0x00000000u, 0x00000000u, 0xFFFFFFFFu, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u},
    {0x0Cu, "RS2",                false,   0x00000000u, 0x00000000u, 0xFFFFFFFFu, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u},
    {0x10u, "RD",                 false,   0x00000000u, 0x00000000u, 0xFFFFFFFFu, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u},
    {0x14u, "INSTR",              false,   0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0xFFFFFFFFu, 0xFFFFFFFFu},
    {0x18u, "HVCLASS",            false,   0x00000000u, 0x00000000u, 0xFFFFFFFFu, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u},
    {0x1Cu, "HDC_REQ",            true,    0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u},
    {0x20u, "RSIZE",              false,   0x00000000u, 0x00000000u, 0xFFFFFFFFu, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u},
    {0x24u, "WSIZE",              false,   0x00000000u, 0x00000000u, 0xFFFFFFFFu, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u},
    {0x28u, "INTERRUPT",          true,    0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u},
    {0x2Cu, "SIMD",               false,   0x00000000u, 0xFFFFFFFFu, 0x00000000u, 0xFFFFFFFFu, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u},
    {0x30u, "SPM_NUM",            false,   0x00000000u, 0xFFFFFFFFu, 0x00000000u, 0xFFFFFFFFu, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u},
    {0x34u, "PERF_BUNDLE",        false,   0x00000000u, 0x00000000u, 0x00000000u, 0xFFFFFFFFu, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u},
    {0x38u, "PERF_BIND",          false,   0x00000000u, 0x00000000u, 0x00000000u, 0xFFFFFFFFu, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u},
    {0x3Cu, "PERF_SIM",           false,   0x00000000u, 0x00000000u, 0x00000000u, 0xFFFFFFFFu, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u},
    {0x40u, "PERF_CLIP",          false,   0x00000000u, 0x00000000u, 0x00000000u, 0xFFFFFFFFu, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u},
    {0x44u, "PERF_PERM",          false,   0x00000000u, 0x00000000u, 0x00000000u, 0xFFFFFFFFu, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u},
    {0x48u, "PERF_SEARCH",        false,   0x00000000u, 0x00000000u, 0x00000000u, 0xFFFFFFFFu, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u},
    {0x4Cu, "ID",                 false,   0x48444341u, 0x00000000u, 0x00000000u, 0xFFFFFFFFu, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u},
    {0x50u, "VERSION",            false,   0x00020000u, 0x00000000u, 0x00000000u, 0x00FFFFFFu, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u},
    {0x54u, "CONFIG",             false,   0x00000000u, 0xBFFFFFFFu, 0x00000000u, 0xBFFFFFFFu, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u},
    {0x58u, "STATUS",             false,   0x00000000u, 0x00000000u, 0x00000000u, 0x00000001u, 0x0000001Eu, 0x00000000u, 0x00000000u, 0x0000001Fu},
    {0x5Cu, "CONTROL",            false,   0x00000000u, 0x00000000u, 0x00000006u, 0x00000000u, 0x00000000u, 0x00000009u, 0x00000000u, 0x00000000u},
    {0x60u, "EXC_CODE",           false,   0x00000000u, 0x00000000u, 0x00000000u, 0x0000FFFFu, 0x00000000u, 0x00000000u, 0x00000000u, 0x0000FFFFu},
    {0x64u, "SEARCH_DIST",        false,   0x00000000u, 0x00000000u, 0x00000000u, 0xFFFFFFFFu, 0x00000000u, 0x00000000u, 0x00000000u, 0xFFFFFFFFu},
    {0x68u, "SEARCH_IDX",         false,   0x00000000u, 0x00000000u, 0x00000000u, 0xFFFFFFFFu, 0x00000000u, 0x00000000u, 0x00000000u, 0xFFFFFFFFu},
    {0x6Cu, "EXC_INFO",           false,   0x00000000u, 0x00000000u, 0x00000000u, 0x00000FFFu, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000FFFu},
    {0x70u, "RESERVED",           true,    0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u},
    {0x74u, "RESERVED",           true,    0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u},
    {0x78u, "RESERVED",           true,    0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u},
    {0x7Cu, "TEST",               false,   0x00000000u, 0x00000000u, 0xFFFFFFFFu, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u, 0x00000000u},
}};
// clang-format on

/// Description of the word at a byte offset (a multiple of 4 below kMapBytes), e.g.
/// info(reg::status::kOffset).w1c_mask.
constexpr const RegisterInfo& info(std::uint32_t offset) noexcept {
  return kRegisters[offset / 4u];
}

}  // namespace hdc::regmap

#endif  // HDC_REGMAP_HPP
