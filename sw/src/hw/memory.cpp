// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
#include "hdc/hw/memory.hpp"

#include <sstream>

#include "hdc/error.hpp"

namespace hdc::hw {

namespace {
constexpr std::uint32_t kCacheSync = 0x730;
constexpr std::uint32_t kCacheId = 0x000;
}  // namespace

Pl310CacheSync::Pl310CacheSync(RegisterBus& l2c, Clock& clock, std::chrono::microseconds timeout)
    : l2c_(l2c), clock_(clock), timeout_(timeout) {}

void Pl310CacheSync::sync() {
  l2c_.write32(kCacheSync, 0);
  const std::chrono::nanoseconds deadline = clock_.now() + timeout_;
  while ((l2c_.read32(kCacheSync) & 1u) != 0) {
    if (clock_.now() > deadline) {
      throw Error(Errc::Timeout,
                  "L2 cache sync (PL310 Cache Sync, offset 0x730) did not complete within " +
                      std::to_string(timeout_.count()) + " us");
    }
  }
}

std::uint32_t Pl310CacheSync::cache_id() { return l2c_.read32(kCacheId); }

HostMemory::HostMemory(std::uint64_t fake_phys_addr, std::size_t size) : phys_(fake_phys_addr) {
  if (size == 0 || size % 4 != 0) {
    throw Error(Errc::InvalidArgument,
                "HostMemory: size " + std::to_string(size) + " is not a positive multiple of 4");
  }
  words_.assign(size / 4, 0);
}

std::size_t HostMemory::check(std::size_t byte_offset, std::size_t words) const {
  if (byte_offset % 4 != 0 || byte_offset > size() || words > (size() - byte_offset) / 4) {
    std::ostringstream os;
    os << "HostMemory: " << words << " words at byte offset " << byte_offset
       << " are unaligned or outside the " << size() << "-byte window";
    throw Error(Errc::InvalidArgument, os.str());
  }
  return byte_offset / 4;
}

void HostMemory::write_words(std::size_t byte_offset, Span<const std::uint32_t> words) {
  const std::size_t first = check(byte_offset, words.size());
  for (std::size_t i = 0; i < words.size(); ++i) words_[first + i] = words[i];
}

void HostMemory::read_words(std::size_t byte_offset, Span<std::uint32_t> words) {
  const std::size_t first = check(byte_offset, words.size());
  for (std::size_t i = 0; i < words.size(); ++i) words[i] = words_[first + i];
}

void HostMemory::sync_for_device() {
  ++syncs_device_;
  if (hook_) hook_(true);
}

void HostMemory::sync_for_cpu() {
  ++syncs_cpu_;
  if (hook_) hook_(false);
}

}  // namespace hdc::hw
