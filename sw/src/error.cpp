// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
#include "hdc/error.hpp"

#include <cstring>

namespace hdc {

const char* to_string(Errc code) noexcept {
  switch (code) {
    case Errc::InvalidArgument:
      return "InvalidArgument";
    case Errc::DimensionMismatch:
      return "DimensionMismatch";
    case Errc::OutOfRange:
      return "OutOfRange";
    case Errc::Timeout:
      return "Timeout";
    case Errc::Busy:
      return "Busy";
    case Errc::InstructionRejected:
      return "InstructionRejected";
    case Errc::HardwareException:
      return "HardwareException";
    case Errc::DmaError:
      return "DmaError";
    case Errc::WrongBitstream:
      return "WrongBitstream";
    case Errc::UnsupportedVersion:
      return "UnsupportedVersion";
    case Errc::ConfigMismatch:
      return "ConfigMismatch";
    case Errc::LayoutDoesNotFit:
      return "LayoutDoesNotFit";
    case Errc::CounterOverflow:
      return "CounterOverflow";
    case Errc::ModelMismatch:
      return "ModelMismatch";
    case Errc::FileFormat:
      return "FileFormat";
    case Errc::ChecksumMismatch:
      return "ChecksumMismatch";
    case Errc::SystemError:
      return "SystemError";
    case Errc::Unsupported:
      return "Unsupported";
    case Errc::Internal:
      return "Internal";
  }
  return "unknown";
}

Error::Error(Errc code, const std::string& message) : std::runtime_error(message), code_(code) {}

Error::Error(Errc code, const std::string& message, std::uint32_t hw_code)
    : std::runtime_error(message), code_(code), hw_code_(hw_code) {}

Error Error::system(const std::string& what, int errno_value) {
  Error e(Errc::SystemError, what + ": " + std::strerror(errno_value));
  e.sys_errno_ = errno_value;
  return e;
}

}  // namespace hdc
