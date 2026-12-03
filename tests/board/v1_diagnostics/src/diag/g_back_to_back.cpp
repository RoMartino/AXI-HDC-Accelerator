// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
// g. Back-to-back instructions: hvbundle immediately followed by hvbind.
//
// The RTL has no busy/done handshake visible to software in V9 (done is not
// wired, busy goes nowhere readable). pipeline_ctrl enables a functional unit
// only when the FSM is in hdc_init at the cycle of the one-cycle INSTR pulse,
// so an instruction written while the previous one runs is dropped; and the
// SPM selects (hdc_rd_to_sc/rs1/rs2) are re-sampled from the live AXI RD/RS1/
// RS2 registers every cycle of hdc_exec, so writing the next instruction's
// operands redirects the running one.
#include <sstream>

#include "../common/hwdefs.hpp"
#include "diags.hpp"

namespace v1diag {

using namespace v9;

namespace {

const uint32_t X_ADDR = 0x20000u;     // SPM_C + 0: HV bundled (as in accl_encoding)
const uint32_t CNT_ADDR = 0x30000u;   // SPM_D + 0: counters (rd = rs1)
const uint32_t A_ADDR = 0x00000u;     // SPM_A + 0: bind operand 1
const uint32_t B_ADDR = 0x10000u;     // SPM_B + 0: bind operand 2
const uint32_t BIND_RD = 0x28000u;    // SPM_C + 0x8000: bind result
const uint32_t SENT = 0x77777777u;

enum Variant { CONTROL_WAIT, DRIVER_STYLE, BARE, BARE_LONG };

struct VarResult {
  bool bind_ok, bind_untouched, bundle_ok, spm_c_intact;
  double issue_gap_ns;
};

VarResult run_variant(Ctx& ctx, Variant v, uint32_t hvsize, Json& out) {
  Accel& acc = ctx.acc;
  Rng rng(ctx.opt.seed + static_cast<unsigned>(v) * 7919u);
  uint32_t words = hvsize / 4, cwords = words * 16;
  Words x = random_words(rng, words), a = random_words(rng, words), b = random_words(rng, words);
  Words cnt(cwords);
  for (uint32_t i = 0; i < cwords; ++i) cnt[i] = (rng.below(1024) << 16) | rng.below(1024);
  Words cregion(cwords, SENT);  // SPM_C [0, 16*hvsize): x then sentinel
  for (uint32_t i = 0; i < words; ++i) cregion[i] = x[i];
  acc.set_reg(R_HVSIZE, hvsize);
  acc.verified_load(X_ADDR, cregion);
  acc.verified_load(CNT_ADDR, cnt);
  acc.verified_load(A_ADDR, a);
  acc.verified_load(B_ADDR, b);
  acc.verified_load(BIND_RD, Words(words, SENT));

  acc.reset_pulse();
  uint64_t t0 = ctx.p.now_ns();
  if (v == CONTROL_WAIT) {
    acc.issue(OP_BUNDLE, CNT_ADDR, CNT_ADDR, X_ADDR, ISSUE_DRIVER);
    acc.settle();
    acc.issue(OP_BIND, BIND_RD, A_ADDR, B_ADDR, ISSUE_DRIVER);
  } else {
    IssueStyle st = (v == DRIVER_STYLE) ? ISSUE_DRIVER : ISSUE_BARE;
    acc.issue(OP_BUNDLE, CNT_ADDR, CNT_ADDR, X_ADDR, st);
    acc.issue(OP_BIND, BIND_RD, A_ADDR, B_ADDR, st);  // no wait
  }
  uint64_t t1 = ctx.p.now_ns();
  acc.settle();

  Words cnt_hw = acc.safe_store(CNT_ADDR, cwords * 4);
  Words bind_hw = acc.safe_store(BIND_RD, hvsize);
  Words c_hw = acc.safe_store(X_ADDR, cwords * 4);

  VarResult r;
  r.bind_ok = bind_hw == xor_words(a, b);
  r.bind_untouched = bind_hw == Words(words, SENT);
  // diag b owns the bit mapping question: accept either layout here.
  r.bundle_ok = cnt_hw == bundle_ref(cnt, x, true) || cnt_hw == bundle_ref(cnt, x, false);
  r.spm_c_intact = c_hw == cregion;
  r.issue_gap_ns = static_cast<double>(t1 - t0);
  out.set("hvsize", hvsize);
  out.set("counter_rows", cwords / ROW_WORDS);
  out.set("bind_result_present", r.bind_ok);
  out.set("bind_destination_untouched", r.bind_untouched);
  out.set("bundle_result_correct", r.bundle_ok);
  out.set("spm_c_intact", r.spm_c_intact);
  out.set("issue_sequence_ns", r.issue_gap_ns);
  return r;
}

std::string brief(const VarResult& v) {
  if (v.bind_ok && v.bundle_ok && v.spm_c_intact) return "both correct";
  std::string s;
  s += v.bind_ok ? "bind ok" : (v.bind_untouched ? "bind DROPPED" : "bind WRONG");
  s += v.bundle_ok ? ", bundle ok" : ", bundle WRONG";
  if (!v.spm_c_intact) s += ", SPM_C overwritten";
  return s;
}

void body(Ctx& ctx, Result& r) {
  Accel& acc = ctx.acc;
  double wns = acc.axi_write_ns(200);
  Json j0 = Json::object(), j1 = Json::object(), j2 = Json::object(), j3 = Json::object();
  Json j0l = Json::object();
  VarResult v0 = run_variant(ctx, CONTROL_WAIT, HV_BYTES, j0);
  VarResult v1 = run_variant(ctx, DRIVER_STYLE, HV_BYTES, j1);
  VarResult v2 = run_variant(ctx, BARE, HV_BYTES, j2);
  // HVSIZE = 1024 is validated neither by h_baseline nor by g0: g3 counts only
  // if the same operations with a settle in between are correct at 1024 B.
  VarResult v0l = run_variant(ctx, CONTROL_WAIT, 1024, j0l);
  VarResult v3 = run_variant(ctx, BARE_LONG, 1024, j3);
  bool ctl_long = v0l.bind_ok && v0l.bundle_ok && v0l.spm_c_intact;
  acc.set_reg(R_HVSIZE, HV_BYTES);
  r.details.set("axi_lite_write_ns", wns);
  r.details.set("bundle_cycles_estimate_32_rows", 32 + 8);
  r.details.set("bundle_ns_estimate_32_rows", (32 + 8) * 11.0);
  r.details.set("g0_control_settle_between", j0);
  r.details.set("g0_control_settle_between_1024B", j0l);
  r.details.set("g3_counted", ctl_long);
  r.details.set("g1_driver_style_32_rows", j1);
  r.details.set("g2_bare_32_rows", j2);
  r.details.set("g3_bare_256_rows", j3);

  std::ostringstream obs;
  obs << "control: " << brief(v0) << "; driver-style: " << brief(v1) << "; bare: " << brief(v2)
      << "; bare, 256-row bundle: " << brief(v3) << (ctl_long ? "" : " (not counted: 1024 B control failed)")
      << " (AXI-Lite write " << static_cast<int>(wns) << " ns)";
  r.observed = obs.str();
  r.note(r.observed);
  bool ctl = v0.bind_ok && v0.bundle_ok && v0.spm_c_intact;
  bool bug = !(v1.bind_ok && v1.bundle_ok && v1.spm_c_intact) || !(v2.bind_ok && v2.bundle_ok && v2.spm_c_intact) ||
             (ctl_long && !(v3.bind_ok && v3.bundle_ok && v3.spm_c_intact));
  if (!ctl) {
    r.verdict = VERDICT_INCONCLUSIVE;
    r.note("the control (settle between the two instructions) already fails");
  } else if (bug) {
    r.verdict = VERDICT_CONFIRMED;
    if (v1.bind_ok && v1.bundle_ok && v1.spm_c_intact)
      r.note("driver-style issue is slow enough for a 32-row bundle; the race shows with fewer writes or longer ops");
  } else {
    r.verdict = VERDICT_NOT_REPRODUCED;
  }
}

}  // namespace

const DiagInfo& diag_g_back_to_back() {
  static const DiagInfo info = {
      "g_back_to_back",
      "an instruction written while the previous one executes is lost (FU enables are set only in "
      "hdc_init) and writing its RD/RS1/RS2 redirects the running instruction (SPM selects follow "
      "the live registers); software cannot see busy/done in V9",
      "after hvbundle (32 counter rows) + immediate hvbind: bind destination untouched and/or bundle "
      "counters wrong or written into the bind's SPM; the 256-row variant makes the overlap certain",
      true, body};
  return info;
}

}  // namespace v1diag
