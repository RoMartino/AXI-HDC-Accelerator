// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
// d. hvsearch state across searches without an intermediate GPIO reset:
// search_unit keeps temp_best_class_sim / _index and exec_ctrl keeps
// class_index; both are cleared only by rst_ni.
#include <sstream>

#include "../common/hwdefs.hpp"
#include "diags.hpp"

namespace v1diag {

using namespace v9;

namespace {

const unsigned NCLASS = 26;            // config.hpp HVCLASS
const uint32_t AM_ADDR = 0x30000u;     // SPM_D + 0
const uint32_t Q1_ADDR = 0x00000u;     // SPM_A + 0
const uint32_t Q2_ADDR = 0x00080u;     // SPM_A + 128
const uint32_t RES_ADDR = 0x20000u;    // SPM_C rows 0..3 hold results
const uint32_t SENTINEL = 0xEEEEEEEEu;

void search(Accel& acc, uint32_t rd, uint32_t q) {
  acc.issue(OP_SEARCH, rd, q, AM_ADDR, ISSUE_DRIVER);
  acc.settle();
}

Words results(Accel& acc) { return acc.safe_store(RES_ADDR, 4 * ROW_BYTES); }

void body(Ctx& ctx, Result& r) {
  Accel& acc = ctx.acc;
  acc.set_reg(R_HVSIZE, HV_BYTES);
  acc.set_reg(R_HVCLASS, HV_BYTES * NCLASS);  // as lib hvsearch()
  Rng rng(ctx.opt.seed);
  Words am = random_words(rng, HV_WORDS * NCLASS);
  unsigned k1 = 3 + rng.below(8), k2 = 14 + rng.below(10);  // distinct, both valid
  Words c1(am.begin() + k1 * HV_WORDS, am.begin() + (k1 + 1) * HV_WORDS);
  Words c2(am.begin() + k2 * HV_WORDS, am.begin() + (k2 + 1) * HV_WORDS);
  Words far = random_words(rng, HV_WORDS);
  std::vector<uint32_t> dfar(NCLASS);
  for (unsigned c = 0; c < NCLASS; ++c)
    dfar[c] = hamming(far, Words(am.begin() + c * HV_WORDS, am.begin() + (c + 1) * HV_WORDS));
  unsigned kfar = static_cast<unsigned>(argmin_first(dfar));

  acc.verified_load(AM_ADDR, am);
  Words sent(4 * ROW_WORDS, SENTINEL);

  // Controls (reset before each search: the safe usage).
  acc.verified_load(RES_ADDR, sent);
  acc.verified_load(Q1_ADDR, c2);
  acc.reset_pulse();
  search(acc, RES_ADDR, Q1_ADDR);
  acc.verified_load(Q1_ADDR, far);
  acc.reset_pulse();
  search(acc, RES_ADDR + 64, Q1_ADDR);
  Words ctl = results(acc);
  bool ctl_ok = ctl[0] == k2 && ctl[16] == kfar;

  // d1: exact match first (best distance 0), then another exact match.
  acc.verified_load(RES_ADDR, sent);
  acc.verified_load(Q1_ADDR, c1);
  acc.verified_load(Q2_ADDR, c2);
  acc.reset_pulse();
  search(acc, RES_ADDR, Q1_ADDR);
  search(acc, RES_ADDR + 64, Q2_ADDR);  // no reset in between
  Words d1 = results(acc);

  // d2: far query first (best distance ~470), then an exact match.
  acc.verified_load(RES_ADDR, sent);
  acc.verified_load(Q1_ADDR, far);
  acc.reset_pulse();
  search(acc, RES_ADDR, Q1_ADDR);
  search(acc, RES_ADDR + 64, Q2_ADDR);  // no reset in between
  Words d2 = results(acc);

  r.details.set("k1", k1);
  r.details.set("k2", k2);
  r.details.set("k_far", kfar);
  r.details.set("far_min_distance", dfar[kfar]);
  r.details.set("control_search_c2", ctl[0]);
  r.details.set("control_search_far", ctl[16]);
  r.details.set("d1_first", d1[0]);
  r.details.set("d1_second", d1[16]);
  r.details.set("d2_first", d2[0]);
  r.details.set("d2_second", d2[16]);
  r.details.set("d2_second_minus_k2", static_cast<long long>(d2[16]) - static_cast<long long>(k2));
  bool d1_bug = d1[16] != k2, d2_bug = d2[16] != k2;
  r.details.set("d1_second_stale", d1[16] == d1[0] && d1_bug);

  std::ostringstream obs;
  obs << "controls (reset before each): " << ctl[0] << "/" << k2 << ", " << ctl[16] << "/" << kfar
      << "; back-to-back exact->exact returned " << d1[0] << " then " << d1[16] << " (expected " << k1
      << ", " << k2 << "); far->exact returned " << d2[0] << " then " << d2[16] << " (expected " << kfar
      << ", " << k2 << ")";
  r.observed = obs.str();
  r.note(r.observed);
  if (!ctl_ok || d1[0] != k1 || d2[0] != kfar) {
    r.verdict = VERDICT_INCONCLUSIVE;
    r.note("a reset-separated (or first) search is already wrong: check h_baseline first");
  } else if (d1_bug || d2_bug) {
    r.verdict = VERDICT_CONFIRMED;
  } else {
    r.verdict = VERDICT_NOT_REPRODUCED;
  }
}

}  // namespace

const DiagInfo& diag_d_search_state() {
  static const DiagInfo info = {
      "d_search_state",
      "hvsearch does not clear its state at instruction start: search_unit's best distance/index "
      "and exec_ctrl's class counter are reset only by rst_ni, so a second search without a GPIO "
      "reset is wrong",
      "second search returns the first search's class when the first had a better best distance "
      "(exact -> exact), or an index offset by the first search's class count (far -> exact)",
      true, body};
  return info;
}

}  // namespace v1diag
