// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
#include "diag.hpp"

#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include <fstream>
#include <string>

#include "hwdefs.hpp"
#include "sim.hpp"

#ifndef V1DIAG_VERSION
#define V1DIAG_VERSION "unknown"
#endif

namespace v1diag {

const char* const VERDICT_CONFIRMED = "bug-confirmed";
const char* const VERDICT_NOT_REPRODUCED = "bug-not-reproduced";
const char* const VERDICT_INCONCLUSIVE = "inconclusive";

std::string Result::json_line() const {
  Json j = Json::object();
  j.set("test", test);
  j.set("hypothesis", hypothesis);
  j.set("expected_if_bug", expected_if_bug);
  j.set("observed", observed);
  j.set("verdict", verdict);
  j.set("details", details);
  return j.dump();
}

Result run_diag(const DiagInfo& info, Platform& p, const Options& opt) {
  Result r;
  r.test = info.name;
  r.hypothesis = info.hypothesis;
  r.expected_if_bug = info.expected_if_bug;
  uint64_t t0 = p.now_ns();
  r.details.set("tool_version", V1DIAG_VERSION);
  r.details.set("backend", p.backend());
  r.details.set("seed", static_cast<unsigned long long>(opt.seed));
  r.details.set("settle_us", opt.settle_us);
  std::string notes = p.os_notes();
  if (!notes.empty()) r.details.set("os_notes", notes);

  AxiDma dma(p);
  Accel acc(p, dma, opt.settle_us, opt.dma_timeout_us);
  Ctx ctx(p, dma, acc, opt);
  bool touched = false;
  uint32_t hvsize_saved = v9::HV_BYTES;
  try {
    if (info.needs_accel) {
      Json id = Json::object();
      bool ok = acc.identity_ok(id);
      r.details.set("identity", id);
      if (!ok) {
        r.verdict = VERDICT_INCONCLUSIVE;
        r.observed = "accelerator/DMA identity registers do not match V9 (wrong bitstream?); nothing else was touched";
        r.note(r.observed);
        r.details.set("duration_ms", static_cast<double>(p.now_ns() - t0) / 1e6);
        return r;
      }
      touched = true;
      p.arm_emergency();  // from here on a signal resets the DMA and pulses rst_ni
      r.details.set("ddr_mapping_probe", p.mapping_probe());
      hvsize_saved = acc.reg(v9::R_HVSIZE);
      r.details.set("prologue", acc.clean_slate());
    }
    info.body(ctx, r);
  } catch (const HwError& e) {
    r.verdict = VERDICT_INCONCLUSIVE;
    r.observed = std::string("hardware error: ") + e.what();
    r.details.set("error", e.what());
    r.note(r.observed);
  } catch (const std::exception& e) {
    r.verdict = VERDICT_INCONCLUSIVE;
    r.observed = std::string("internal error: ") + e.what();
    r.details.set("error", e.what());
    r.note(r.observed);
  }
  if (touched) {
    try {
      r.details.set("epilogue", acc.clean_slate());
      acc.set_reg(v9::R_HVSIZE, hvsize_saved ? hvsize_saved : v9::HV_BYTES);
    } catch (const std::exception& e) {
      r.details.set("epilogue_error", e.what());
      r.note(std::string("epilogue failed: ") + e.what());
      try {
        acc.reset_pulse();
        dma.reset();  // never leave an S2MM armed or an MM2S stalled
      } catch (...) {
        emergency_safe_state();
      }
    }
    try {
      r.details.set("gpio_after", acc.gpio_value());
    } catch (...) {
    }
  }
  r.details.set("counters", acc.counters_json());
  r.details.set("duration_ms", static_cast<double>(p.now_ns() - t0) / 1e6);
  return r;
}

// ------------------------------------------------------------------ CLI ----
namespace {

char g_abort_line[2048];
volatile size_t g_abort_len = 0;

void on_fatal_signal(int) {
  // Also on SIGBUS/SIGSEGV (e.g. an AXI error while a transfer is in flight):
  // the pointers are mapped in advance; a second fault while the signal is
  // blocked simply terminates the process.
  emergency_safe_state();
  if (g_abort_len) {
    ssize_t w = write(STDOUT_FILENO, g_abort_line, g_abort_len);
    (void)w;
  }
  _exit(4);
}

void prepare_abort_line(const DiagInfo& info) {
  Json j = Json::object();
  j.set("test", info.name);
  j.set("hypothesis", info.hypothesis);
  j.set("expected_if_bug", info.expected_if_bug);
  j.set("observed", "aborted by watchdog or signal; accelerator reset pulsed and AXI DMA reset");
  j.set("verdict", VERDICT_INCONCLUSIVE);
  Json d = Json::object();
  d.set("aborted", true);
  d.set("tool_version", V1DIAG_VERSION);
  j.set("details", d);
  std::string s = j.dump() + "\n";
  g_abort_len = s.size() < sizeof(g_abort_line) ? s.size() : 0;
  if (g_abort_len) memcpy(g_abort_line, s.data(), g_abort_len);
}

void usage(const char* prog, const DiagInfo& info) {
  fprintf(stderr,
          "usage: %s [options]\n"
          "  %s\n\n"
          "Hypothesis: %s\n\n"
          "options:\n"
          "  --sim[=rtl|ideal]    run against the behavioural model instead of /dev/mem\n"
          "  --sim-fault=drop:N|zero-s2mm   model fault injection (tests of the verdict logic)\n"
          "  --seed N             RNG seed (default 0x1DEA5EED)\n"
          "  --settle-us N        wait after each compute instruction (default 2000)\n"
          "  --dma-timeout-us N   per-transfer DMA timeout (default 200000)\n"
          "  --watchdog-s N       abort (and reset the accelerator) after N s (default 120)\n"
          "  --force              skip the 'PL is configured' interlock (devmem only)\n"
          "  --no-l2-sync         no L2C-310 Cache Sync before DMA doorbells (dsb only)\n"
          "  --verbose            more human-readable output on stderr\n"
          "  -h, --help           this help\n"
          "Output: one JSON line on stdout, a human-readable summary on stderr.\n"
          "Exit: 0 verdict produced, 2 usage error, 3 platform failure, 4 aborted.\n",
          prog, info.name, info.hypothesis);
}

bool parse_u64(const char* s, uint64_t* out) {
  if (!s || !*s) return false;
  char* end = 0;
  unsigned long long v = strtoull(s, &end, 0);
  if (*end) return false;
  *out = v;
  return true;
}

// The FPGA manager state, or "<missing>". V1DIAG_FPGA_STATE_FILE overrides the
// path (tests). On Zynq, "unknown" means PCFG_DONE is clear: PL not configured.
std::string read_fpga_state(std::string* path_out) {
  const char* env = getenv("V1DIAG_FPGA_STATE_FILE");
  std::string path = (env && *env) ? env : "/sys/class/fpga_manager/fpga0/state";
  *path_out = path;
  std::ifstream f(path.c_str());
  if (!f) return "<missing>";
  std::string s;
  std::getline(f, s);
  return s;
}

}  // namespace

int diag_main(const DiagInfo& info, int argc, char** argv) {
  Options opt;
  for (int i = 1; i < argc; ++i) {
    std::string a = argv[i];
    uint64_t v = 0;
    const char* val = (i + 1 < argc) ? argv[i + 1] : 0;
    if (a == "-h" || a == "--help") {
      usage(argv[0], info);
      return 0;
    } else if (a == "--sim" || a == "--sim=rtl") {
      opt.backend = "sim-rtl";
    } else if (a == "--sim=ideal") {
      opt.backend = "sim-ideal";
    } else if (a.compare(0, 17, "--sim-fault=drop:") == 0 && parse_u64(a.c_str() + 17, &v) && v > 0) {
      opt.sim_drop_mm2s_every = static_cast<unsigned>(v);
    } else if (a == "--sim-fault=zero-s2mm") {
      opt.sim_zero_s2mm = true;
    } else if (a == "--verbose") {
      opt.verbose = true;
    } else if (a == "--force") {
      opt.force = true;
    } else if (a == "--no-l2-sync") {
      opt.l2_sync = false;
    } else if ((a == "--seed" || a == "--settle-us" || a == "--dma-timeout-us" || a == "--watchdog-s") &&
               parse_u64(val, &v)) {
      if (a == "--seed") opt.seed = v;
      if (a == "--settle-us") opt.settle_us = static_cast<uint32_t>(v);
      if (a == "--dma-timeout-us") opt.dma_timeout_us = static_cast<uint32_t>(v);
      if (a == "--watchdog-s") {
        if (v == 0 || v > 3600) {
          fprintf(stderr, "%s: --watchdog-s must be 1..3600 (0 would disable the watchdog)\n", argv[0]);
          return 2;
        }
        opt.watchdog_s = static_cast<unsigned>(v);
      }
      ++i;
    } else {
      fprintf(stderr, "%s: bad argument '%s'\n", argv[0], a.c_str());
      usage(argv[0], info);
      return 2;
    }
  }

  if ((opt.sim_drop_mm2s_every || opt.sim_zero_s2mm) && opt.backend == "devmem") {
    fprintf(stderr, "%s: --sim-fault needs --sim\n", argv[0]);
    return 2;
  }
  prepare_abort_line(info);
  signal(SIGALRM, on_fatal_signal);
  signal(SIGINT, on_fatal_signal);
  signal(SIGTERM, on_fatal_signal);
  signal(SIGHUP, on_fatal_signal);
  signal(SIGBUS, on_fatal_signal);
  signal(SIGSEGV, on_fatal_signal);

  Platform* p = 0;
  Result r;
  r.test = info.name;
  r.hypothesis = info.hypothesis;
  r.expected_if_bug = info.expected_if_bug;
  try {
    if (opt.backend == "devmem") {
      std::string path;
      std::string st = read_fpga_state(&path);
      if (info.needs_accel && st != "operating" && !opt.force) {
        r.observed = "PL not known to be configured (fpga_manager state '" + st + "' in " + path +
                     "); refusing to touch PL addresses (--force to override)";
        r.details.set("fpga_manager_state", st);
        printf("%s\n", r.json_line().c_str());
        fprintf(stderr, "[%s] %s\n", info.name, r.observed.c_str());
        return 3;
      }
      p = open_devmem_platform(opt.l2_sync);
    } else {
      SimKnobs knobs;
      knobs.fault_drop_mm2s_every = opt.sim_drop_mm2s_every;
      knobs.fault_zero_s2mm = opt.sim_zero_s2mm;
      p = open_sim_platform(opt.backend == "sim-ideal" ? SIM_IDEAL : SIM_RTL, knobs);
    }
  } catch (const std::exception& e) {
    r.observed = std::string("cannot open platform: ") + e.what();
    r.details.set("error", e.what());
    printf("%s\n", r.json_line().c_str());
    fprintf(stderr, "[%s] %s\n", info.name, r.observed.c_str());
    return 3;
  }

  alarm(opt.watchdog_s);
  r = run_diag(info, *p, opt);
  alarm(0);
  delete p;

  printf("%s\n", r.json_line().c_str());
  fflush(stdout);
  fprintf(stderr, "[%s] verdict: %s\n", info.name, r.verdict.c_str());
  fprintf(stderr, "[%s] observed: %s\n", info.name, r.observed.c_str());
  for (size_t i = 0; i < r.summary.size(); ++i) fprintf(stderr, "[%s]   %s\n", info.name, r.summary[i].c_str());
  return 0;
}

}  // namespace v1diag
