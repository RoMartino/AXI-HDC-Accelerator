// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
// Unit tests of the host reference computations, the JSON writer and the
// DMA status decoder. No hardware, no model.
#include <string.h>

#include <set>

#include "../common/dma.hpp"
#include "../common/hwdefs.hpp"
#include "../common/json.hpp"
#include "../common/ref.hpp"
#include "minitest.hpp"

namespace minitest {
int failures = 0;
int checks = 0;
}  // namespace minitest

using namespace v1diag;

// Straight transcription of lib/src/hdc_class.cpp HDC_op::bundle() and clip()
// for HV_SIZE_BIT = 1024, COUNTER_BITS = 16 (COUNTER_NUM = 2): the reference
// model used by the library must agree with bundle_ref(with_pi = true).
static Words lib_bundle(const Words& counters, const Words& hv) {
  const int HV_CHUNKS = 32, COUNTER_BITS = 16, COUNTER_NUM = 2;
  Words out(counters.size());
  int j = HV_CHUNKS - 1;
  for (int i = HV_CHUNKS * COUNTER_BITS - 1; i >= 0; i--) {
    uint32_t temp = 0;
    int shift_amount = 32 - COUNTER_NUM - COUNTER_NUM * (i % COUNTER_BITS);
    int b = (hv[j] >> shift_amount) & ((1 << COUNTER_NUM) - 1);
    if (i % COUNTER_BITS == 0 && i != 0) j--;
    for (int bit = 32 - COUNTER_BITS; bit >= 0; bit -= COUNTER_BITS) {
      int bits_of_A = (counters[i] >> bit) & ((1 << COUNTER_BITS) - 1);
      int bit_of_B = (b >> (bit / COUNTER_BITS)) & 1;
      int result_bits = bits_of_A + bit_of_B;
      if (result_bits > (1 << COUNTER_BITS) - 1) result_bits -= 1 << COUNTER_BITS;
      temp |= static_cast<uint32_t>(result_bits) << bit;
    }
    out[i] = temp;
  }
  return out;
}

static Words lib_clip(const Words& bundled, int count) {
  Words d(32, 0u);
  int bundled_idx = 0, counter_idx = 0, thr = count / 2;
  for (int i = 0; i < 32; i++)
    for (int j = 0; j < 32; j++) {
      if (counter_idx == 32) {
        counter_idx = 0;
        bundled_idx++;
      }
      uint32_t c = (bundled[bundled_idx] >> counter_idx) & 0xFFFFu;
      if (static_cast<int>(c) > thr) d[i] |= 1u << j;
      counter_idx += 16;
    }
  return d;
}

static void test_pi() {
  // the formula from the brief: pi(p) = 30 - p (p even), 32 - p (p odd)
  for (int p = 0; p < 32; ++p) CHECK_EQ(pi_bit(p), (p % 2 == 0) ? 30 - p : 32 - p);
  // a bijection on 0..31 and an involution
  std::set<int> seen;
  for (int p = 0; p < 32; ++p) {
    seen.insert(pi_bit(p));
    CHECK_EQ(pi_bit(pi_bit(p)), p);
  }
  CHECK_EQ(seen.size(), static_cast<size_t>(32));
  // mappings.vhd l.179-182 with COUNTERS_NUMBER = 2: dest group k <- source
  // bits [31-2k : 30-2k], bit order inside the group preserved.
  for (int k = 0; k < 16; ++k) {
    CHECK_EQ(pi_bit(2 * k), 30 - 2 * k);
    CHECK_EQ(pi_bit(2 * k + 1), 31 - 2 * k);
  }
  CHECK_EQ(pi_word(0x00000001u), 0x40000000u);  // bit 30 of y <- bit 0 of x
  CHECK_EQ(pi_word(0x80000000u), 0x00000002u);  // bit 1 of y <- bit 31 of x
  CHECK_EQ(pi_word(0xFFFFFFFFu), 0xFFFFFFFFu);
  Rng rng(7);
  for (int i = 0; i < 100; ++i) {
    uint32_t x = rng.u32();
    CHECK_EQ(pi_word(pi_word(x)), x);
    CHECK_EQ(popcount32(pi_word(x)), popcount32(x));
  }
}

static void test_bundle_clip_vs_lib() {
  Rng rng(11);
  for (int trial = 0; trial < 20; ++trial) {
    Words hv = random_words(rng, 32);
    Words cnt(512);
    for (size_t i = 0; i < cnt.size(); ++i) cnt[i] = rng.u32() & 0x03FF03FFu;
    if (trial == 0)
      for (size_t i = 0; i < cnt.size(); ++i) cnt[i] = 0xFFFFFFFFu;  // wrap-around case
    CHECK(bundle_ref(cnt, hv, true) == lib_bundle(cnt, hv));
  }
  // clip(bundle(0, x), 1) == pi(x) word by word, for both models
  for (int trial = 0; trial < 20; ++trial) {
    Words x = random_words(rng, 32);
    Words c = bundle_ref(Words(512, 0u), x, true);
    Words y = clip_ref(c, 1, 32);
    CHECK(y == lib_clip(c, 1));
    bool all = true;
    for (int w = 0; w < 32; ++w) all = all && y[w] == pi_word(x[w]);
    CHECK(all);
    CHECK(clip_ref(bundle_ref(Words(512, 0u), x, false), 1, 32) == x);  // identity layout
  }
  // majority over 617 bundles (the driver's DS_FEATURE_SIZE)
  Words acc(512, 0u);
  Words ones(32, 0xFFFFFFFFu), zero(32, 0u);
  for (int i = 0; i < 309; ++i) acc = bundle_ref(acc, ones, true);
  for (int i = 0; i < 308; ++i) acc = bundle_ref(acc, zero, true);
  CHECK(clip_ref(acc, 617, 32) == ones);  // 309 > 617/2 = 308
  CHECK(clip_ref(acc, 617, 32) == lib_clip(acc, 617));
  CHECK(clip_ref(acc, 619, 32) == zero);  // 309 > 309 is false
}

static void test_permutation_recovery() {
  const size_t nbits = 1024;
  std::vector<int> pi = predicted_pi_permutation(nbits);
  // f = clip(bundle(0, .), 1) with pi; recover it from index-coded vectors
  std::vector<Words> outs, outs_c;
  for (unsigned t = 0; t < 10; ++t) {
    outs.push_back(clip_ref(bundle_ref(Words(512, 0u), index_code_vector(t, nbits, false), true), 1, 32));
    outs_c.push_back(clip_ref(bundle_ref(Words(512, 0u), index_code_vector(t, nbits, true), true), 1, 32));
  }
  std::vector<int> src = recover_permutation(outs, outs_c, 10, nbits);
  CHECK(src == pi);
  CHECK(describe_permutation(src).find("pi") == 0);
  Rng rng(3);
  Words x = random_words(rng, 32);
  CHECK(apply_permutation(x, src) == clip_ref(bundle_ref(Words(512, 0u), x, true), 1, 32));
  // identity
  std::vector<Words> io, ioc;
  for (unsigned t = 0; t < 10; ++t) {
    io.push_back(index_code_vector(t, nbits, false));
    ioc.push_back(index_code_vector(t, nbits, true));
  }
  std::vector<int> id = recover_permutation(io, ioc, 10, nbits);
  CHECK_EQ(describe_permutation(id), std::string("identity"));
  // a stuck output bit is reported as -1
  io[3][0] |= 1u;
  ioc[3][0] |= 1u;
  std::vector<int> bad = recover_permutation(io, ioc, 10, nbits);
  CHECK_EQ(bad[0], -1);
  CHECK_EQ(bad[1], 1);
}

static void test_tags() {
  Words rows = tagged_rows(1, 5, 3, 0x123);
  CHECK_EQ(rows.size(), static_cast<size_t>(48));
  unsigned s = 9, r = 9;
  CHECK(decode_beat(&rows[16], 0x123, &s, &r));
  CHECK_EQ(s, 1u);
  CHECK_EQ(r, 6u);
  CHECK(!decode_beat(&rows[16], 0x124, &s, &r));  // wrong salt
  Words broken(rows.begin() + 16, rows.begin() + 32);
  broken[7] ^= 1u;
  CHECK(!decode_beat(&broken[0], 0x123, &s, &r));
  // the full 1023-row tag space is unique per (spm,row)
  Words all = tagged_rows(3, 0, 1023, 0xABC);
  CHECK(decode_beat(&all[1022 * 16], 0xABC, &s, &r));
  CHECK_EQ(r, 1022u);
  CHECK_EQ(s, 3u);
}

static void test_misc_ref() {
  CHECK_EQ(popcount32(0u), 0u);
  CHECK_EQ(popcount32(0xFFFFFFFFu), 32u);
  CHECK_EQ(popcount32(0x80000001u), 2u);
  Words a(32, 0xF0F0F0F0u), b(32, 0x0F0F0F0Fu);
  CHECK_EQ(hamming(a, b), 1024u);
  CHECK_EQ(hamming(a, a), 0u);
  Rng rng(5);
  Words f = flip_random_bits(a, rng, 100);
  CHECK_EQ(hamming(a, f), 100u);
  std::vector<uint32_t> d;
  d.push_back(5);
  d.push_back(3);
  d.push_back(3);
  d.push_back(9);
  CHECK_EQ(argmin_first(d), static_cast<size_t>(1));
  Rng r1(42), r2(42);
  CHECK_EQ(r1.next(), r2.next());
  CHECK_EQ(hex32(0xABCu), std::string("0x00000abc"));
  CHECK_EQ(v9::spm(v9::SPM_C, 0x1234), 0x21234u);
}

static void test_json() {
  CHECK_EQ(Json::escape("a\"b\\c\n\t\x01"), std::string("a\\\"b\\\\c\\n\\t\\u0001"));
  Json o = Json::object();
  o.set("test", "x");
  o.set("n", 3);
  o.set("u", 4000000000u);
  o.set("neg", -2);
  o.set("b", true);
  o.set("d", 1.5);
  Json arr = Json::array();
  arr.push("q");
  arr.push(static_cast<uint64_t>(7));
  o.set("arr", arr);
  Json inner = Json::object();
  inner.set("k", "v");
  o.set("obj", inner);
  o.set("n", 4);  // replace keeps the position
  CHECK_EQ(o.dump(), std::string("{\"test\":\"x\",\"n\":4,\"u\":4000000000,\"neg\":-2,\"b\":true,\"d\":1.5,"
                                 "\"arr\":[\"q\",7],\"obj\":{\"k\":\"v\"}}"));
  CHECK(o.get("obj") != 0);
  CHECK(o.get("missing") == 0);
  CHECK_EQ(Json::number(1.0 / 0.0).dump(), std::string("null"));
}

static void test_dmasr() {
  CHECK_EQ(decode_dmasr(0x00001002u), std::string("Idle|IOC"));
  CHECK_EQ(decode_dmasr(0x00004011u), std::string("Halted|DMAIntErr|ErrIrq"));
  CHECK_EQ(decode_dmasr(0u), std::string("Running"));
  DmaStatus st;
  st.sr = 0x1002u;
  CHECK(st.ok());
  st.sr = 0x5012u;
  CHECK(!st.ok());
  st.sr = 0x1002u;
  st.timed_out = true;
  CHECK(!st.ok());
  // SLCR allow-list: clock registers only
  CHECK(v9::slcr_offset_allowed(0x170));
  CHECK(v9::slcr_offset_allowed(0x108));
  CHECK(!v9::slcr_offset_allowed(0x240));  // FPGA_RST_CTRL is not a clock register
  CHECK(!v9::slcr_offset_allowed(0x008));  // SLCR_UNLOCK
}

int main() {
  test_pi();
  test_bundle_clip_vs_lib();
  test_permutation_recovery();
  test_tags();
  test_misc_ref();
  test_json();
  test_dmasr();
  MINITEST_MAIN_END("test_ref")
}
