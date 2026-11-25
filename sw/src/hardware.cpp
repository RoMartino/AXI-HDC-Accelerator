// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
#include "hdc/hardware.hpp"

#include <sstream>

#include "hdc/error.hpp"

namespace hdc {

std::string Version::to_string() const {
  return std::to_string(major) + "." + std::to_string(minor) + "." + std::to_string(patch);
}

std::string HardwareInfo::to_string() const {
  std::ostringstream os;
  os << "HDC accelerator " << version.to_string() << ": SIMD=" << simd << " SPM_NUM=" << spm_num
     << " COUNTER_BITS=" << counter_bits << " ADDR_WIDTH=" << addr_width
     << " perf=" << (perf_counters ? "yes" : "no");
  return os.str();
}

SpmAddr SpmAddr::at(std::uint32_t bank, std::uint32_t offset, std::uint32_t addr_width) {
  const std::uint64_t limit = 1ull << addr_width;
  if (addr_width >= 32 || offset >= limit ||
      static_cast<std::uint64_t>(bank) >= (1ull << (32 - addr_width))) {
    std::ostringstream os;
    os << "SpmAddr: bank " << bank << " offset 0x" << std::hex << offset
       << " outside an address with " << std::dec << addr_width << "-bit offsets";
    throw Error(Errc::OutOfRange, os.str());
  }
  return SpmAddr((bank << addr_width) | offset);
}

std::uint32_t SpmAddr::bank(std::uint32_t addr_width) const noexcept {
  return addr_width >= 32 ? 0u : value_ >> addr_width;
}

std::uint32_t SpmAddr::offset(std::uint32_t addr_width) const noexcept {
  return addr_width >= 32 ? value_ : value_ & ((1u << addr_width) - 1u);
}

SpmAddr SpmAddr::operator+(std::uint32_t bytes) const {
  if (bytes > 0xFFFFFFFFu - value_) {
    std::ostringstream os;
    os << "SpmAddr: 0x" << std::hex << value_ << " + 0x" << bytes << " overflows 32 bits";
    throw Error(Errc::OutOfRange, os.str());
  }
  return SpmAddr(value_ + bytes);
}

}  // namespace hdc
