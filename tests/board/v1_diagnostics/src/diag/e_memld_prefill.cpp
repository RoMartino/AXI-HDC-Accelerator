// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
// e. Two HVMEMLD in a row without a GPIO reset (HDC_Scratchpad_Memory_Interface
// .vhd ~l.277-308).
//
// Reading of the RTL (see README): a load that ends on TLAST leaves
// DMA_w_counter / DMA_addr_w_int at their final values and keeps
// DMA_SPM_sel_w_int; the next start does not clear the counter. Hence
//  (1) in the start cycle s_axis_tready is already 1 towards the PREVIOUS SPM
//      at the PREVIOUS end address: with a pre-filled FIFO, beat 0 lands there;
//  (2) one cycle later counter >= size (same size) ends the load: nothing is
//      written to the new SPM and the rest of the packet stays in the FIFO,
//      which the GPIO reset does not clear.
// e1 uses the driver order (MM2S completed before HVMEMLD: FIFO pre-filled),
// e2 issues the second HVMEMLD before its MM2S (FIFO empty at the start cycle),
// which separates mechanism (1) from mechanism (2).
#include <sstream>

#include "../common/hwdefs.hpp"
#include "diags.hpp"

namespace v1diag {

using namespace v9;

namespace {

const uint32_t A_ADDR = 0x00000u;      // SPM_A + 0
const uint32_t B_ADDR = 0x10000u;      // SPM_B + 0
const uint32_t PROBE_ADDR = 0x3F000u;  // SPM_D + 0xF000: catches FIFO leftovers

struct Outcome {
  bool load1_ok, second_ok, beat0_in_prev_spm, second_untouched, a_row3_untouched;
  int leftover_rows;  // rows of B found by the probe load (-1: unrecognised)
  std::string probe_desc;
};

int row_index(const Words& rows, unsigned nrows, const Words& v, size_t off) {
  for (unsigned i = 0; i < nrows; ++i)
    if (words_equal(v, off, rows, i * ROW_WORDS, ROW_WORDS)) return static_cast<int>(i);
  return -1;
}

Outcome run_variant(Accel& acc, LoadOrder second_order, const Words& A, const Words& B, Json& out) {
  Words sentA = fill_pattern(4 * ROW_WORDS, 0x5A000000u), sentB = fill_pattern(2 * ROW_WORDS, 0x5B000000u);
  Words sentD = fill_pattern(2 * ROW_WORDS, 0x5D000000u);
  acc.verified_load(A_ADDR, sentA);
  acc.verified_load(B_ADDR, sentB);
  acc.verified_load(PROBE_ADDR, sentD);

  acc.reset_pulse();
  acc.load(A_ADDR, A, LOAD_DRIVER_ORDER);
  acc.load(B_ADDR, B, second_order);  // no GPIO reset in between
  acc.reset_pulse();

  // Probe: a fresh load (after reset) with no new data consumes whatever is
  // left in the PS->PL FIFO, up to its TLAST.
  acc.set_reg(R_WSIZE, 0x1000u);
  acc.set_reg(R_RS1, PROBE_ADDR);
  acc.set_reg(R_INSTR, OP_MEMLD);
  acc.settle_us(2000);
  acc.reset_pulse();

  Words a = acc.safe_store(A_ADDR, 4 * ROW_BYTES);
  Words b = acc.safe_store(B_ADDR, 2 * ROW_BYTES);
  Words d = acc.safe_store(PROBE_ADDR, 2 * ROW_BYTES);

  Outcome o;
  o.load1_ok = words_equal(a, 0, A, 0, 2 * ROW_WORDS);
  o.second_ok = b == B;
  o.beat0_in_prev_spm = words_equal(a, 2 * ROW_WORDS, B, 0, ROW_WORDS);
  o.second_untouched = b == sentB;
  o.a_row3_untouched = words_equal(a, 3 * ROW_WORDS, sentA, 3 * ROW_WORDS, ROW_WORDS);
  int p0 = row_index(B, 2, d, 0), p1 = row_index(B, 2, d, ROW_WORDS);
  bool d0_sent = words_equal(d, 0, sentD, 0, ROW_WORDS), d1_sent = words_equal(d, ROW_WORDS, sentD, ROW_WORDS, ROW_WORDS);
  std::ostringstream pd;
  if (d0_sent && d1_sent) {
    o.leftover_rows = 0;
    pd << "FIFO empty";
  } else if (p0 >= 0 && (p1 >= 0 || d1_sent)) {
    o.leftover_rows = p1 >= 0 ? 2 : 1;
    pd << "FIFO held B[" << p0 << "]" << (p1 >= 0 ? (std::string(", B[") + std::to_string(p1) + "]") : "");
  } else {
    o.leftover_rows = -1;
    pd << "probe rows unrecognised: " << hex_words(d, 4);
  }
  o.probe_desc = pd.str();

  out.set("load1_ok", o.load1_ok);
  out.set("second_load_ok", o.second_ok);
  out.set("beat0_of_B_in_SPM_A_row2", o.beat0_in_prev_spm);
  out.set("SPM_B_untouched", o.second_untouched);
  out.set("SPM_A_row3_untouched", o.a_row3_untouched);
  out.set("fifo_leftover", o.probe_desc);
  out.set("spm_a_rows", hex_words(a, 2 * ROW_WORDS + 4));
  out.set("spm_b_row0", hex_words(b, 4));
  return o;
}

bool fully_correct(const Outcome& o) {
  return o.second_ok && !o.beat0_in_prev_spm && o.a_row3_untouched && o.leftover_rows == 0;
}

// The exact outcome predicted from the RTL for each variant (README, e).
bool predicted_e1(const Outcome& o) {
  return o.second_untouched && o.beat0_in_prev_spm && o.a_row3_untouched && o.leftover_rows == 1;
}
bool predicted_e2(const Outcome& o) {
  return o.second_untouched && !o.beat0_in_prev_spm && o.a_row3_untouched && o.leftover_rows == 2;
}

std::string describe(const Outcome& o) {
  std::ostringstream os;
  if (o.second_ok && !o.beat0_in_prev_spm && o.leftover_rows == 0) return "second load correct";
  os << (o.second_ok ? "SPM_B correct" : o.second_untouched ? "SPM_B untouched (load dropped)" : "SPM_B corrupted");
  if (o.beat0_in_prev_spm) os << ", B[0] written to SPM_A row 2 (end of the previous load)";
  os << ", " << o.probe_desc;
  return os.str();
}

void body(Ctx& ctx, Result& r) {
  Accel& acc = ctx.acc;
  Rng rng(ctx.opt.seed);
  Words A = random_words(rng, 2 * ROW_WORDS), B = random_words(rng, 2 * ROW_WORDS);
  Json e1 = Json::object(), e2 = Json::object();
  Outcome o1 = run_variant(acc, LOAD_DRIVER_ORDER, A, B, e1);
  e1.set("stream_hygiene_after", acc.clean_slate());
  Outcome o2 = run_variant(acc, LOAD_INSTR_FIRST, A, B, e2);
  e2.set("stream_hygiene_after", acc.clean_slate());
  r.details.set("e1_driver_order_prefilled", e1);
  r.details.set("e2_second_load_instr_first", e2);
  r.details.set("rtl_prediction_e1", "SPM_B untouched, B[0] in SPM_A row 2, B[1] left in FIFO");
  r.details.set("rtl_prediction_e2", "SPM_B untouched, SPM_A row 2 untouched, B[0..1] left in FIFO");

  bool p1 = predicted_e1(o1), p2 = predicted_e2(o2), c1 = fully_correct(o1), c2 = fully_correct(o2);
  r.details.set("e1_matches_rtl_prediction", p1);
  r.details.set("e2_matches_rtl_prediction", p2);
  r.observed = "e1 (pre-filled FIFO): " + describe(o1) + "; e2 (FIFO empty at start): " + describe(o2);
  r.note(r.observed);
  if (!o1.load1_ok || !o2.load1_ok) {
    r.verdict = VERDICT_INCONCLUSIVE;
    r.note("the first load (right after a reset) is already wrong: check h_baseline");
  } else if (c1 && c2) {
    r.verdict = VERDICT_NOT_REPRODUCED;
  } else if ((p1 || p2) && (p1 || c1) && (p2 || c2)) {
    // every variant is either the predicted failure or fully correct
    r.verdict = VERDICT_CONFIRMED;
    if (p2)
      r.note("e2 fails too: the root cause is the counter left at its final value after TLAST, not only the pre-filled FIFO");
  } else {
    r.verdict = VERDICT_INCONCLUSIVE;
    r.note("wrong data, but not the pattern predicted from the RTL: another fault (see details, h_baseline)");
  }
}

}  // namespace

const DiagInfo& diag_e_memld_prefill() {
  static const DiagInfo info = {
      "e_memld_prefill",
      "a second HVMEMLD issued without a GPIO reset misplaces data: with the input FIFO pre-filled "
      "(driver order) the first beat is taken in the start cycle with the previous SPM select; and "
      "DMA_w_counter is not cleared after a TLAST-terminated load, so an equal-size second load "
      "ends immediately and leaves the rest of the packet in the PS->PL FIFO",
      "load A->SPM_A then B->SPM_B (128 B each, no reset): SPM_B keeps its old content, B[0] lands "
      "in SPM_A row 2 (pre-filled case only) and the remaining beats stay in the FIFO, poisoning the "
      "next load even after a reset",
      true, body};
  return info;
}

}  // namespace v1diag
