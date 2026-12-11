// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
/// @file
/// Simulated v2 accelerator behind a FakeBus (plan D4): the register contract of
/// docs/register-map.md, the operand checks of hdc::isa, the operations of hdc::ref on the banks,
/// the AXI-Stream ports of MEMLD/MEMSTR, the busy cycles of PERF_*, and injectable faults. It does
/// not model cycles, FIFO depth or backpressure (cocotb and the board check those).
#ifndef HDC_SIM_SIM_ACCELERATOR_HPP
#define HDC_SIM_SIM_ACCELERATOR_HPP

#include <cstdint>
#include <deque>
#include <functional>
#include <optional>
#include <vector>

#include "hdc/hw/register_bus.hpp"
#include "hdc/isa.hpp"
#include "hdc/sim/sim_dma.hpp"
#include "hdc/span.hpp"

namespace hdc::sim {

/// Generics and identity of the simulated accelerator.
struct SimConfig {
  std::uint32_t simd = 16, spm_num = 4, counter_bits = 16, addr_width = 16;
  bool perf_counters = true;
  std::uint32_t version_major = 2, version_minor = 0, version_patch = 0;
  std::uint32_t magic = isa::kIdMagic;
  /// The block design of v2: GPIO bit 0 resets the core and both AXI-Stream FIFOs. false: the
  /// core only (stale beats survive in the FIFOs).
  bool gpio_resets_stream_path = true;
  /// GPIO data at power-up. 0 = core held in reset, as the Linux GPIO driver leaves it.
  std::uint32_t gpio_initial = 0;
  /// STATUS reads with busy = 1 after every accepted instruction but MEMLD/MEMSTR (initial
  /// AccelFaults::busy_polls): models an instruction not ended when the first STATUS read arrives.
  std::uint32_t busy_polls = 0;
};

/// Injectable faults of the accelerator.
struct AccelFaults {
  std::uint32_t busy_polls = 0;  ///< STATUS reads with busy = 1 after every accepted instruction
                                 ///< but MEMLD/MEMSTR (busy as long as the stream needs)
  bool stuck_busy = false;       ///< the next accepted instruction never ends (until a reset)
  std::optional<std::uint32_t> force_exception;  ///< the next instruction raises this code
  bool reject_next = false;                      ///< the next INSTR write is rejected
  /// Called after an instruction ran (results already in the banks): tests corrupt results here.
  std::function<void(const isa::Instruction&)> after_execute;
};

class SimAccelerator final : public StreamPort {
 public:
  /// Installs the register model on `regs` (a 4 KiB window).
  SimAccelerator(hw::FakeBus& regs, const SimConfig& config);
  SimAccelerator(const SimAccelerator&) = delete;
  SimAccelerator& operator=(const SimAccelerator&) = delete;
  SimAccelerator(SimAccelerator&&) = delete;
  SimAccelerator& operator=(SimAccelerator&&) = delete;
  ~SimAccelerator() override = default;

  AccelFaults& faults() noexcept { return faults_; }
  const SimConfig& config() const noexcept { return config_; }
  isa::Config isa_config() const noexcept;
  /// Direct access to a bank (32-bit words) for tests. @throws hdc::Error (OutOfRange).
  Span<std::uint32_t> bank(std::uint32_t index);
  /// Instructions accepted and run without exception, in order.
  const std::vector<isa::Instruction>& history() const noexcept { return history_; }
  /// Instructions accepted that raised an exception, with their code.
  const std::vector<std::pair<isa::Instruction, std::uint32_t>>& exceptions() const noexcept {
    return exceptions_;
  }
  std::uint64_t rejected_count() const noexcept { return rejected_; }
  /// Reset edge of the GPIO (bit 0 from 1 to 0): aborts the instruction and clears the core
  /// state; the stream queues too if `clear_stream_queues`.
  void reset_core(bool clear_stream_queues);
  /// GPIO bit 0 = 0 holds the core in reset: INSTR writes are rejected.
  void set_held_in_reset(bool held) noexcept { held_ = held; }
  bool held_in_reset() const noexcept { return held_; }
  bool busy() const noexcept { return busy_; }
  std::size_t queued_input_words() const noexcept { return in_.size(); }
  std::size_t queued_output_words() const noexcept { return out_.size(); }

  void push(Span<const std::uint32_t> words, bool last) override;
  std::size_t pull(Span<std::uint32_t> out, bool& last) override;

 private:
  enum class Outcome { Done, Error };
  struct InWord {
    std::uint32_t word;
    bool last;
  };
  struct OutWord {
    std::uint32_t word;
    bool last;
    std::uint64_t tag;
  };
  struct Load {
    std::uint32_t bank = 0, word = 0, words_left = 0;
  };

  std::uint32_t read_status();
  void write_instr(std::uint32_t value);
  void write_control(std::uint32_t value);
  void soft_reset();
  void finish(Outcome outcome, std::uint32_t code = 0, std::uint32_t info = 0);
  void apply_pending();
  void raise(std::uint32_t code, std::uint32_t info);
  void execute(const isa::Instruction& i);
  void consume_input();
  void add_perf(const isa::Instruction& i, std::uint64_t cycles);
  std::vector<std::uint32_t> read_spm(std::uint32_t addr, std::uint32_t bytes) const;
  void write_spm(std::uint32_t addr, Span<const std::uint32_t> words);
  isa::Registers capture() const;

  hw::FakeBus& regs_;
  SimConfig config_;
  AccelFaults faults_;
  std::vector<std::vector<std::uint32_t>> banks_;
  std::vector<isa::Instruction> history_;
  std::vector<std::pair<isa::Instruction, std::uint32_t>> exceptions_;
  std::uint64_t rejected_ = 0;

  // Core state.
  bool held_ = false;
  bool busy_ = false;
  bool stuck_ = false;
  std::uint32_t polls_left_ = 0;
  std::optional<Outcome> pending_;  ///< outcome applied when the busy polls run out
  std::uint32_t pending_code_ = 0, pending_info_ = 0;
  bool pending_overflow_ = false;
  std::uint32_t status_ = 0;  ///< sticky bits
  std::uint32_t exc_code_ = 0, exc_info_ = 0, search_dist_ = 0, search_idx_ = 0;
  std::uint32_t control_ = 0, last_instr_ = 0;
  std::uint32_t perf_[6] = {};
  std::optional<Load> load_;
  std::optional<std::uint64_t> store_tag_;  ///< MEMSTR busy until its words are pulled
  std::uint64_t next_tag_ = 1;
  std::deque<InWord> in_;
  std::deque<OutWord> out_;
};

}  // namespace hdc::sim

#endif
