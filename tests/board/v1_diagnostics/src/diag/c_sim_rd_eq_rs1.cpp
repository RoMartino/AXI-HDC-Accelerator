// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
// c. hvsim with rd == rs1 (lib accl_inference: hvsim(SPM_C, SPM_C, AM + i*128)).
#include <sstream>

#include "../common/hwdefs.hpp"
#include "diags.hpp"

namespace v1diag {

using namespace v9;

namespace {

const uint32_t Q_ADDR = 0x20000u;     // SPM_C + 0 (query, as in the driver)
const uint32_t AM0 = 0x30000u;        // SPM_D + 0
const uint32_t AM1 = 0x30080u;        // SPM_D + 128
const uint32_t CTRL_RD = 0x10000u;    // SPM_B + 0 (separate destination)

uint32_t sim_word(Accel& acc, uint32_t rd, uint32_t rs1, uint32_t rs2) {
  acc.reset_pulse();
  acc.issue(OP_SIM, rd, rs1, rs2, ISSUE_DRIVER);
  acc.settle();
  return acc.safe_store(rd & ~0x3Fu, ROW_BYTES)[(rd & 0x3Fu) / 4];
}

void body(Ctx& ctx, Result& r) {
  Accel& acc = ctx.acc;
  acc.set_reg(R_HVSIZE, HV_BYTES);
  Rng rng(ctx.opt.seed);
  Words q = random_words(rng, HV_WORDS), a0 = random_words(rng, HV_WORDS), a1 = random_words(rng, HV_WORDS);
  q[0] |= 0x80000000u;  // word 0 can never be mistaken for a distance (<= 1024)
  uint32_t d0 = hamming(q, a0), d1 = hamming(q, a1);
  acc.verified_load(Q_ADDR, q);
  acc.verified_load(AM0, a0);
  acc.verified_load(AM1, a1);
  acc.verified_load(CTRL_RD, fill_pattern(ROW_WORDS, 0xC0C0C0C0u));

  // Control: distance written to a different SPM; the query must stay intact.
  uint32_t d_ctrl = sim_word(acc, CTRL_RD, Q_ADDR, AM0);
  Words q_ctrl = acc.safe_store(Q_ADDR, HV_BYTES);
  bool ctrl_ok = d_ctrl == d0 && q_ctrl == q;

  // Driver pattern: rd == rs1.
  uint32_t w0 = sim_word(acc, Q_ADDR, Q_ADDR, AM0);
  Words q_after = acc.safe_store(Q_ADDR, HV_BYTES);
  bool rest_intact = words_equal(q_after, 1, q, 1, HV_WORDS - 1);
  bool overwritten = q_after[0] == d0 && rest_intact;
  bool intact = q_after == q;

  // Next class, as accl_inference does, on the (possibly) corrupted query.
  uint32_t d1_obs = sim_word(acc, Q_ADDR, Q_ADDR, AM1);
  Words q_corr = q_after;
  uint32_t d1_corrupt = hamming(q_corr, a1);

  r.details.set("d0_reference", d0);
  r.details.set("d0_control_separate_rd", d_ctrl);
  r.details.set("query_intact_after_control", q_ctrl == q);
  r.details.set("query_word0_before", hex32(q[0]));
  r.details.set("query_word0_after_rd_eq_rs1", hex32(q_after[0]));
  r.details.set("query_words_1_31_intact", rest_intact);
  r.details.set("word0_equals_distance", q_after[0] == d0);
  r.details.set("returned_word_rd_eq_rs1", w0);
  r.details.set("d1_reference_clean_query", d1);
  r.details.set("d1_reference_corrupted_query", d1_corrupt);
  r.details.set("d1_observed", d1_obs);
  r.details.set("second_class_distance_error", static_cast<long long>(d1_obs) - static_cast<long long>(d1));

  std::ostringstream obs;
  obs << "after hvsim(rd=rs1=SPM_C) the query word 0 is " << hex32(q_after[0]) << " (was " << hex32(q[0])
      << ", distance " << d0 << "); next-class distance " << d1_obs << " vs clean " << d1;
  r.observed = obs.str();
  r.note(r.observed);
  if (!ctrl_ok) {
    r.verdict = VERDICT_INCONCLUSIVE;
    r.note("control (rd in another SPM) failed: the similarity result itself is wrong, see h_baseline");
  } else if (overwritten) {
    r.verdict = VERDICT_CONFIRMED;
  } else if (intact) {
    r.verdict = VERDICT_NOT_REPRODUCED;
  } else {
    r.verdict = VERDICT_INCONCLUSIVE;
    r.note("the query changed, but not in the predicted way");
  }
}

}  // namespace

const DiagInfo& diag_c_sim_rd_rs1() {
  static const DiagInfo info = {
      "c_sim_rd_eq_rs1",
      "hvsim writes its 32-bit distance at RD; with rd == rs1 (lib accl_inference) it overwrites "
      "word 0 of the query, so every following class is compared against a corrupted query",
      "after hvsim(rd=rs1=SPM_C, rs2=class0) word 0 of the query row equals the distance, words "
      "1..31 unchanged; the next class distance is computed on the corrupted query",
      true, body};
  return info;
}

}  // namespace v1diag
