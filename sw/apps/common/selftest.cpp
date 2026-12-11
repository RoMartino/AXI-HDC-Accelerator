// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
#include "common/selftest.hpp"

#include <sys/wait.h>
#include <unistd.h>

#include <algorithm>
#include <csignal>
#include <random>
#include <sstream>

#include "common/cli.hpp"
#include "hdc/error.hpp"
#include "hdc/hw/dma.hpp"
#include "hdc/ops.hpp"
#include "hdc/regmap.hpp"

namespace hdc::app {

namespace r = regmap::reg;

namespace {

using Words = std::vector<std::uint32_t>;

std::string hex(std::uint64_t v) {
  std::ostringstream os;
  os << "0x" << std::hex << v;
  return os.str();
}

/// State shared by the sections.
class Engine {
 public:
  Engine(Accelerator& acc, const SelftestOptions& o)
      : acc_(acc), o_(o), rng_(o.seed), cfg_(acc.isa_config()), info_(acc.info()) {
    const std::vector<std::uint32_t> wanted =
        o.dims.empty() ? std::vector<std::uint32_t>{1024, 4096, 16384} : o.dims;
    for (std::uint32_t d : wanted) {
      if (d != 0 && d % 8 == 0 && (d / 8) % cfg_.row_bytes() == 0 && d / 8 <= cfg_.bank_bytes())
        dims_.push_back(d);
    }
    if (dims_.empty())
      throw Error(Errc::InvalidArgument, "selftest: no dimension fits the hardware");
  }

  SectionResult run(const std::string& name);

 private:
  using Check = std::function<void(SectionResult&)>;
  std::uint32_t pick(std::uint32_t n) { return static_cast<std::uint32_t>(rng_() % n); }
  Words random_words(std::size_t n) {
    Words w(n);
    for (auto& x : w) x = static_cast<std::uint32_t>(rng_());
    return w;
  }
  std::uint32_t bank_bytes() const { return static_cast<std::uint32_t>(cfg_.bank_bytes()); }
  /// A row-aligned address in `bank` with `len` bytes free after it.
  SpmAddr place(std::uint32_t bank, std::uint64_t len) {
    const std::uint32_t row = cfg_.row_bytes();
    const std::uint64_t slots = (bank_bytes() - len) / row + 1;
    const std::uint32_t off = static_cast<std::uint32_t>((rng_() % slots) * row);
    return SpmAddr((bank << cfg_.addr_width) | off);
  }
  /// Three different banks (sources a, b; destination c), or nothing with fewer than 3 banks.
  bool banks(std::uint32_t& a, std::uint32_t& b, std::uint32_t& c) {
    if (cfg_.spm_num < 3) return false;
    a = pick(cfg_.spm_num);
    b = (a + 1 + pick(cfg_.spm_num - 1)) % cfg_.spm_num;
    do {
      c = pick(cfg_.spm_num);
    } while (c == a || c == b);
    return true;
  }
  std::uint32_t dim_for(std::uint64_t per_dim_bytes_factor) {
    // a dimension whose footprint (dim/8 * factor) fits a bank
    std::vector<std::uint32_t> ok;
    for (std::uint32_t d : dims_)
      if (static_cast<std::uint64_t>(d / 8) * per_dim_bytes_factor <= bank_bytes()) ok.push_back(d);
    if (ok.empty()) return 0;
    return ok[pick(static_cast<std::uint32_t>(ok.size()))];
  }
  Hypervector load_hv(SpmAddr at, std::uint32_t dim) {
    Words w = random_words(dim / 32);
    acc_.load(at, w);
    return Hypervector::from_words(dim, std::move(w));
  }
  Hypervector store_hv(SpmAddr at, std::uint32_t dim) {
    Words w(dim / 32);
    acc_.store(at, w);
    return Hypervector::from_words(dim, std::move(w));
  }
  static void fail(SectionResult& s, const std::string& what) {
    if (s.failures++ == 0) s.first_failure = what;
  }
  void cases(SectionResult& s, std::uint32_t n, const std::function<void(std::uint32_t)>& one);

  void registers(SectionResult& s);
  void load_store(SectionResult& s);
  void op_section(SectionResult& s, isa::Opcode op);
  void perm_raw(SectionResult& s);
  void back_to_back(SectionResult& s);
  void overflow(SectionResult& s);
  void exceptions(SectionResult& s);
  void rejected(SectionResult& s);
  void aliases(SectionResult& s);
  void tlast_recovery(SectionResult& s);
  void perf(SectionResult& s);
  void stress(SectionResult& s);
  void buffer_mapping(SectionResult& s);

  Accelerator& acc_;
  SelftestOptions o_;
  std::mt19937_64 rng_;
  isa::Config cfg_;
  HardwareInfo info_;
  std::vector<std::uint32_t> dims_;
};

void Engine::cases(SectionResult& s, std::uint32_t n,
                   const std::function<void(std::uint32_t)>& one) {
  for (std::uint32_t i = 0; i < n; ++i) {
    ++s.cases;
    try {
      one(i);
    } catch (const Error& e) {
      fail(s, "case " + std::to_string(i) + ": " + to_string(e.code()) + ": " + e.what());
      try {
        acc_.recover_stream_path();
      } catch (const Error&) {
        return;
      }
    }
  }
}

void Engine::registers(SectionResult& s) {
  hw::RegisterBus& b = acc_.unsafe_registers();
  std::vector<std::uint32_t> patterns{0u, 0xFFFFFFFFu, 0xA5A5A5A5u, 0x5A5A5A5Au, 0x48444341u};
  for (std::uint32_t i = 0; i < 32; ++i) patterns.push_back(1u << i);
  for (std::uint32_t p : patterns) {
    ++s.cases;
    b.write32(r::test::kOffset, p);
    const std::uint32_t got = b.read32(r::test::kOffset);
    if (got != p) fail(s, "TEST wrote " + hex(p) + " read " + hex(got));
  }
  b.write32(r::test::kOffset, 0);
  const struct {
    std::uint32_t off, want;
    const char* name;
  } fixed[] = {{r::id::kOffset, isa::kIdMagic, "ID"},
               {0x04, 0, "reserved 0x04"},
               {0x1C, 0, "reserved 0x1C"},
               {0x28, 0, "reserved 0x28"},
               {0x70, 0, "reserved 0x70"},
               {0x74, 0, "reserved 0x74"},
               {0x78, 0, "reserved 0x78"},
               {r::simd::kOffset, info_.simd, "SIMD"},
               {r::spm_num::kOffset, info_.spm_num, "SPM_NUM"}};
  for (const auto& f : fixed) {
    ++s.cases;
    const std::uint32_t got = b.read32(f.off);
    if (got != f.want)
      fail(s, std::string(f.name) + " reads " + hex(got) + ", expected " + hex(f.want));
  }
  ++s.cases;
  const Status st = acc_.status();
  if (st.raw != 0 || st.exception_code != 0) fail(s, "STATUS not clear at rest: " + hex(st.raw));
  s.info = "CONFIG=" + hex(b.read32(r::config::kOffset)) +
           " VERSION=" + hex(b.read32(r::version::kOffset));
}

void Engine::load_store(SectionResult& s) {
  const std::uint32_t row = cfg_.row_bytes();
  cases(s, o_.cases, [&](std::uint32_t i) {
    // sizes from one row to a whole bank, biased to small ones
    const std::uint32_t max_rows = bank_bytes() / row;
    std::uint32_t rows =
        i % 10 == 0 ? max_rows : 1 + pick(std::min(max_rows, i % 3 == 0 ? max_rows : 64u));
    const SpmAddr at = place(pick(cfg_.spm_num), static_cast<std::uint64_t>(rows) * row);
    const Words w = random_words(static_cast<std::size_t>(rows) * row / 4);
    acc_.load(at, w);
    Words back(w.size());
    acc_.store(at, back);
    if (back != w) {
      std::size_t k = 0;
      while (back[k] == w[k]) ++k;
      fail(s, std::to_string(rows * row) + " B at " + hex(at.value()) + ": word " +
                  std::to_string(k) + " is " + hex(back[k]) + ", expected " + hex(w[k]));
    }
  });
}

void Engine::op_section(SectionResult& s, isa::Opcode op) {
  const std::uint32_t cb = cfg_.counter_bits;
  const std::uint32_t max_n = cb >= 32 ? 0xFFFFFFFFu : (1u << cb) - 1u;
  std::uint32_t a = 0, b = 0, c = 0;
  if (!banks(a, b, c)) {
    s.info = "needs 3 banks";
    return;
  }
  cases(s, o_.cases, [&](std::uint32_t) {
    banks(a, b, c);
    const bool counters = op == isa::Opcode::Bundle || op == isa::Opcode::Clip;
    const std::uint32_t dim = dim_for(counters ? cb : 1);
    if (dim == 0) return;
    acc_.set_dimension(dim);
    const std::uint32_t hv = dim / 8;
    const std::string where = std::string(isa::to_string(op)) + " D=" + std::to_string(dim);
    switch (op) {
      case isa::Opcode::Bind: {
        const SpmAddr x = place(a, hv), y = place(b, hv), rd = place(c, hv);
        const Hypervector X = load_hv(x, dim), Y = load_hv(y, dim);
        acc_.bind(rd, x, y);
        if (store_hv(rd, dim) != ref::bind(X, Y))
          fail(s, where + ": result differs from ref::bind");
        break;
      }
      case isa::Opcode::Bundle: {
        const SpmAddr cnt = place(a, std::uint64_t{hv} * cb), y = place(b, hv);
        const bool in_place = pick(2) == 0;
        const SpmAddr rd = in_place ? cnt : place(c, std::uint64_t{hv} * cb);
        Words cw = random_words(static_cast<std::size_t>(hv) * cb / 4);
        acc_.load(cnt, cw);
        CounterVector C = CounterVector::from_words(dim, cb, cw);
        const Hypervector Y = load_hv(y, dim);
        const bool hw_ovf = acc_.bundle(rd, cnt, y);
        const bool ref_ovf = ref::bundle(C, Y);
        Words back(cw.size());
        acc_.store(rd, back);
        if (CounterVector::from_words(dim, cb, back) != C)
          fail(s, where + ": counters differ from ref::bundle");
        if (hw_ovf != ref_ovf)
          fail(s, where + ": STATUS.overflow " + std::to_string(hw_ovf) + ", ref " +
                      std::to_string(ref_ovf));
        break;
      }
      case isa::Opcode::Clip: {
        const SpmAddr cnt = place(a, std::uint64_t{hv} * cb), rd = place(c, hv);
        const std::uint32_t n = pick(std::min(max_n, 2000u) + 1);
        CounterVector C(dim, cb);
        for (std::uint32_t i = 0; i < dim; ++i)
          C.set_counter(i, pick(std::min(max_n, 2 * n + 1) + 1));
        acc_.load(cnt, C.words());
        acc_.clip(rd, cnt, n);
        if (store_hv(rd, dim) != ref::clip(C, n))
          fail(s, where + " N=" + std::to_string(n) + ": result differs from ref::clip");
        break;
      }
      case isa::Opcode::Permute: {
        const SpmAddr x = place(a, hv), rd = place(c, hv);
        const Hypervector X = load_hv(x, dim);
        const std::uint32_t k = static_cast<std::uint32_t>(rng_());
        acc_.permute(rd, x, k);
        if (store_hv(rd, dim) != ref::permute(X, k, cfg_.simd))
          fail(s, where + " k=" + std::to_string(k) + ": result differs from ref::permute");
        break;
      }
      case isa::Opcode::Similarity: {
        const SpmAddr x = place(a, hv), y = place(b, hv), rd = place(c, cfg_.row_bytes());
        const Hypervector X = load_hv(x, dim);
        Hypervector Y = X;  // near X so distances cover small values too
        for (std::uint32_t i = 0, n = pick(dim + 1); i < n; ++i) Y.flip_bit(pick(dim));
        acc_.load(y, Y.words());
        const Words fill(cfg_.row_bytes() / 4, 0xDEADBEEFu);
        acc_.load(rd, fill);
        acc_.similarity(rd, x, y);
        Words row(cfg_.row_bytes() / 4);
        acc_.store(rd, row);
        if (row[0] != ref::hamming(X, Y))
          fail(s, where + ": distance " + std::to_string(row[0]) + ", ref " +
                      std::to_string(ref::hamming(X, Y)));
        if (!std::all_of(row.begin() + 1, row.end(),
                         [](std::uint32_t v) { return v == 0xDEADBEEFu; }))
          fail(s, where + ": SIM wrote more than one word");
        break;
      }
      case isa::Opcode::Search: {
        const std::uint32_t max_classes = std::max(1u, std::min(16u, bank_bytes() / hv));
        const std::uint32_t k = 1 + pick(max_classes);
        const SpmAddr q = place(a, hv), cls = place(b, std::uint64_t{k} * hv), rd = place(c, 4);
        std::vector<Hypervector> classes;
        Words all;
        for (std::uint32_t i = 0; i < k; ++i) {
          if (i > 0 && pick(4) == 0)
            classes.push_back(classes[pick(i)]);  // ties
          else
            classes.push_back(Hypervector::from_words(dim, random_words(dim / 32)));
          all.insert(all.end(), classes.back().words().begin(), classes.back().words().end());
        }
        acc_.load(cls, all);
        Hypervector Q = classes[pick(k)];
        for (std::uint32_t i = 0, n = pick(dim / 4 + 1); i < n; ++i) Q.flip_bit(pick(dim));
        acc_.load(q, Q.words());
        const SearchResult got = acc_.search(rd, q, cls, k);
        const SearchResult want = ref::search(Q, classes);
        if (got.index != want.index || got.distance != want.distance) {
          fail(s, where + " classes=" + std::to_string(k) + ": index/distance " +
                      std::to_string(got.index) + "/" + std::to_string(got.distance) + ", ref " +
                      std::to_string(want.index) + "/" + std::to_string(want.distance));
        }
        if (acc_.read_word(rd) != want.index) fail(s, where + ": index written at RD differs");
        break;
      }
      default:
        break;
    }
  });
}

void Engine::perm_raw(SectionResult& s) {
  std::uint32_t a = 0, b = 0, c = 0;
  if (!banks(a, b, c)) return;
  cases(s, std::max(1u, o_.cases / 4), [&](std::uint32_t i) {
    const std::uint32_t dim = dim_for(1);
    acc_.set_dimension(dim);
    const std::uint32_t hv = dim / 8, rows = hv / cfg_.row_bytes();
    const SpmAddr x = place(a, hv), rd = place(c, hv);
    const Hypervector X = load_hv(x, dim);
    const std::uint32_t k = i % 4 == 0   ? rows
                            : i % 4 == 1 ? 0xFFFFFFFFu
                                         : rows + static_cast<std::uint32_t>(rng_() % 1000000u);
    isa::Registers g;
    g.hvsize = hv;
    g.rs1 = x.value();
    g.rs2 = k;
    g.rd = rd.value();
    const Accelerator::RawResult res = acc_.execute_raw(regmap::opcode::kPerm, g);
    if (!res.status.done || res.status.error) {
      fail(s, "PERM k=" + std::to_string(k) + ": STATUS " + hex(res.status.raw));
      return;
    }
    if (store_hv(rd, dim) != ref::permute(X, k, cfg_.simd))
      fail(s, "PERM D=" + std::to_string(dim) + " raw k=" + std::to_string(k) +
                  " (R=" + std::to_string(rows) + "): differs from k mod R");
  });
}

void Engine::back_to_back(SectionResult& s) {
  if (cfg_.spm_num < 4) {
    s.info = "needs 4 banks";
    return;
  }
  const std::uint32_t cb = cfg_.counter_bits;
  cases(s, std::max(1u, o_.cases / 4), [&](std::uint32_t) {
    const std::uint32_t dim = dim_for(cb);
    acc_.set_dimension(dim);
    const std::uint32_t hv = dim / 8;
    const std::uint32_t aw = cfg_.addr_width;
    const SpmAddr x(0u << aw), y(1u << aw), z(2u << aw), cnt(3u << aw);
    const SpmAddr p(x.value() + hv), dist(y.value() + 2 * hv), proto(z.value() + hv),
        idx(z.value() + 2 * hv);
    const Hypervector X = load_hv(x, dim), Y = load_hv(y, dim);
    acc_.load(cnt, Words(static_cast<std::size_t>(hv) * cb / 4, 0u));
    // a chain without stores in between: every result feeds the next instruction
    acc_.bind(z, x, y);           // Z = X ^ Y
    acc_.bundle(cnt, cnt, z);     // C = Z
    acc_.bundle(cnt, cnt, x);     // C = Z + X
    acc_.bundle(cnt, cnt, z);     // C = 2Z + X
    acc_.permute(p, z, 1);        // P = perm(Z, 1)
    acc_.clip(proto, cnt, 3);     // T = clip(C, 3)
    acc_.similarity(dist, p, z);  // d = hamming(P, Z)  (sources in banks 0 and 2)
    const SearchResult sr = acc_.search(idx, x, y, 1);
    const Hypervector Z = ref::bind(X, Y);
    CounterVector C(dim, cb);
    ref::bundle(C, Z);
    ref::bundle(C, X);
    ref::bundle(C, Z);
    const Hypervector P = ref::permute(Z, 1, cfg_.simd), T = ref::clip(C, 3);
    if (store_hv(z, dim) != Z) fail(s, "BIND result in the chain");
    if (store_hv(p, dim) != P) fail(s, "PERM result in the chain");
    if (store_hv(proto, dim) != T) fail(s, "CLIP result in the chain");
    if (acc_.read_word(dist) != ref::hamming(P, Z)) fail(s, "SIM result in the chain");
    if (sr.distance != ref::hamming(X, Y) || sr.index != 0) fail(s, "SEARCH result in the chain");
  });
}

void Engine::overflow(SectionResult& s) {
  const std::uint32_t cb = cfg_.counter_bits;
  if (cb >= 32) {
    s.info = "COUNTER_BITS=32: no wrap to test";
    return;
  }
  cases(s, 4, [&](std::uint32_t i) {
    const std::uint32_t dim = dim_for(cb);
    acc_.set_dimension(dim);
    const std::uint32_t hv = dim / 8;
    const SpmAddr cnt(0u), ones(1u << cfg_.addr_width);
    CounterVector C(dim, cb);
    const std::uint32_t start = i % 2 == 0 ? (1u << cb) - 1u : (1u << cb) - 2u;
    for (std::uint32_t k = 0; k < dim; ++k) C.set_counter(k, start);
    acc_.load(cnt, C.words());
    acc_.load(ones, Words(hv / 4, 0xFFFFFFFFu));
    const bool ovf = acc_.bundle(cnt, cnt, ones);
    if (ovf != (i % 2 == 0))
      fail(s,
           "STATUS.overflow " + std::to_string(ovf) + " from counters at " + std::to_string(start));
    if (acc_.status().overflow) fail(s, "STATUS.overflow not cleared by the driver");
    Words back(C.words().size());
    acc_.store(cnt, back);
    const std::uint32_t want = (start + 1u) & ((1u << cb) - 1u);
    if (CounterVector::from_words(dim, cb, back).counter(dim - 1) != want)
      fail(s, "wrapped counter value");
  });
}

void Engine::exceptions(SectionResult& s) {
  const std::uint32_t aw = cfg_.addr_width, row = cfg_.row_bytes(), bank = bank_bytes();
  const std::uint32_t hv = row * 2;
  const auto at = [aw](std::uint32_t b, std::uint32_t off) { return (b << aw) | off; };
  struct Case {
    const char* name;
    std::uint32_t instr;
    isa::Registers g;
  };
  const auto regs = [&](std::uint32_t hvsize, std::uint32_t rs1, std::uint32_t rs2,
                        std::uint32_t rd, std::uint32_t hvclass = 1, std::uint32_t size = 0) {
    isa::Registers g;
    g.hvsize = hvsize;
    g.rs1 = rs1;
    g.rs2 = rs2;
    g.rd = rd;
    g.hvclass = hvclass;
    g.rsize = size;
    g.wsize = size;
    return g;
  };
  const std::uint32_t B0 = at(0, 0), B1 = at(1 % cfg_.spm_num, 0), B2 = at(2 % cfg_.spm_num, 0);
  std::vector<Case> list{
      {"opcode 0x00", 0x00, regs(hv, B0, B1, B2)},
      {"opcode 0x03", 0x03, regs(hv, B0, B1, B2)},
      {"opcode 0x81", 0x81, regs(hv, B0, B1, B2)},
      {"opcode 0x100", 0x100, regs(hv, B0, B1, B2)},
      {"HVSIZE 0", regmap::opcode::kBind, regs(0, B0, B1, B2)},
      {"HVSIZE partial row", regmap::opcode::kBind, regs(hv + 4, B0, B1, B2)},
      {"HVSIZE > bank", regmap::opcode::kPerm, regs(bank + row, B0, 1, B2)},
      {"RS1 bank >= SPM_NUM", regmap::opcode::kBind, regs(hv, at(cfg_.spm_num, 0), B1, B2)},
      {"RS2 unaligned", regmap::opcode::kSim, regs(hv, B0, B1 + 4, B2)},
      {"RD unaligned", regmap::opcode::kBind, regs(hv, B0, B1, B2 + 4)},
      {"RS1 counters cross bank", regmap::opcode::kBundle, regs(hv, at(0, bank - row), B1, B2)},
      {"RS2 classes cross bank", regmap::opcode::kSearch,
       regs(hv, B0, at(1 % cfg_.spm_num, bank - hv), B2, 3)},
      {"CLIP N = 2^CB", regmap::opcode::kClip,
       regs(hv, B0, cfg_.counter_bits >= 32 ? 0 : 1u << cfg_.counter_bits, B2)},
      {"SEARCH 0 classes", regmap::opcode::kSearch, regs(hv, B0, B1, B2, 0)},
      {"sources in one bank", regmap::opcode::kBind, regs(hv, B0, B0 + hv, B2)},
      {"BUNDLE sources in one bank", regmap::opcode::kBundle,
       regs(hv, B0, B0 + hv * cfg_.counter_bits, B2)},
      {"RD overlaps RS1", regmap::opcode::kBind, regs(hv, B0, B1, B0 + row)},
      {"PERM in place", regmap::opcode::kPerm, regs(hv, B0, 1, B0)},
      {"CLIP RD in counters", regmap::opcode::kClip, regs(hv, B0, 1, B0 + row)},
      {"BUNDLE RD = RS2", regmap::opcode::kBundle, regs(hv, B0, B1, B1)},
      {"MEMLD WSIZE 0", regmap::opcode::kMemld, regs(hv, B0, 0, 0, 1, 0)},
      {"MEMSTR RSIZE partial row", regmap::opcode::kMemstr, regs(hv, B0, 0, 0, 1, row + 4)},
      {"MEMLD crosses bank", regmap::opcode::kMemld, regs(hv, at(0, bank - row), 0, 0, 1, 2 * row)},
      {"MEMSTR bank >= SPM_NUM", regmap::opcode::kMemstr,
       regs(hv, at(cfg_.spm_num, 0), 0, 0, 1, row)},
  };
  for (const Case& c : list) {
    ++s.cases;
    const isa::CheckResult want = isa::check(c.instr, c.g, cfg_);
    if (!want) {
      fail(s, std::string(c.name) + ": not illegal for this configuration (test bug)");
      continue;
    }
    try {
      const Accelerator::RawResult got = acc_.execute_raw(c.instr, c.g);
      const std::uint32_t want_info = isa::exc_info(c.instr, want.operand);
      if (!got.status.error || got.status.done ||
          got.status.exception_code != static_cast<std::uint32_t>(want.code) ||
          got.status.exception_info != want_info) {
        fail(s, std::string(c.name) + ": hardware STATUS " + hex(got.status.raw) + " EXC_CODE " +
                    hex(got.status.exception_code) + " EXC_INFO " + hex(got.status.exception_info) +
                    ", isa::check " +
                    isa::describe_exception(static_cast<std::uint32_t>(want.code)) + " " +
                    hex(want_info));
      }
      const bool counted = isa::decode_opcode(c.instr) && c.instr != regmap::opcode::kMemld &&
                           c.instr != regmap::opcode::kMemstr;
      if (info_.perf_counters && got.perf_delta != (counted ? 1u : 0u))
        fail(s, std::string(c.name) + ": PERF grew by " + std::to_string(got.perf_delta));
      // the core is usable right away: a valid instruction without any reset
      isa::Registers ok = regs(hv, B0, B1, B2);
      const Accelerator::RawResult next = acc_.execute_raw(regmap::opcode::kBind, ok);
      if (!next.status.done || next.status.error)
        fail(s, std::string(c.name) + ": next instruction STATUS " + hex(next.status.raw));
    } catch (const Error& e) {
      fail(s, std::string(c.name) + ": " + e.what());
      acc_.recover_stream_path();
    }
  }
}

void Engine::rejected(SectionResult& s) {
  // A long BUNDLE (counters filling a bank: R*CB + 5 cycles), then INSTR again right away.
  const std::uint32_t cb = cfg_.counter_bits, aw = cfg_.addr_width;
  if (cfg_.spm_num < 2) return;
  const std::uint32_t hv =
      std::max(cfg_.row_bytes(), (bank_bytes() / cb) / cfg_.row_bytes() * cfg_.row_bytes());
  const std::uint32_t dim = hv * 8;
  const SpmAddr cnt(0u), y(1u << aw);
  ++s.cases;
  CounterVector C(dim, cb);
  for (std::uint32_t k = 0; k < dim; ++k) C.set_counter(k, pick(100));
  acc_.load(cnt, C.words());
  const Hypervector Y = load_hv(y, dim);
  hw::RegisterBus& b = acc_.unsafe_registers();
  b.write32(r::hvsize::kOffset, hv);
  b.write32(r::rs1::kOffset, cnt.value());
  b.write32(r::rs2::kOffset, y.value());
  b.write32(r::rd::kOffset, cnt.value());
  b.write32(r::instr::kOffset, regmap::opcode::kBundle);
  b.write32(r::instr::kOffset, regmap::opcode::kBind);  // while busy: must be rejected
  std::uint32_t st = 0;
  for (int i = 0; i < 1000000 && ((st = b.read32(r::status::kOffset)) & 1u) != 0; ++i) {
  }
  const std::uint32_t instr = b.read32(r::instr::kOffset);
  b.write32(r::status::kOffset, st & 0x1Eu);
  acc_.reset();  // the register cache of the driver no longer matches the registers
  if (st != 0x12u)
    fail(s, "STATUS after BUNDLE + INSTR while busy: " + hex(st) + ", expected done|rejected 0x12");
  if (instr != regmap::opcode::kBundle)
    fail(s, "INSTR reads " + hex(instr) + ", expected the BUNDLE");
  ref::bundle(C, Y);
  Words back(C.words().size());
  acc_.store(cnt, back);
  if (CounterVector::from_words(dim, cb, back) != C) fail(s, "the BUNDLE result is not exact");
  s.info = "BUNDLE of " + std::to_string(hv / cfg_.row_bytes() * cb + 5) + " cycles";
}

void Engine::aliases(SectionResult& s) {
  // The exact aliases the ISA allows (docs/register-map.md): BIND RD = RS1 or RS2; SIM and SEARCH
  // with RD at the base of a source, which overwrites word 0 of that source.
  std::uint32_t a = 0, b = 0, c = 0;
  if (!banks(a, b, c)) {
    s.info = "needs 3 banks";
    return;
  }
  const auto rest_equal = [](const Hypervector& got, const Hypervector& was) {
    for (std::size_t w = 1; w < got.words().size(); ++w)
      if (got.words()[w] != was.words()[w]) return false;
    return true;
  };
  cases(s, std::max(1u, o_.cases / 4), [&](std::uint32_t) {
    banks(a, b, c);
    const std::uint32_t dim = dim_for(1);
    acc_.set_dimension(dim);
    const std::uint32_t hv = dim / 8;
    const std::string d = " D=" + std::to_string(dim);
    const SpmAddr x = place(a, hv), y = place(b, hv);
    const Hypervector X = load_hv(x, dim), Y = load_hv(y, dim);
    acc_.bind(x, x, y);  // RD = RS1
    if (store_hv(x, dim) != ref::bind(X, Y)) fail(s, "BIND RD=RS1" + d);
    acc_.load(x, X.words());
    acc_.bind(y, x, y);  // RD = RS2
    if (store_hv(y, dim) != ref::bind(X, Y)) fail(s, "BIND RD=RS2" + d);
    acc_.load(y, Y.words());
    const std::uint32_t dist = ref::hamming(X, Y);
    acc_.similarity(x, x, y);  // RD = base of RS1: word 0 of x becomes the distance
    Hypervector got = store_hv(x, dim);
    if (got.words()[0] != dist || !rest_equal(got, X)) fail(s, "SIM RD=RS1" + d);
    acc_.load(x, X.words());
    acc_.similarity(y, x, y);  // RD = base of RS2
    got = store_hv(y, dim);
    if (got.words()[0] != dist || !rest_equal(got, Y)) fail(s, "SIM RD=RS2" + d);
    // SEARCH over k classes, RD at the query and at class 0
    const std::uint32_t k = 1 + pick(std::max(1u, std::min(8u, bank_bytes() / hv)));
    const SpmAddr q = place(a, hv), cls = place(b, std::uint64_t{k} * hv);
    std::vector<Hypervector> classes;
    Words all;
    for (std::uint32_t i = 0; i < k; ++i) {
      classes.push_back(Hypervector::from_words(dim, random_words(dim / 32)));
      all.insert(all.end(), classes.back().words().begin(), classes.back().words().end());
    }
    Hypervector Q = classes[pick(k)];
    for (std::uint32_t i = 0, n = pick(dim / 4 + 1); i < n; ++i) Q.flip_bit(pick(dim));
    const SearchResult want = ref::search(Q, classes);
    acc_.load(cls, all);
    acc_.load(q, Q.words());
    SearchResult r1 = acc_.search(q, q, cls, k);
    got = store_hv(q, dim);
    if (r1.index != want.index || r1.distance != want.distance || got.words()[0] != want.index ||
        !rest_equal(got, Q))
      fail(s, "SEARCH RD=RS1 (query)" + d + " classes=" + std::to_string(k));
    acc_.load(q, Q.words());
    r1 = acc_.search(cls, q, cls, k);
    got = store_hv(cls, dim);
    if (r1.index != want.index || r1.distance != want.distance || got.words()[0] != want.index ||
        !rest_equal(got, classes[0]))
      fail(s, "SEARCH RD=RS2 (class 0)" + d + " classes=" + std::to_string(k));
  });
}

void Engine::tlast_recovery(SectionResult& s) {
  // Stale packets in the input stream, as an aborted transfer leaves them: a packet is sent by the
  // DMA with no MEMLD waiting, then a normal load() must report it and recover the stream path,
  // and the next load must be exact. Cases: same length (the MEMLD ends with done before the DMA
  // starts), longer and shorter than WSIZE (TLAST_MISMATCH).
  namespace ax = hw::axidma;
  hw::RegisterBus& dma = acc_.unsafe_dma_registers();
  hw::MemoryWindow& tx = acc_.unsafe_tx_buffer();
  const std::uint32_t row = cfg_.row_bytes();
  if (tx.size() < 2u * row) return;
  struct Case {
    const char* name;
    std::uint32_t stale_rows, load_rows;
    Errc code;
    std::uint32_t hw_code;
  };
  const Case list[] = {
      {"stale packet of WSIZE", 1, 1, Errc::DmaError, 0},
      {"stale packet longer than WSIZE", 2, 1, Errc::HardwareException,
       regmap::exc_code::kTlastMismatch},
      {"stale packet shorter than WSIZE", 1, 2, Errc::HardwareException,
       regmap::exc_code::kTlastMismatch},
  };
  std::uint32_t idle = 0;
  for (const Case& c : list) {
    ++s.cases;
    const SpmAddr dst(pick(cfg_.spm_num) << cfg_.addr_width);
    const std::uint64_t gen = acc_.generation();
    // 1. the stale packet: TX buffer, then MM2S started by hand
    tx.write_words(0, Words(static_cast<std::size_t>(c.stale_rows) * row / 4, 0x0BAD0BADu));
    tx.sync_for_device();
    if ((dma.read32(ax::kMm2sDmasr) & ax::kSrHalted) != 0)
      dma.write32(ax::kMm2sDmacr, ax::kCrRunStop);
    dma.write32(ax::kMm2sDmasr, ax::kSrIrqs);
    dma.write32(ax::kMm2sSa, static_cast<std::uint32_t>(tx.phys_addr()));
    dma.write32(ax::kMm2sLength, c.stale_rows * row);
    const double t0 = now_seconds();
    while ((dma.read32(ax::kMm2sDmasr) & ax::kSrIdle) == 0 && now_seconds() - t0 < 0.01) {
    }
    idle += (dma.read32(ax::kMm2sDmasr) & ax::kSrIdle) != 0 ? 1u : 0u;
    // 2. a normal load must see it and recover
    const Words fresh = random_words(static_cast<std::size_t>(c.load_rows) * row / 4);
    try {
      acc_.load(dst, fresh);
      fail(s, std::string(c.name) + ": load() returned normally");
    } catch (const Error& e) {
      const std::string what = e.what();
      if (e.code() != c.code || e.hw_code() != c.hw_code ||
          what.find("stream path recovered") == std::string::npos || acc_.generation() == gen) {
        fail(s, std::string(c.name) + ": " + to_string(e.code()) + " " + what);
      }
    }
    // 3. the next transfer is exact
    const Words next = random_words(static_cast<std::size_t>(c.load_rows) * row / 4);
    acc_.load(dst, next);
    Words back(next.size());
    acc_.store(dst, back);
    if (back != next) fail(s, std::string(c.name) + ": the load after the recovery differs");
  }
  s.info =
      "stale packet fully sent by the DMA before the load in " + std::to_string(idle) + "/3 cases";
}

void Engine::perf(SectionResult& s) {
  if (!info_.perf_counters) {
    s.info = "no performance counters (CONFIG.perf_counters=0)";
    return;
  }
  std::uint32_t a = 0, b = 0, c = 0;
  if (!banks(a, b, c)) return;
  const std::uint32_t cb = cfg_.counter_bits, aw = cfg_.addr_width;
  for (std::uint32_t dim : dims_) {
    const std::uint32_t hv = dim / 8, rows = hv / cfg_.row_bytes();
    const bool fits_counters = static_cast<std::uint64_t>(hv) * cb <= bank_bytes();
    const auto R = [aw](std::uint32_t bank) { return bank << aw; };
    struct P {
      std::uint32_t op;
      isa::Registers g;
    };
    std::vector<P> list;
    const auto regs = [&](std::uint32_t rs1, std::uint32_t rs2, std::uint32_t rd,
                          std::uint32_t cls = 1) {
      isa::Registers g;
      g.hvsize = hv;
      g.rs1 = rs1;
      g.rs2 = rs2;
      g.rd = rd;
      g.hvclass = cls;
      return g;
    };
    list.push_back({regmap::opcode::kBind, regs(R(a), R(b), R(c))});
    list.push_back({regmap::opcode::kPerm, regs(R(a), 1, R(c))});
    list.push_back({regmap::opcode::kPerm, regs(R(a), rows + 1, R(c))});
    list.push_back({regmap::opcode::kSim, regs(R(a), R(b), R(c))});
    const std::uint32_t cls = std::min(4u, bank_bytes() / hv);
    list.push_back({regmap::opcode::kSearch, regs(R(a), R(b), R(c), cls)});
    if (fits_counters) {
      list.push_back({regmap::opcode::kBundle, regs(R(a), R(b), R(a))});
      list.push_back({regmap::opcode::kClip, regs(R(a), 1, R(c))});
    }
    for (const P& p : list) {
      ++s.cases;
      const Accelerator::RawResult res = acc_.execute_raw(p.op, p.g);
      const std::uint64_t want = isa::busy_cycles({p.op, p.g}, cfg_);
      if (!res.status.done || res.perf_delta != want) {
        fail(s, std::string(isa::to_string(static_cast<isa::Opcode>(p.op))) + " D=" +
                    std::to_string(dim) + ": PERF grew by " + std::to_string(res.perf_delta) +
                    ", formula " + std::to_string(want) + " (STATUS " + hex(res.status.raw) + ")");
      }
    }
  }
}

void Engine::stress(SectionResult& s) {
  const std::uint32_t row = cfg_.row_bytes();
  cases(s, o_.stress_iterations, [&](std::uint32_t) {
    const std::uint32_t rows = 1 + pick(std::min(bank_bytes() / row, 1024u));
    const SpmAddr at = place(pick(cfg_.spm_num), static_cast<std::uint64_t>(rows) * row);
    const Words w = random_words(static_cast<std::size_t>(rows) * row / 4);
    acc_.load(at, w);
    Words back(w.size());
    acc_.store(at, back);
    if (back != w)
      fail(s, std::to_string(rows * row) + " B at " + hex(at.value()) + " came back different");
  });
}

void Engine::buffer_mapping(SectionResult& s) {
  ++s.cases;
  const std::uintptr_t base = acc_.unsafe_tx_buffer().cpu_address();
  if (base == 0) {
    s.info = "host memory (simulated buffers)";
    return;
  }
  // An unaligned 32-bit load in a child process: SIGBUS means a Device/Strongly-ordered mapping,
  // success Normal memory (non-cacheable or write-combined with O_SYNC).
  const pid_t pid = ::fork();
  if (pid == 0) {
    const volatile std::uint32_t* p =
        reinterpret_cast<const volatile std::uint32_t*>(base + 1);  // NOLINT
    (void)*p;
    ::_exit(0);
  }
  int status = 0;
  if (pid < 0 || ::waitpid(pid, &status, 0) != pid) {
    s.info = "probe failed (fork/waitpid)";
    return;
  }
  if (WIFSIGNALED(status) && WTERMSIG(status) == SIGBUS) {
    s.info = "TX buffer " + hex(acc_.unsafe_tx_buffer().phys_addr()) +
             ": unaligned load -> SIGBUS: Device/Strongly-ordered mapping (outside kernel RAM)";
  } else if (WIFEXITED(status) && WEXITSTATUS(status) == 0) {
    s.info = "TX buffer " + hex(acc_.unsafe_tx_buffer().phys_addr()) +
             ": unaligned load accepted: Normal memory (non-cacheable/write-combined)";
  } else {
    s.info = "probe ended with status " + std::to_string(status);
  }
}

SectionResult Engine::run(const std::string& name) {
  SectionResult s;
  s.section = name;
  const double t0 = now_seconds();
  try {
    if (name == "registers")
      registers(s);
    else if (name == "load_store")
      load_store(s);
    else if (name == "bind")
      op_section(s, isa::Opcode::Bind);
    else if (name == "bundle")
      op_section(s, isa::Opcode::Bundle);
    else if (name == "clip")
      op_section(s, isa::Opcode::Clip);
    else if (name == "permute")
      op_section(s, isa::Opcode::Permute);
    else if (name == "similarity")
      op_section(s, isa::Opcode::Similarity);
    else if (name == "search")
      op_section(s, isa::Opcode::Search);
    else if (name == "perm_raw")
      perm_raw(s);
    else if (name == "back_to_back")
      back_to_back(s);
    else if (name == "overflow")
      overflow(s);
    else if (name == "exceptions")
      exceptions(s);
    else if (name == "rejected")
      rejected(s);
    else if (name == "aliases")
      aliases(s);
    else if (name == "tlast_recovery")
      tlast_recovery(s);
    else if (name == "perf")
      perf(s);
    else if (name == "stress_load_store")
      stress(s);
    else if (name == "buffer_mapping")
      buffer_mapping(s);
  } catch (const Error& e) {
    fail(s, std::string(to_string(e.code())) + ": " + e.what());
    try {
      acc_.recover_stream_path();
    } catch (const Error&) {
    }
  }
  s.seconds = now_seconds() - t0;
  return s;
}

}  // namespace

const std::vector<std::string>& selftest_sections() {
  static const std::vector<std::string> names{
      "registers", "load_store",        "bind",          "bundle",   "clip",
      "permute",   "similarity",        "search",        "perm_raw", "back_to_back",
      "overflow",  "exceptions",        "rejected",      "aliases",  "tlast_recovery",
      "perf",      "stress_load_store", "buffer_mapping"};
  return names;
}

std::vector<SectionResult> run_selftest(
    Accelerator& accelerator, const SelftestOptions& options,
    const std::function<void(const SectionResult&)>& on_section) {
  for (const std::string& n : options.only) {
    const auto& all = selftest_sections();
    if (std::find(all.begin(), all.end(), n) == all.end())
      throw Error(Errc::InvalidArgument, "selftest: unknown section '" + n + "'");
  }
  Engine engine(accelerator, options);
  std::vector<SectionResult> out;
  for (const std::string& n : selftest_sections()) {
    if (!options.only.empty() &&
        std::find(options.only.begin(), options.only.end(), n) == options.only.end())
      continue;
    out.push_back(engine.run(n));
    if (on_section) on_section(out.back());
  }
  return out;
}

std::string to_json(const SectionResult& r) {
  std::ostringstream os;
  os << "{\"section\":\"" << json_escape(r.section) << "\",\"cases\":" << r.cases
     << ",\"failures\":" << r.failures << ",\"first_failure\":";
  if (r.first_failure.empty())
    os << "null";
  else
    os << "\"" << json_escape(r.first_failure) << "\"";
  os << ",\"info\":";
  if (r.info.empty())
    os << "null";
  else
    os << "\"" << json_escape(r.info) << "\"";
  os << ",\"seconds\":" << r.seconds << "}";
  return os.str();
}

}  // namespace hdc::app
