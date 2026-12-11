// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
//
// Randomised driver-vs-reference test (task 6.3.6): random valid programs, allowed aliases
// included, run through Accelerator on the simulator and on a host model of the banks updated
// with hdc::ref; at the end every bank region must be equal.
#include <doctest/doctest.h>

#include <random>
#include <vector>

#include "hdc/accelerator.hpp"
#include "hdc/ops.hpp"
#include "hdc/regmap.hpp"
#include "support/sim_fixtures.hpp"

using hdc::Hypervector;
using hdc::SpmAddr;
using hdc::isa::Opcode;

namespace {

constexpr std::uint32_t kSpan = 1u << 16;  // bytes of every bank used by the program

struct HostModel {
  std::uint32_t aw, cb, simd;
  std::vector<std::vector<std::uint32_t>> banks;
  std::vector<std::uint32_t> read(std::uint32_t addr, std::uint32_t bytes) const {
    const auto& b = banks[addr >> aw];
    const std::uint32_t w = (addr & ((1u << aw) - 1u)) / 4u;
    const auto first = b.begin() + static_cast<std::ptrdiff_t>(w);
    return std::vector<std::uint32_t>(first, first + static_cast<std::ptrdiff_t>(bytes / 4u));
  }
  void write(std::uint32_t addr, hdc::Span<const std::uint32_t> v) {
    auto& b = banks[addr >> aw];
    std::copy(v.begin(), v.end(),
              b.begin() + static_cast<std::ptrdiff_t>((addr & ((1u << aw) - 1u)) / 4u));
  }
  Hypervector hv(std::uint32_t addr, std::uint32_t hvsize) const {
    return Hypervector::from_words(hvsize * 8, read(addr, hvsize));
  }
  void apply(Opcode op, const hdc::isa::Registers& g) {
    const std::uint32_t dim = g.hvsize * 8;
    switch (op) {
      case Opcode::Bind:
        write(g.rd, hdc::ref::bind(hv(g.rs1, g.hvsize), hv(g.rs2, g.hvsize)).words());
        break;
      case Opcode::Bundle: {
        hdc::CounterVector c = hdc::CounterVector::from_words(dim, cb, read(g.rs1, g.hvsize * cb));
        hdc::ref::bundle(c, hv(g.rs2, g.hvsize));
        write(g.rd, c.words());
        break;
      }
      case Opcode::Clip: {
        const hdc::CounterVector c =
            hdc::CounterVector::from_words(dim, cb, read(g.rs1, g.hvsize * cb));
        write(g.rd, hdc::ref::clip(c, g.rs2).words());
        break;
      }
      case Opcode::Permute:
        write(g.rd, hdc::ref::permute(hv(g.rs1, g.hvsize), g.rs2, simd).words());
        break;
      case Opcode::Similarity: {
        const std::uint32_t d = hdc::ref::hamming(hv(g.rs1, g.hvsize), hv(g.rs2, g.hvsize));
        write(g.rd, hdc::Span<const std::uint32_t>(&d, 1));
        break;
      }
      case Opcode::Search: {
        std::vector<Hypervector> cl;
        for (std::uint32_t k = 0; k < g.hvclass; ++k)
          cl.push_back(hv(g.rs2 + k * g.hvsize, g.hvsize));
        const hdc::SearchResult s = hdc::ref::search(hv(g.rs1, g.hvsize), cl);
        write(g.rd, hdc::Span<const std::uint32_t>(&s.index, 1));
        break;
      }
      default:
        break;
    }
  }
};

std::uint64_t footprint_src1(Opcode op, const hdc::isa::Registers& g, std::uint32_t cb) {
  return (op == Opcode::Bundle || op == Opcode::Clip) ? std::uint64_t{g.hvsize} * cb : g.hvsize;
}

}  // namespace

TEST_SUITE("accelerator_random") {
  TEST_CASE("random_programs_match_ref_on_sim") {
    std::mt19937_64 rng(20261211);
    std::size_t total = 0;
    for (std::uint32_t simd : {4u, 8u, 16u, 32u}) {
      for (std::uint32_t cb : {4u, 8u, 16u}) {
        for (std::uint32_t aw : {16u, 20u}) {
          hdc::sim::SimConfig c{simd, 4, cb, aw};
          auto b = hdc::testing::make_sim_board(c);
          b.sys->set_recording(false);
          const hdc::isa::Config cfg{simd, 4, cb, aw};
          const std::uint32_t row = 4 * simd;
          HostModel m{aw, cb, simd, {}};
          m.banks.assign(4, std::vector<std::uint32_t>((1u << aw) / 4, 0u));
          for (std::uint32_t bank = 0; bank < 4; ++bank) {
            const auto w = hdc::testing::random_words(rng, kSpan / 4);
            b.acc.load(SpmAddr(bank << aw), w);
            m.write(bank << aw, w);
          }
          int done = 0;
          while (done < 300) {
            const Opcode ops[] = {Opcode::Bind,    Opcode::Bundle,     Opcode::Clip,
                                  Opcode::Permute, Opcode::Similarity, Opcode::Search};
            const Opcode op = ops[rng() % 6];
            hdc::isa::Registers g;
            g.hvsize = row * (1 + static_cast<std::uint32_t>(rng() % 4));
            const auto addr = [&] {
              const std::uint32_t bank = static_cast<std::uint32_t>(rng() % 4);
              return (bank << aw) | (row * static_cast<std::uint32_t>(rng() % (kSpan / row)));
            };
            g.rs1 = addr();
            g.rs2 = addr();
            g.rd = addr();
            g.hvclass = 1 + static_cast<std::uint32_t>(rng() % 4);
            if (op == Opcode::Clip) g.rs2 = static_cast<std::uint32_t>(rng() % (1u << cb));
            if (op == Opcode::Permute) g.rs2 = static_cast<std::uint32_t>(rng());
            const std::uint32_t alias = static_cast<std::uint32_t>(rng() % 8);
            if (alias == 0) g.rd = g.rs1;
            if (alias == 1 && op != Opcode::Clip && op != Opcode::Permute) g.rd = g.rs2;
            // keep every footprint inside the compared span of its bank
            const auto inside = [&](std::uint32_t a, std::uint64_t len) {
              return (a & ((1u << aw) - 1u)) + len <= kSpan;
            };
            const std::uint64_t rd_len = op == Opcode::Bundle ? std::uint64_t{g.hvsize} * cb
                                         : (op == Opcode::Similarity || op == Opcode::Search)
                                             ? 4u
                                             : g.hvsize;
            const std::uint64_t rs2_len =
                op == Opcode::Search ? std::uint64_t{g.hvclass} * g.hvsize : g.hvsize;
            if (!inside(g.rs1, footprint_src1(op, g, cb)) || !inside(g.rd, rd_len) ||
                ((op != Opcode::Clip && op != Opcode::Permute) && !inside(g.rs2, rs2_len)))
              continue;
            if (hdc::isa::check(static_cast<std::uint32_t>(op), g, cfg)) continue;
            b.acc.set_dimension(g.hvsize * 8);
            switch (op) {
              case Opcode::Bind:
                b.acc.bind(SpmAddr(g.rd), SpmAddr(g.rs1), SpmAddr(g.rs2));
                break;
              case Opcode::Bundle:
                b.acc.bundle(SpmAddr(g.rd), SpmAddr(g.rs1), SpmAddr(g.rs2));
                break;
              case Opcode::Clip:
                b.acc.clip(SpmAddr(g.rd), SpmAddr(g.rs1), g.rs2);
                break;
              case Opcode::Permute:
                b.acc.permute(SpmAddr(g.rd), SpmAddr(g.rs1), g.rs2);
                break;
              case Opcode::Similarity:
                b.acc.similarity(SpmAddr(g.rd), SpmAddr(g.rs1), SpmAddr(g.rs2));
                break;
              case Opcode::Search:
                (void)b.acc.search(SpmAddr(g.rd), SpmAddr(g.rs1), SpmAddr(g.rs2), g.hvclass);
                break;
              default:
                break;
            }
            m.apply(op, g);
            ++done;
          }
          total += static_cast<std::size_t>(done);
          for (std::uint32_t bank = 0; bank < 4; ++bank) {
            std::vector<std::uint32_t> got(kSpan / 4);
            b.acc.store(SpmAddr(bank << aw), got);
            CHECK_MESSAGE(got == m.read(bank << aw, kSpan),
                          "SIMD " << simd << " CB " << cb << " AW " << aw << " bank " << bank);
          }
          CHECK(b.sim().rejected_count() == 0);
        }
      }
    }
    CHECK(total == 24u * 300u);
  }
}
