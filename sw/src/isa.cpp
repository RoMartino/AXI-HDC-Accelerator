// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
#include "hdc/isa.hpp"

#include <array>
#include <sstream>

namespace hdc::isa {

static_assert(regmap::exc_code::kPriority[0] == regmap::exc_code::kIllegalInstruction &&
                  regmap::exc_code::kPriority[1] == regmap::exc_code::kIllegalVectorSize &&
                  regmap::exc_code::kPriority[2] == regmap::exc_code::kIllegalAddress &&
                  regmap::exc_code::kPriority[3] == regmap::exc_code::kScratchpadOverflow &&
                  regmap::exc_code::kPriority[4] == regmap::exc_code::kIllegalOperand &&
                  regmap::exc_code::kPriority[5] == regmap::exc_code::kReadSameScratchpad &&
                  regmap::exc_code::kPriority[6] == regmap::exc_code::kWriteSameScratchpad,
              "check() follows the priority of rtl/regmap.yaml: update it with the map");

namespace {

/// Role of an operand register for one opcode (hdcref.regmap.OPCODE_USES).
enum class Role {
  None,
  Size,
  SrcHv,
  DstHv,
  SrcCounters,
  DstCounters,
  SrcClasses,
  DstWord,
  SrcBuffer,
  DstBuffer,
  Scalar
};

struct Uses {
  Operand size;  // register holding the size operand
  Role rs1 = Role::None, rs2 = Role::None, rd = Role::None;
};

Uses uses_of(Opcode op) {
  switch (op) {
    case Opcode::Bind:
      return {Operand::Hvsize, Role::SrcHv, Role::SrcHv, Role::DstHv};
    case Opcode::Bundle:
      return {Operand::Hvsize, Role::SrcCounters, Role::SrcHv, Role::DstCounters};
    case Opcode::Clip:
      return {Operand::Hvsize, Role::SrcCounters, Role::Scalar, Role::DstHv};
    case Opcode::Permute:
      return {Operand::Hvsize, Role::SrcHv, Role::Scalar, Role::DstHv};
    case Opcode::Similarity:
      return {Operand::Hvsize, Role::SrcHv, Role::SrcHv, Role::DstWord};
    case Opcode::Search:
      return {Operand::Hvsize, Role::SrcHv, Role::SrcClasses, Role::DstWord};
    case Opcode::MemLoad:
      return {Operand::Wsize, Role::DstBuffer, Role::None, Role::None};
    case Opcode::MemStore:
      return {Operand::Rsize, Role::SrcBuffer, Role::None, Role::None};
  }
  return {Operand::Hvsize};
}

bool is_address(Role r) { return r != Role::None && r != Role::Scalar && r != Role::Size; }
bool is_source(Role r) {
  return r == Role::SrcHv || r == Role::SrcCounters || r == Role::SrcClasses ||
         r == Role::SrcBuffer;
}
bool is_destination(Role r) {
  return r == Role::DstHv || r == Role::DstCounters || r == Role::DstWord || r == Role::DstBuffer;
}

std::uint64_t footprint(Role role, const Registers& r, const Config& c) {
  switch (role) {
    case Role::SrcHv:
    case Role::DstHv:
      return r.hvsize;
    case Role::SrcCounters:
    case Role::DstCounters:
      return counter_block_bytes(r.hvsize, c);
    case Role::SrcClasses:
      return static_cast<std::uint64_t>(r.hvclass) * r.hvsize;
    case Role::DstWord:
      return 4;
    case Role::SrcBuffer:
      return r.rsize;
    case Role::DstBuffer:
      return r.wsize;
    default:
      return 0;
  }
}

std::uint32_t reg_value(Operand o, const Registers& r) {
  switch (o) {
    case Operand::Hvsize:
      return r.hvsize;
    case Operand::Rs1:
      return r.rs1;
    case Operand::Rs2:
      return r.rs2;
    case Operand::Rd:
      return r.rd;
    case Operand::Hvclass:
      return r.hvclass;
    case Operand::Rsize:
      return r.rsize;
    case Operand::Wsize:
      return r.wsize;
    case Operand::Instr:
      return 0;
  }
  return 0;
}

std::string hex(std::uint64_t v) {
  std::ostringstream os;
  os << "0x" << std::hex << v;
  return os.str();
}

struct AddressOperand {
  Operand name;
  Role role;
};

}  // namespace

const char* to_string(Opcode op) noexcept {
  const char* n = regmap::name_of(regmap::opcode::kEntries, static_cast<std::uint32_t>(op));
  return n != nullptr ? n : "UNKNOWN";
}

const char* to_string(ExcCode code) noexcept {
  const char* n = regmap::name_of(regmap::exc_code::kEntries, static_cast<std::uint32_t>(code));
  return n != nullptr ? n : "UNKNOWN";
}

const char* to_string(Operand operand) noexcept {
  const char* n =
      regmap::name_of(regmap::exc_operand::kEntries, static_cast<std::uint32_t>(operand));
  return n != nullptr ? n : "UNKNOWN";
}

std::optional<Opcode> decode_opcode(std::uint32_t value) noexcept {
  for (const regmap::EnumEntry& e : regmap::opcode::kEntries) {
    if (e.value == value) return static_cast<Opcode>(value);
  }
  return std::nullopt;
}

std::string describe_exception(std::uint32_t raw_code) {
  for (const regmap::EnumEntry& e : regmap::exc_code::kEntries) {
    if (e.value == raw_code) {
      return std::string(e.name) + " (" + hex(raw_code) + (e.retired ? ", retired v1 code)" : ")");
    }
  }
  return "unknown (" + hex(raw_code) + ")";
}

std::string describe_exc_info(std::uint32_t info) {
  const std::uint32_t op = regmap::reg::exc_info::kOpcode.get(info);
  const std::uint32_t operand = regmap::reg::exc_info::kOperand.get(info);
  const char* op_name = regmap::name_of(regmap::opcode::kEntries, op);
  const char* operand_name = regmap::name_of(regmap::exc_operand::kEntries, operand);
  std::string out = "instruction ";
  out += op_name != nullptr ? op_name : hex(op);
  out += ", operand ";
  out += operand_name != nullptr ? operand_name : hex(operand);
  return out;
}

Config Config::from(const HardwareInfo& info) noexcept {
  return Config{info.simd, info.spm_num, info.counter_bits, info.addr_width};
}

std::uint64_t counter_block_bytes(std::uint32_t hvsize, const Config& config) noexcept {
  return static_cast<std::uint64_t>(hvsize) * config.counter_bits;
}

std::uint32_t exc_info(std::uint32_t instr, Operand operand) noexcept {
  const std::uint32_t op = decode_opcode(instr) ? instr : 0u;
  return regmap::reg::exc_info::kOpcode.put(op) |
         regmap::reg::exc_info::kOperand.put(static_cast<std::uint32_t>(operand));
}

CheckResult check(std::uint32_t instr, const Registers& r, const Config& c) {
  const auto fail = [](ExcCode code, Operand operand, std::string detail) {
    CheckResult out;
    out.code = code;
    out.operand = operand;
    out.detail = std::move(detail);
    return out;
  };
  const std::optional<Opcode> op = decode_opcode(instr);
  if (!op) {
    return fail(ExcCode::IllegalInstruction, Operand::Instr,
                "INSTR=" + hex(instr) + " is not one of the eight opcodes");
  }
  const Uses u = uses_of(*op);
  std::array<AddressOperand, 3> all{
      {{Operand::Rs1, u.rs1}, {Operand::Rs2, u.rs2}, {Operand::Rd, u.rd}}};
  const std::uint64_t bank = c.bank_bytes();
  const std::uint32_t row = c.row_bytes();
  // 64-bit shift: ADDR_WIDTH may be 32 (one bank of 4 GiB), where a 32-bit shift is undefined.
  const auto bank_of = [&](std::uint32_t a) -> std::uint64_t {
    return static_cast<std::uint64_t>(a) >> c.addr_width;
  };
  const auto offset_of = [&](std::uint32_t a) -> std::uint64_t { return a & (bank - 1); };

  const std::uint32_t size = reg_value(u.size, r);
  if (size == 0 || size % row != 0 || size > bank) {
    return fail(ExcCode::IllegalVectorSize, u.size,
                std::string(to_string(u.size)) + "=" + std::to_string(size) +
                    " B: must be a positive multiple of the row (" + std::to_string(row) +
                    " B) up to a bank (" + std::to_string(bank) + " B)");
  }
  for (const AddressOperand& a : all) {
    if (!is_address(a.role)) continue;
    const std::uint32_t v = reg_value(a.name, r);
    if (bank_of(v) >= c.spm_num) {
      return fail(ExcCode::IllegalAddress, a.name,
                  std::string(to_string(a.name)) + "=" + hex(v) + " selects bank " +
                      std::to_string(bank_of(v)) + " of " + std::to_string(c.spm_num));
    }
    if (offset_of(v) % row != 0) {
      return fail(ExcCode::IllegalAddress, a.name,
                  std::string(to_string(a.name)) + "=" + hex(v) + " is not aligned to the row (" +
                      std::to_string(row) + " B)");
    }
  }
  for (const AddressOperand& a : all) {
    if (!is_address(a.role)) continue;
    const std::uint32_t v = reg_value(a.name, r);
    const std::uint64_t len = footprint(a.role, r, c);
    if (offset_of(v) + len > bank) {
      return fail(ExcCode::ScratchpadOverflow, a.name,
                  std::string(to_string(a.name)) + "=" + hex(v) + ": " + std::to_string(len) +
                      " B cross the end of bank " + std::to_string(bank_of(v)) + " (" +
                      std::to_string(bank) + " B)");
    }
  }
  if (*op == Opcode::Clip && static_cast<std::uint64_t>(r.rs2) >= (1ull << c.counter_bits)) {
    return fail(ExcCode::IllegalOperand, Operand::Rs2,
                "CLIP N=" + std::to_string(r.rs2) +
                    " does not fit COUNTER_BITS=" + std::to_string(c.counter_bits));
  }
  if (*op == Opcode::Search && r.hvclass == 0) {
    return fail(ExcCode::IllegalOperand, Operand::Hvclass, "SEARCH with HVCLASS=0 classes");
  }
  // Sources and destination, in the order RS1, RS2, RD.
  std::array<AddressOperand, 3> sources{};
  std::size_t n_sources = 0;
  for (const AddressOperand& a : all) {
    if (is_source(a.role)) sources[n_sources++] = a;
  }
  if (n_sources == 2 &&
      bank_of(reg_value(sources[0].name, r)) == bank_of(reg_value(sources[1].name, r))) {
    return fail(ExcCode::ReadSameScratchpad, Operand::Rs2,
                "the two sources " + hex(reg_value(sources[0].name, r)) + " and " +
                    hex(reg_value(sources[1].name, r)) + " are in the same bank " +
                    std::to_string(bank_of(reg_value(sources[0].name, r))));
  }
  if (is_destination(u.rd)) {
    const std::uint32_t rd = r.rd;
    const std::uint64_t rd_len = footprint(u.rd, r, c);
    for (std::size_t i = 0; i < n_sources; ++i) {
      const std::uint32_t s = reg_value(sources[i].name, r);
      const std::uint64_t s_len = footprint(sources[i].role, r, c);
      if (bank_of(rd) != bank_of(s) || rd_len == 0 || s_len == 0) continue;
      const std::uint64_t orl = offset_of(rd), os = offset_of(s);
      if (!(orl < os + s_len && os < orl + rd_len)) continue;
      bool exact_allowed = false;
      if (rd == s) {
        switch (*op) {
          case Opcode::Bind:
            exact_allowed = true;
            break;
          case Opcode::Bundle:
            exact_allowed = sources[i].name == Operand::Rs1;
            break;
          case Opcode::Similarity:
          case Opcode::Search:
            exact_allowed = true;
            break;
          default:
            break;
        }
      }
      if (exact_allowed) continue;
      return fail(ExcCode::WriteSameScratchpad, Operand::Rd,
                  "RD=" + hex(rd) + " (" + std::to_string(rd_len) + " B) overlaps " +
                      to_string(sources[i].name) + "=" + hex(s) + " (" + std::to_string(s_len) +
                      " B) in a way " + to_string(*op) + " does not allow");
    }
  }
  return CheckResult{};
}

std::uint64_t busy_cycles(const Instruction& i, const Config& c) {
  const std::optional<Opcode> op = decode_opcode(i.instr);
  if (!op || *op == Opcode::MemLoad || *op == Opcode::MemStore) return 0;
  if (check(i, c)) return 1;
  const std::uint64_t rows = i.regs.hvsize / c.row_bytes();
  switch (*op) {
    case Opcode::Bind:
      return rows + 5;
    case Opcode::Bundle:
    case Opcode::Clip:
      return rows * c.counter_bits + 5;
    case Opcode::Permute:
      return rows + 4 + (i.regs.rs2 >= rows ? 33 : 0);
    case Opcode::Similarity:
      return rows + 7;
    case Opcode::Search:
      return rows * i.regs.hvclass + 8;
    default:
      return 0;
  }
}

}  // namespace hdc::isa
