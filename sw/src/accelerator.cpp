// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
#include "hdc/accelerator.hpp"

#include <algorithm>
#include <array>
#include <sstream>
#include <string>
#include <utility>
#include <vector>

#include "hdc/error.hpp"
#include "hdc/hw/dma.hpp"
#include "hdc/regmap.hpp"

namespace hdc {

namespace r = regmap::reg;

namespace {

constexpr std::uint32_t kBusy = r::status::kBusy.mask(), kDone = r::status::kDone.mask(),
                        kError = r::status::kError.mask(), kOverflow = r::status::kOverflow.mask(),
                        kRejected = r::status::kRejected.mask();
constexpr std::uint32_t kSticky = kDone | kError | kOverflow | kRejected;
/// Polls of STATUS before the first look at the clock: most instructions end before the first
/// poll returns, so the common path never reads the clock.
constexpr unsigned kPollsBeforeClock = 16;

/// Operand registers, in the order of the register cache.
enum Operand : std::size_t { kHvsize, kRs1, kRs2, kRd, kHvclass, kRsize, kWsize, kOperands };
constexpr std::array<std::uint32_t, kOperands> kOperandOffset{
    r::hvsize::kOffset,  r::rs1::kOffset,   r::rs2::kOffset,  r::rd::kOffset,
    r::hvclass::kOffset, r::rsize::kOffset, r::wsize::kOffset};

std::string hex(std::uint64_t v) {
  std::ostringstream os;
  os << "0x" << std::hex << v;
  return os.str();
}

bool power_of_two(std::uint32_t v) { return v != 0 && (v & (v - 1)) == 0; }

std::uint32_t log2_u32(std::uint32_t v) {
  std::uint32_t n = 0;
  while ((1u << n) < v) ++n;
  return n;
}

int perf_offset(isa::Opcode op) {
  switch (op) {
    case isa::Opcode::Bind:
      return static_cast<int>(r::perf_bind::kOffset);
    case isa::Opcode::Bundle:
      return static_cast<int>(r::perf_bundle::kOffset);
    case isa::Opcode::Clip:
      return static_cast<int>(r::perf_clip::kOffset);
    case isa::Opcode::Permute:
      return static_cast<int>(r::perf_perm::kOffset);
    case isa::Opcode::Similarity:
      return static_cast<int>(r::perf_sim::kOffset);
    case isa::Opcode::Search:
      return static_cast<int>(r::perf_search::kOffset);
    default:
      return -1;
  }
}

/// Which operand registers an opcode reads (hdcref.regmap.OPCODE_USES).
std::vector<Operand> uses(isa::Opcode op) {
  switch (op) {
    case isa::Opcode::Search:
      return {kHvsize, kRs1, kRs2, kRd, kHvclass};
    case isa::Opcode::MemLoad:
      return {kWsize, kRs1};
    case isa::Opcode::MemStore:
      return {kRsize, kRs1};
    default:
      return {kHvsize, kRs1, kRs2, kRd};
  }
}

std::uint32_t value_of(Operand o, const isa::Registers& g) {
  switch (o) {
    case kHvsize:
      return g.hvsize;
    case kRs1:
      return g.rs1;
    case kRs2:
      return g.rs2;
    case kRd:
      return g.rd;
    case kHvclass:
      return g.hvclass;
    case kRsize:
      return g.rsize;
    case kWsize:
      return g.wsize;
    default:
      return 0;
  }
}

}  // namespace

Status Status::decode(std::uint32_t raw) noexcept {
  Status s;
  s.raw = raw;
  s.busy = (raw & kBusy) != 0;
  s.done = (raw & kDone) != 0;
  s.error = (raw & kError) != 0;
  s.overflow = (raw & kOverflow) != 0;
  s.rejected = (raw & kRejected) != 0;
  return s;
}

struct Accelerator::Impl {
  hw::Platform platform;
  AcceleratorOptions options;
  HardwareInfo info;
  isa::Config cfg;
  std::unique_ptr<hw::AxiDma> dma;
  std::uint32_t dim = 0;
  std::uint64_t generation = 0;
  std::array<std::optional<std::uint32_t>, kOperands> cache{};

  hw::RegisterBus& regs() { return *platform.accel; }
  hw::Clock& clock() { return *platform.clock; }
  void log(LogLevel level, const std::string& text) const {
    if (options.log) options.log(level, text);
  }
  void invalidate_cache() { cache.fill(std::nullopt); }

  void write_operand(Operand o, std::uint32_t v) {
    if (options.cache_registers && cache[o] && *cache[o] == v) return;
    regs().write32(kOperandOffset[o], v);
    cache[o] = v;
  }

  /// isa::check before any bus access (plan D10, Review Focus 2).
  void validate(isa::Opcode op, const isa::Registers& g) const {
    if (!options.validate) return;
    const isa::CheckResult c = isa::check(static_cast<std::uint32_t>(op), g, cfg);
    if (c) {
      throw Error(Errc::InvalidArgument,
                  std::string(isa::to_string(op)) + ": " + c.detail +
                      " (the hardware would raise " +
                      isa::describe_exception(static_cast<std::uint32_t>(c.code)) + ")",
                  static_cast<std::uint32_t>(c.code));
    }
  }

  /// Polls STATUS until the instruction ended (or was rejected). @throws Timeout.
  std::uint32_t wait_end(const char* what) {
    hw::RegisterBus& bus = regs();
    std::chrono::nanoseconds deadline{0};
    for (unsigned i = 0;; ++i) {
      const std::uint32_t st = bus.read32(r::status::kOffset);
      if ((st & kBusy) == 0 && (st & (kDone | kError | kRejected)) != 0) return st;
      if (i == kPollsBeforeClock) {
        deadline = clock().now() + options.timeout;
      } else if (i > kPollsBeforeClock && clock().now() > deadline) {
        throw Error(Errc::Timeout, std::string(what) + ": no completion within " +
                                       std::to_string(options.timeout.count()) +
                                       " us (STATUS=" + hex(st) + ")");
      }
    }
  }

  /// Reads EXC_CODE/EXC_INFO if error is set (before the W1C), then clears exactly the flags seen.
  Status conclude(std::uint32_t raw) {
    Status s = Status::decode(raw);
    if (s.error) {
      s.exception_code = regs().read32(r::exc_code::kOffset);
      s.exception_info = regs().read32(r::exc_info::kOffset);
    }
    if ((raw & kSticky) != 0) regs().write32(r::status::kOffset, raw & kSticky);
    return s;
  }

  /// Turns a rejected or failed instruction into an exception.
  void raise_if_failed(const char* what, const Status& s) {
    if (s.rejected) {
      invalidate_cache();
      throw Error(Errc::InstructionRejected,
                  std::string(what) + ": the accelerator rejected the instruction (STATUS=" +
                      hex(s.raw) + "): INSTR was written while it was busy or held in reset");
    }
    if (s.error) {
      invalidate_cache();
      throw Error(Errc::HardwareException,
                  std::string(what) + ": hardware exception " +
                      isa::describe_exception(s.exception_code) + ", " +
                      isa::describe_exc_info(s.exception_info),
                  s.exception_code);
    }
  }

  /// One compute instruction: check, operands, INSTR, wait, conclude.
  Status run(isa::Opcode op, const isa::Registers& g) {
    validate(op, g);
    for (Operand o : uses(op)) write_operand(o, value_of(o, g));
    regs().write32(r::instr::kOffset, static_cast<std::uint32_t>(op));
    std::uint32_t raw = 0;
    try {
      raw = wait_end(isa::to_string(op));
    } catch (const Error& e) {
      if (e.code() != Errc::Timeout) throw;
      soft_reset_after_timeout();
      throw Error(Errc::Timeout, std::string(e.what()) + "; the core was soft-reset");
    }
    const Status s = conclude(raw);
    if (options.log) {
      std::ostringstream os;
      os << isa::to_string(op) << " hvsize=" << g.hvsize << " rs1=" << hex(g.rs1)
         << " rs2=" << hex(g.rs2) << " rd=" << hex(g.rd);
      if (op == isa::Opcode::Search) os << " classes=" << g.hvclass;
      os << " -> STATUS=" << hex(raw);
      log(LogLevel::Debug, os.str());
    }
    raise_if_failed(isa::to_string(op), s);
    return s;
  }

  void soft_reset_after_timeout() {
    try {
      soft_reset();
    } catch (const Error&) {
      // the timeout is what the caller must see; a failing reset shows up at the next call
    }
  }

  void soft_reset() {
    regs().write32(r::control::kOffset, r::control::kSoftReset.mask());
    invalidate_cache();
    ++generation;
    const std::chrono::nanoseconds deadline = clock().now() + options.timeout;
    std::uint32_t st = 0;
    while (((st = regs().read32(r::status::kOffset)) & kBusy) != 0) {
      if (clock().now() > deadline) {
        throw Error(Errc::Timeout, "soft reset: the core is still busy after " +
                                       std::to_string(options.timeout.count()) +
                                       " us (STATUS=" + hex(st) + ")");
      }
    }
    regs().write32(r::status::kOffset, kSticky);
  }

  void recover(bool at_open = false) {
    if (at_open) {
      log(LogLevel::Info, "start-up: DMA reset, GPIO bit 0 low and high, DMA reset, soft reset");
    } else {
      log(LogLevel::Warning,
          "recovering the stream path (DMA reset, GPIO reset, DMA reset); the scratchpad "
          "contents are no longer reliable");
    }
    try {
      dma->reset();
    } catch (const Error& e) {
      log(LogLevel::Warning, std::string("first DMA reset: ") + e.what());
    }
    platform.gpio->write32(0, 0u);  // bit 0 low: core (and, in the v2 design, FIFOs) in reset
    clock().sleep_for(options.gpio_reset_hold);
    platform.gpio->write32(0, 1u);
    clock().sleep_for(options.gpio_reset_hold);
    dma->reset();
    if (!options.gpio_resets_stream_path) drain_s2mm();
    soft_reset();
  }

  /// Core-only GPIO: stale beats may wait in the output FIFO. Arm S2MM for the longest transfer
  /// and discard what arrives within drain_timeout.
  void drain_s2mm() {
    const std::uint32_t granule = std::max(cfg.row_bytes(), options.dma_alignment);
    const std::size_t cap =
        std::min<std::size_t>(platform.rx->size(), options.max_dma_transfer_bytes);
    const auto bytes = static_cast<std::uint32_t>(cap / granule * granule);
    if (bytes == 0) return;
    try {
      dma->start(hw::DmaChannel::S2mm, platform.rx->phys_addr(), bytes);
      const std::uint32_t got = dma->wait_for(hw::DmaChannel::S2mm, options.drain_timeout);
      log(LogLevel::Warning, "drained " + std::to_string(got) + " B of stale stream data");
    } catch (const Error&) {
      // nothing to drain (timeout) or a short packet error: the DMA is reset below
    }
    dma->reset();
  }

  void check_transfer(isa::Opcode op, SpmAddr addr, std::size_t words) const {
    const std::uint64_t bytes = static_cast<std::uint64_t>(words) * 4u;
    if (bytes == 0 || bytes > cfg.bank_bytes()) {
      throw Error(Errc::InvalidArgument,
                  std::string(isa::to_string(op)) + ": " + std::to_string(bytes) +
                      " B: must be a positive multiple of the row (" +
                      std::to_string(cfg.row_bytes()) + " B) up to a bank (" +
                      std::to_string(cfg.bank_bytes()) + " B)",
                  regmap::exc_code::kIllegalVectorSize);
    }
    isa::Registers g;
    g.rs1 = addr.value();
    (op == isa::Opcode::MemLoad ? g.wsize : g.rsize) = static_cast<std::uint32_t>(bytes);
    const isa::CheckResult c = isa::check(static_cast<std::uint32_t>(op), g, cfg);
    if (c) {  // always checked: a MEMLD/MEMSTR the hardware refuses would leave the DMA waiting
      throw Error(Errc::InvalidArgument,
                  std::string(isa::to_string(op)) + ": " + c.detail +
                      " (the hardware would raise " +
                      isa::describe_exception(static_cast<std::uint32_t>(c.code)) + ")",
                  static_cast<std::uint32_t>(c.code));
    }
  }

  /// Before the DMA starts, an accepted MEMLD has no data and must be busy. A MEMLD that already
  /// ended (done, or error) consumed beats that were waiting in the input stream: stale data of
  /// an earlier aborted transfer. That is reported (the caller recovers the stream path) instead
  /// of starting the DMA, whose packet would otherwise stay in the FIFO for the next MEMLD.
  void check_memld_waits() {
    std::uint32_t st = 0;
    // STATUS = 0 (not busy, no flag) can only mean that the INSTR write is not visible yet: the
    // register file guarantees busy or the outcome to a read that follows the write response.
    for (int i = 0; i < 8 && (st = regs().read32(r::status::kOffset)) == 0; ++i) {
    }
    if ((st & kBusy) != 0) return;
    const Status s = conclude(st);
    raise_if_failed("MEMLD", s);  // error (e.g. TLAST_MISMATCH on stale beats) or rejected
    throw Error(Errc::DmaError,
                "stale data in the input stream: the MEMLD ended before the DMA started (STATUS=" +
                    hex(st) + "), with beats left by an earlier transfer");
  }

  /// A failure in the middle of a transfer: recover the stream path, then report.
  [[noreturn]] void transfer_failed(const char* what, const Error& e) {
    try {
      recover();
    } catch (const Error& r2) {
      throw Error(
          e.code(),
          std::string(what) + ": " + e.what() + "; stream-path recovery failed too: " + r2.what(),
          e.hw_code());
    }
    throw Error(e.code(),
                std::string(what) + ": " + e.what() +
                    "; stream path recovered, scratchpad contents no longer reliable",
                e.hw_code());
  }

  void load(SpmAddr dst, Span<const std::uint32_t> words) {
    check_transfer(isa::Opcode::MemLoad, dst, words.size());
    const std::uint32_t granule = std::max(cfg.row_bytes(), options.dma_alignment);
    hw::MemoryWindow& tx = *platform.tx;
    const std::size_t piece_max = tx.size() / granule * granule;
    if (piece_max == 0)
      throw Error(Errc::Internal, "MEMLD: TX buffer smaller than one DMA granule");
    const std::size_t total = words.size() * 4u;
    for (std::size_t piece = 0; piece < total; piece += piece_max) {
      const auto piece_bytes = static_cast<std::uint32_t>(std::min(piece_max, total - piece));
      tx.write_words(0, words.subspan(piece / 4u, piece_bytes / 4u));
      tx.sync_for_device();
      for (const hw::DmaChunk& c : dma->plan(piece_bytes, granule)) {
        const std::uint32_t at = dst.value() + static_cast<std::uint32_t>(piece) + c.offset;
        write_operand(kWsize, c.bytes);
        write_operand(kRs1, at);
        regs().write32(r::instr::kOffset, regmap::opcode::kMemld);
        try {
          check_memld_waits();
          dma->start(hw::DmaChannel::Mm2s, tx.phys_addr() + c.offset, c.bytes);
          dma->wait(hw::DmaChannel::Mm2s);
          const Status s = conclude(wait_end("MEMLD"));
          raise_if_failed("MEMLD", s);
        } catch (const Error& e) {
          transfer_failed("MEMLD", e);
        }
        if (options.log) {
          log(LogLevel::Debug, "MEMLD " + std::to_string(c.bytes) + " B to " + hex(at));
        }
      }
    }
  }

  void store(SpmAddr src, Span<std::uint32_t> words) {
    check_transfer(isa::Opcode::MemStore, src, words.size());
    const std::uint32_t granule = std::max(cfg.row_bytes(), options.dma_alignment);
    hw::MemoryWindow& rx = *platform.rx;
    const std::size_t piece_max = rx.size() / granule * granule;
    if (piece_max == 0)
      throw Error(Errc::Internal, "MEMSTR: RX buffer smaller than one DMA granule");
    const std::size_t total = words.size() * 4u;
    for (std::size_t piece = 0; piece < total; piece += piece_max) {
      const auto piece_bytes = static_cast<std::uint32_t>(std::min(piece_max, total - piece));
      for (const hw::DmaChunk& c : dma->plan(piece_bytes, granule)) {
        const std::uint32_t at = src.value() + static_cast<std::uint32_t>(piece) + c.offset;
        try {
          dma->start(hw::DmaChannel::S2mm, rx.phys_addr() + c.offset, c.bytes);
          write_operand(kRsize, c.bytes);
          write_operand(kRs1, at);
          regs().write32(r::instr::kOffset, regmap::opcode::kMemstr);
          const std::uint32_t got = dma->wait(hw::DmaChannel::S2mm);
          if (got != c.bytes) {
            throw Error(Errc::DmaError, "S2MM received " + std::to_string(got) + " B, expected " +
                                            std::to_string(c.bytes) + " B");
          }
          const Status s = conclude(wait_end("MEMSTR"));
          raise_if_failed("MEMSTR", s);
        } catch (const Error& e) {
          transfer_failed("MEMSTR", e);
        }
        if (options.log) {
          log(LogLevel::Debug, "MEMSTR " + std::to_string(c.bytes) + " B from " + hex(at));
        }
      }
      rx.sync_for_cpu();
      rx.read_words(0, words.subspan(piece / 4u, piece_bytes / 4u));
    }
  }

  isa::Registers vector_regs() const {
    if (dim == 0) {
      throw Error(Errc::InvalidArgument, "the dimension is not set: call set_dimension() first",
                  regmap::exc_code::kIllegalVectorSize);
    }
    isa::Registers g;
    g.hvsize = dim / 8u;
    return g;
  }
};

namespace {

void check_identity(hw::RegisterBus& bus, const ExpectedConfig& expect, HardwareInfo& info) {
  // Reads only (Review Focus 5): an unknown bitstream is probed safely.
  const std::uint32_t id = bus.read32(r::id::kOffset);
  const std::uint32_t version = bus.read32(r::version::kOffset);
  const std::uint32_t config = bus.read32(r::config::kOffset);
  const std::uint32_t simd_reg = bus.read32(r::simd::kOffset);
  const std::uint32_t spm_reg = bus.read32(r::spm_num::kOffset);
  if (id != isa::kIdMagic) {
    if (id == 0 && power_of_two(simd_reg) && simd_reg <= 32 && spm_reg >= 1 && spm_reg <= 64) {
      throw Error(Errc::WrongBitstream,
                  "v1 accelerator (V9 bitstream): ID=0x00000000 at 0x4C, SIMD=" +
                      std::to_string(simd_reg) + " SPM_NUM=" + std::to_string(spm_reg) +
                      "; this library drives the v2 hardware: load a v2 bitstream");
    }
    throw Error(Errc::WrongBitstream, "no HDC accelerator v2: ID=" + hex(id) + " (expected " +
                                          hex(isa::kIdMagic) + " \"HDCA\")");
  }
  info.magic = id;
  info.version.major = r::version::kMajor.get(version);
  info.version.minor = r::version::kMinor.get(version);
  info.version.patch = r::version::kPatch.get(version);
  if (info.version.major != regmap::kVersionMajor) {
    throw Error(Errc::UnsupportedVersion, "hardware version " + info.version.to_string() +
                                              ": this library supports " +
                                              std::to_string(regmap::kVersionMajor) + ".x");
  }
  info.simd = r::config::kSimd.get(config);
  info.spm_num = r::config::kSpmNum.get(config);
  info.counter_bits = r::config::kCounterBits.get(config);
  info.addr_width = r::config::kAddrWidth.get(config);
  info.perf_counters = r::config::kPerfCounters.get(config) != 0;
  std::vector<std::string> bad;
  if (!power_of_two(info.simd) || info.simd > 32) bad.push_back("SIMD not a power of 2 in [1, 32]");
  if (info.spm_num < 1 || info.spm_num > 64) bad.push_back("SPM_NUM outside [1, 64]");
  if (info.counter_bits != 4 && info.counter_bits != 8 && info.counter_bits != 16 &&
      info.counter_bits != 32) {
    bad.push_back("COUNTER_BITS not 4, 8, 16 or 32");
  }
  if (info.simd != 0 && (info.addr_width < log2_u32(info.row_bytes()) || info.addr_width > 24))
    bad.push_back("ADDR_WIDTH outside [log2(row), 24]");
  if (info.simd != simd_reg)
    bad.push_back("CONFIG.simd differs from SIMD=" + std::to_string(simd_reg));
  if (info.spm_num != spm_reg) {
    bad.push_back("CONFIG.spm_num differs from SPM_NUM=" + std::to_string(spm_reg));
  }
  if (!bad.empty()) {
    std::string msg = "implausible CONFIG=" + hex(config) + " (SIMD=" + std::to_string(info.simd) +
                      " SPM_NUM=" + std::to_string(info.spm_num) +
                      " COUNTER_BITS=" + std::to_string(info.counter_bits) +
                      " ADDR_WIDTH=" + std::to_string(info.addr_width) + "):";
    for (const std::string& b : bad) msg += " " + b + ";";
    msg.pop_back();
    throw Error(Errc::WrongBitstream, msg);
  }
  std::string diff;
  const auto cmp = [&diff](const char* name, std::uint32_t have,
                           const std::optional<std::uint32_t>& want) {
    if (want && *want != have) {
      if (!diff.empty()) diff += "; ";
      diff +=
          std::string(name) + "=" + std::to_string(have) + ", expected " + std::to_string(*want);
    }
  };
  cmp("SIMD", info.simd, expect.simd);
  cmp("SPM_NUM", info.spm_num, expect.spm_num);
  cmp("COUNTER_BITS", info.counter_bits, expect.counter_bits);
  cmp("ADDR_WIDTH", info.addr_width, expect.addr_width);
  if (!diff.empty()) {
    throw Error(Errc::ConfigMismatch, "accelerator configuration differs: " + diff);
  }
}

}  // namespace

Accelerator::Accelerator(std::unique_ptr<Impl> impl) : impl_(std::move(impl)) {}
Accelerator::Accelerator(Accelerator&&) noexcept = default;
Accelerator& Accelerator::operator=(Accelerator&&) noexcept = default;
Accelerator::~Accelerator() = default;

Accelerator Accelerator::open(const AcceleratorOptions& options) {
  return attach(hw::open_devmem_platform(options.devmem), options);
}

Accelerator Accelerator::attach(hw::Platform platform, const AcceleratorOptions& options) {
  if (platform.accel == nullptr || platform.dma == nullptr || platform.gpio == nullptr ||
      platform.tx == nullptr || platform.rx == nullptr || platform.clock == nullptr) {
    throw Error(Errc::InvalidArgument, "Accelerator::attach: incomplete platform");
  }
  // Waits compute now() + timeout in nanoseconds: bound them so that it cannot overflow.
  const std::chrono::microseconds kMaxWait = std::chrono::hours(1);
  for (const auto& t : {std::make_pair("timeout", options.timeout),
                        std::make_pair("drain_timeout", options.drain_timeout),
                        std::make_pair("gpio_reset_hold", options.gpio_reset_hold)}) {
    if (t.second.count() <= 0 || t.second > kMaxWait) {
      throw Error(Errc::InvalidArgument, std::string("Accelerator: ") + t.first + " of " +
                                             std::to_string(t.second.count()) +
                                             " us outside (0, 1 h]");
    }
  }
  auto impl = std::make_unique<Impl>();
  impl->platform = std::move(platform);
  impl->options = options;
  check_identity(*impl->platform.accel, options.expect, impl->info);
  impl->cfg = isa::Config::from(impl->info);
  // The DMA moves whole rows from 64-byte aligned buffer offsets: a buffer must hold at least one
  // such granule and a whole number of rows (a smaller one would split a transfer into zero-byte
  // pieces).
  const std::uint32_t granule = std::max(impl->cfg.row_bytes(), options.dma_alignment);
  for (const auto& b :
       {std::make_pair("TX", impl->platform.tx), std::make_pair("RX", impl->platform.rx)}) {
    const std::size_t size = b.second->size();
    if (size < granule || size % impl->cfg.row_bytes() != 0) {
      throw Error(Errc::InvalidArgument, std::string(b.first) + " DMA buffer of " +
                                             std::to_string(size) + " B: it must hold at least " +
                                             std::to_string(granule) + " B (a row of " +
                                             std::to_string(impl->cfg.row_bytes()) +
                                             " B at the DMA alignment) and a whole number of rows");
    }
  }
  hw::DmaOptions dopt;
  dopt.max_transfer_bytes = options.max_dma_transfer_bytes;
  dopt.address_alignment = options.dma_alignment;
  dopt.timeout = options.timeout;
  impl->dma =
      std::make_unique<hw::AxiDma>(*impl->platform.dma, *impl->platform.clock, dopt, options.log);
  if (options.reset_on_open) {
    impl->recover(true);
  } else {
    const std::uint32_t st = impl->regs().read32(r::status::kOffset);
    if ((st & kSticky) != 0) impl->regs().write32(r::status::kOffset, st & kSticky);
  }
  impl->generation = 0;
  impl->log(LogLevel::Info, impl->info.to_string());
  return Accelerator(std::move(impl));
}

const HardwareInfo& Accelerator::info() const noexcept { return impl_->info; }
isa::Config Accelerator::isa_config() const noexcept { return impl_->cfg; }
const AcceleratorOptions& Accelerator::options() const noexcept { return impl_->options; }
std::uint64_t Accelerator::generation() const noexcept { return impl_->generation; }
std::uint32_t Accelerator::dimension() const noexcept { return impl_->dim; }

void Accelerator::set_dimension(std::uint32_t dim) {
  const std::uint32_t row = impl_->cfg.row_bytes();
  if (dim == 0 || dim % 8 != 0 || (dim / 8) % row != 0 || dim / 8 > impl_->cfg.bank_bytes()) {
    throw Error(Errc::InvalidArgument,
                "set_dimension: D=" + std::to_string(dim) + " must be a positive multiple of " +
                    std::to_string(8 * row) + " (a row of " + std::to_string(row) +
                    " B) with D/8 up to a bank (" + std::to_string(impl_->cfg.bank_bytes()) + " B)",
                regmap::exc_code::kIllegalVectorSize);
  }
  impl_->dim = dim;
}

void Accelerator::load(SpmAddr dst, Span<const std::uint32_t> words) { impl_->load(dst, words); }

void Accelerator::store(SpmAddr src, Span<std::uint32_t> words) { impl_->store(src, words); }

std::uint32_t Accelerator::read_word(SpmAddr row) {
  std::vector<std::uint32_t> w(impl_->cfg.row_bytes() / 4u);
  impl_->store(row, w);
  return w[0];
}

void Accelerator::bind(SpmAddr rd, SpmAddr rs1, SpmAddr rs2) {
  isa::Registers g = impl_->vector_regs();
  g.rd = rd.value();
  g.rs1 = rs1.value();
  g.rs2 = rs2.value();
  impl_->run(isa::Opcode::Bind, g);
}

bool Accelerator::bundle(SpmAddr rd, SpmAddr counters, SpmAddr hv) {
  isa::Registers g = impl_->vector_regs();
  g.rd = rd.value();
  g.rs1 = counters.value();
  g.rs2 = hv.value();
  return impl_->run(isa::Opcode::Bundle, g).overflow;
}

void Accelerator::clip(SpmAddr rd, SpmAddr counters, std::uint32_t n) {
  isa::Registers g = impl_->vector_regs();
  g.rd = rd.value();
  g.rs1 = counters.value();
  g.rs2 = n;
  impl_->run(isa::Opcode::Clip, g);
}

void Accelerator::permute(SpmAddr rd, SpmAddr src, std::uint32_t k) {
  isa::Registers g = impl_->vector_regs();
  const std::uint32_t rows = g.hvsize / impl_->cfg.row_bytes();
  g.rd = rd.value();
  g.rs1 = src.value();
  g.rs2 = k % rows;
  impl_->run(isa::Opcode::Permute, g);
}

void Accelerator::similarity(SpmAddr rd, SpmAddr a, SpmAddr b) {
  isa::Registers g = impl_->vector_regs();
  g.rd = rd.value();
  g.rs1 = a.value();
  g.rs2 = b.value();
  impl_->run(isa::Opcode::Similarity, g);
}

SearchResult Accelerator::search(SpmAddr rd, SpmAddr query, SpmAddr classes, std::uint32_t count) {
  isa::Registers g = impl_->vector_regs();
  g.rd = rd.value();
  g.rs1 = query.value();
  g.rs2 = classes.value();
  g.hvclass = count;
  impl_->run(isa::Opcode::Search, g);
  SearchResult s{};
  s.index = impl_->regs().read32(r::search_idx::kOffset);
  s.distance = impl_->regs().read32(r::search_dist::kOffset);
  return s;
}

Accelerator::RawResult Accelerator::execute_raw(std::uint32_t instr, const isa::Registers& regs) {
  Impl& m = *impl_;
  for (std::size_t o = 0; o < kOperands; ++o)
    m.write_operand(static_cast<Operand>(o), value_of(static_cast<Operand>(o), regs));
  const std::optional<isa::Opcode> op = isa::decode_opcode(instr);
  const int perf = op && m.info.perf_counters ? perf_offset(*op) : -1;
  const std::uint32_t before = perf >= 0 ? m.regs().read32(static_cast<std::uint32_t>(perf)) : 0u;
  m.regs().write32(r::instr::kOffset, instr);
  std::uint32_t raw = 0;
  try {
    raw = m.wait_end("raw instruction");
  } catch (const Error& e) {
    if (e.code() != Errc::Timeout) throw;
    m.soft_reset_after_timeout();
    throw;
  }
  RawResult out;
  out.status = m.conclude(raw);
  if (perf >= 0) out.perf_delta = m.regs().read32(static_cast<std::uint32_t>(perf)) - before;
  if (out.status.error || out.status.rejected) m.invalidate_cache();
  return out;
}

Status Accelerator::status() {
  Status s = Status::decode(impl_->regs().read32(r::status::kOffset));
  s.exception_code = impl_->regs().read32(r::exc_code::kOffset);
  s.exception_info = impl_->regs().read32(r::exc_info::kOffset);
  return s;
}

void Accelerator::reset() { impl_->soft_reset(); }

void Accelerator::recover_stream_path() { impl_->recover(); }

PerfCounters Accelerator::perf_counters() {
  if (!impl_->info.perf_counters) {
    throw Error(Errc::Unsupported,
                "the accelerator was built without performance counters (CONFIG.perf_counters=0)");
  }
  hw::RegisterBus& b = impl_->regs();
  PerfCounters p;
  p.bind = b.read32(r::perf_bind::kOffset);
  p.bundle = b.read32(r::perf_bundle::kOffset);
  p.clip = b.read32(r::perf_clip::kOffset);
  p.permute = b.read32(r::perf_perm::kOffset);
  p.similarity = b.read32(r::perf_sim::kOffset);
  p.search = b.read32(r::perf_search::kOffset);
  return p;
}

void Accelerator::clear_perf_counters() {
  impl_->regs().write32(r::control::kOffset, r::control::kPerfClear.mask());
}

hw::RegisterBus& Accelerator::unsafe_registers() noexcept { return *impl_->platform.accel; }
hw::MemoryWindow& Accelerator::unsafe_tx_buffer() noexcept { return *impl_->platform.tx; }
hw::RegisterBus& Accelerator::unsafe_dma_registers() noexcept { return *impl_->platform.dma; }

}  // namespace hdc
