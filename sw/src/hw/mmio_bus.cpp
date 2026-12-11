// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
#include <fcntl.h>
#include <sys/mman.h>
#include <unistd.h>

#include <cerrno>
#include <sstream>
#include <utility>

#include "hdc/error.hpp"
#include "hdc/hw/barrier.hpp"
#include "hdc/hw/memory.hpp"
#include "hdc/hw/register_bus.hpp"
#include "hw/mapping.hpp"

static_assert(sizeof(off_t) == 8, "build with _FILE_OFFSET_BITS=64 (mmap offsets above 2 GiB)");

namespace hdc::hw {

namespace detail {

namespace {

std::string hex(std::uint64_t v) {
  std::ostringstream os;
  os << "0x" << std::hex << v;
  return os.str();
}

Error mapping_error(const char* what, const std::string& step, const std::string& device,
                    std::uint64_t phys, int err) {
  std::string text = std::string(what) + ": " + step + " " + device + " at " + hex(phys);
  if (err == EACCES || err == EPERM) text += " (run as root)";
  return Error::system(text, err);
}

}  // namespace

Mapping::Mapping(const std::string& device, std::uint64_t phys, std::size_t size,
                 const char* what) {
  const long page_size = ::sysconf(_SC_PAGESIZE);
  const std::uint64_t page = page_size > 0 ? static_cast<std::uint64_t>(page_size) : 4096u;
  const std::uint64_t map_base = phys & ~(page - 1);
  const std::uint64_t delta = phys - map_base;
  map_len_ = static_cast<std::size_t>(((delta + size + page - 1) / page) * page);
  fd_ = ::open(device.c_str(), O_RDWR | O_SYNC | O_CLOEXEC);
  if (fd_ < 0) throw mapping_error(what, "open", device, phys, errno);
  void* p = ::mmap(nullptr, map_len_, PROT_READ | PROT_WRITE, MAP_SHARED, fd_,
                   static_cast<off_t>(map_base));
  if (p == MAP_FAILED) {
    const int err = errno;
    ::close(fd_);
    fd_ = -1;
    throw mapping_error(what, "mmap", device, phys, err);
  }
  map_ = p;
  base_ = static_cast<volatile std::uint32_t*>(p) + delta / 4;  // phys is 4-byte aligned
}

Mapping::~Mapping() {
  if (map_ != nullptr) ::munmap(map_, map_len_);
  if (fd_ >= 0) ::close(fd_);
}

}  // namespace detail

namespace {

void check_size(std::uint64_t phys, std::size_t size, const char* what) {
  if (phys % 4 != 0) {
    std::ostringstream os;
    os << what << ": physical address 0x" << std::hex << phys << " is not 4-byte aligned";
    throw Error(Errc::InvalidArgument, os.str());
  }
  if (size == 0 || size % 4 != 0) {
    throw Error(Errc::InvalidArgument, std::string(what) + ": size " + std::to_string(size) +
                                           " is not a positive multiple of 4");
  }
}

}  // namespace

// ---- MmioBus ----

MmioBus::MmioBus(std::uint64_t phys_addr, std::uint32_t size, const std::string& device)
    : phys_(phys_addr), size_(size) {
  check_size(phys_addr, size, "MmioBus");
  map_ = std::make_unique<detail::Mapping>(device, phys_addr, size, "MmioBus");
}

MmioBus::~MmioBus() = default;

MmioBus::MmioBus(MmioBus&& other) noexcept
    : map_(std::move(other.map_)), phys_(other.phys_), size_(other.size_) {
  other.phys_ = 0;
  other.size_ = 0;
}

MmioBus& MmioBus::operator=(MmioBus&& other) noexcept {
  if (this != &other) {
    map_ = std::move(other.map_);
    phys_ = other.phys_;
    size_ = other.size_;
    other.phys_ = 0;
    other.size_ = 0;
  }
  return *this;
}

volatile std::uint32_t* MmioBus::reg(std::uint32_t offset) const {
  if (offset % 4 != 0 || offset >= size_) {
    std::ostringstream os;
    os << "MmioBus: offset 0x" << std::hex << offset << " is unaligned or outside the 0x" << size_
       << "-byte window at 0x" << phys_;
    throw Error(Errc::InvalidArgument, os.str());
  }
  return map_->base() + offset / 4;
}

std::uint32_t MmioBus::read32(std::uint32_t offset) { return *reg(offset); }

void MmioBus::write32(std::uint32_t offset, std::uint32_t value) { *reg(offset) = value; }

// ---- MmioMemory ----

MmioMemory::MmioMemory(std::uint64_t phys_addr, std::size_t size, OuterCache* outer,
                       const std::string& device)
    : outer_(outer), phys_(phys_addr), size_(size) {
  check_size(phys_addr, size, "MmioMemory");
  map_ = std::make_unique<detail::Mapping>(device, phys_addr, size, "MmioMemory");
}

MmioMemory::~MmioMemory() = default;

MmioMemory::MmioMemory(MmioMemory&& other) noexcept
    : map_(std::move(other.map_)), outer_(other.outer_), phys_(other.phys_), size_(other.size_) {
  other.outer_ = nullptr;
  other.phys_ = 0;
  other.size_ = 0;
}

MmioMemory& MmioMemory::operator=(MmioMemory&& other) noexcept {
  if (this != &other) {
    map_ = std::move(other.map_);
    outer_ = other.outer_;
    phys_ = other.phys_;
    size_ = other.size_;
    other.outer_ = nullptr;
    other.phys_ = 0;
    other.size_ = 0;
  }
  return *this;
}

volatile std::uint32_t* MmioMemory::at(std::size_t byte_offset, std::size_t words) const {
  if (byte_offset % 4 != 0 || byte_offset > size_ || words > (size_ - byte_offset) / 4) {
    std::ostringstream os;
    os << "MmioMemory: " << words << " words at byte offset " << byte_offset
       << " are unaligned or outside the " << size_ << "-byte buffer at 0x" << std::hex << phys_;
    throw Error(Errc::InvalidArgument, os.str());
  }
  return map_->base() + byte_offset / 4;
}

void MmioMemory::write_words(std::size_t byte_offset, Span<const std::uint32_t> words) {
  volatile std::uint32_t* p = at(byte_offset, words.size());
  for (std::size_t i = 0; i < words.size(); ++i) p[i] = words[i];
}

void MmioMemory::read_words(std::size_t byte_offset, Span<std::uint32_t> words) {
  volatile std::uint32_t* p = at(byte_offset, words.size());
  for (std::size_t i = 0; i < words.size(); ++i) words[i] = p[i];
}

void MmioMemory::sync_for_device() {
  barrier_store();
  if (outer_ != nullptr) outer_->sync();
  barrier_full();
}

void MmioMemory::sync_for_cpu() { barrier_full(); }

std::uintptr_t MmioMemory::cpu_address() const noexcept {
  return map_ ? reinterpret_cast<std::uintptr_t>(map_->base()) : 0u;  // NOLINT: diagnostics only
}

}  // namespace hdc::hw
