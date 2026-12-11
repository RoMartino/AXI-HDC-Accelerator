// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
#include "common/cli.hpp"

#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <iostream>
#include <limits>
#include <sstream>

#include "hdc/error.hpp"
#include "hdc/sim/sim_system.hpp"

namespace hdc::app {

namespace {

bool parse_u64(const std::string& s, std::uint64_t& out) {
  if (s.empty() || s[0] == '-' || s[0] == '+') return false;
  char* end = nullptr;
  errno = 0;
  const unsigned long long v = std::strtoull(s.c_str(), &end, 0);
  if (errno != 0 || end == nullptr || *end != '\0') return false;
  out = v;
  return true;
}

std::vector<std::uint64_t> parse_list(const std::string& text, const char* what) {
  std::vector<std::uint64_t> out;
  std::stringstream ss(text);
  std::string item;
  while (std::getline(ss, item, ',')) {
    std::uint64_t v = 0;
    if (!parse_u64(item, v)) {
      throw Error(Errc::InvalidArgument, std::string(what) + ": '" + item + "' is not a number");
    }
    out.push_back(v);
  }
  return out;
}

}  // namespace

ArgParser::ArgParser(std::string program, std::string summary)
    : program_(std::move(program)), summary_(std::move(summary)) {}

void ArgParser::flag(const std::string& name, bool& target, const std::string& help) {
  Opt o;
  o.name = name;
  o.help = help;
  o.kind = 0;
  o.flag = &target;
  opts_.push_back(o);
}

void ArgParser::option(const std::string& name, std::string& target, const std::string& metavar,
                       const std::string& help) {
  Opt o;
  o.name = name;
  o.metavar = metavar;
  o.help = help;
  o.kind = 1;
  o.str = &target;
  opts_.push_back(o);
}

void ArgParser::option(const std::string& name, std::uint32_t& target, const std::string& metavar,
                       const std::string& help) {
  Opt o;
  o.name = name;
  o.metavar = metavar;
  o.help = help;
  o.kind = 2;
  o.u32 = &target;
  opts_.push_back(o);
}

void ArgParser::option(const std::string& name, std::uint64_t& target, const std::string& metavar,
                       const std::string& help) {
  Opt o;
  o.name = name;
  o.metavar = metavar;
  o.help = help;
  o.kind = 3;
  o.u64 = &target;
  opts_.push_back(o);
}

void ArgParser::optional_value(const std::string& name, bool& present, std::string& value,
                               const std::string& metavar, const std::string& help) {
  Opt o;
  o.name = name;
  o.metavar = metavar;
  o.help = help;
  o.kind = 4;
  o.flag = &present;
  o.str = &value;
  opts_.push_back(o);
}

std::string ArgParser::usage() const {
  std::ostringstream os;
  os << "usage: " << program_ << " [options]\n" << summary_ << "\n\noptions:\n";
  for (const Opt& o : opts_) {
    std::string left = "  --" + o.name;
    if (o.kind == 4) left += "[=" + o.metavar + "]";
    if (o.kind == 1 || o.kind == 2 || o.kind == 3) left += " " + o.metavar;
    os << left;
    if (left.size() < 30)
      os << std::string(30 - left.size(), ' ');
    else
      os << "\n" << std::string(30, ' ');
    os << o.help << "\n";
  }
  os << "  --help                      this text\n";
  return os.str();
}

std::optional<int> ArgParser::parse(int argc, const char* const* argv) {
  const auto fail = [this](const std::string& msg) {
    std::cerr << program_ << ": " << msg << "\n\n" << usage();
    return std::optional<int>(kExitUsage);
  };
  for (int i = 1; i < argc; ++i) {
    std::string arg = argv[i];
    if (arg == "--help" || arg == "-h") {
      std::cout << usage();
      return 0;
    }
    if (arg.rfind("--", 0) != 0) return fail("unexpected argument '" + arg + "'");
    std::string name = arg.substr(2), value;
    bool has_value = false;
    const std::size_t eq = name.find('=');
    if (eq != std::string::npos) {
      value = name.substr(eq + 1);
      name = name.substr(0, eq);
      has_value = true;
    }
    const Opt* opt = nullptr;
    for (const Opt& o : opts_) {
      if (o.name == name) opt = &o;
    }
    if (opt == nullptr) return fail("unknown option --" + name);
    if (opt->kind == 0) {
      if (has_value) return fail("--" + name + " takes no value");
      *opt->flag = true;
      continue;
    }
    if (opt->kind == 4) {
      *opt->flag = true;
      if (has_value) *opt->str = value;
      continue;
    }
    if (!has_value) {
      if (i + 1 >= argc) return fail("--" + name + " needs a value (" + opt->metavar + ")");
      value = argv[++i];
    }
    if (opt->kind == 1) {
      *opt->str = value;
    } else {
      std::uint64_t v = 0;
      if (!parse_u64(value, v) || (opt->kind == 2 && v > 0xFFFFFFFFull))
        return fail("--" + name + ": '" + value + "' is not a valid number");
      if (opt->kind == 2)
        *opt->u32 = static_cast<std::uint32_t>(v);
      else
        *opt->u64 = v;
    }
  }
  return std::nullopt;
}

void add_backend_options(ArgParser& p, BackendChoice& c) {
  p.option("backend", c.backend, "ref|accel",
           "where to compute (default: accel with --sim or --hw, ref otherwise)");
  p.optional_value("sim", c.sim, c.sim_config, "SIMD,SPM_NUM,CB,AW",
                   "simulated accelerator (default 16,4,16,16)");
  p.flag("hw", c.hw, "the accelerator of the board, through /dev/mem (root)");
  p.option("dma-max", c.dma_max, "BYTES",
           "largest DMA transfer (default 65535; v2 design: 8388607)");
  p.option("dma-buffers", c.dma_buffers, "TX,RX[,BYTES]",
           "physical DMA buffers (default 0x30000000,0x34000000,4194304)");
  p.flag("allow-system-ram", c.allow_system_ram,
         "accept DMA buffers in kernel RAM (/proc/iomem 'System RAM'): unsafe");
  p.flag("no-reset", c.no_reset, "do not reset the stream path and the core when opening");
  p.option("timeout-us", c.timeout_us, "US",
           "bound of one instruction or transfer (default 1 s, at most 1 h)");
  p.option("expect-simd", c.expect_simd, "N", "refuse an accelerator with another SIMD");
  p.option("expect-cb", c.expect_cb, "N", "refuse an accelerator with another COUNTER_BITS");
  p.option("expect-aw", c.expect_aw, "N", "refuse an accelerator with another ADDR_WIDTH");
  p.option("expect-spm", c.expect_spm, "N", "refuse an accelerator with another SPM_NUM");
  p.flag("verbose", c.verbose, "driver log on stderr (one line per instruction)");
}

std::string validate_choice(const BackendChoice& c) {
  if (!c.backend.empty() && c.backend != "ref" && c.backend != "accel")
    return "--backend must be ref or accel";
  if (c.sim && c.hw) return "--sim and --hw exclude each other";
  if (c.backend == "accel" && !c.sim && !c.hw) return "--backend accel needs --sim or --hw";
  return "";
}

AcceleratorOptions accelerator_options(const BackendChoice& c) {
  AcceleratorOptions o;
  o.max_dma_transfer_bytes = c.dma_max;
  if (c.timeout_us == 0 ||
      c.timeout_us > kMaxTimeoutUs) {  // beyond, steady_clock arithmetic overflows
    throw Error(Errc::InvalidArgument, "--timeout-us " + std::to_string(c.timeout_us) +
                                           " outside [1, " + std::to_string(kMaxTimeoutUs) +
                                           "] (one hour)");
  }
  o.timeout = std::chrono::microseconds(static_cast<std::int64_t>(c.timeout_us));
  o.reset_on_open = !c.no_reset;
  if (c.expect_simd != 0) o.expect.simd = c.expect_simd;
  if (c.expect_cb != 0) o.expect.counter_bits = c.expect_cb;
  if (c.expect_aw != 0) o.expect.addr_width = c.expect_aw;
  if (c.expect_spm != 0) o.expect.spm_num = c.expect_spm;
  if (!c.dma_buffers.empty()) {
    const std::vector<std::uint64_t> v = parse_list(c.dma_buffers, "--dma-buffers");
    if (v.size() < 2 || v.size() > 3)
      throw Error(Errc::InvalidArgument, "--dma-buffers wants TX,RX[,BYTES]");
    o.devmem.tx_phys = v[0];
    o.devmem.rx_phys = v[1];
    if (v.size() == 3) {
      // size_t is 32 bits on the board: a larger value would be truncated silently
      if (v[2] > std::numeric_limits<std::size_t>::max() || v[2] > 0xFFFFFFFFull) {
        throw Error(Errc::InvalidArgument,
                    "--dma-buffers: " + std::to_string(v[2]) + " B is beyond 32-bit addressing");
      }
      o.devmem.buffer_bytes = static_cast<std::size_t>(v[2]);
    }
  }
  o.devmem.allow_system_ram_buffers = c.allow_system_ram;
  if (c.verbose) {
    o.log = [](LogLevel level, std::string_view text) {
      const char* tag = level == LogLevel::Debug  ? "debug"
                        : level == LogLevel::Info ? "info"
                                                  : "warning";
      std::cerr << "[" << tag << "] " << text << "\n";
    };
  }
  return o;
}

Accelerator open_accelerator(const BackendChoice& c) {
  const AcceleratorOptions o = accelerator_options(c);
  if (c.hw) return Accelerator::open(o);
  sim::SimConfig sc;
  if (!c.sim_config.empty()) {
    const std::vector<std::uint64_t> v = parse_list(c.sim_config, "--sim");
    if (v.size() != 4)
      throw Error(Errc::InvalidArgument, "--sim wants SIMD,SPM_NUM,CB,AW, e.g. --sim=16,4,16,16");
    sc.simd = static_cast<std::uint32_t>(v[0]);
    sc.spm_num = static_cast<std::uint32_t>(v[1]);
    sc.counter_bits = static_cast<std::uint32_t>(v[2]);
    sc.addr_width = static_cast<std::uint32_t>(v[3]);
  }
  sc.busy_polls = 1;  // instructions are seen busy once, as on the board after INSTR
  auto sys = sim::SimSystem::create(sc);
  sys->set_recording(false);
  return Accelerator::attach(sys->platform(), o);
}

std::string target_name(const BackendChoice& c) {
  if (c.hw) return "hw";
  return "sim" + (c.sim_config.empty() ? std::string() : "=" + c.sim_config);
}

int run_main(const std::function<int()>& body) {
  try {
    return body();
  } catch (const Error& e) {
    std::cerr << "error (" << to_string(e.code()) << "): " << e.what() << "\n";
    return kExitError;
  } catch (const std::exception& e) {
    std::cerr << "error: " << e.what() << "\n";
    return kExitError;
  }
}

std::string json_escape(std::string_view text) {
  std::string out;
  for (const char ch : text) {
    switch (ch) {
      case '"':
        out += "\\\"";
        break;
      case '\\':
        out += "\\\\";
        break;
      case '\n':
        out += "\\n";
        break;
      case '\r':
        out += "\\r";
        break;
      case '\t':
        out += "\\t";
        break;
      default:
        if (static_cast<unsigned char>(ch) < 0x20) {
          char buf[8];
          std::snprintf(buf, sizeof buf, "\\u%04x", static_cast<unsigned>(ch));
          out += buf;
        } else {
          out += ch;
        }
    }
  }
  return out;
}

double now_seconds() {
  return std::chrono::duration<double>(std::chrono::steady_clock::now().time_since_epoch()).count();
}

}  // namespace hdc::app
