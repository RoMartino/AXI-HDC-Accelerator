// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
// h. Sanity baseline: the "safe" usage (GPIO reset around every transfer and
// before every compute instruction, one instruction at a time, waits) must
// match the host reference. If this fails, the other verdicts are unreliable.
#include <sstream>

#include "../common/hwdefs.hpp"
#include "diags.hpp"

namespace v1diag {

using namespace v9;

namespace {

const unsigned NCLASS = 26;

struct Tally {
  unsigned ok, total;
  Tally() : ok(0), total(0) {}
  void add(bool b) {
    ++total;
    if (b) ++ok;
  }
  bool all() const { return ok == total && total > 0; }
};

Json tally_json(const Tally& t) {
  Json j = Json::object();
  j.set("passed", t.ok);
  j.set("total", t.total);
  return j;
}

void body(Ctx& ctx, Result& r) {
  Accel& acc = ctx.acc;
  acc.set_reg(R_HVSIZE, HV_BYTES);
  Rng rng(ctx.opt.seed);
  Tally ls, bind, sim, search;
  Json failures = Json::array();

  // 1. load/store round trip in every SPM, at the start, middle and last row.
  const uint32_t offs[] = {0x0000u, 0x0080u, 0xFF80u};
  for (unsigned s = 0; s < SPM_NUM; ++s) {
    for (unsigned i = 0; i < 3; ++i) {
      Words v = random_words(rng, HV_WORDS);
      uint32_t addr = spm(static_cast<Spm>(s), offs[i]);
      acc.safe_load(addr, v);
      bool ok = acc.safe_store(addr, HV_BYTES) == v;
      ls.add(ok);
      if (!ok) failures.push("load/store " + hex32(addr));
    }
  }
  {
    Words v = random_words(rng, 4096 / 4);
    acc.safe_load(spm(SPM_B, 0x1000), v);
    bool ok = acc.safe_store(spm(SPM_B, 0x1000), 4096) == v;
    ls.add(ok);
    if (!ok) failures.push("load/store 4 KiB SPM_B+0x1000");
  }

  // 2. bind, 3. similarity
  for (unsigned t = 0; t < 3; ++t) {
    Words a = random_words(rng, HV_WORDS), b = random_words(rng, HV_WORDS);
    acc.safe_load(spm(SPM_A, 0), a);
    acc.safe_load(spm(SPM_B, 0), b);
    acc.reset_pulse();
    acc.issue(OP_BIND, spm(SPM_C, 0), spm(SPM_A, 0), spm(SPM_B, 0), ISSUE_DRIVER);
    acc.settle();
    bool ok = acc.safe_store(spm(SPM_C, 0), HV_BYTES) == xor_words(a, b);
    bind.add(ok);
    if (!ok) failures.push("bind trial " + std::to_string(t));

    acc.safe_load(spm(SPM_A, 0x200), a);
    acc.safe_load(spm(SPM_B, 0x200), b);
    acc.reset_pulse();
    acc.issue(OP_SIM, spm(SPM_C, 0x200), spm(SPM_A, 0x200), spm(SPM_B, 0x200), ISSUE_DRIVER);
    acc.settle();
    uint32_t d = acc.safe_store(spm(SPM_C, 0x200), ROW_BYTES)[0];
    ok = d == hamming(a, b);
    sim.add(ok);
    if (!ok) failures.push("sim trial " + std::to_string(t) + ": got " + std::to_string(d) + " expected " +
                           std::to_string(hamming(a, b)));
  }

  // 4. associative search, reset before each search (the safe usage).
  Words am = random_words(rng, HV_WORDS * NCLASS);
  acc.safe_load(spm(SPM_D, 0), am);
  acc.set_reg(R_HVCLASS, HV_BYTES * NCLASS);
  Json picks = Json::array();
  for (unsigned t = 0; t < 3; ++t) {
    unsigned k = rng.below(NCLASS);
    Words c(am.begin() + k * HV_WORDS, am.begin() + (k + 1) * HV_WORDS);
    Words q = flip_random_bits(c, rng, 100);
    std::vector<uint32_t> dist(NCLASS);
    for (unsigned i = 0; i < NCLASS; ++i)
      dist[i] = hamming(q, Words(am.begin() + i * HV_WORDS, am.begin() + (i + 1) * HV_WORDS));
    unsigned expect = static_cast<unsigned>(argmin_first(dist));
    acc.safe_load(spm(SPM_A, 0x400), q);
    acc.reset_pulse();
    acc.issue(OP_SEARCH, spm(SPM_C, 0x400), spm(SPM_A, 0x400), spm(SPM_D, 0), ISSUE_DRIVER);
    acc.settle();
    uint32_t got = acc.safe_store(spm(SPM_C, 0x400), ROW_BYTES)[0];
    bool ok = got == expect;
    search.add(ok);
    picks.push(std::to_string(got) + "/" + std::to_string(expect));
    if (!ok) failures.push("search trial " + std::to_string(t) + ": got " + std::to_string(got) + " expected " +
                           std::to_string(expect));
  }

  r.details.set("load_store", tally_json(ls));
  r.details.set("bind", tally_json(bind));
  r.details.set("similarity", tally_json(sim));
  r.details.set("search", tally_json(search));
  r.details.set("search_got_over_expected", picks);
  if (failures.size()) r.details.set("failures", failures);
  std::ostringstream obs;
  obs << "load/store " << ls.ok << "/" << ls.total << ", bind " << bind.ok << "/" << bind.total << ", sim "
      << sim.ok << "/" << sim.total << ", search " << search.ok << "/" << search.total;
  r.observed = obs.str();
  r.note(r.observed);
  bool all = ls.all() && bind.all() && sim.all() && search.all();
  r.verdict = all ? VERDICT_NOT_REPRODUCED : VERDICT_CONFIRMED;
  if (!all) r.note("baseline FAILED: the safe usage does not match the reference; treat other results with care");
}

}  // namespace

const DiagInfo& diag_h_baseline() {
  static const DiagInfo info = {
      "h_baseline",
      "baseline health: with the safe usage (reset around every transfer and before each "
      "instruction, one instruction at a time) load/store, bind, similarity and search match the "
      "host reference, proving board, image and DMA path work ('bug' = the baseline is broken)",
      "any mismatch between hardware and host reference in the safe usage",
      true, body};
  return info;
}

}  // namespace v1diag
