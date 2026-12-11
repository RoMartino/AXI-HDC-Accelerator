// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
//
// Command-line helpers shared by the hdc-* programs (hdc::app): option parsing, the choice of
// backend and accelerator (--sim / --hw), error reporting with the exit codes of plan D2 and
// JSON output.
#ifndef HDC_APPS_COMMON_CLI_HPP
#define HDC_APPS_COMMON_CLI_HPP

#include <cstdint>
#include <functional>
#include <memory>
#include <optional>
#include <string>
#include <string_view>
#include <vector>

#include "hdc/accelerator.hpp"

namespace hdc::app {

/// Exit codes (plan D2).
inline constexpr int kExitOk = 0, kExitError = 1, kExitUsage = 2, kExitMismatch = 3;
/// Largest --timeout-us: one hour (the deadline arithmetic in nanoseconds stays far from overflow).
inline constexpr std::uint64_t kMaxTimeoutUs = 3600ull * 1000000ull;

/// Minimal --long-option parser: "--name value" or "--name=value"; flags take no value; options
/// declared with an optional value accept "--name" alone or "--name=value".
class ArgParser {
 public:
  ArgParser(std::string program, std::string summary);
  void flag(const std::string& name, bool& target, const std::string& help);
  void option(const std::string& name, std::string& target, const std::string& metavar,
              const std::string& help);
  void option(const std::string& name, std::uint32_t& target, const std::string& metavar,
              const std::string& help);
  void option(const std::string& name, std::uint64_t& target, const std::string& metavar,
              const std::string& help);
  /// "--name" sets `present`; "--name=value" also sets `value`.
  void optional_value(const std::string& name, bool& present, std::string& value,
                      const std::string& metavar, const std::string& help);
  /// nullopt: go on; 0: --help was printed; 2: usage error (message and usage on stderr).
  std::optional<int> parse(int argc, const char* const* argv);
  std::string usage() const;

 private:
  struct Opt {
    std::string name, metavar, help;
    int kind;  // 0 flag, 1 string, 2 u32, 3 u64, 4 optional value
    bool* flag = nullptr;
    std::string* str = nullptr;
    std::uint32_t* u32 = nullptr;
    std::uint64_t* u64 = nullptr;
  };
  std::string program_, summary_;
  std::vector<Opt> opts_;
};

/// Where the accelerator comes from and how it is driven.
struct BackendChoice {
  std::string backend;  ///< "ref" or "accel"; "" = accel with --sim/--hw, ref otherwise
  bool sim = false;     ///< --sim[=SIMD,SPM_NUM,CB,AW]
  std::string sim_config;
  bool hw = false;  ///< --hw: the board through /dev/mem
  std::uint32_t dma_max = 0xFFFF;
  std::uint64_t timeout_us = 1000000;
  std::uint32_t expect_simd = 0, expect_cb = 0, expect_aw = 0, expect_spm = 0;  ///< 0 = any
  std::string dma_buffers;  ///< --dma-buffers TX,RX[,BYTES] (hex or decimal)
  bool allow_system_ram = false;
  bool no_reset = false;
  bool verbose = false;
  /// True if the accel backend is selected (explicitly or by --sim/--hw).
  bool accel() const { return backend == "accel" || (backend.empty() && (sim || hw)); }
};

void add_backend_options(ArgParser& parser, BackendChoice& choice);
/// Checks the combination (exactly one of --sim/--hw for the accel backend). @return an error
/// message, empty if fine.
std::string validate_choice(const BackendChoice& choice);
/// AcceleratorOptions from the choice (log on stderr with --verbose).
AcceleratorOptions accelerator_options(const BackendChoice& choice);
/// --sim: a simulated board; --hw: Accelerator::open on /dev/mem.
/// @throws hdc::Error (InvalidArgument) for a malformed --sim configuration, and the errors of
/// Accelerator::open/attach.
Accelerator open_accelerator(const BackendChoice& choice);
/// "sim SIMD=16 ..." or "hw" for reports.
std::string target_name(const BackendChoice& choice);

/// Runs `body`; an hdc::Error is printed as "error (<Errc>): <message>" and gives exit code 1.
int run_main(const std::function<int()>& body);
/// JSON string literal content (quotes, backslashes and controls escaped).
std::string json_escape(std::string_view text);
/// Seconds of a steady clock (for timings).
double now_seconds();

}  // namespace hdc::app

#endif
