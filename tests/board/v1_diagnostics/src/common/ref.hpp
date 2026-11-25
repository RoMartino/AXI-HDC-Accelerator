// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
// Host-side reference computations used to judge the hardware results.
// Pure functions, no hardware access: unit-tested on the host (src/tests).
#ifndef V1DIAG_REF_HPP
#define V1DIAG_REF_HPP

#include <stddef.h>
#include <stdint.h>

#include <string>
#include <vector>

namespace v1diag {

typedef std::vector<uint32_t> Words;

// splitmix64: deterministic, seedable, identical on host and board.
class Rng {
 public:
  explicit Rng(uint64_t seed) : s_(seed) {}
  uint64_t next();
  uint32_t u32() { return static_cast<uint32_t>(next() >> 32); }
  uint32_t below(uint32_t n) { return static_cast<uint32_t>((next() >> 33) % n); }

 private:
  uint64_t s_;
};

Words random_words(Rng& rng, size_t n);
uint32_t popcount32(uint32_t x);
uint32_t hamming(const Words& a, const Words& b);  // over min(size) words
Words xor_words(const Words& a, const Words& b);
Words flip_random_bits(const Words& a, Rng& rng, unsigned nflips);  // distinct bits

// ---- bundle / clip ("pi" bit-group reversal, hdl/Controllers/mappings.vhd)
// mappings.vhd feeds the bundling unit with the HV word whose 2-bit groups are
// reversed: operand bit p comes from HV bit pi(p), pi(p) = 30-p (p even),
// 32-p (p odd). pi is an involution.
int pi_bit(int p);
uint32_t pi_word(uint32_t x);  // y.bit(p) = x.bit(pi(p))

// Counter layout used by both the RTL and lib/src/hdc_class.cpp::bundle():
// counter word (16*w + i), half k (bits 16k..16k+15) counts HV word w,
// bit source_bit(2i+k). With_pi selects the RTL mapping (pi) or the identity.
Words bundle_ref(const Words& counters, const Words& hv, bool with_pi);
// Clip (clipping_unit.vhd): threshold = rs2 >> 1, bit = counter > threshold;
// output word w, bit p <- counter word 16*w + p/2, half p%2.
Words clip_ref(const Words& counters, uint32_t rs2_value, size_t hv_words);

// ---- bit-permutation recovery with index-coded vectors
// Vector t (0 <= t < index_bits) has bit b set iff bit t of b is 1.
Words index_code_vector(unsigned t, size_t nbits, bool complement);
// Given f(V_t) and f(~V_t) for t = 0..index_bits-1, returns for every output
// bit o the input bit f reads (or -1 when the pair is not complementary, i.e.
// the output bit does not follow a single input bit).
std::vector<int> recover_permutation(const std::vector<Words>& outs, const std::vector<Words>& outs_c,
                                     unsigned index_bits, size_t nbits);
Words apply_permutation(const Words& x, const std::vector<int>& src);  // y[o] = x[src[o]]
std::vector<int> predicted_pi_permutation(size_t nbits);              // 32w + pi(p)
// One-line description of a permutation relative to identity / pi, e.g.
// "identity", "pi (2-bit groups reversed within each 32-bit word)", or a sample.
std::string describe_permutation(const std::vector<int>& src);

// ---- associative search
size_t argmin_first(const std::vector<uint32_t>& d);  // first minimum wins

// ---- row tags (diag f, e): every word of a 64-byte row is self-describing.
// [31:28]=0xA [27:26]=spm [25:16]=row [15:4]=salt [3:0]=word index
uint32_t row_tag(unsigned spm, unsigned row, unsigned salt, unsigned word);
Words tagged_rows(unsigned spm, unsigned first_row, unsigned nrows, unsigned salt);
// Decodes a 16-word beat; returns false when the words are not a consistent tag.
bool decode_beat(const uint32_t* w16, unsigned salt, unsigned* spm, unsigned* row);

// Hex helpers for JSON details.
std::string hex32(uint32_t v);
std::string hex_words(const Words& w, size_t max_words);

}  // namespace v1diag

#endif
