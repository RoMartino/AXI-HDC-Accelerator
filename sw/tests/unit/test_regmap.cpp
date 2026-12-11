// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
//
// The K4 contract: the register map the library depends on (task 6.3.0), pinned against the
// generated header (rtl/regmap.yaml -> scripts/gen_regmap.py -> include/hdc/regmap.hpp).
#include <doctest/doctest.h>

#include <set>

#include "hdc/isa.hpp"
#include "hdc/regmap.hpp"

namespace r = hdc::regmap::reg;

TEST_SUITE("regmap") {
  TEST_CASE("regmap_v1_offsets_unchanged") {
    CHECK(r::hvsize::kOffset == 0x00u);
    CHECK(r::rs1::kOffset == 0x08u);
    CHECK(r::rs2::kOffset == 0x0Cu);
    CHECK(r::rd::kOffset == 0x10u);
    CHECK(r::instr::kOffset == 0x14u);
    CHECK(r::hvclass::kOffset == 0x18u);
    CHECK(r::rsize::kOffset == 0x20u);
    CHECK(r::wsize::kOffset == 0x24u);
    CHECK(r::simd::kOffset == 0x2Cu);
    CHECK(r::spm_num::kOffset == 0x30u);
    CHECK(r::perf_bundle::kOffset == 0x34u);
    CHECK(r::perf_bind::kOffset == 0x38u);
    CHECK(r::perf_sim::kOffset == 0x3Cu);
    CHECK(r::perf_clip::kOffset == 0x40u);
    CHECK(r::perf_perm::kOffset == 0x44u);
    CHECK(r::perf_search::kOffset == 0x48u);
    CHECK(r::test::kOffset == 0x7Cu);
  }

  TEST_CASE("regmap_new_registers_in_free_window") {
    const std::uint32_t offs[] = {
        r::id::kOffset,          r::version::kOffset,    r::config::kOffset,
        r::status::kOffset,      r::control::kOffset,    r::exc_code::kOffset,
        r::search_dist::kOffset, r::search_idx::kOffset, r::exc_info::kOffset};
    std::set<std::uint32_t> seen;
    for (std::uint32_t o : offs) {
      CHECK(o >= hdc::regmap::kNewFirstOffset);
      CHECK(o <= hdc::regmap::kNewLastOffset);
      CHECK(o % 4 == 0);
      seen.insert(o);
    }
    CHECK(seen.size() == sizeof(offs) / sizeof(offs[0]));
    CHECK(r::id::kMagicValue == 0x48444341u);  // "HDCA"
    CHECK(hdc::isa::kIdMagic == r::id::kMagicValue);
  }

  TEST_CASE("regmap_status_bits_distinct") {
    const hdc::regmap::Field bits[] = {r::status::kBusy, r::status::kDone, r::status::kError,
                                       r::status::kOverflow, r::status::kRejected};
    std::uint32_t all = 0;
    for (const auto& b : bits) {
      CHECK(b.width == 1u);
      CHECK((all & b.mask()) == 0u);
      all |= b.mask();
    }
    CHECK(all == 0x1Fu);
    // the W1C flags are exactly done|error|overflow|rejected: the driver clears what it saw
    CHECK(hdc::regmap::info(r::status::kOffset).w1c_mask == 0x1Eu);
  }

  TEST_CASE("regmap_config_fields_are_bytes") {
    // CONFIG of the Zybo bitstream (read on the board on 11/12/2026): 0x90100410.
    const std::uint32_t config = 0x90100410u;
    CHECK(r::config::kSimd.get(config) == 16u);
    CHECK(r::config::kSpmNum.get(config) == 4u);
    CHECK(r::config::kCounterBits.get(config) == 16u);
    CHECK(r::config::kAddrWidth.get(config) == 16u);
    CHECK(r::config::kPerfCounters.get(config) == 1u);
    hdc::regmap::Generics g;
    g.simd = 16;
    g.spm_num = 4;
    g.counter_bits = 16;
    g.addr_width = 16;
    g.perf_counters = true;
    CHECK(r::config::pack(g) == config);
  }

  TEST_CASE("regmap_exc_info_fields") {
    CHECK(r::exc_info::kOpcode.lsb == 0u);
    CHECK(r::exc_info::kOpcode.width == 8u);
    CHECK(r::exc_info::kOperand.lsb == 8u);
    CHECK(r::exc_info::kOperand.width == 4u);
    CHECK(hdc::isa::exc_info(hdc::regmap::opcode::kBind, hdc::isa::Operand::Rs2) == 0x301u);
    CHECK(hdc::isa::exc_info(0x3u, hdc::isa::Operand::Instr) == 0x500u);  // illegal: opcode 0
    CHECK(hdc::regmap::exc_code::kTlastMismatch == 0x106u);
  }
}
