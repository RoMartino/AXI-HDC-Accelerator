// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
/// @file
/// Driver of the v2 accelerator (plan D10): identity and configuration checks, scratchpad loads
/// and stores through the AXI DMA, the six operations with STATUS polling and exception
/// translation, soft reset and recovery of the stream path. Not thread-safe: one Accelerator per
/// process (open() takes an exclusive lock).
#ifndef HDC_ACCELERATOR_HPP
#define HDC_ACCELERATOR_HPP

#include <chrono>
#include <cstdint>
#include <memory>
#include <optional>

#include "hdc/hardware.hpp"
#include "hdc/hw/platform.hpp"
#include "hdc/isa.hpp"
#include "hdc/log.hpp"
#include "hdc/ops.hpp"
#include "hdc/span.hpp"

namespace hdc {

/// Configuration the caller requires; unset fields are not checked.
struct ExpectedConfig {
  std::optional<std::uint32_t> simd, spm_num, counter_bits, addr_width;
};

struct AcceleratorOptions {
  hw::DevMemConfig devmem;  ///< only for open()
  ExpectedConfig expect;
  /// Bound of every wait: one instruction, one DMA transfer.
  std::chrono::microseconds timeout{1000000};
  /// Largest DMA transfer: 0xFFFF is safe for every block design (V9: 16-bit length register);
  /// the v2 block design has 23 bits (docs/hardware-build.md, DMA_LEN_WIDTH).
  std::uint32_t max_dma_transfer_bytes = 0xFFFF;
  /// Buffer alignment the DMA needs (no realignment engine; stream of 4*SIMD bytes).
  std::uint32_t dma_alignment = 64;
  /// v2 block design: GPIO bit 0 resets the core and both AXI-Stream FIFOs. false: a design whose
  /// GPIO resets the core only (no v2 block design does that): the recovery then drains the S2MM
  /// side, but it cannot empty the INPUT FIFO; stale input beats make every later MEMLD fail with
  /// "stale data in the input stream" until the FIFO is reset by other means.
  bool gpio_resets_stream_path = true;
  std::chrono::microseconds drain_timeout{1000};
  /// How long GPIO bit 0 is held at 0 during a recovery.
  std::chrono::microseconds gpio_reset_hold{100};
  /// open()/attach(): recover the stream path (DMA, GPIO, DMA), soft reset, clear the flags.
  bool reset_on_open = true;
  /// Check every instruction with isa::check before touching the bus.
  bool validate = true;
  /// Write an operand register only when its value changes.
  bool cache_registers = true;
  LogSink log;
};

/// A STATUS word, decoded.
struct Status {
  std::uint32_t raw = 0;
  bool busy = false, done = false, error = false, overflow = false, rejected = false;
  std::uint32_t exception_code = 0;  ///< EXC_CODE, read before the flags were cleared
  std::uint32_t exception_info = 0;  ///< EXC_INFO, idem
  static Status decode(std::uint32_t raw) noexcept;
};

/// PERF_* registers: busy cycles per instruction type, modulo 2^32.
struct PerfCounters {
  std::uint32_t bind = 0, bundle = 0, clip = 0, permute = 0, similarity = 0, search = 0;
};

class Accelerator {
 public:
  /// Opens the board: open_devmem_platform(options.devmem), then attach().
  /// @throws hdc::Error as open_devmem_platform() and attach().
  static Accelerator open(const AcceleratorOptions& options = {});
  /// Drives `platform`: reads ID, VERSION, CONFIG, SIMD and SPM_NUM before any write, checks
  /// them, then (reset_on_open) recovers the stream path and soft-resets the core.
  /// @throws hdc::Error (WrongBitstream) no v2 identity (a V9 bitstream reads ID = 0) or
  /// implausible CONFIG, (UnsupportedVersion) major != 2, (ConfigMismatch) differs from
  /// options.expect (the message names the field and both values), (Timeout) core stays busy.
  static Accelerator attach(hw::Platform platform, const AcceleratorOptions& options = {});

  Accelerator(Accelerator&&) noexcept;
  Accelerator& operator=(Accelerator&&) noexcept;
  Accelerator(const Accelerator&) = delete;
  Accelerator& operator=(const Accelerator&) = delete;
  ~Accelerator();

  const HardwareInfo& info() const noexcept;
  isa::Config isa_config() const noexcept;
  const AcceleratorOptions& options() const noexcept;
  /// +1 at every reset() and stream-path recovery: the scratchpad may no longer hold what the
  /// caller loaded (AccelBackend uses it to detect a reset).
  std::uint64_t generation() const noexcept;

  /// Sets D for the six operations: HVSIZE = dim / 8. @throws hdc::Error (InvalidArgument) unless
  /// dim > 0, dim / 8 is a multiple of the row and fits a bank (hw_code ILLEGAL_VECTOR_SIZE).
  void set_dimension(std::uint32_t dim);
  /// 0 until set_dimension().
  std::uint32_t dimension() const noexcept;

  /// MEMLD: copies `words` to the scratchpad at `dst` (one bank, whole rows), in DMA chunks.
  /// @throws hdc::Error (InvalidArgument) size or address the hardware would reject (hw_code =
  /// its exception code; nothing touched); after recovering the stream path: (DmaError) DMA error
  /// or stale data in the input stream (the MEMLD ended before the DMA started),
  /// (HardwareException) TLAST_MISMATCH, (Timeout).
  void load(SpmAddr dst, Span<const std::uint32_t> words);
  /// MEMSTR: copies words.size() words from the scratchpad at `src` (whole rows).
  void store(SpmAddr src, Span<std::uint32_t> words);
  /// Word 0 of the row at `row` (one row is stored).
  std::uint32_t read_word(SpmAddr row);

  /// BIND: rd = rs1 XOR rs2. rd may be exactly rs1 or rs2 (in place); any other overlap with a
  /// source is refused (WRITE_SAME_SCRATCHPAD), as is a pair of sources in one bank.
  void bind(SpmAddr rd, SpmAddr rs1, SpmAddr rs2);
  /// BUNDLE: counter block rd = counters + hv; rd may be exactly `counters` (accumulation in
  /// place). @return true if a counter wrapped (STATUS.overflow).
  bool bundle(SpmAddr rd, SpmAddr counters, SpmAddr hv);
  /// CLIP: rd = (counters > floor(n / 2)); rd must not overlap the counters.
  void clip(SpmAddr rd, SpmAddr counters, std::uint32_t n);
  /// PERM: rd = src rotated by k rows; RS2 = k mod R; rd must not overlap src (no PERM in place).
  void permute(SpmAddr rd, SpmAddr src, std::uint32_t k);
  /// SIM: one word at rd = Hamming distance of a and b; the rest of the row at rd is not written.
  /// rd may be the base address of a or b (an exact alias the ISA allows): word 0 of that source
  /// is then overwritten with the distance, its other words are kept.
  void similarity(SpmAddr rd, SpmAddr a, SpmAddr b);
  /// SEARCH over `count` consecutive classes from `classes`; index and distance from SEARCH_IDX
  /// and SEARCH_DIST (rd receives the index too, one word). rd may be the base address of the
  /// query or of `classes`: word 0 of the query or of class 0 is then overwritten with the index.
  SearchResult search(SpmAddr rd, SpmAddr query, SpmAddr classes, std::uint32_t count);

  /// Outcome of a raw instruction (selftest): never throws for a hardware exception.
  struct RawResult {
    Status status;
    std::uint64_t perf_delta = 0;  ///< growth of PERF_<op>, 0 if none
  };
  /// Writes every operand register, issues `instr` without isa::check and waits; EXC_CODE and
  /// EXC_INFO are read before the flags are cleared. @throws hdc::Error (Timeout) only.
  RawResult execute_raw(std::uint32_t instr, const isa::Registers& regs);

  /// STATUS now (and EXC_CODE/EXC_INFO), without clearing anything.
  Status status();
  /// Soft reset (CONTROL.soft_reset), wait for idle, clear the flags; keeps the dimension.
  void reset();
  /// Stream-path recovery (DMA reset, GPIO bit 0 low then high, DMA reset; with a core-only GPIO
  /// also an S2MM drain), then reset(). Used after DMA errors and timeouts.
  void recover_stream_path();
  /// @throws hdc::Error (Unsupported) if CONFIG.perf_counters = 0.
  PerfCounters perf_counters();
  void clear_perf_counters();

  /// The raw register window: bypasses every check (selftest only).
  hw::RegisterBus& unsafe_registers() noexcept;
  /// The TX buffer (selftest probe of the memory type).
  hw::MemoryWindow& unsafe_tx_buffer() noexcept;
  /// The AXI DMA registers, bypassing the driver (selftest: stale packets in the input stream).
  hw::RegisterBus& unsafe_dma_registers() noexcept;

 private:
  struct Impl;
  explicit Accelerator(std::unique_ptr<Impl> impl);
  std::unique_ptr<Impl> impl_;
};

}  // namespace hdc

#endif
