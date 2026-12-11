// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
//
// hdc::isa: the operand checks (one case per rule and its complement), names, busy cycles, and the
// agreement with hdcref.isa on the committed cases of sw/tests/tools/gen_isa_cases.py.
#include <doctest/doctest.h>

#include <fstream>
#include <sstream>
#include <string>

#include "hdc/isa.hpp"
#include "support/fixtures.hpp"

using hdc::isa::Config;
using hdc::isa::ExcCode;
using hdc::isa::Opcode;
using hdc::isa::Operand;
using hdc::isa::Registers;
using hdc::testing::contains;

namespace {

// SIMD 4 (rows of 16 B), 4 banks of 64 KiB, CB 16: the configuration of python/tests/test_isa.py.
const Config kCfg{4, 4, 16, 16};
constexpr std::uint32_t kBank = 1u << 16;

std::uint32_t bank(std::uint32_t b, std::uint32_t row = 0) { return b * kBank + 16u * row; }

Registers legal(Opcode op) {
  Registers g;
  g.hvsize = 64;
  g.rs1 = bank(0);
  g.rs2 = bank(1);
  g.rd = bank(2);
  g.hvclass = 3;
  g.rsize = 64;
  g.wsize = 64;
  if (op == Opcode::Clip || op == Opcode::Permute) g.rs2 = 3;
  return g;
}

hdc::isa::CheckResult run(Opcode op, const Registers& g) {
  return hdc::isa::check(static_cast<std::uint32_t>(op), g, kCfg);
}

void expect(Opcode op, const Registers& g, ExcCode code, Operand operand) {
  const hdc::isa::CheckResult r = run(op, g);
  CHECK_MESSAGE(r.code == code, hdc::isa::to_string(op) << ": got " << hdc::isa::to_string(r.code)
                                                        << " (" << r.detail << ")");
  CHECK(r.operand == operand);
}

const Opcode kAll[] = {Opcode::Bind,       Opcode::Bundle, Opcode::Clip,    Opcode::Permute,
                       Opcode::Similarity, Opcode::Search, Opcode::MemLoad, Opcode::MemStore};

}  // namespace

TEST_SUITE("isa") {
  TEST_CASE("isa_check_accepts_valid_instruction_of_each_op") {
    for (Opcode op : kAll) CHECK_FALSE(run(op, legal(op)));
  }

  TEST_CASE("isa_check_rejects_non_onehot_opcode") {
    for (std::uint32_t v : {0u, 3u, 0x81u, 0x100u, 0x101u, 0xFFFFFFFFu, 0x80000040u}) {
      const auto r = hdc::isa::check(v, legal(Opcode::Bind), kCfg);
      CHECK(r.code == ExcCode::IllegalInstruction);
      CHECK(r.operand == Operand::Instr);
    }
  }

  TEST_CASE("isa_check_rejects_zero_or_unaligned_hvsize") {
    for (std::uint32_t size : {0u, 4u, 24u, kBank + 16u}) {
      Registers g = legal(Opcode::Bind);
      g.hvsize = size;
      expect(Opcode::Bind, g, ExcCode::IllegalVectorSize, Operand::Hvsize);
    }
    Registers g = legal(Opcode::MemLoad);
    g.wsize = 8;
    expect(Opcode::MemLoad, g, ExcCode::IllegalVectorSize, Operand::Wsize);
    g = legal(Opcode::MemStore);
    g.rsize = 0;
    expect(Opcode::MemStore, g, ExcCode::IllegalVectorSize, Operand::Rsize);
    g = legal(Opcode::Bind);
    g.hvsize = kBank;  // a whole bank is legal
    CHECK_FALSE(run(Opcode::Bind, g));
    g = legal(Opcode::MemLoad);
    g.hvsize = 0;  // MEMLD's size is WSIZE, not HVSIZE
    CHECK_FALSE(run(Opcode::MemLoad, g));
  }

  TEST_CASE("isa_check_rejects_unaligned_address_per_operand") {
    Registers g = legal(Opcode::Bind);
    g.rs2 = bank(1) + 4;
    expect(Opcode::Bind, g, ExcCode::IllegalAddress, Operand::Rs2);
    g = legal(Opcode::Bind);
    g.rd = bank(2) + 8;
    expect(Opcode::Bind, g, ExcCode::IllegalAddress, Operand::Rd);
    g = legal(Opcode::MemLoad);
    g.rs1 = bank(0) + 4;
    expect(Opcode::MemLoad, g, ExcCode::IllegalAddress, Operand::Rs1);
  }

  TEST_CASE("isa_check_rejects_bank_beyond_spm_num") {
    Registers g = legal(Opcode::Bind);
    g.rs1 = bank(4);
    expect(Opcode::Bind, g, ExcCode::IllegalAddress, Operand::Rs1);
    g.rs1 = bank(9);
    g.rd = bank(7);  // RS1 is reported first
    expect(Opcode::Bind, g, ExcCode::IllegalAddress, Operand::Rs1);
    g = legal(Opcode::Permute);
    g.rs2 = 0xFFFFFFFFu;  // a scalar is not an address
    CHECK_FALSE(run(Opcode::Permute, g));
    g = legal(Opcode::MemLoad);
    g.rs2 = bank(0);
    g.rd = bank(9);  // MEMLD reads only RS1 and WSIZE
    CHECK_FALSE(run(Opcode::MemLoad, g));
  }

  TEST_CASE("isa_check_rejects_footprint_crossing_bank") {
    // BUNDLE with HVSIZE 128 B and CB 16: counters of 2048 B at offset 64512 end at 66560.
    Registers g = legal(Opcode::Bundle);
    g.hvsize = 128;
    g.rs1 = bank(0) + 64512;
    g.rd = bank(2);
    expect(Opcode::Bundle, g, ExcCode::ScratchpadOverflow, Operand::Rs1);
    g.rs1 = bank(0) + kBank - 2048;  // ending exactly at the end is legal
    CHECK_FALSE(run(Opcode::Bundle, g));
    g = legal(Opcode::Similarity);
    g.rd = bank(2) + kBank - 16;  // SIM writes 4 bytes: the last row is legal
    CHECK_FALSE(run(Opcode::Similarity, g));
    g = legal(Opcode::Search);
    g.rs2 = bank(1) + kBank - 64 * 2;  // 3 classes of 64 B from 128 B before the end
    expect(Opcode::Search, g, ExcCode::ScratchpadOverflow, Operand::Rs2);
    g = legal(Opcode::MemStore);
    g.rs1 = bank(3) + kBank - 32;
    expect(Opcode::MemStore, g, ExcCode::ScratchpadOverflow, Operand::Rs1);
  }

  TEST_CASE("isa_check_rejects_clip_n_above_max_counter") {
    Registers g = legal(Opcode::Clip);
    g.rs2 = 0xFFFF;
    CHECK_FALSE(run(Opcode::Clip, g));
    g.rs2 = 0;  // N = 0 is legal
    CHECK_FALSE(run(Opcode::Clip, g));
    g.rs2 = 0x10000;
    expect(Opcode::Clip, g, ExcCode::IllegalOperand, Operand::Rs2);
  }

  TEST_CASE("isa_check_rejects_search_zero_classes") {
    Registers g = legal(Opcode::Search);
    g.hvclass = 0;
    expect(Opcode::Search, g, ExcCode::IllegalOperand, Operand::Hvclass);
  }

  TEST_CASE("isa_check_rejects_same_bank_sources") {
    for (Opcode op : {Opcode::Bind, Opcode::Bundle, Opcode::Similarity, Opcode::Search}) {
      Registers g = legal(op);
      g.hvsize = 16;
      g.rs2 = bank(0, 100);
      expect(op, g, ExcCode::ReadSameScratchpad, Operand::Rs2);
    }
  }

  TEST_CASE("isa_check_allows_exact_alias") {
    Registers g = legal(Opcode::Bind);
    g.rd = g.rs1;
    CHECK_FALSE(run(Opcode::Bind, g));
    g.rd = g.rs2;
    CHECK_FALSE(run(Opcode::Bind, g));
    g = legal(Opcode::Bundle);
    g.rd = g.rs1;  // accumulation in place
    CHECK_FALSE(run(Opcode::Bundle, g));
    for (Opcode op : {Opcode::Similarity, Opcode::Search}) {
      g = legal(op);
      g.rd = g.rs1;
      CHECK_FALSE(run(op, g));
      g.rd = g.rs2;
      CHECK_FALSE(run(op, g));
    }
    g = legal(Opcode::Bind);
    g.rd = bank(1, 4);  // RD in the bank of a source without overlap is legal
    CHECK_FALSE(run(Opcode::Bind, g));
  }

  TEST_CASE("isa_check_rejects_partial_overlap_and_inplace_perm_clip") {
    Registers g = legal(Opcode::Bind);
    g.rd = g.rs1 + 16;
    expect(Opcode::Bind, g, ExcCode::WriteSameScratchpad, Operand::Rd);
    g = legal(Opcode::Bundle);
    g.rd = g.rs2;  // the hypervector source is not an accumulator
    expect(Opcode::Bundle, g, ExcCode::WriteSameScratchpad, Operand::Rd);
    g = legal(Opcode::Permute);
    g.rd = g.rs1;
    expect(Opcode::Permute, g, ExcCode::WriteSameScratchpad, Operand::Rd);
    g = legal(Opcode::Clip);
    g.rd = g.rs1 + 64;  // inside the counters
    expect(Opcode::Clip, g, ExcCode::WriteSameScratchpad, Operand::Rd);
    g = legal(Opcode::Similarity);
    g.rd = g.rs1 + 16;  // inside the query, not at its base
    expect(Opcode::Similarity, g, ExcCode::WriteSameScratchpad, Operand::Rd);
  }

  TEST_CASE("isa_check_priority_order") {
    Registers g = legal(Opcode::Bind);
    g.hvsize = 8;     // ILLEGAL_VECTOR_SIZE
    g.rs1 = bank(7);  // ILLEGAL_ADDRESS
    g.rs2 = bank(7);  // READ_SAME too
    CHECK(hdc::isa::check(0x3u, g, kCfg).code == ExcCode::IllegalInstruction);
    expect(Opcode::Bind, g, ExcCode::IllegalVectorSize, Operand::Hvsize);
    g.hvsize = 64;
    expect(Opcode::Bind, g, ExcCode::IllegalAddress, Operand::Rs1);
    g = legal(Opcode::Clip);
    g.rs1 = bank(0) + kBank - 64;  // counters cross the end
    g.rs2 = 0x10000;               // and N is illegal: overflow comes first
    expect(Opcode::Clip, g, ExcCode::ScratchpadOverflow, Operand::Rs1);
    g = legal(Opcode::Search);
    g.hvclass = 0;
    g.rs2 = bank(0, 8);  // same bank as RS1 too: ILLEGAL_OPERAND comes first
    expect(Opcode::Search, g, ExcCode::IllegalOperand, Operand::Hvclass);
    g = legal(Opcode::Bind);
    g.rs2 = bank(0, 8);
    g.rd = g.rs2 + 16;  // READ_SAME before WRITE_SAME
    expect(Opcode::Bind, g, ExcCode::ReadSameScratchpad, Operand::Rs2);
  }

  TEST_CASE("describe_exception_names_known_and_unknown_codes") {
    CHECK(hdc::isa::describe_exception(0x103) == "READ_SAME_SCRATCHPAD (0x103)");
    CHECK(hdc::isa::describe_exception(0x106) == "TLAST_MISMATCH (0x106)");
    CHECK(hdc::isa::describe_exception(0x1f0) == "unknown (0x1f0)");
    CHECK(contains(hdc::isa::describe_exception(0x110), "retired"));
    CHECK(hdc::isa::describe_exc_info(0x301) == "instruction BIND, operand RS2");
    CHECK(std::string(hdc::isa::to_string(Opcode::MemStore)) == "MEMSTR");
    CHECK(std::string(hdc::isa::to_string(ExcCode::TlastMismatch)) == "TLAST_MISMATCH");
    CHECK_FALSE(hdc::isa::decode_opcode(0x3));
    CHECK(*hdc::isa::decode_opcode(0x20) == Opcode::Search);
  }

  TEST_CASE("busy_cycles_follow_the_formulas") {
    // docs/microarchitecture.md section 12, here with R = 4 rows (64 B at SIMD 4) and CB 16.
    const auto cyc = [](Opcode op, Registers g) {
      return hdc::isa::busy_cycles({static_cast<std::uint32_t>(op), g}, kCfg);
    };
    CHECK(cyc(Opcode::Bind, legal(Opcode::Bind)) == 4 + 5);
    CHECK(cyc(Opcode::Bundle, legal(Opcode::Bundle)) == 4 * 16 + 5);
    CHECK(cyc(Opcode::Clip, legal(Opcode::Clip)) == 4 * 16 + 5);
    CHECK(cyc(Opcode::Permute, legal(Opcode::Permute)) == 4 + 4);  // k = 3 < R
    Registers g = legal(Opcode::Permute);
    g.rs2 = 4;  // k >= R: the division adds 33
    CHECK(cyc(Opcode::Permute, g) == 4 + 4 + 33);
    CHECK(cyc(Opcode::Similarity, legal(Opcode::Similarity)) == 4 + 7);
    CHECK(cyc(Opcode::Search, legal(Opcode::Search)) == 4 * 3 + 8);
    g = legal(Opcode::Bind);
    g.hvsize = 0;  // raises at issue: one cycle
    CHECK(cyc(Opcode::Bind, g) == 1);
    CHECK(hdc::isa::busy_cycles({0x3u, legal(Opcode::Bind)}, kCfg) == 0);
    CHECK(cyc(Opcode::MemLoad, legal(Opcode::MemLoad)) == 0);
  }

  TEST_CASE("isa_check_with_addr_width_32") {
    // one bank covering the 32-bit address space: every address is in bank 0 (hdcref: >> 32 = 0)
    const Config c32{4, 2, 16, 32};
    Registers g = legal(Opcode::Bind);
    g.rs1 = 0x00000000;
    g.rs2 = 0x80000000;
    g.rd = 0xC0000000;
    const auto r = hdc::isa::check(static_cast<std::uint32_t>(Opcode::Bind), g, c32);
    CHECK(r.code == ExcCode::ReadSameScratchpad);
    CHECK(r.operand == Operand::Rs2);
    g.hvsize = 0xFFFFFFF0u;  // a legal size in a 4 GiB bank, but RD + size crosses its end
    const auto p = hdc::isa::check(static_cast<std::uint32_t>(Opcode::Permute), g, c32);
    CHECK(p.code == ExcCode::ScratchpadOverflow);  // as hdcref.isa.check
    CHECK(p.operand == Operand::Rd);
  }

  TEST_CASE("golden_isa_check_matches_hdcref_isa") {
    const std::string path = std::string(HDC_TEST_DATA_DIR) + "/isa_cases.txt";
    std::ifstream in(path);
    REQUIRE_MESSAGE(in.good(), "missing " << path << " (sw/tests/tools/gen_isa_cases.py)");
    std::string line;
    std::size_t cases = 0, failures = 0, line_no = 0;
    while (std::getline(in, line)) {
      ++line_no;
      if (line.empty() || line[0] == '#') continue;
      std::istringstream ls(line);
      Config c;
      std::uint32_t instr = 0, code = 0, operand = 0;
      Registers g;
      ls >> c.simd >> c.spm_num >> c.counter_bits >> c.addr_width >> instr >> g.hvsize >> g.rs1 >>
          g.rs2 >> g.rd >> g.hvclass >> g.rsize >> g.wsize >> code >> operand;
      REQUIRE_MESSAGE(!ls.fail(), path << ":" << line_no << ": malformed");
      const hdc::isa::CheckResult r = hdc::isa::check(instr, g, c);
      const auto got_code = static_cast<std::uint32_t>(r.code);
      const std::uint32_t got_operand = r ? static_cast<std::uint32_t>(r.operand) : 0u;
      ++cases;
      if (got_code != code || got_operand != operand) {
        if (++failures <= 5) {
          FAIL_CHECK(path << ":" << line_no << ": hdcref " << code << "/" << operand << ", C++ "
                          << got_code << "/" << got_operand << " (" << r.detail << ")");
        }
      }
    }
    CHECK(failures == 0);
    CHECK(cases >= 4000);
  }
}
