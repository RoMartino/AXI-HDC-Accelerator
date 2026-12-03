// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
// b. Bundle + clip bit mapping ("pi"): bundle one HV into zeroed 16-bit
// counters, clip with N = 1 (threshold 0), store, and recover the bit
// permutation with 10 index-coded vectors and their complements.
#include <sstream>

#include "../common/hwdefs.hpp"
#include "diags.hpp"

namespace v1diag {

using namespace v9;

namespace {

const uint32_t HV_ADDR = 0x10000u;     // SPM_B + 0
const uint32_t CNT_ADDR = 0x30000u;    // SPM_D + 0 (2048 B of counters)
const uint32_t OUT_ADDR = 0x20000u;    // SPM_C + 0
const unsigned NBITS = HV_WORDS * 32;  // 1024
const unsigned INDEX_BITS = 10;

Words bundle_clip(Accel& acc, const Words& x, Words* counters_out) {
  acc.verified_load(CNT_ADDR, zeros(HV_WORDS * 16));
  acc.verified_load(HV_ADDR, x);
  acc.reset_pulse();
  acc.issue(OP_BUNDLE, CNT_ADDR, CNT_ADDR, HV_ADDR, ISSUE_DRIVER);  // rd = rs1 = counters, rs2 = HV
  acc.settle();
  if (counters_out) *counters_out = acc.safe_store(CNT_ADDR, HV_BYTES * 16);
  acc.reset_pulse();
  acc.issue(OP_CLIP, OUT_ADDR, CNT_ADDR, 1u, ISSUE_DRIVER);  // rs2 = N = 1 -> threshold 0
  acc.settle();
  return acc.safe_store(OUT_ADDR, HV_BYTES);
}

void body(Ctx& ctx, Result& r) {
  Accel& acc = ctx.acc;
  acc.set_reg(R_HVSIZE, HV_BYTES);
  std::vector<Words> outs, outs_c;
  Words counters0;
  for (unsigned t = 0; t < INDEX_BITS; ++t) {
    outs.push_back(bundle_clip(acc, index_code_vector(t, NBITS, false), t == 0 ? &counters0 : 0));
    outs_c.push_back(bundle_clip(acc, index_code_vector(t, NBITS, true), 0));
  }
  Rng rng(ctx.opt.seed);
  Words x = random_words(rng, HV_WORDS);
  Words y = bundle_clip(acc, x, 0);

  std::vector<int> src = recover_permutation(outs, outs_c, INDEX_BITS, NBITS);
  std::vector<int> pred = predicted_pi_permutation(NBITS);
  bool is_pi = src == pred;
  bool is_id = true;
  unsigned undefined = 0, cross_word = 0;
  for (unsigned o = 0; o < NBITS; ++o) {
    if (src[o] != static_cast<int>(o)) is_id = false;
    if (src[o] < 0)
      ++undefined;
    else if (static_cast<unsigned>(src[o]) / 32 != o / 32)
      ++cross_word;
  }
  bool random_consistent = apply_permutation(x, src) == y;
  Words v0 = index_code_vector(0, NBITS, false);
  bool cnt_rtl = counters0 == bundle_ref(zeros(HV_WORDS * 16), v0, true);
  bool cnt_ideal = counters0 == bundle_ref(zeros(HV_WORDS * 16), v0, false);

  Json word0 = Json::array();
  for (unsigned o = 0; o < 32; ++o) word0.push(Json::integer(src[o]));
  Json pi0 = Json::array();
  for (unsigned o = 0; o < 32; ++o) pi0.push(Json::integer(pred[o]));
  r.details.set("observed_src_of_word0_bits", word0);
  r.details.set("predicted_pi_src_of_word0_bits", pi0);
  r.details.set("mapping", describe_permutation(src));
  r.details.set("mapping_is_pi", is_pi);
  r.details.set("mapping_is_identity", is_id);
  r.details.set("output_bits_not_single_input", undefined);
  r.details.set("output_bits_from_other_word", cross_word);
  r.details.set("random_vector_consistent_with_mapping", random_consistent);
  r.details.set("random_vector_equals_input", y == x);
  r.details.set("counters_match_rtl_and_lib_bundle_model", cnt_rtl);
  r.details.set("counters_match_identity_layout", cnt_ideal);
  r.details.set("random_x_word0", hex32(x[0]));
  r.details.set("random_y_word0", hex32(y[0]));
  r.details.set("pi_of_x_word0", hex32(pi_word(x[0])));

  std::ostringstream obs;
  obs << "clip(bundle(x), N=1) applies: " << describe_permutation(src)
      << "; random-vector check " << (random_consistent ? "consistent" : "INCONSISTENT")
      << "; counter layout " << (cnt_rtl ? "matches" : "does not match") << " lib bundle() model";
  r.observed = obs.str();
  r.note(r.observed);
  if (!random_consistent || undefined) {
    r.verdict = VERDICT_INCONCLUSIVE;
    r.note("the operation is not a clean bit permutation: see details");
  } else if (is_pi) {
    r.verdict = VERDICT_CONFIRMED;
  } else if (is_id) {
    r.verdict = VERDICT_NOT_REPRODUCED;
  } else {
    r.verdict = VERDICT_INCONCLUSIVE;
    r.note("a permutation that is neither identity nor the predicted pi");
  }
}

}  // namespace

const DiagInfo& diag_b_pi() {
  static const DiagInfo info = {
      "b_pi_bundle_clip",
      "mappings.vhd (~l.179-182) feeds the bundling unit with the HV word whose 2-bit groups are "
      "reversed and clipping_unit.vhd does not undo it, so clip(bundle(0, x), N=1) != x",
      "output bit p of every 32-bit word equals input bit pi(p) of the same word, pi(p) = 30-p (p "
      "even), 32-p (p odd); identity would mean no bug",
      true, body};
  return info;
}

}  // namespace v1diag
