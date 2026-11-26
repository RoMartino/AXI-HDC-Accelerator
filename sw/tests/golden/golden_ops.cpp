// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
//
// Golden handlers of the operations of plan task 6.1: bind, bundle, clip, permute, sim, search
// (plain and bulk), rng and next_below.
#include <cstdint>
#include <string>
#include <vector>

#include "golden/golden.hpp"
#include "hdc/ops.hpp"
#include "hdc/rng.hpp"

namespace hdc::testing {

namespace {

std::uint64_t seed_of(const std::vector<std::uint32_t>& w) {
  return static_cast<std::uint64_t>(w.at(0)) | (static_cast<std::uint64_t>(w.at(1)) << 32);
}

Hypervector hv_in(const HdcvecFile& f, const HdcvecCase& c, const std::string& name) {
  return Hypervector::from_words(f.config.d, words_of(c, c.in, name));
}

CounterVector acc_in(const HdcvecFile& f, const HdcvecCase& c) {
  return CounterVector::from_words(f.config.d, f.config.cb, words_of(c, c.in, "acc"));
}

std::uint32_t param32(const HdcvecCase& c, const std::string& key) {
  return static_cast<std::uint32_t>(c.params.at(key));
}

// ---- bulk input generation: python/hdcref/vectors.py, "Bulk cases" ----

struct Bulk {
  std::uint32_t d;
  std::uint64_t seed;
  std::uint64_t count;
};

Bulk bulk_of(const HdcvecCase& c) {
  return Bulk{static_cast<std::uint32_t>(c.params.at("d")), c.params.at("seed"),
              c.params.at("count")};
}

Hypervector toggled(Hypervector hv, const std::vector<std::uint32_t>& p, std::uint32_t t) {
  for (std::uint32_t i = 0; i < t; ++i) hv.flip_bit(p[i]);
  return hv;
}

Hypervector not_of(const Hypervector& a) {
  std::vector<std::uint32_t> w(a.words().begin(), a.words().end());
  for (auto& x : w) x = ~x;
  return Hypervector::from_words(a.dim(), std::move(w));
}

CounterVector counters_of_hv(const Hypervector& w, std::uint32_t d, std::uint32_t cb) {
  return CounterVector::from_words(d, cb,
                                   std::vector<std::uint32_t>(w.words().begin(), w.words().end()));
}

// Counter values <-> natural-layout words, without per-counter bounds checks (speed of the bulk
// cases in a Debug + sanitizer build).
std::vector<std::uint32_t> unpack(const CounterVector& c) {
  const std::uint32_t cb = c.counter_bits(), per = 32 / cb, max = c.max_counter();
  std::vector<std::uint32_t> v(c.dim());
  for (std::uint32_t i = 0; i < c.dim(); ++i) v[i] = (c.words()[i / per] >> ((i % per) * cb)) & max;
  return v;
}

CounterVector pack(const std::vector<std::uint32_t>& v, std::uint32_t cb) {
  const std::uint32_t per = 32 / cb;
  std::vector<std::uint32_t> w(v.size() / per, 0);
  for (std::size_t i = 0; i < v.size(); ++i) w[i / per] |= v[i] << ((i % per) * cb);
  return CounterVector::from_words(static_cast<std::uint32_t>(v.size()), cb, std::move(w));
}

std::uint32_t bit_of(const Hypervector& z, std::uint32_t i) {
  return (z.words()[i / 32] >> (i % 32)) & 1u;
}

std::uint32_t bulk_bind(const HdcvecFile&, const HdcvecCase& c) {
  const Bulk b = bulk_of(c);
  std::uint32_t crc = 0;
  for (std::uint64_t j = 0; j < b.count; ++j) {
    Xoshiro128ss g(b.seed + j);
    const Hypervector x = g.random_hv(b.d), y = g.random_hv(b.d);
    crc = crc_words(crc, ref::bind(x, y).words());
  }
  return crc;
}

std::uint32_t bulk_sim(const HdcvecFile&, const HdcvecCase& c) {
  const Bulk b = bulk_of(c);
  std::uint32_t crc = 0;
  for (std::uint64_t j = 0; j < b.count; ++j) {
    Xoshiro128ss g(b.seed + j);
    const Hypervector a = g.random_hv(b.d);
    const std::uint32_t m = g.next_below(4);
    const Hypervector r = g.random_hv(b.d);
    const std::uint32_t t = g.next_below(17);
    std::vector<std::uint32_t> p(16);
    for (auto& x : p) x = g.next_below(b.d);
    const Hypervector bb = m == 0 ? a : m == 1 ? not_of(a) : m == 2 ? toggled(a, p, t) : r;
    crc = crc_u32(crc, ref::hamming(a, bb));
  }
  return crc;
}

std::uint32_t bulk_bundle(const HdcvecFile& f, const HdcvecCase& c) {
  const Bulk b = bulk_of(c);
  const std::uint32_t cb = f.config.cb;
  std::uint32_t crc = 0;
  for (std::uint64_t j = 0; j < b.count; ++j) {
    Xoshiro128ss g(b.seed + j);
    const std::uint32_t m = g.next_below(4);
    const Hypervector w = g.random_hv(b.d * cb), z = g.random_hv(b.d), hv = g.random_hv(b.d);
    CounterVector acc(b.d, cb);
    if (m == 0) {
      acc = counters_of_hv(w, b.d, cb);
    } else if (m == 1) {
      acc = CounterVector::from_words(b.d, cb,
                                      std::vector<std::uint32_t>(acc.num_words(), 0xFFFFFFFFu));
    } else if (m == 3) {
      std::vector<std::uint32_t> v(b.d);
      for (std::uint32_t i = 0; i < b.d; ++i) v[i] = acc.max_counter() - bit_of(z, i);
      acc = pack(v, cb);
    }
    const bool overflow = ref::bundle(acc, hv);
    crc = crc_words(crc, acc.words());
    crc = crc_u32(crc, overflow ? 1u : 0u);
  }
  return crc;
}

std::uint32_t bulk_clip(const HdcvecFile& f, const HdcvecCase& c) {
  const Bulk b = bulk_of(c);
  const std::uint32_t cb = f.config.cb;
  std::uint32_t crc = 0;
  for (std::uint64_t j = 0; j < b.count; ++j) {
    Xoshiro128ss g(b.seed + j);
    const std::uint32_t n = g.next_below(1ull << cb);
    const std::uint32_t m = g.next_below(3);
    const Hypervector w = g.random_hv(b.d * cb), z = g.random_hv(b.d);
    CounterVector acc = counters_of_hv(w, b.d, cb);
    if (m == 1) {
      std::vector<std::uint32_t> v = unpack(acc);
      for (auto& x : v) x = static_cast<std::uint32_t>(x % (static_cast<std::uint64_t>(n) + 1));
      acc = pack(v, cb);
    } else if (m == 2) {
      std::vector<std::uint32_t> v(b.d);
      for (std::uint32_t i = 0; i < b.d; ++i) v[i] = (n >> 1) + bit_of(z, i);
      acc = pack(v, cb);
    }
    crc = crc_words(crc, ref::clip(acc, n).words());
  }
  return crc;
}

std::uint32_t bulk_permute(const HdcvecFile& f, const HdcvecCase& c) {
  const Bulk b = bulk_of(c);
  const std::uint32_t simd = f.config.simd;
  const std::uint32_t rows = b.d / (32 * simd);
  std::uint32_t crc = 0;
  for (std::uint64_t j = 0; j < b.count; ++j) {
    Xoshiro128ss g(b.seed + j);
    const std::uint32_t m = g.next_below(3);
    const std::uint32_t k0 = g.next_below(rows);
    const std::uint32_t k1 = g.next_below(3ull * rows);
    const std::uint32_t k2 = g.next_u32();
    const Hypervector hv = g.random_hv(b.d);
    const std::uint32_t k = m == 0 ? k0 : m == 1 ? rows + k1 : k2;
    crc = crc_words(crc, ref::permute(hv, k, simd).words());
  }
  return crc;
}

std::uint32_t bulk_search(const HdcvecFile&, const HdcvecCase& c) {
  const Bulk b = bulk_of(c);
  std::uint32_t crc = 0;
  for (std::uint64_t j = 0; j < b.count; ++j) {
    Xoshiro128ss g(b.seed + j);
    const std::uint32_t count = 1 + g.next_below(8);
    std::vector<Hypervector> cls;
    for (int i = 0; i < 8; ++i) cls.push_back(g.random_hv(b.d));
    const std::uint32_t m = g.next_below(3);
    const std::uint32_t i = g.next_below(count);
    const std::uint32_t jj = g.next_below(count);
    const std::uint32_t t = g.next_below(17);
    std::vector<std::uint32_t> p(16);
    for (auto& x : p) x = g.next_below(b.d);
    const Hypervector r = g.random_hv(b.d);
    if (m == 2) cls[jj] = cls[i];
    const Hypervector query = m == 0 ? r : toggled(cls[i], p, t);
    cls.resize(count);
    const SearchResult res = ref::search(query, cls);
    crc = crc_u32(crc, res.index);
    crc = crc_u32(crc, res.distance);
  }
  return crc;
}

// ---- plain handlers ----

std::string plain_bind(const HdcvecFile& f, const HdcvecCase& c) {
  return compare_words("rd", ref::bind(hv_in(f, c, "a"), hv_in(f, c, "b")).words(),
                       words_of(c, c.out, "rd"));
}

std::string plain_bundle(const HdcvecFile& f, const HdcvecCase& c) {
  CounterVector acc = acc_in(f, c);
  const bool overflow = ref::bundle(acc, hv_in(f, c, "hv"));
  return compare_words("rd", acc.words(), words_of(c, c.out, "rd")) +
         compare_int("overflow", overflow ? 1 : 0, c.out_int.at("overflow"));
}

std::string plain_clip(const HdcvecFile& f, const HdcvecCase& c) {
  return compare_words("rd", ref::clip(acc_in(f, c), param32(c, "n")).words(),
                       words_of(c, c.out, "rd"));
}

std::string plain_permute(const HdcvecFile& f, const HdcvecCase& c) {
  return compare_words("rd",
                       ref::permute(hv_in(f, c, "hv"), param32(c, "k"), f.config.simd).words(),
                       words_of(c, c.out, "rd"));
}

std::string plain_sim(const HdcvecFile& f, const HdcvecCase& c) {
  return compare_int("distance", ref::hamming(hv_in(f, c, "a"), hv_in(f, c, "b")),
                     c.out_int.at("distance"));
}

std::string plain_search(const HdcvecFile& f, const HdcvecCase& c) {
  const std::vector<Hypervector> classes =
      hvs_of(words_of(c, c.in, "classes"), f.config.d, param32(c, "classes"));
  const SearchResult r = ref::search(hv_in(f, c, "query"), classes);
  return compare_int("index", r.index, c.out_int.at("index")) +
         compare_int("distance", r.distance, c.out_int.at("distance"));
}

std::string plain_rng(const HdcvecFile&, const HdcvecCase& c) {
  Xoshiro128ss g(seed_of(words_of(c, c.in, "seed")));
  const auto s = g.state();
  std::string msg = compare_words("state", Span<const std::uint32_t>(s.data(), s.size()),
                                  words_of(c, c.out, "state"));
  std::vector<std::uint32_t> outputs(param32(c, "n"));
  for (auto& x : outputs) x = g.next_u32();
  return msg + compare_words("outputs", outputs, words_of(c, c.out, "outputs"));
}

std::string plain_next_below(const HdcvecFile&, const HdcvecCase& c) {
  Xoshiro128ss g(seed_of(words_of(c, c.in, "seed")));
  const std::vector<std::uint32_t>& bounds = words_of(c, c.in, "bounds");
  std::vector<std::uint32_t> values;
  for (std::uint32_t n : bounds) values.push_back(g.next_below(n));
  const auto s = g.state();
  return compare_words("values", values, words_of(c, c.out, "values")) +
         compare_words("state", Span<const std::uint32_t>(s.data(), s.size()),
                       words_of(c, c.out, "state"));
}

const bool kRegistered = register_golden("bind", {plain_bind, bulk_bind}) &&
                         register_golden("bundle", {plain_bundle, bulk_bundle}) &&
                         register_golden("clip", {plain_clip, bulk_clip}) &&
                         register_golden("permute", {plain_permute, bulk_permute}) &&
                         register_golden("sim", {plain_sim, bulk_sim}) &&
                         register_golden("search", {plain_search, bulk_search}) &&
                         register_golden("rng", {plain_rng, nullptr}) &&
                         register_golden("next_below", {plain_next_below, nullptr});

}  // namespace

}  // namespace hdc::testing
