// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
#include "hdc/sim/sim_accelerator.hpp"

#include <algorithm>
#include <sstream>

#include "hdc/error.hpp"
#include "hdc/hypervector.hpp"
#include "hdc/ops.hpp"

namespace hdc::sim {

namespace r = regmap::reg;

namespace {

constexpr std::uint32_t kBusy = 1u << 0, kDone = 1u << 1, kError = 1u << 2, kOverflow = 1u << 3,
                        kRejected = 1u << 4, kSticky = kDone | kError | kOverflow | kRejected;
static_assert(r::status::kBusy.mask() == kBusy && r::status::kDone.mask() == kDone &&
                  r::status::kError.mask() == kError && r::status::kOverflow.mask() == kOverflow &&
                  r::status::kRejected.mask() == kRejected,
              "STATUS bits of the generated map");

int perf_index(isa::Opcode op) {
  switch (op) {
    case isa::Opcode::Bundle:
      return 0;
    case isa::Opcode::Bind:
      return 1;
    case isa::Opcode::Similarity:
      return 2;
    case isa::Opcode::Clip:
      return 3;
    case isa::Opcode::Permute:
      return 4;
    case isa::Opcode::Search:
      return 5;
    default:
      return -1;
  }
}

std::string hex(std::uint32_t v) {
  std::ostringstream os;
  os << "0x" << std::hex << v;
  return os.str();
}

}  // namespace

SimAccelerator::SimAccelerator(hw::FakeBus& regs, const SimConfig& config)
    : regs_(regs), config_(config) {
  if (config.addr_width < 4 || config.addr_width > 24 || config.spm_num == 0 ||
      config.spm_num > 64 || config.simd == 0) {
    throw Error(Errc::InvalidArgument, "SimAccelerator: unsupported configuration");
  }
  banks_.assign(config.spm_num, std::vector<std::uint32_t>((1u << config.addr_width) / 4, 0));
  held_ = (config.gpio_initial & 1u) == 0;
  faults_.busy_polls = config.busy_polls;

  // Generic handling of the map: reserved words read 0, writes to words without a writable field
  // are the SLVERR of the hardware (an exception here, so a driver bug cannot go unnoticed).
  for (const regmap::RegisterInfo& info : regmap::kRegisters) {
    const std::uint32_t off = info.offset;
    const bool writable = (info.rw_mask | info.w1c_mask | info.w1p_mask | info.cmd_mask) != 0;
    if (info.reserved) regs_.on_read(off, [](std::uint32_t, std::uint32_t) { return 0u; });
    if (info.reserved || !writable) {
      const std::string name = info.name;
      regs_.on_write(off, [name](std::uint32_t o, std::uint32_t) {
        throw Error(Errc::Internal, "SimAccelerator: write to " + name + " (" + hex(o) +
                                        "), which has no writable field: the hardware answers "
                                        "SLVERR");
      });
    }
  }
  regmap::Generics g;
  g.simd = config.simd;
  g.spm_num = config.spm_num;
  g.counter_bits = config.counter_bits;
  g.addr_width = config.addr_width;
  g.perf_counters = config.perf_counters;
  const std::uint32_t id = config.magic;
  const std::uint32_t version = r::version::kMajor.put(config.version_major) |
                                r::version::kMinor.put(config.version_minor) |
                                r::version::kPatch.put(config.version_patch);
  const std::uint32_t cfg = r::config::pack(g);
  const auto constant = [this](std::uint32_t off, std::uint32_t v) {
    regs_.on_read(off, [v](std::uint32_t, std::uint32_t) { return v; });
  };
  constant(r::id::kOffset, id);
  constant(r::version::kOffset, version);
  constant(r::config::kOffset, cfg);
  constant(r::simd::kOffset, r::simd::pack(g));
  constant(r::spm_num::kOffset, r::spm_num::pack(g));
  for (int i = 0; i < 6; ++i) {
    const std::uint32_t off = r::perf_bundle::kOffset + 4u * static_cast<std::uint32_t>(i);
    regs_.on_read(off, [this, i](std::uint32_t, std::uint32_t) {
      return config_.perf_counters ? perf_[i] : 0u;
    });
  }
  regs_.on_read(r::status::kOffset, [this](std::uint32_t, std::uint32_t) { return read_status(); });
  regs_.on_write(r::status::kOffset, [this](std::uint32_t, std::uint32_t v) {
    status_ &= ~(v & kSticky);
    if ((v & kError) != 0) exc_code_ = exc_info_ = 0;
  });
  regs_.on_read(r::control::kOffset,
                [this](std::uint32_t, std::uint32_t) { return control_ & 0x6u; });
  regs_.on_write(r::control::kOffset, [this](std::uint32_t, std::uint32_t v) { write_control(v); });
  regs_.on_read(r::instr::kOffset, [this](std::uint32_t, std::uint32_t) { return last_instr_; });
  regs_.on_write(r::instr::kOffset, [this](std::uint32_t, std::uint32_t v) { write_instr(v); });
  regs_.on_read(r::exc_code::kOffset, [this](std::uint32_t, std::uint32_t) { return exc_code_; });
  regs_.on_read(r::exc_info::kOffset, [this](std::uint32_t, std::uint32_t) { return exc_info_; });
  regs_.on_read(r::search_dist::kOffset,
                [this](std::uint32_t, std::uint32_t) { return search_dist_; });
  regs_.on_read(r::search_idx::kOffset,
                [this](std::uint32_t, std::uint32_t) { return search_idx_; });
}

isa::Config SimAccelerator::isa_config() const noexcept {
  return isa::Config{config_.simd, config_.spm_num, config_.counter_bits, config_.addr_width};
}

Span<std::uint32_t> SimAccelerator::bank(std::uint32_t index) {
  if (index >= banks_.size()) {
    throw Error(Errc::OutOfRange, "SimAccelerator::bank: bank " + std::to_string(index) + " of " +
                                      std::to_string(banks_.size()));
  }
  return Span<std::uint32_t>(banks_[index]);
}

isa::Registers SimAccelerator::capture() const {
  isa::Registers g;
  g.hvsize = regs_.peek(r::hvsize::kOffset);
  g.rs1 = regs_.peek(r::rs1::kOffset);
  g.rs2 = regs_.peek(r::rs2::kOffset);
  g.rd = regs_.peek(r::rd::kOffset);
  g.hvclass = regs_.peek(r::hvclass::kOffset);
  g.rsize = regs_.peek(r::rsize::kOffset);
  g.wsize = regs_.peek(r::wsize::kOffset);
  return g;
}

std::uint32_t SimAccelerator::read_status() {
  if (busy_ && !stuck_ && polls_left_ > 0) {
    --polls_left_;  // this read still sees busy
    return status_ | kBusy;
  }
  if (busy_ && !stuck_ && pending_) apply_pending();
  return status_ | (busy_ ? kBusy : 0u);
}

void SimAccelerator::apply_pending() {
  const Outcome o = *pending_;
  pending_.reset();
  busy_ = false;
  if (o == Outcome::Done) {
    status_ |= kDone | (pending_overflow_ ? kOverflow : 0u);
  } else {
    if ((status_ & kError) == 0) {  // EXC_* keep the first exception until error is cleared
      exc_code_ = pending_code_;
      exc_info_ = pending_info_;
    }
    status_ |= kError;
  }
  pending_overflow_ = false;
}

void SimAccelerator::finish(Outcome outcome, std::uint32_t code, std::uint32_t info) {
  pending_ = outcome;
  pending_code_ = code;
  pending_info_ = info;
  if (polls_left_ == 0 && !stuck_) apply_pending();  // the hardware ends without being polled
}

void SimAccelerator::raise(std::uint32_t code, std::uint32_t info) {
  finish(Outcome::Error, code, info);
}

void SimAccelerator::write_control(std::uint32_t value) {
  control_ = value & 0x6u;
  if ((value & r::control::kSoftReset.mask()) != 0) soft_reset();
  if ((value & r::control::kPerfClear.mask()) != 0)
    std::fill(std::begin(perf_), std::end(perf_), 0u);
}

void SimAccelerator::soft_reset() {
  busy_ = stuck_ = false;
  polls_left_ = 0;
  pending_.reset();
  pending_overflow_ = false;
  load_.reset();
  store_tag_.reset();
  status_ = 0;
  exc_code_ = exc_info_ = search_dist_ = search_idx_ = 0;
}

void SimAccelerator::reset_core(bool clear_stream_queues) {
  soft_reset();
  if (clear_stream_queues) {
    in_.clear();
    out_.clear();
  }
}

void SimAccelerator::add_perf(const isa::Instruction& i, std::uint64_t cycles) {
  const std::optional<isa::Opcode> op = isa::decode_opcode(i.instr);
  if (!op) return;
  const int idx = perf_index(*op);
  if (idx >= 0) perf_[idx] += static_cast<std::uint32_t>(cycles);
}

void SimAccelerator::write_instr(std::uint32_t value) {
  if (held_ || busy_ || faults_.reject_next) {
    faults_.reject_next = false;
    status_ |= kRejected;
    ++rejected_;
    return;
  }
  const isa::Instruction i{value, capture()};
  busy_ = true;
  // MEMLD and MEMSTR are busy as long as the stream needs (a MEMLD that finds its beats already
  // queued ends at once, as on the board); busy_polls delays the other instructions.
  polls_left_ =
      value == regmap::opcode::kMemld || value == regmap::opcode::kMemstr ? 0u : faults_.busy_polls;
  if (faults_.stuck_busy) {
    stuck_ = true;
    faults_.stuck_busy = false;
  }
  const std::optional<isa::Opcode> op = isa::decode_opcode(value);
  if (!op) {  // raised by the register file: 0 cycles, INSTR keeps its value
    exceptions_.emplace_back(i, regmap::exc_code::kIllegalInstruction);
    raise(regmap::exc_code::kIllegalInstruction, isa::exc_info(value, isa::Operand::Instr));
    return;
  }
  last_instr_ = value;
  if (faults_.force_exception) {
    const std::uint32_t code = *faults_.force_exception;
    faults_.force_exception.reset();
    exceptions_.emplace_back(i, code);
    add_perf(i, 1);
    raise(code, isa::exc_info(value, isa::Operand::Rs1));
    return;
  }
  const isa::CheckResult c = isa::check(i, isa_config());
  if (c) {
    exceptions_.emplace_back(i, static_cast<std::uint32_t>(c.code));
    add_perf(i, 1);
    raise(static_cast<std::uint32_t>(c.code), isa::exc_info(value, c.operand));
    return;
  }
  execute(i);
}

std::vector<std::uint32_t> SimAccelerator::read_spm(std::uint32_t addr, std::uint32_t bytes) const {
  const std::uint32_t b = addr >> config_.addr_width;
  const std::uint32_t w = (addr & ((1u << config_.addr_width) - 1u)) / 4u;
  const auto& bank = banks_.at(b);
  if (w + bytes / 4u > bank.size()) throw Error(Errc::Internal, "SimAccelerator: read past bank");
  const auto first = bank.begin() + static_cast<std::ptrdiff_t>(w);
  return std::vector<std::uint32_t>(first, first + static_cast<std::ptrdiff_t>(bytes / 4u));
}

void SimAccelerator::write_spm(std::uint32_t addr, Span<const std::uint32_t> words) {
  const std::uint32_t b = addr >> config_.addr_width;
  const std::uint32_t w = (addr & ((1u << config_.addr_width) - 1u)) / 4u;
  auto& bank = banks_.at(b);
  if (w + words.size() > bank.size())
    throw Error(Errc::Internal, "SimAccelerator: write past bank");
  std::copy(words.begin(), words.end(), bank.begin() + static_cast<std::ptrdiff_t>(w));
}

void SimAccelerator::execute(const isa::Instruction& i) {
  const isa::Registers& g = i.regs;
  const std::uint32_t dim = g.hvsize * 8u;
  const std::uint32_t cb = config_.counter_bits;
  const auto hv = [&](std::uint32_t addr) {
    return Hypervector::from_words(dim, read_spm(addr, g.hvsize));
  };
  const auto counters = [&](std::uint32_t addr) {
    return CounterVector::from_words(dim, cb, read_spm(addr, g.hvsize * cb));
  };
  const isa::Opcode op = static_cast<isa::Opcode>(i.instr);
  bool overflow = false;
  switch (op) {
    case isa::Opcode::Bind:
      write_spm(g.rd, ref::bind(hv(g.rs1), hv(g.rs2)).words());
      break;
    case isa::Opcode::Bundle: {
      CounterVector acc = counters(g.rs1);
      overflow = ref::bundle(acc, hv(g.rs2));
      write_spm(g.rd, acc.words());
      break;
    }
    case isa::Opcode::Clip:
      write_spm(g.rd, ref::clip(counters(g.rs1), g.rs2).words());
      break;
    case isa::Opcode::Permute:
      write_spm(g.rd, ref::permute(hv(g.rs1), g.rs2, config_.simd).words());
      break;
    case isa::Opcode::Similarity: {
      const std::uint32_t d = ref::hamming(hv(g.rs1), hv(g.rs2));
      write_spm(g.rd, Span<const std::uint32_t>(&d, 1));
      break;
    }
    case isa::Opcode::Search: {
      std::vector<Hypervector> classes;
      classes.reserve(g.hvclass);
      for (std::uint32_t c = 0; c < g.hvclass; ++c) classes.push_back(hv(g.rs2 + c * g.hvsize));
      const SearchResult s = ref::search(hv(g.rs1), classes);
      write_spm(g.rd, Span<const std::uint32_t>(&s.index, 1));
      search_idx_ = s.index;
      search_dist_ = s.distance;
      break;
    }
    case isa::Opcode::MemLoad: {
      history_.push_back(i);
      Load l;
      l.bank = g.rs1 >> config_.addr_width;
      l.word = (g.rs1 & ((1u << config_.addr_width) - 1u)) / 4u;
      l.words_left = g.wsize / 4u;
      load_ = l;
      consume_input();
      return;
    }
    case isa::Opcode::MemStore: {
      history_.push_back(i);
      const std::vector<std::uint32_t> data = read_spm(g.rs1, g.rsize);
      const std::uint64_t tag = next_tag_++;
      for (std::size_t k = 0; k < data.size(); ++k)
        out_.push_back(OutWord{data[k], k + 1 == data.size(), tag});
      store_tag_ = tag;
      return;
    }
  }
  history_.push_back(i);
  add_perf(i, isa::busy_cycles(i, isa_config()));
  pending_overflow_ = overflow;
  finish(Outcome::Done);
  if (faults_.after_execute) faults_.after_execute(i);
}

void SimAccelerator::consume_input() {
  while (load_ && !in_.empty()) {
    const InWord w = in_.front();
    in_.pop_front();
    banks_[load_->bank][load_->word++] = w.word;
    --load_->words_left;
    const bool end = load_->words_left == 0;
    if (w.last || end) {
      const bool ok = w.last && end;
      load_.reset();
      if (ok) {
        finish(Outcome::Done);
      } else {
        raise(regmap::exc_code::kTlastMismatch,
              isa::exc_info(regmap::opcode::kMemld, isa::Operand::Wsize));
      }
    }
  }
}

void SimAccelerator::push(Span<const std::uint32_t> words, bool last) {
  if (held_ && config_.gpio_resets_stream_path) return;  // the FIFO is held in reset
  for (std::size_t k = 0; k < words.size(); ++k)
    in_.push_back(InWord{words[k], last && k + 1 == words.size()});
  consume_input();
}

std::size_t SimAccelerator::pull(Span<std::uint32_t> out, bool& last) {
  last = false;
  if (held_ && config_.gpio_resets_stream_path) return 0;
  std::size_t n = 0;
  while (n < out.size() && !out_.empty()) {
    const OutWord w = out_.front();
    out_.pop_front();
    out[n++] = w.word;
    if (w.last) {
      last = true;
      break;
    }
  }
  if (store_tag_ && (out_.empty() || out_.back().tag != *store_tag_)) {
    store_tag_.reset();
    finish(Outcome::Done);
  }
  return n;
}

}  // namespace hdc::sim
