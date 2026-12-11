// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
/// @file
/// The v2 instruction set seen from software: opcodes, exception codes, the operand checks the
/// accelerator runs when it accepts an instruction (the C++ form of python/hdcref/isa.py, same
/// rules in the same order) and the busy cycles of each instruction (docs/microarchitecture.md,
/// section 12). The numeric values come from the generated register map (hdc/regmap.hpp).
#ifndef HDC_ISA_HPP
#define HDC_ISA_HPP

#include <cstdint>
#include <optional>
#include <string>

#include "hdc/hardware.hpp"
#include "hdc/regmap.hpp"

namespace hdc::isa {

/// Values written to INSTR (one bit each).
enum class Opcode : std::uint32_t {
  Bind = regmap::opcode::kBind,
  Bundle = regmap::opcode::kBundle,
  Clip = regmap::opcode::kClip,
  Permute = regmap::opcode::kPerm,
  Similarity = regmap::opcode::kSim,
  Search = regmap::opcode::kSearch,
  MemLoad = regmap::opcode::kMemld,
  MemStore = regmap::opcode::kMemstr
};

/// Exception codes read in EXC_CODE (the codes v2 raises; the retired v1 codes are only names).
enum class ExcCode : std::uint32_t {
  None = regmap::exc_code::kNone,
  IllegalInstruction = regmap::exc_code::kIllegalInstruction,
  IllegalVectorSize = regmap::exc_code::kIllegalVectorSize,
  IllegalAddress = regmap::exc_code::kIllegalAddress,
  ScratchpadOverflow = regmap::exc_code::kScratchpadOverflow,
  ReadSameScratchpad = regmap::exc_code::kReadSameScratchpad,
  WriteSameScratchpad = regmap::exc_code::kWriteSameScratchpad,
  IllegalOperand = regmap::exc_code::kIllegalOperand,
  TlastMismatch = regmap::exc_code::kTlastMismatch
};

/// Operand reported in EXC_INFO.operand: the word index of its register.
enum class Operand : std::uint32_t {
  Hvsize = regmap::exc_operand::kHvsize,
  Rs1 = regmap::exc_operand::kRs1,
  Rs2 = regmap::exc_operand::kRs2,
  Rd = regmap::exc_operand::kRd,
  Instr = regmap::exc_operand::kInstr,
  Hvclass = regmap::exc_operand::kHvclass,
  Rsize = regmap::exc_operand::kRsize,
  Wsize = regmap::exc_operand::kWsize
};

/// "HDCA", the value of the ID register.
inline constexpr std::uint32_t kIdMagic = regmap::reg::id::kMagicValue;

/// "BIND", ..., "MEMSTR".
const char* to_string(Opcode op) noexcept;
/// "READ_SAME_SCRATCHPAD" etc.; "NONE" for None.
const char* to_string(ExcCode code) noexcept;
/// "RS1" etc.
const char* to_string(Operand operand) noexcept;
/// The opcode written as `value`, or nothing if it is not one of the eight.
std::optional<Opcode> decode_opcode(std::uint32_t value) noexcept;
/// "READ_SAME_SCRATCHPAD (0x103)", "SPM_A_OVERFLOW_RS1 (0x110, retired v1 code)" or
/// "unknown (0x1f0)".
std::string describe_exception(std::uint32_t raw_code);
/// "instruction BIND, operand RS2" for an EXC_INFO word ("instruction 0" for an illegal one).
std::string describe_exc_info(std::uint32_t exc_info);

/// Generics the checks depend on.
struct Config {
  std::uint32_t simd = 0, spm_num = 0, counter_bits = 0, addr_width = 0;
  std::uint32_t row_bytes() const noexcept { return 4u * simd; }
  std::uint64_t bank_bytes() const noexcept { return 1ull << addr_width; }
  static Config from(const HardwareInfo& info) noexcept;
};

/// The operand registers an instruction reads (captured when INSTR is written). Missing operands
/// read 0, as in hdcref.isa.
struct Registers {
  std::uint32_t hvsize = 0, rs1 = 0, rs2 = 0, rd = 0, hvclass = 0, rsize = 0, wsize = 0;
  friend bool operator==(const Registers& a, const Registers& b) noexcept {
    return a.hvsize == b.hvsize && a.rs1 == b.rs1 && a.rs2 == b.rs2 && a.rd == b.rd &&
           a.hvclass == b.hvclass && a.rsize == b.rsize && a.wsize == b.wsize;
  }
};

/// An instruction as the accelerator sees it: the raw INSTR value and the captured registers.
struct Instruction {
  std::uint32_t instr = 0;
  Registers regs;
};

/// Outcome of check(): no exception, or the code and the operand that failed.
struct CheckResult {
  ExcCode code = ExcCode::None;
  Operand operand = Operand::Hvsize;
  std::string detail;  ///< human-readable reason, empty when code == None
  explicit operator bool() const noexcept { return code != ExcCode::None; }
};

/// The exception `instr` raises when accepted with these registers (hdcref.isa.check): checks in
/// the priority order of regmap::exc_code::kPriority, operands in the order RS1, RS2, RD.
CheckResult check(std::uint32_t instr, const Registers& regs, const Config& config);
inline CheckResult check(const Instruction& i, const Config& config) {
  return check(i.instr, i.regs, config);
}

/// The EXC_INFO word for an exception of `instr` (opcode 0 for ILLEGAL_INSTRUCTION).
std::uint32_t exc_info(std::uint32_t instr, Operand operand) noexcept;

/// Bytes an operand covers from its address, by role (hdcref.isa.footprint).
std::uint64_t counter_block_bytes(std::uint32_t hvsize, const Config& config) noexcept;

/// STATUS.busy cycles of an accepted compute instruction (what PERF_<op> adds): BIND R+5, BUNDLE
/// and CLIP R*CB+5, PERM R+4 (+33 if k >= R), SIM R+7, SEARCH R*C+8; 1 for an instruction that
/// raises at issue; 0 for ILLEGAL_INSTRUCTION, MEMLD and MEMSTR (no counter).
std::uint64_t busy_cycles(const Instruction& i, const Config& config);

}  // namespace hdc::isa

#endif
