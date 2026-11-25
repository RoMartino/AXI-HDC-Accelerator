// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
#include "ref.hpp"

#include <stdio.h>

#include <sstream>

namespace v1diag {

uint64_t Rng::next() {
  uint64_t z = (s_ += 0x9E3779B97F4A7C15ull);
  z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ull;
  z = (z ^ (z >> 27)) * 0x94D049BB133111EBull;
  return z ^ (z >> 31);
}

Words random_words(Rng& rng, size_t n) {
  Words w(n);
  for (size_t i = 0; i < n; ++i) w[i] = rng.u32();
  return w;
}

uint32_t popcount32(uint32_t x) {
  x = x - ((x >> 1) & 0x55555555u);
  x = (x & 0x33333333u) + ((x >> 2) & 0x33333333u);
  x = (x + (x >> 4)) & 0x0F0F0F0Fu;
  return (x * 0x01010101u) >> 24;
}

uint32_t hamming(const Words& a, const Words& b) {
  size_t n = a.size() < b.size() ? a.size() : b.size();
  uint32_t d = 0;
  for (size_t i = 0; i < n; ++i) d += popcount32(a[i] ^ b[i]);
  return d;
}

Words xor_words(const Words& a, const Words& b) {
  Words r(a.size());
  for (size_t i = 0; i < a.size(); ++i) r[i] = a[i] ^ (i < b.size() ? b[i] : 0u);
  return r;
}

Words flip_random_bits(const Words& a, Rng& rng, unsigned nflips) {
  Words r = a;
  size_t nbits = a.size() * 32;
  std::vector<char> used(nbits, 0);
  unsigned done = 0;
  while (done < nflips && done < nbits) {
    uint32_t b = rng.below(static_cast<uint32_t>(nbits));
    if (used[b]) continue;
    used[b] = 1;
    r[b / 32] ^= 1u << (b % 32);
    ++done;
  }
  return r;
}

int pi_bit(int p) { return (p % 2 == 0) ? 30 - p : 32 - p; }

uint32_t pi_word(uint32_t x) {
  uint32_t y = 0;
  for (int p = 0; p < 32; ++p)
    if (x & (1u << pi_bit(p))) y |= 1u << p;
  return y;
}

Words bundle_ref(const Words& counters, const Words& hv, bool with_pi) {
  Words out = counters;
  for (size_t w = 0; w < hv.size(); ++w) {
    for (unsigned i = 0; i < 16; ++i) {
      for (unsigned k = 0; k < 2; ++k) {
        int p = static_cast<int>(2 * i + k);
        int src = with_pi ? pi_bit(p) : p;
        if (!((hv[w] >> src) & 1u)) continue;
        size_t cw = 16 * w + i;
        if (cw >= out.size()) continue;
        uint32_t shift = 16 * k;
        uint32_t c = (out[cw] >> shift) & 0xFFFFu;
        c = (c + 1) & 0xFFFFu;  // 16-bit counters wrap, like the RTL
        out[cw] = (out[cw] & ~(0xFFFFu << shift)) | (c << shift);
      }
    }
  }
  return out;
}

Words clip_ref(const Words& counters, uint32_t rs2_value, size_t hv_words) {
  uint32_t thr = (rs2_value >> 1) & 0xFFFFu;  // resize(rs2(31 downto 1), 16)
  Words out(hv_words, 0u);
  for (size_t w = 0; w < hv_words; ++w) {
    for (unsigned p = 0; p < 32; ++p) {
      size_t cw = 16 * w + p / 2;
      uint32_t c = cw < counters.size() ? (counters[cw] >> (16 * (p % 2))) & 0xFFFFu : 0u;
      if (c > thr) out[w] |= 1u << p;
    }
  }
  return out;
}

Words index_code_vector(unsigned t, size_t nbits, bool complement) {
  Words v((nbits + 31) / 32, 0u);
  for (size_t b = 0; b < nbits; ++b) {
    bool bit = ((b >> t) & 1u) != 0;
    if (complement) bit = !bit;
    if (bit) v[b / 32] |= 1u << (b % 32);
  }
  return v;
}

std::vector<int> recover_permutation(const std::vector<Words>& outs, const std::vector<Words>& outs_c,
                                     unsigned index_bits, size_t nbits) {
  std::vector<int> src(nbits, -1);
  for (size_t o = 0; o < nbits; ++o) {
    int idx = 0;
    bool ok = true;
    for (unsigned t = 0; t < index_bits && ok; ++t) {
      if (t >= outs.size() || t >= outs_c.size() || o / 32 >= outs[t].size() || o / 32 >= outs_c[t].size()) {
        ok = false;
        break;
      }
      bool a = (outs[t][o / 32] >> (o % 32)) & 1u;
      bool c = (outs_c[t][o / 32] >> (o % 32)) & 1u;
      if (a == c) ok = false;  // constant / not a single-input function
      if (a) idx |= 1 << t;
    }
    if (ok && static_cast<size_t>(idx) < nbits) src[o] = idx;
  }
  return src;
}

Words apply_permutation(const Words& x, const std::vector<int>& src) {
  Words y(x.size(), 0u);
  for (size_t o = 0; o < src.size() && o / 32 < y.size(); ++o) {
    int s = src[o];
    if (s < 0 || static_cast<size_t>(s) / 32 >= x.size()) continue;
    if ((x[s / 32] >> (s % 32)) & 1u) y[o / 32] |= 1u << (o % 32);
  }
  return y;
}

std::vector<int> predicted_pi_permutation(size_t nbits) {
  std::vector<int> src(nbits);
  for (size_t o = 0; o < nbits; ++o) src[o] = static_cast<int>(32 * (o / 32) + pi_bit(static_cast<int>(o % 32)));
  return src;
}

std::string describe_permutation(const std::vector<int>& src) {
  bool ident = true, pi = true;
  size_t undefined = 0;
  for (size_t o = 0; o < src.size(); ++o) {
    if (src[o] < 0) ++undefined;
    if (src[o] != static_cast<int>(o)) ident = false;
    if (src[o] != static_cast<int>(32 * (o / 32) + pi_bit(static_cast<int>(o % 32)))) pi = false;
  }
  if (ident) return "identity";
  if (pi) return "pi (2-bit groups reversed within each 32-bit word: 30-p even, 32-p odd)";
  std::ostringstream os;
  os << "other permutation (" << undefined << " output bits not driven by a single input bit); word0 src:";
  for (size_t o = 0; o < 32 && o < src.size(); ++o) os << " " << src[o];
  return os.str();
}

size_t argmin_first(const std::vector<uint32_t>& d) {
  size_t best = 0;
  for (size_t i = 1; i < d.size(); ++i)
    if (d[i] < d[best]) best = i;
  return best;
}

uint32_t row_tag(unsigned spm, unsigned row, unsigned salt, unsigned word) {
  return (0xAu << 28) | ((spm & 3u) << 26) | ((row & 0x3FFu) << 16) | ((salt & 0xFFFu) << 4) | (word & 0xFu);
}

Words tagged_rows(unsigned spm, unsigned first_row, unsigned nrows, unsigned salt) {
  Words w(static_cast<size_t>(nrows) * 16);
  for (unsigned r = 0; r < nrows; ++r)
    for (unsigned j = 0; j < 16; ++j) w[r * 16 + j] = row_tag(spm, first_row + r, salt, j);
  return w;
}

bool decode_beat(const uint32_t* w16, unsigned salt, unsigned* spm, unsigned* row) {
  uint32_t first = w16[0];
  if ((first >> 28) != 0xAu || ((first >> 4) & 0xFFFu) != (salt & 0xFFFu)) return false;
  unsigned s = (first >> 26) & 3u, r = (first >> 16) & 0x3FFu;
  for (unsigned j = 0; j < 16; ++j)
    if (w16[j] != row_tag(s, r, salt, j)) return false;
  *spm = s;
  *row = r;
  return true;
}

std::string hex32(uint32_t v) {
  char b[16];
  snprintf(b, sizeof(b), "0x%08x", v);
  return b;
}

std::string hex_words(const Words& w, size_t max_words) {
  std::string s;
  for (size_t i = 0; i < w.size() && i < max_words; ++i) {
    if (i) s += " ";
    s += hex32(w[i]);
  }
  if (w.size() > max_words) s += " ...";
  return s;
}

}  // namespace v1diag
