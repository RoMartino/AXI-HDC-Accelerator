// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
//
// hdc-bench: time of one instruction seen from software (driver included) and busy cycles from
// the performance counters, per operation; bandwidth of load and store.
#include <algorithm>
#include <chrono>
#include <iomanip>
#include <iostream>
#include <random>
#include <sstream>

#include "common/cli.hpp"
#include "hdc/regmap.hpp"

using namespace hdc::app;

namespace {

struct Stats {
  double min_us = 1e30, max_us = 0, sum_us = 0;
  std::uint64_t n = 0;
  void add(double us) {
    min_us = std::min(min_us, us);
    max_us = std::max(max_us, us);
    sum_us += us;
    ++n;
  }
  double mean() const { return n == 0 ? 0.0 : sum_us / static_cast<double>(n); }
};

double us_since(std::chrono::steady_clock::time_point t0) {
  return std::chrono::duration<double, std::micro>(std::chrono::steady_clock::now() - t0).count();
}

}  // namespace

int main(int argc, char** argv) {
  return run_main([&] {
    BackendChoice choice;
    std::uint32_t iterations = 1000, dim = 1024;
    std::uint64_t fclk = 100000000;
    bool json = false;
    ArgParser p(
        "hdc-bench",
        "Per operation: wall time of one call (driver, bus and accelerator) as min, mean and\n"
        "max over blocks of 16 calls, and the busy cycles from PERF_* with the time they take\n"
        "at --fclk-hz; then the bandwidth of MEMLD and MEMSTR through the DMA for 64 B, 4 KiB\n"
        "and 64 KiB (blocks of 4 transfers).");
    add_backend_options(p, choice);
    p.option("iterations", iterations, "N", "calls per operation (default 1000)");
    p.option("dim", dim, "D", "hypervector dimension (default 1024)");
    p.option("fclk-hz", fclk, "HZ", "accelerator clock for the cycle times (default 100000000)");
    p.flag("json", json, "one JSON line per measurement");
    if (const auto rc = p.parse(argc, argv)) return *rc;
    std::string bad = validate_choice(choice);
    if (bad.empty() && !choice.sim && !choice.hw) bad = "choose --sim or --hw";
    if (bad.empty() && (iterations == 0 || fclk == 0))
      bad = "--iterations and --fclk-hz must be positive";
    if (!bad.empty()) {
      std::cerr << "hdc-bench: " << bad << "\n";
      return kExitUsage;
    }
    hdc::Accelerator acc = open_accelerator(choice);
    const hdc::HardwareInfo& hw = acc.info();
    acc.set_dimension(dim);
    const std::uint32_t aw = hw.addr_width, hv = dim / 8, cb = hw.counter_bits;
    const hdc::SpmAddr A(0u << aw), B(1u << aw), C(2u << aw), D(3u << aw);
    std::mt19937_64 rng(1);
    std::vector<std::uint32_t> w(hv / 4);
    for (auto& x : w) x = static_cast<std::uint32_t>(rng());
    acc.load(A, w);
    acc.load(B, w);
    acc.load(D, std::vector<std::uint32_t>(static_cast<std::size_t>(hv) * cb / 4, 0u));
    constexpr std::uint32_t kBlock = 16, kXferBlock = 4;
    const std::uint32_t blocks = std::max(1u, iterations / kBlock);
    double clock_us = 0;
    {
      const auto c0 = std::chrono::steady_clock::now();
      for (int i = 0; i < 1000; ++i) (void)std::chrono::steady_clock::now();
      clock_us = us_since(c0) / 1000.0;
    }
    if (json) {
      std::cout << "{\"clock_read_us\":" << clock_us << "}\n";
    } else {
      std::cout << hw.to_string() << " (" << target_name(choice) << "), D=" << dim << ", "
                << blocks * kBlock << " calls per operation, cycle times at "
                << static_cast<double>(fclk) / 1e6 << " MHz; one clock reading costs " << clock_us
                << " us\n";
      std::cout << "  per call, from blocks of " << kBlock << " calls (" << kXferBlock
                << " transfers): min, mean and max over the blocks\n";
      std::cout << "  op        us/call min    mean     max   cycles  us(hw)  us(driver+bus)\n";
    }
    struct Op {
      const char* name;
      std::function<void()> run;
      std::uint32_t hdc::PerfCounters::*perf;
    };
    const Op ops[] = {
        {"bind", [&] { acc.bind(C, A, B); }, &hdc::PerfCounters::bind},
        {"bundle", [&] { acc.bundle(D, D, A); }, &hdc::PerfCounters::bundle},
        {"clip", [&] { acc.clip(C, D, 1); }, &hdc::PerfCounters::clip},
        {"permute", [&] { acc.permute(C, A, 1); }, &hdc::PerfCounters::permute},
        {"similarity", [&] { acc.similarity(C, A, B); }, &hdc::PerfCounters::similarity},
        {"search", [&] { (void)acc.search(C, A, B, 1); }, &hdc::PerfCounters::search},
    };
    for (const Op& op : ops) {
      op.run();  // warm-up: operand registers cached
      const hdc::PerfCounters before = hw.perf_counters ? acc.perf_counters() : hdc::PerfCounters{};
      // One method for min, mean and max: blocks of kBlock calls, one clock reading per block
      // (on the Zynq-7000 clock_gettime is a system call of about a microsecond), its cost
      // subtracted; the per-call time of a block is the block time / kBlock.
      Stats s;
      for (std::uint32_t blk = 0; blk < blocks; ++blk) {
        const auto t0 = std::chrono::steady_clock::now();
        for (std::uint32_t i = 0; i < kBlock; ++i) op.run();
        s.add(std::max(0.0, us_since(t0) - clock_us) / kBlock);
      }
      const double mean_us = s.mean();
      double cycles = -1;
      if (hw.perf_counters) {
        const hdc::PerfCounters after = acc.perf_counters();
        cycles = static_cast<double>(after.*(op.perf) - before.*(op.perf)) / (blocks * kBlock);
      }
      const double us_hw = cycles < 0 ? -1 : cycles * 1e6 / static_cast<double>(fclk);
      if (json) {
        std::cout << "{\"op\":\"" << op.name << "\",\"dim\":" << dim
                  << ",\"iterations\":" << blocks * kBlock << ",\"us_min\":" << s.min_us
                  << ",\"us_mean\":" << mean_us << ",\"us_max\":" << s.max_us << ",\"cycles\":";
        if (cycles < 0)
          std::cout << "null,\"us_hw\":null";
        else
          std::cout << cycles << ",\"us_hw\":" << us_hw;
        std::cout << "}\n";
      } else {
        std::cout << "  " << std::left << std::setw(10) << op.name << std::right << std::fixed
                  << std::setprecision(2) << std::setw(9) << s.min_us << std::setw(8) << mean_us
                  << std::setw(8) << s.max_us;
        if (cycles < 0)
          std::cout << "      n/a     n/a     n/a\n";
        else
          std::cout << std::setw(9) << std::setprecision(1) << cycles << std::setw(8)
                    << std::setprecision(3) << us_hw << std::setw(10) << std::setprecision(2)
                    << mean_us - us_hw << "\n";
        std::cout << std::defaultfloat;
      }
    }
    // MEMLD / MEMSTR through the DMA
    for (std::uint32_t bytes : {64u, 4096u, 65536u}) {
      if (bytes > hw.bank_bytes() || bytes % hw.row_bytes() != 0) continue;
      std::vector<std::uint32_t> data(bytes / 4);
      for (auto& x : data) x = static_cast<std::uint32_t>(rng());
      // the same method: blocks of kXferBlock transfers, per-transfer time = block time / size
      const std::uint32_t nblk =
          std::max(1u, std::min(iterations, bytes >= 65536 ? 100u : 1000u) / kXferBlock);
      const std::uint32_t n = nblk * kXferBlock;
      Stats ld, st;
      for (std::uint32_t blk = 0; blk < nblk; ++blk) {
        auto t0 = std::chrono::steady_clock::now();
        for (std::uint32_t i = 0; i < kXferBlock; ++i) acc.load(B, data);
        ld.add(std::max(0.0, us_since(t0) - clock_us) / kXferBlock);
        t0 = std::chrono::steady_clock::now();
        for (std::uint32_t i = 0; i < kXferBlock; ++i) acc.store(B, data);
        st.add(std::max(0.0, us_since(t0) - clock_us) / kXferBlock);
      }
      for (int k = 0; k < 2; ++k) {
        const Stats& s = k == 0 ? ld : st;
        const char* name = k == 0 ? "load" : "store";
        const double mbps = static_cast<double>(bytes) / s.mean();  // B/us = MB/s
        if (json) {
          std::cout << "{\"op\":\"" << name << "\",\"bytes\":" << bytes << ",\"iterations\":" << n
                    << ",\"us_min\":" << s.min_us << ",\"us_mean\":" << s.mean()
                    << ",\"us_max\":" << s.max_us << ",\"mb_per_s\":" << mbps << "}\n";
        } else {
          std::cout << "  " << std::left << std::setw(6) << name << std::right << std::setw(6)
                    << bytes << " B" << std::fixed << std::setprecision(2) << std::setw(10)
                    << s.min_us << std::setw(9) << s.mean() << std::setw(9) << s.max_us << " us  "
                    << std::setprecision(1) << mbps << " MB/s\n"
                    << std::defaultfloat;
        }
      }
    }
    return kExitOk;
  });
}
