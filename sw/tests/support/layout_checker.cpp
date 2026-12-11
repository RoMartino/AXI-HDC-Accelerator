// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
#include "support/layout_checker.hpp"

#include <algorithm>
#include <functional>
#include <map>
#include <set>

namespace hdc::testing {

std::vector<std::string> check_layout(const SpmLayout& layout) {
  std::vector<std::string> v;
  const SpmGeometry& g = layout.geometry();
  struct Region {
    std::uint64_t begin, end;
    std::string name;
  };
  std::vector<Region> regions;
  std::map<std::string, std::set<std::uint32_t>> banks_of;
  for (const SpmArray& a : layout.arrays()) {
    std::uint64_t placed = 0;
    std::uint32_t next_first = 0;
    for (const SpmSegment& s : a.segments) {
      const std::uint32_t addr = s.base.value();
      const std::uint32_t bank = addr >> g.addr_width;
      const std::uint32_t offset = addr & ((1u << g.addr_width) - 1u);
      if (bank != s.bank) v.push_back(a.name + ": segment bank field differs from its address");
      if (bank >= g.banks) v.push_back(a.name + ": segment in a bank that does not exist");
      if (offset % g.row_bytes != 0) v.push_back(a.name + ": segment not aligned to the row");
      const std::uint64_t len = static_cast<std::uint64_t>(s.count) * a.element_bytes;
      if (offset + len > g.bank_bytes)
        v.push_back(a.name + ": segment crosses the end of its bank");
      if (s.count == 0) v.push_back(a.name + ": empty segment");
      if (s.first != next_first)
        v.push_back(a.name + ": segments do not cover the elements in order");
      next_first = s.first + s.count;
      placed += s.count;
      regions.push_back(Region{addr, addr + len, a.name});
      banks_of[a.name].insert(bank);
    }
    if (placed != a.count) v.push_back(a.name + ": not every element is placed");
  }
  std::sort(regions.begin(), regions.end(),
            [](const Region& x, const Region& y) { return x.begin < y.begin; });
  for (std::size_t i = 1; i < regions.size(); ++i) {
    if (regions[i].begin < regions[i - 1].end)
      v.push_back(regions[i - 1].name + " overlaps " + regions[i].name);
  }
  for (const auto& p : layout.separations()) {
    for (std::uint32_t b : banks_of[p.first]) {
      if (banks_of[p.second].count(b) != 0)
        v.push_back(p.first + " and " + p.second + " share a bank");
    }
  }
  return v;
}

bool disjoint(const std::vector<std::uint32_t>& a, const std::vector<std::uint32_t>& b) {
  for (std::uint32_t x : a) {
    if (std::find(b.begin(), b.end(), x) != b.end()) return false;
  }
  return true;
}

std::optional<std::string> brute_force_fits(
    const SpmGeometry& g, const std::vector<SpmRequest>& requests,
    const std::vector<std::pair<std::string, std::string>>& separate) {
  const std::size_t n = requests.size();
  std::vector<std::vector<std::uint32_t>> counts(n, std::vector<std::uint32_t>(g.banks, 0));
  std::vector<std::uint64_t> used(g.banks, 0);
  auto index_of = [&](const std::string& name) {
    for (std::size_t i = 0; i < n; ++i) {
      if (requests[i].name == name) return i;
    }
    return n;
  };
  auto separations_ok = [&]() {
    for (const auto& p : separate) {
      const std::size_t a = index_of(p.first), b = index_of(p.second);
      for (std::uint32_t k = 0; k < g.banks; ++k) {
        if (counts[a][k] > 0 && counts[b][k] > 0) return false;
      }
    }
    return true;
  };
  std::function<bool(std::size_t)> place_array;
  // distributes the remaining elements of array i over banks k.., then moves to array i + 1
  std::function<bool(std::size_t, std::uint32_t, std::uint32_t)> distribute =
      [&](std::size_t i, std::uint32_t k, std::uint32_t left) -> bool {
    if (left == 0) return place_array(i + 1);
    if (k == g.banks) return false;
    const std::uint64_t e = requests[i].element_bytes;
    const std::uint32_t max_here =
        static_cast<std::uint32_t>(std::min<std::uint64_t>(left, (g.bank_bytes - used[k]) / e));
    for (std::uint32_t c = 0; c <= max_here; ++c) {
      if (!requests[i].splittable && c != 0 && c != left) continue;
      counts[i][k] = c;
      used[k] += c * e;
      if (distribute(i, k + 1, left - c)) return true;  // keep the solution in counts
      used[k] -= c * e;
      counts[i][k] = 0;
    }
    return false;
  };
  place_array = [&](std::size_t i) -> bool {
    if (i == n) return separations_ok();
    return distribute(i, 0, requests[i].count);
  };
  if (!place_array(0)) return std::nullopt;
  std::string out;
  for (std::size_t i = 0; i < n; ++i) {
    out += (i ? "; " : "") + requests[i].name + ":";
    for (std::uint32_t k = 0; k < g.banks; ++k) out += " " + std::to_string(counts[i][k]);
  }
  return out;
}

std::vector<std::string> check_instruction(const isa::Instruction& in, const SpmLayout& layout,
                                           std::uint32_t counter_bits) {
  std::vector<std::string> out;
  const std::uint32_t aw = layout.geometry().addr_width;
  const auto element_of = [&](std::uint32_t addr) -> const SpmArray* {
    for (const SpmArray& a : layout.arrays()) {
      for (std::uint32_t i = 0; i < a.count; ++i) {
        if (a.element(i).value() == addr) return &a;
      }
    }
    return nullptr;
  };
  const std::optional<isa::Opcode> op = isa::decode_opcode(in.instr);
  if (!op) return {"not an opcode"};
  const isa::Registers& g = in.regs;
  const bool two_sources = *op == isa::Opcode::Bind || *op == isa::Opcode::Bundle ||
                           *op == isa::Opcode::Similarity || *op == isa::Opcode::Search;
  const bool counters_src = *op == isa::Opcode::Bundle || *op == isa::Opcode::Clip;
  struct Range {
    std::uint32_t addr;
    std::uint64_t len;
  };
  std::vector<Range> sources;
  sources.push_back({g.rs1, counters_src ? std::uint64_t{g.hvsize} * counter_bits : g.hvsize});
  if (two_sources) {
    sources.push_back(
        {g.rs2, *op == isa::Opcode::Search ? std::uint64_t{g.hvclass} * g.hvsize : g.hvsize});
  }
  for (const Range& r : sources) {
    if (element_of(r.addr) == nullptr) out.push_back("source not at an element start");
  }
  if (element_of(g.rd) == nullptr) out.push_back("RD not at an element start");
  if (two_sources && (sources[0].addr >> aw) == (sources[1].addr >> aw))
    out.push_back("sources in the same bank");
  const std::uint64_t rd_len = *op == isa::Opcode::Bundle ? std::uint64_t{g.hvsize} * counter_bits
                               : (*op == isa::Opcode::Similarity || *op == isa::Opcode::Search)
                                   ? 4u
                                   : g.hvsize;
  for (std::size_t k = 0; k < sources.size(); ++k) {
    const Range& r = sources[k];
    const bool same_bank = (r.addr >> aw) == (g.rd >> aw);
    const bool overlap = same_bank && g.rd < r.addr + r.len && r.addr < g.rd + rd_len;
    const bool in_place = *op == isa::Opcode::Bundle && k == 0 && g.rd == r.addr;
    if (overlap && !in_place) out.push_back("RD overlaps a source");
  }
  return out;
}

}  // namespace hdc::testing
