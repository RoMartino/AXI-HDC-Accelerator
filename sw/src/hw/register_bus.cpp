// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
#include "hdc/hw/register_bus.hpp"

#include <sstream>
#include <utility>

#include "hdc/error.hpp"

namespace hdc::hw {

FakeBus::FakeBus(std::uint32_t size) {
  if (size == 0 || size % 4 != 0) {
    throw Error(Errc::InvalidArgument,
                "FakeBus: size " + std::to_string(size) + " is not a positive multiple of 4");
  }
  regs_.assign(size / 4, 0);
}

std::size_t FakeBus::index(std::uint32_t offset) const {
  if (offset % 4 != 0 || offset / 4 >= regs_.size()) {
    std::ostringstream os;
    os << "FakeBus: offset 0x" << std::hex << offset << " is unaligned or outside the 0x" << size()
       << "-byte window";
    throw Error(Errc::InvalidArgument, os.str());
  }
  return offset / 4;
}

std::uint32_t FakeBus::read32(std::uint32_t offset) {
  std::uint32_t value = regs_[index(offset)];
  const auto it = read_hooks_.find(offset);
  if (it != read_hooks_.end()) {
    for (const ReadHook& hook : it->second) value = hook(offset, value);
  }
  if (tracing_) trace_.push_back(Access{false, offset, value});
  return value;
}

void FakeBus::write32(std::uint32_t offset, std::uint32_t value) {
  regs_[index(offset)] = value;
  if (tracing_) trace_.push_back(Access{true, offset, value});
  const auto it = write_hooks_.find(offset);
  if (it != write_hooks_.end()) {
    for (const WriteHook& hook : it->second) hook(offset, value);
  }
}

void FakeBus::on_read(std::uint32_t offset, ReadHook hook) {
  (void)index(offset);
  read_hooks_[offset].push_back(std::move(hook));
}

void FakeBus::on_write(std::uint32_t offset, WriteHook hook) {
  (void)index(offset);
  write_hooks_[offset].push_back(std::move(hook));
}

void FakeBus::poke(std::uint32_t offset, std::uint32_t value) { regs_[index(offset)] = value; }

std::uint32_t FakeBus::peek(std::uint32_t offset) const { return regs_[index(offset)]; }

}  // namespace hdc::hw
