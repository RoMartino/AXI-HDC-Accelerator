// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
// Common scaffolding of every diagnostic: options, result record, runner.
#ifndef V1DIAG_DIAG_HPP
#define V1DIAG_DIAG_HPP

#include <stdint.h>

#include <string>
#include <vector>

#include "accel.hpp"
#include "json.hpp"
#include "platform.hpp"

namespace v1diag {

extern const char* const VERDICT_CONFIRMED;     // "bug-confirmed"
extern const char* const VERDICT_NOT_REPRODUCED;  // "bug-not-reproduced"
extern const char* const VERDICT_INCONCLUSIVE;  // "inconclusive"

struct Options {
  uint64_t seed;
  uint32_t settle_us;       // wait after each compute instruction (done is not wired)
  uint32_t dma_timeout_us;  // per DMA transfer
  unsigned watchdog_s;      // whole-program watchdog
  bool verbose;
  bool force;               // skip the PL-configured interlock (devmem only)
  bool l2_sync;             // L2C-310 Cache Sync before each DMA doorbell (devmem)
  std::string backend;      // "devmem", "sim-rtl", "sim-ideal"
  unsigned sim_drop_mm2s_every;  // sim fault injection (tests): drop every Nth MM2S beat
  bool sim_zero_s2mm;            // sim fault injection (tests): S2MM writes zeros
  Options() : seed(0x1DEA5EEDull), settle_us(2000), dma_timeout_us(200000), watchdog_s(120),
              verbose(false), force(false), l2_sync(true), backend("devmem"), sim_drop_mm2s_every(0),
              sim_zero_s2mm(false) {}
};

struct Result {
  std::string test;
  std::string hypothesis;
  std::string expected_if_bug;
  std::string observed;
  std::string verdict;
  Json details;
  std::vector<std::string> summary;  // human-readable lines (stderr)
  Result() : verdict(VERDICT_INCONCLUSIVE), details(Json::object()) {}
  void note(const std::string& line) { summary.push_back(line); }
  std::string json_line() const;
};

// Context handed to a diagnostic body.
struct Ctx {
  Platform& p;
  AxiDma& dma;
  Accel& acc;
  const Options& opt;
  Ctx(Platform& p_, AxiDma& d_, Accel& a_, const Options& o_) : p(p_), dma(d_), acc(a_), opt(o_) {}
};

typedef void (*DiagBody)(Ctx& ctx, Result& r);

struct DiagInfo {
  const char* name;         // JSON "test"
  const char* hypothesis;
  const char* expected_if_bug;
  bool needs_accel;         // false for read-only diagnostics (clock)
  DiagBody body;
};

// Runs one diagnostic end-to-end on `p`: identity interlock, prologue
// (clean slate), body, epilogue (clean slate + reset released), error capture.
// Never throws. The returned Result always has a verdict.
Result run_diag(const DiagInfo& info, Platform& p, const Options& opt);

// CLI entry used by every diagnostic binary: parses options, opens the
// backend, installs the watchdog and signal handlers, prints the JSON line on
// stdout and the summary on stderr. Exit code: 0 always when a verdict was
// produced (the verdict is in the JSON), 2 usage error, 3 platform failure.
int diag_main(const DiagInfo& info, int argc, char** argv);

}  // namespace v1diag

#endif
