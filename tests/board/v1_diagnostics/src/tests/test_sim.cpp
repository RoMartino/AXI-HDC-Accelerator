// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
// Runs every diagnostic against the behavioural model and checks that the
// verdicts and key details are those predicted from the RTL (SIM_RTL) and
// that a defect-free system is not flagged (SIM_IDEAL).
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <memory>
#include <string>

#include "../common/diag.hpp"
#include "../common/dma.hpp"
#include "../common/hwdefs.hpp"
#include "../common/sim.hpp"
#include "../diag/diags.hpp"
#include "minitest.hpp"

namespace minitest {
int failures = 0;
int checks = 0;
}  // namespace minitest

using namespace v1diag;

static Result run(const DiagInfo& info, SimMode mode, const SimKnobs& k = SimKnobs()) {
  std::unique_ptr<Platform> p(open_sim_platform(mode, k));
  Options opt;
  opt.backend = mode == SIM_RTL ? "sim-rtl" : "sim-ideal";
  Result r = run_diag(info, *p, opt);
  fprintf(stderr, "  %-24s %-9s -> %-18s | %s\n", info.name, opt.backend.c_str(), r.verdict.c_str(),
          r.observed.substr(0, 150).c_str());
  return r;
}

static const Json* path(const Json& j, const char* a, const char* b = 0) {
  const Json* x = j.get(a);
  if (x && b) x = x->get(b);
  return x;
}

static bool is_true(const Json& j, const char* a, const char* b = 0) {
  const Json* x = path(j, a, b);
  return x && x->kind() == Json::BOOL && x->as_bool();
}

static std::string dumped(const Json& j, const char* a, const char* b = 0) {
  const Json* x = path(j, a, b);
  return x ? x->dump() : std::string("<absent>");
}

static void check_common(const Result& r) {
  CHECK(!r.test.empty());
  CHECK(!r.hypothesis.empty());
  CHECK(!r.expected_if_bug.empty());
  CHECK(!r.observed.empty());
  CHECK(r.verdict == VERDICT_CONFIRMED || r.verdict == VERDICT_NOT_REPRODUCED || r.verdict == VERDICT_INCONCLUSIVE);
  std::string line = r.json_line();
  CHECK(line.find('\n') == std::string::npos);
  CHECK(line.compare(0, 9, "{\"test\":\"") == 0);
  CHECK(r.details.get("error") == 0);
  if (r.test != "a_clock") {
    CHECK_EQ(dumped(r.details, "gpio_after"), std::string("1"));
    CHECK(r.details.get("epilogue") != 0);
  }
}

int main() {
  const DiagInfo* all[] = {&diag_a_clock(),         &diag_b_pi(),
                           &diag_c_sim_rd_rs1(),    &diag_d_search_state(),
                           &diag_e_memld_prefill(), &diag_f_memstr_backpressure(),
                           &diag_g_back_to_back(),  &diag_h_baseline()};
  const char* rtl_expect[] = {VERDICT_CONFIRMED, VERDICT_CONFIRMED, VERDICT_CONFIRMED, VERDICT_CONFIRMED,
                              VERDICT_CONFIRMED, VERDICT_CONFIRMED, VERDICT_CONFIRMED, VERDICT_NOT_REPRODUCED};
  // c: rd == rs1 overwriting word 0 is the documented hardware semantics; the
  // bug is the driver's use of it, so it is "confirmed" on any hardware.
  const char* ideal_expect[] = {VERDICT_NOT_REPRODUCED, VERDICT_NOT_REPRODUCED, VERDICT_CONFIRMED,
                                VERDICT_NOT_REPRODUCED, VERDICT_NOT_REPRODUCED, VERDICT_NOT_REPRODUCED,
                                VERDICT_NOT_REPRODUCED, VERDICT_NOT_REPRODUCED};
  Result rtl[8], ideal[8];
  fprintf(stderr, "test_sim: behavioural model, RTL-faithful and ideal\n");
  for (int i = 0; i < 8; ++i) {
    rtl[i] = run(*all[i], SIM_RTL);
    ideal[i] = run(*all[i], SIM_IDEAL);
    check_common(rtl[i]);
    check_common(ideal[i]);
    CHECK_EQ(rtl[i].verdict, std::string(rtl_expect[i]));
    CHECK_EQ(ideal[i].verdict, std::string(ideal_expect[i]));
  }

  // a: 90.909 MHz from IO PLL / 11
  CHECK_EQ(dumped(rtl[0].details, "fpga0_divisor0"), std::string("11"));
  CHECK(is_true(rtl[0].details, "fpga0_matches_ps7_init"));
  // b: exactly the predicted pi, counters as in lib bundle()
  CHECK(is_true(rtl[1].details, "mapping_is_pi"));
  CHECK(is_true(rtl[1].details, "counters_match_rtl_and_lib_bundle_model"));
  CHECK(is_true(ideal[1].details, "mapping_is_identity"));
  // c: word 0 replaced by the distance
  CHECK(is_true(rtl[2].details, "word0_equals_distance"));
  CHECK(is_true(rtl[2].details, "query_words_1_31_intact"));
  // d: exact -> exact returns the stale class
  CHECK(is_true(rtl[3].details, "d1_second_stale"));
  // e: both mechanisms, as predicted
  CHECK(is_true(rtl[4].details, "e1_driver_order_prefilled", "beat0_of_B_in_SPM_A_row2"));
  CHECK(is_true(rtl[4].details, "e1_driver_order_prefilled", "SPM_B_untouched"));
  CHECK_EQ(dumped(rtl[4].details, "e1_driver_order_prefilled", "fifo_leftover"), std::string("\"FIFO held B[1]\""));
  CHECK(!is_true(rtl[4].details, "e2_second_load_instr_first", "beat0_of_B_in_SPM_A_row2"));
  CHECK(is_true(rtl[4].details, "e2_second_load_instr_first", "SPM_B_untouched"));
  CHECK_EQ(dumped(rtl[4].details, "e2_second_load_instr_first", "fifo_leftover"),
           std::string("\"FIFO held B[0], B[1]\""));
  // the hygiene after e flushed the leftovers
  CHECK_EQ(dumped(rtl[4].details, "e1_driver_order_prefilled", "stream_hygiene_after"),
           std::string("{\"output_packets_flushed\":0,\"input_packets_flushed\":0}"));
  // f: driver order clean (fits 1024 beats), stress corrupts packet 2 from beat 256
  CHECK(!is_true(rtl[5].details, "driver_single_store_affected"));
  CHECK_EQ(dumped(rtl[5].details, "stress_packet2", "first_mismatch_beat"), std::string("256"));
  CHECK_EQ(dumped(rtl[5].details, "stress_packet1", "mismatching_beats"), std::string("0"));
  CHECK_EQ(dumped(rtl[5].details, "effective_fifo_capacity_estimate_beats"), std::string("1024"));
  // g: driver style survives a 32-row bundle in the model, the bare/long variants do not
  CHECK(is_true(rtl[6].details, "g1_driver_style_32_rows", "bind_result_present"));
  CHECK(!is_true(rtl[6].details, "g2_bare_32_rows", "spm_c_intact"));
  CHECK(!is_true(rtl[6].details, "g3_bare_256_rows", "bind_result_present"));
  CHECK(is_true(rtl[6].details, "g3_bare_256_rows", "bind_destination_untouched"));

  // f with the 512-deep FIFO of automation/BD_*.tcl: the driver's own 48 KiB
  // store must now be flagged (the analyser sees the TCL-era hypothesis).
  SimKnobs small;
  small.fifo_beats = 512;
  Result f512 = run(diag_f_memstr_backpressure(), SIM_RTL, small);
  CHECK_EQ(f512.verdict, std::string(VERDICT_CONFIRMED));
  CHECK(is_true(f512.details, "driver_single_store_affected"));
  // S2MM starts draining a few AXI writes after HVMEMSTR, so the first stall
  // (and the first wrong beat) comes a little after the FIFO depth.
  int first512 = atoi(dumped(f512.details, "c2_driver_order_48KiB", "first_mismatch_beat").c_str());
  CHECK(first512 >= 512 && first512 < 768);

  // A slow S2MM in burst mode (every beat accepted, but late) must not change
  // the healthy verdicts of the ideal system.
  SimKnobs slow;
  slow.s2mm_period = 40;
  Result fslow = run(diag_f_memstr_backpressure(), SIM_IDEAL, slow);
  CHECK_EQ(fslow.verdict, std::string(VERDICT_NOT_REPRODUCED));

  // Fault injection: a broken data path must never yield a confirmed
  // accelerator bug from a diagnostic whose own inputs/controls are affected.
  // h must flag the broken baseline; a_clock (SLCR only) is unaffected. c may
  // legitimately confirm when its own (verified) inputs survived the fault: the
  // run_all.sh baseline gate downgrades it (run_all_selftest checks that).
  {
    SimKnobs drop, zero;
    drop.fault_drop_mm2s_every = 7;
    zero.fault_zero_s2mm = true;
    const SimKnobs* faults[] = {&drop, &zero};
    const char* names[] = {"drop every 7th MM2S beat", "S2MM writes zeros"};
    for (int f = 0; f < 2; ++f) {
      fprintf(stderr, "test_sim: fault injection: %s\n", names[f]);
      for (int i = 1; i < 8; ++i) {
        Result r = run(*all[i], SIM_RTL, *faults[f]);
        if (r.test == "h_baseline") {
          CHECK(r.verdict != std::string(VERDICT_NOT_REPRODUCED));
        } else if (r.test != "c_sim_rd_eq_rs1") {
          CHECK(r.verdict != std::string(VERDICT_CONFIRMED));
        }
      }
    }
  }

  // DMA helper guards (review findings): a second start on a pending channel
  // and a wrapping buffer address are refused; a reset frees the channel.
  {
    std::unique_ptr<Platform> p(open_sim_platform(SIM_RTL));
    AxiDma dma(*p);
    dma.reset();
    dma.s2mm_start(v9::RX_PHYS, 64);  // nothing will arrive
    bool refused = false;
    try {
      dma.s2mm_start(v9::RX_PHYS, 64);
    } catch (const HwError&) {
      refused = true;
    }
    CHECK(refused);
    CHECK(dma.s2mm_wait(100).timed_out);
    dma.reset();
    bool ok_after_reset = true;
    try {
      dma.s2mm_start(v9::RX_PHYS, 64);
    } catch (const HwError&) {
      ok_after_reset = false;
    }
    CHECK(ok_after_reset);
    dma.reset();
    bool wrapped = false;
    try {
      dma.mm2s_start(0xFFFF0040u, 0x100u);
    } catch (const HwError&) {
      wrapped = true;
    }
    CHECK(wrapped);
  }

  MINITEST_MAIN_END("test_sim")
}
