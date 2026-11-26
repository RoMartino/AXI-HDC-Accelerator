// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
// Internal: RAII mapping of a physical range through /dev/mem (or any mappable file).
#ifndef HDC_SRC_HW_MAPPING_HPP
#define HDC_SRC_HW_MAPPING_HPP

#include <cstddef>
#include <cstdint>
#include <string>

namespace hdc::hw::detail {

class Mapping {
 public:
  /// Opens `device` (O_RDWR | O_SYNC | O_CLOEXEC) and maps [phys, phys + size) extended to pages.
  /// @throws hdc::Error (SystemError) naming `what`, the device, the address and errno.
  Mapping(const std::string& device, std::uint64_t phys, std::size_t size, const char* what);
  ~Mapping();
  Mapping(const Mapping&) = delete;
  Mapping& operator=(const Mapping&) = delete;
  Mapping(Mapping&&) = delete;
  Mapping& operator=(Mapping&&) = delete;

  /// Address of `phys` in the mapping.
  volatile std::uint32_t* base() const noexcept { return base_; }

 private:
  int fd_ = -1;
  void* map_ = nullptr;
  std::size_t map_len_ = 0;
  volatile std::uint32_t* base_ = nullptr;
};

}  // namespace hdc::hw::detail

#endif
