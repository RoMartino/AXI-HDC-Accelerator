// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
// f. HVMEMSTR under back-pressure from the PL->PS FIFO.
//
// The read side of HDC_Scratchpad_Memory_Interface.vhd advances the RAM read
// address one cycle ahead of the handshake (DMA_data_valid path), so while
// m_axis_tready is low the registered RAM output moves on to the next row:
// m_axis_tdata is not held stable, violating AXI-Stream, and a beat is lost.
//
// V9 has a 1024 x 64 B FIFO (design_1.hwh), i.e. 64 KiB, which is more than
// one HVMEMSTR can move (RSIZE and the S2MM length are 16-bit): a single store
// issued before S2MM (the driver order) can no longer overflow it. The
// diagnostic therefore (C2/C3) checks the driver order at 48 KiB and at the
// maximum 65472 B, and (stress) forces back-pressure deterministically with two
// 48 KiB stores queued before any S2MM, which needs 1536 > 1024 FIFO slots.
#include <map>
#include <sstream>

#include "../common/hwdefs.hpp"
#include "diags.hpp"

namespace v1diag {

using namespace v9;

namespace {

const unsigned ROWS_FULL = MAX_XFER_BYTES / ROW_BYTES;  // 1023
const unsigned ROWS_STRESS = 768;                       // 48 KiB

struct Analysis {
  unsigned beats, mismatches, undecodable, wrong_spm, tail_beyond;
  int first_mismatch, last_mismatch;
  std::map<int, unsigned> delta_hist;  // observed row - expected row
  Analysis() : beats(0), mismatches(0), undecodable(0), wrong_spm(0), tail_beyond(0), first_mismatch(-1), last_mismatch(-1) {}
  bool clean() const { return mismatches == 0; }
  // The signature predicted from the RTL: every wrong beat is a well-formed
  // tag of the same SPM carrying a LATER row (the address ran ahead).
  bool backpressure_signature() const {
    if (mismatches == 0 || undecodable || wrong_spm) return false;
    // tail_beyond: the last beat carries the row after the tagged range (+1)
    for (std::map<int, unsigned>::const_iterator it = delta_hist.begin(); it != delta_hist.end(); ++it)
      if (it->first <= 0) return false;
    return true;
  }
};

Analysis analyse(const Words& got, unsigned spm_id, unsigned first_row, unsigned salt) {
  Analysis a;
  a.beats = static_cast<unsigned>(got.size() / ROW_WORDS);
  for (unsigned k = 0; k < a.beats; ++k) {
    unsigned s = 0, row = 0;
    bool ok = decode_beat(&got[k * ROW_WORDS], salt, &s, &row);
    unsigned expect = first_row + k;
    if (ok && s == spm_id && row == expect) continue;
    ++a.mismatches;
    if (a.first_mismatch < 0) a.first_mismatch = static_cast<int>(k);
    a.last_mismatch = static_cast<int>(k);
    if (!ok && k + 1 == a.beats && expect + 1 >= ROWS_FULL && a.mismatches > 1) {
      // last beat of a shifted packet: it carries row 1023, which is not tagged
      ++a.tail_beyond;
      ++a.delta_hist[1];
    } else if (!ok) {
      ++a.undecodable;
    } else if (s != spm_id) {
      ++a.wrong_spm;
    } else {
      ++a.delta_hist[static_cast<int>(row) - static_cast<int>(expect)];
    }
  }
  return a;
}

Json to_json(const Analysis& a) {
  Json j = Json::object();
  j.set("beats", a.beats);
  j.set("mismatching_beats", a.mismatches);
  j.set("first_mismatch_beat", a.first_mismatch);
  j.set("last_mismatch_beat", a.last_mismatch);
  j.set("undecodable_beats", a.undecodable);
  j.set("beats_from_other_spm", a.wrong_spm);
  j.set("last_beat_beyond_tagged_rows", a.tail_beyond);
  Json h = Json::object();
  for (std::map<int, unsigned>::const_iterator it = a.delta_hist.begin(); it != a.delta_hist.end(); ++it)
    h.set(std::to_string(it->first), it->second);
  j.set("row_delta_histogram", h);
  return j;
}

std::string brief(const Analysis& a) {
  std::ostringstream os;
  if (a.clean()) return "clean";
  os << a.mismatches << "/" << a.beats << " beats wrong from beat " << a.first_mismatch;
  if (!a.delta_hist.empty()) {
    os << " (row deltas:";
    for (std::map<int, unsigned>::const_iterator it = a.delta_hist.begin(); it != a.delta_hist.end(); ++it)
      os << " " << (it->first > 0 ? "+" : "") << it->first << "x" << it->second;
    os << ")";
  }
  return os.str();
}

void body(Ctx& ctx, Result& r) {
  Accel& acc = ctx.acc;
  Rng rng(ctx.opt.seed);
  unsigned salt = 1 + rng.below(0xFFE);
  Words ta = tagged_rows(0, 0, ROWS_FULL, salt), tb = tagged_rows(1, 0, ROWS_FULL, salt);
  acc.safe_load(spm(SPM_A, 0), ta);
  acc.safe_load(spm(SPM_B, 0), tb);

  // C1: verify the SPM contents with stores that cannot see back-pressure
  // (16 KiB each, S2MM armed first).
  bool c1 = true;
  for (unsigned s = 0; s < 2; ++s) {
    for (unsigned row = 0; row < ROWS_FULL; row += 256) {
      unsigned n = (ROWS_FULL - row) < 256 ? ROWS_FULL - row : 256;
      Words got = acc.safe_store(spm(s == 0 ? SPM_A : SPM_B, row * ROW_BYTES), n * ROW_BYTES);
      if (!analyse(got, s, row, salt).clean()) c1 = false;
    }
  }
  r.details.set("c1_contents_verified", c1);
  if (!c1) {
    r.verdict = VERDICT_INCONCLUSIVE;
    r.observed = "the tagged rows could not be read back with back-pressure-free stores (load or store path broken)";
    r.note(r.observed);
    return;
  }

  // C2 / C3: the driver order (HVMEMSTR, then S2MM), single store.
  Words got;
  acc.reset_pulse();
  acc.store(spm(SPM_A, 0), ROWS_STRESS * ROW_BYTES, got, STORE_DRIVER_ORDER);
  Analysis c2 = analyse(got, 0, 0, salt);
  acc.reset_pulse();
  acc.store(spm(SPM_B, 0), ROWS_FULL * ROW_BYTES, got, STORE_DRIVER_ORDER);
  Analysis c3 = analyse(got, 1, 0, salt);
  acc.reset_pulse();
  r.details.set("c2_driver_order_48KiB", to_json(c2));
  r.details.set("c3_driver_order_65472B", to_json(c3));

  // Stress: two 48 KiB stores queued (no S2MM yet) -> 1536 beats for 1024 slots.
  acc.reset_pulse();
  acc.store_issue_only(spm(SPM_A, 0), ROWS_STRESS * ROW_BYTES);
  acc.settle_us(1000);  // packet 1 (768 beats) fits: fully queued
  acc.reset_pulse();    // store 2 starts from a clean engine (only back-pressure differs)
  acc.store_issue_only(spm(SPM_B, 0), ROWS_STRESS * ROW_BYTES);
  acc.settle_us(1000);  // packet 2 stalls once the FIFO is full
  Words p1, p2;
  DmaStatus s1 = acc.s2mm_collect(ROWS_STRESS * ROW_BYTES, p1, 0, ctx.opt.dma_timeout_us);
  DmaStatus s2;
  if (s1.ok()) {
    s2 = acc.s2mm_collect(ROWS_STRESS * ROW_BYTES, p2, 0x10000u, ctx.opt.dma_timeout_us);
  } else {
    acc.dma().reset();  // never program an S2MM that is still pending or in error
    s2.timed_out = true;
  }
  acc.reset_pulse();
  r.details.set("stress_s2mm_1", s1.describe());
  r.details.set("stress_s2mm_2", s2.describe());
  r.details.set("v9_fifo_depth_beats", FIFO_BEATS);
  bool driver_affected = !c2.clean() || !c3.clean();
  bool driver_sig = (c2.clean() || c2.backpressure_signature()) && (c3.clean() || c3.backpressure_signature());
  r.details.set("driver_single_store_affected", driver_affected);
  std::ostringstream obs;
  obs << "driver order single store: 48 KiB " << brief(c2) << ", 65472 B " << brief(c3);
  if (!s1.ok() || !s2.ok()) {
    // e.g. a FIFO shallower than 768 beats: store 2 is issued while store 1
    // still streams and is dropped. The driver-order checks still stand.
    obs << "; stress did not complete (" << s1.describe() << " / " << s2.describe() << ")";
    r.observed = obs.str();
    r.note(r.observed);
    r.verdict = (driver_affected && driver_sig) ? VERDICT_CONFIRMED : VERDICT_INCONCLUSIVE;
    return;
  }
  Analysis a1 = analyse(p1, 0, 0, salt), a2 = analyse(p2, 1, 0, salt);
  r.details.set("stress_packet1", to_json(a1));
  r.details.set("stress_packet2", to_json(a2));
  if (a2.first_mismatch >= 0)
    r.details.set("effective_fifo_capacity_estimate_beats", ROWS_STRESS + static_cast<unsigned>(a2.first_mismatch));
  obs << "; stress (2 x 48 KiB queued): packet 1 " << brief(a1) << ", packet 2 " << brief(a2);
  r.observed = obs.str();
  r.note(r.observed);
  bool any_wrong = !a2.clean() || !a1.clean() || driver_affected;
  bool signature = a1.clean() && (a2.clean() || a2.backpressure_signature()) && driver_sig;
  r.details.set("mismatches_match_backpressure_signature", any_wrong && signature);
  if (any_wrong && !signature) {
    r.verdict = VERDICT_INCONCLUSIVE;
    r.note("data is wrong but not in the predicted way (later rows of the same SPM): another fault, see details");
  } else if (any_wrong) {
    r.verdict = VERDICT_CONFIRMED;
    if (!driver_affected)
      r.note("mechanism confirmed under forced back-pressure; the driver's single store fits the 64 KiB V9 FIFO");
  } else {
    r.verdict = VERDICT_NOT_REPRODUCED;
  }
}

}  // namespace

const DiagInfo& diag_f_memstr_backpressure() {
  static const DiagInfo info = {
      "f_memstr_backpressure",
      "HVMEMSTR loses data under back-pressure: the RAM read address runs one row ahead of the "
      "m_axis handshake, so a stalled beat is replaced by the next row (AXI-Stream data not held "
      "while TVALID && !TREADY); with the driver order (S2MM armed after the store) back-pressure "
      "appears when the queued bytes exceed the PL->PS FIFO (V9: 1024 x 64 B)",
      "driver-order single stores fit the 64 KiB V9 FIFO and come back clean; with two 48 KiB "
      "stores queued, packet 2 is wrong from beat ~256 (= 1024 - 768) on, wrong beats carrying the "
      "tag of a later row (+1)",
      true, body};
  return info;
}

}  // namespace v1diag
