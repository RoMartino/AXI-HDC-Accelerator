// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
// a. PL clock: read the SLCR clock registers (read-only) and compute FCLK0.
// Touches nothing in the PL.
#include <math.h>

#include <sstream>

#include "../common/hwdefs.hpp"
#include "diags.hpp"

namespace v1diag {

using namespace v9;

namespace {

double pll_hz(uint32_t ctrl, double ps) {
  if (ctrl & (1u << 4)) return ps;  // PLL_BYPASS_FORCE
  return ps * static_cast<double>((ctrl >> 12) & 0x7Fu);
}

double rel(double a, double b) { return b != 0 ? fabs(a - b) / b : 1e9; }

void body(Ctx& ctx, Result& r) {
  Region& s = ctx.p.slcr();
  const double ps = PS_CLK_HZ_ZYBO;
  uint32_t arm = s.rd(SLCR_ARM_PLL_CTRL), ddr = s.rd(SLCR_DDR_PLL_CTRL), io = s.rd(SLCR_IO_PLL_CTRL);
  uint32_t st = s.rd(SLCR_PLL_STATUS), armclk = s.rd(SLCR_ARM_CLK_CTRL), f0 = s.rd(SLCR_FPGA0_CLK_CTRL);
  Json regs = Json::object();
  regs.set("ARM_PLL_CTRL", hex32(arm));
  regs.set("DDR_PLL_CTRL", hex32(ddr));
  regs.set("IO_PLL_CTRL", hex32(io));
  regs.set("PLL_STATUS", hex32(st));
  regs.set("ARM_CLK_CTRL", hex32(armclk));
  regs.set("FPGA0_CLK_CTRL", hex32(f0));
  r.details.set("slcr", regs);

  double arm_hz = pll_hz(arm, ps), ddr_hz = pll_hz(ddr, ps), io_hz = pll_hz(io, ps);
  uint32_t src = (f0 >> 4) & 3u, d0 = (f0 >> 8) & 0x3Fu, d1 = (f0 >> 20) & 0x3Fu;
  double src_hz = (src == 2) ? arm_hz : (src == 3) ? ddr_hz : io_hz;
  double fclk0 = (d0 && d1) ? src_hz / (d0 * d1) : 0.0;
  uint32_t csrc = (armclk >> 4) & 3u, cdiv = (armclk >> 8) & 0x3Fu;
  double csrc_hz = (csrc == 2) ? ddr_hz : (csrc == 3) ? io_hz : arm_hz;
  double cpu_hz = cdiv ? csrc_hz / cdiv : 0.0;

  r.details.set("ps_clk_hz_assumed", ps);
  r.details.set("io_pll_hz", io_hz);
  r.details.set("arm_pll_hz", arm_hz);
  r.details.set("fpga0_source", src == 2 ? "ARM PLL" : src == 3 ? "DDR PLL" : "IO PLL");
  r.details.set("fpga0_divisor0", d0);
  r.details.set("fpga0_divisor1", d1);
  r.details.set("fpga0_matches_ps7_init", (f0 & 0x03F03F30u) == 0x00100B00u);
  r.details.set("fclk0_hz", fclk0);
  r.details.set("cpu_6x4x_hz_from_slcr", cpu_hz);
  r.details.set("config_hpp_frequency_hz", CONFIG_HPP_FREQUENCY);

  uint64_t os_cpu = ctx.p.os_cpu_hz(), os_fclk = ctx.p.os_fclk0_hz();
  bool cross_known = os_cpu != 0;
  bool cross_ok = cross_known && rel(cpu_hz, static_cast<double>(os_cpu)) < 0.01;
  r.details.set("cpu_hz_from_os", static_cast<unsigned long long>(os_cpu));
  r.details.set("ps_clk_cross_check", cross_known ? (cross_ok ? "ok" : "MISMATCH") : "unavailable");
  if (os_fclk) r.details.set("fclk0_hz_from_linux_clk", static_cast<unsigned long long>(os_fclk));

  if (fclk0 > 0) {
    // lib/ converts cycles with CLOCK_PERIOD_NS = 1e9/110e6; real period is 1e9/fclk0.
    r.details.set("timing_error_pct_if_config_used", (fclk0 / CONFIG_HPP_FREQUENCY - 1.0) * 100.0);
  }
  std::ostringstream obs;
  obs << "FCLK0 = " << fclk0 / 1e6 << " MHz (" << (src == 2 ? "ARM" : src == 3 ? "DDR" : "IO") << " PLL "
      << src_hz / 1e6 << " MHz / " << d0 << " / " << d1 << "); config.hpp assumes "
      << CONFIG_HPP_FREQUENCY / 1e6 << " MHz";
  r.observed = obs.str();
  r.note(r.observed);
  r.note("CPU from SLCR " + std::to_string(static_cast<long long>(cpu_hz)) + " Hz, from OS " +
         std::to_string(static_cast<long long>(os_cpu)) + " Hz (PS_CLK cross-check: " +
         (cross_known ? (cross_ok ? "ok" : "MISMATCH") : "unavailable") + ")");

  if (cross_known && !cross_ok) {
    r.verdict = VERDICT_INCONCLUSIVE;
    r.note("the CPU clock computed with PS_CLK=33.333 MHz does not match the OS: PS_CLK assumption wrong?");
  } else if (fclk0 > 0 && rel(fclk0, CONFIG_HPP_FREQUENCY) < 0.005) {
    r.verdict = VERDICT_NOT_REPRODUCED;
  } else if (fclk0 > 0 && rel(fclk0, PL_FCLK0_HZ_EXPECTED) < 0.005) {
    r.verdict = VERDICT_CONFIRMED;
  } else {
    r.verdict = VERDICT_INCONCLUSIVE;
    r.note("FCLK0 matches neither 90.909 MHz (V9 handoff) nor 110 MHz (config.hpp)");
  }
}

}  // namespace

const DiagInfo& diag_a_clock() {
  static const DiagInfo info = {
      "a_clock",
      "lib/inc/config.hpp assumes FREQUENCY = 110 MHz for the accelerator clock, but the V9 PS "
      "configuration (ps7_init) sets FCLK0 = IO PLL 1000 MHz / 11 / 1 = 90.909 MHz",
      "SLCR FPGA0_CLK_CTRL selects IO PLL with divisors 11 and 1 (FCLK0 = 90.909 MHz), i.e. any "
      "cycle-to-time conversion done with config.hpp is off by about 17%",
      false, body};
  return info;
}

}  // namespace v1diag
