// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
//
// Golden handlers of plan task 6.4.2: encode (plain and bulk), quantize, base_vectors,
// level_vectors.
#include <cstdint>
#include <string>
#include <vector>

#include "golden/golden.hpp"
#include "hdc/encoder.hpp"
#include "hdc/rng.hpp"

namespace hdc::testing {

namespace {

std::uint64_t seed_of(const std::vector<std::uint32_t>& w) {
  return static_cast<std::uint64_t>(w.at(0)) | (static_cast<std::uint64_t>(w.at(1)) << 32);
}

std::vector<double> doubles_of(const std::vector<std::uint32_t>& w) {
  std::vector<double> out;
  for (std::size_t i = 0; i + 1 < w.size(); i += 2)
    out.push_back(word_pair_to_double(w[i], w[i + 1]));
  return out;
}

std::vector<std::uint32_t> flatten(const std::vector<Hypervector>& hvs) {
  std::vector<std::uint32_t> out;
  for (const Hypervector& h : hvs) out.insert(out.end(), h.words().begin(), h.words().end());
  return out;
}

Hypervector encode_with(std::uint32_t dim, std::uint32_t cb, const std::vector<std::uint32_t>& q,
                        std::vector<Hypervector> bv, std::vector<Hypervector> lv) {
  const auto features = static_cast<std::uint32_t>(q.size());
  const auto levels = static_cast<std::uint32_t>(lv.size());
  const Encoder enc(EncoderConfig{dim, cb, features, levels, 0}, Quantizer::unit(levels, features),
                    std::move(bv), std::move(lv));
  return enc.encode(q);
}

std::string plain_encode(const HdcvecFile& f, const HdcvecCase& c) {
  const std::vector<std::uint32_t>& q = words_of(c, c.in, "q");
  const std::vector<std::uint32_t>& lvw = words_of(c, c.in, "lv");
  const auto bv = hvs_of(words_of(c, c.in, "bv"), f.config.d, q.size());
  const auto lv = hvs_of(lvw, f.config.d, lvw.size() / (f.config.d / 32));
  return compare_words("rd", encode_with(f.config.d, f.config.cb, q, bv, lv).words(),
                       words_of(c, c.out, "rd"));
}

// python/hdcref/vectors.py, "Bulk cases": encode.
std::uint32_t bulk_encode(const HdcvecFile& f, const HdcvecCase& c) {
  const auto d = static_cast<std::uint32_t>(c.params.at("d"));
  const std::uint64_t seed = c.params.at("seed"), count = c.params.at("count");
  std::uint32_t crc = 0;
  for (std::uint64_t j = 0; j < count; ++j) {
    Xoshiro128ss g(seed + j);
    const std::uint32_t features = 1 + g.next_below(8);
    const std::uint32_t levels = 1 + g.next_below(8);
    std::vector<Hypervector> bv, lv;
    for (int i = 0; i < 8; ++i) bv.push_back(g.random_hv(d));
    for (int i = 0; i < 8; ++i) lv.push_back(g.random_hv(d));
    std::vector<std::uint32_t> q(8);
    for (auto& v : q) v = g.next_below(levels);
    q.resize(features);
    bv.resize(features);
    lv.resize(levels);
    crc = crc_words(crc, encode_with(d, f.config.cb, q, bv, lv).words());
  }
  return crc;
}

std::string plain_quantize(const HdcvecFile&, const HdcvecCase& c) {
  const auto features = static_cast<std::uint32_t>(c.params.at("n"));
  const std::uint32_t levels = words_of(c, c.in, "levels").at(0);
  const Quantizer q(levels, doubles_of(words_of(c, c.in, "lo")),
                    doubles_of(words_of(c, c.in, "hi")));
  const std::vector<double> x = doubles_of(words_of(c, c.in, "x"));
  std::vector<std::uint32_t> got(x.size());
  for (std::size_t s = 0; s < x.size() / features; ++s) {
    q.quantize(Span<const double>(x.data() + s * features, features),
               Span<std::uint32_t>(got.data() + s * features, features));
  }
  return compare_words("q", got, words_of(c, c.out, "q"));
}

std::string plain_base_vectors(const HdcvecFile& f, const HdcvecCase& c) {
  Xoshiro128ss g(seed_of(words_of(c, c.in, "seed")));
  const auto bv = make_base_vectors(g, static_cast<std::uint32_t>(c.params.at("n")), f.config.d);
  return compare_words("bv", flatten(bv), words_of(c, c.out, "bv"));
}

std::string plain_level_vectors(const HdcvecFile& f, const HdcvecCase& c) {
  Xoshiro128ss g(seed_of(words_of(c, c.in, "seed")));
  const auto lv = make_level_vectors(g, static_cast<std::uint32_t>(c.params.at("n")), f.config.d);
  return compare_words("lv", flatten(lv), words_of(c, c.out, "lv"));
}

const bool kRegistered = register_golden("encode", {plain_encode, bulk_encode}) &&
                         register_golden("quantize", {plain_quantize, nullptr}) &&
                         register_golden("base_vectors", {plain_base_vectors, nullptr}) &&
                         register_golden("level_vectors", {plain_level_vectors, nullptr});

}  // namespace

}  // namespace hdc::testing
