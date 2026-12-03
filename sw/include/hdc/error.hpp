// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
/// @file
/// Error model: the library reports every failure as an hdc::Error carrying an hdc::Errc.
#ifndef HDC_ERROR_HPP
#define HDC_ERROR_HPP

#include <cstdint>
#include <stdexcept>
#include <string>

namespace hdc {

/// Category of an hdc::Error. The values are stable; to_string() gives the enumerator name.
enum class Errc : std::uint8_t {
  InvalidArgument =
      1,              ///< Bad argument or illegal instruction (hw_code(): expected exception code).
  DimensionMismatch,  ///< Operands with different dimension or counter width.
  OutOfRange,         ///< Index or range outside the object.
  Timeout,            ///< STATUS, DMA or L2 cache sync did not complete in time.
  Busy,               ///< Resource held by another process (accelerator lock).
  InstructionRejected,  ///< The accelerator raised STATUS.rejected.
  HardwareException,    ///< The accelerator raised STATUS.error; hw_code() is EXC_CODE.
  DmaError,             ///< AXI DMA error bits, channel not idle, wrong length or misalignment.
  WrongBitstream,       ///< PL not programmed, no v2 identity (V9 bitstream), implausible CONFIG.
  UnsupportedVersion,   ///< Hardware major version different from kSupportedHardwareMajor.
  ConfigMismatch,       ///< Hardware configuration differs from what the caller expects.
  LayoutDoesNotFit,     ///< The scratchpad layout has no solution.
  CounterOverflow,      ///< A counter would wrap, or STATUS.overflow was raised unexpectedly.
  ModelMismatch,        ///< Model incompatible with the expectations or with the hardware.
  FileFormat,           ///< Malformed model, dataset or hdcvec file.
  ChecksumMismatch,     ///< CRC32 of a model file differs.
  SystemError,          ///< open/mmap/flock/IO failure; sys_errno() holds errno.
  Unsupported,          ///< Feature absent from the hardware (e.g. performance counters).
  Internal              ///< Violated invariant: a bug in the library or in its use.
};

/// Name of the enumerator, e.g. "ConfigMismatch"; "unknown" for a value outside the enum.
const char* to_string(Errc code) noexcept;

/// The only exception type thrown by the library (besides std::bad_alloc).
class Error : public std::runtime_error {
 public:
  /// @param code category; @param message human-readable text naming the object and the values.
  Error(Errc code, const std::string& message);
  /// @param hw_code accelerator exception code (EXC_CODE) or the code the hardware would raise.
  Error(Errc code, const std::string& message, std::uint32_t hw_code);
  /// Builds an Errc::SystemError with message "<what>: <strerror(errno_value)>".
  static Error system(const std::string& what, int errno_value);

  Errc code() const noexcept { return code_; }
  /// Accelerator exception code, 0 when not applicable.
  std::uint32_t hw_code() const noexcept { return hw_code_; }
  /// errno of a SystemError, 0 otherwise.
  int sys_errno() const noexcept { return sys_errno_; }

 private:
  Errc code_;
  std::uint32_t hw_code_ = 0;
  int sys_errno_ = 0;
};

}  // namespace hdc

#endif
