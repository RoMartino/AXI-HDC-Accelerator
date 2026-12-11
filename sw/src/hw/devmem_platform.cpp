// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
#include <fcntl.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <unistd.h>

#include <cerrno>
#include <cstdio>
#include <fstream>
#include <memory>
#include <sstream>
#include <string>
#include <utility>
#include <vector>

#include "hdc/error.hpp"
#include "hdc/hw/platform.hpp"

namespace hdc::hw {

namespace {

void check_fpga_state(const std::string& path) {
  if (path.empty()) return;
  std::FILE* f = std::fopen(path.c_str(), "r");
  if (f == nullptr) {
    if (errno == ENOENT) return;  // no fpga_manager: nothing to check
    throw Error::system("cannot read the fpga_manager state " + path, errno);
  }
  char buf[64] = {};
  const bool ok = std::fgets(buf, sizeof buf, f) != nullptr || std::feof(f) != 0;
  const int err = errno;
  std::fclose(f);
  if (!ok) throw Error::system("cannot read the fpga_manager state " + path, err);
  std::string state(buf);
  while (!state.empty() && (state.back() == '\n')) state.pop_back();
  while (!state.empty() && (state.back() == ' ' || state.back() == '\r' || state.back() == '\t')) {
    state.pop_back();
  }
  if (state != "operating") {
    throw Error(Errc::WrongBitstream, "PL is not programmed (fpga_manager state '" + state +
                                          "' in " + path + "); load a bitstream with fpgautil");
  }
}

std::string hex(std::uint64_t v) {
  std::ostringstream os;
  os << "0x" << std::hex << v;
  return os.str();
}

struct Range {
  std::uint64_t first, last;  // inclusive, as /proc/iomem
};

/// Top-level "System RAM" ranges of /proc/iomem; nothing if the file is missing or the ranges
/// are hidden (all 0 without CAP_SYS_ADMIN).
std::vector<Range> system_ram(const std::string& path) {
  std::vector<Range> out;
  std::ifstream in(path);
  if (!in) return out;
  bool any_nonzero = false;
  std::string line;
  while (std::getline(in, line)) {
    if (line.empty() || line[0] == ' ') continue;  // nested resources
    const std::size_t dash = line.find('-');
    const std::size_t colon = line.find(" : ");
    if (dash == std::string::npos || colon == std::string::npos || dash > colon) continue;
    std::string name = line.substr(colon + 3);
    while (!name.empty() && (name.back() == '\r' || name.back() == ' ')) name.pop_back();
    Range r{};
    try {
      r.first = std::stoull(line.substr(0, dash), nullptr, 16);
      r.last = std::stoull(line.substr(dash + 1, colon - dash - 1), nullptr, 16);
    } catch (const std::exception&) {
      continue;
    }
    any_nonzero = any_nonzero || r.first != 0 || r.last != 0;
    if (name == "System RAM") out.push_back(r);
  }
  if (!any_nonzero) out.clear();
  return out;
}

void check_buffers(const DevMemConfig& c) {
  const std::uint64_t n = c.buffer_bytes;
  if (n == 0 || n % 4 != 0) {
    throw Error(Errc::InvalidArgument, "DMA buffers of " + std::to_string(n) +
                                           " B: the size must be a positive multiple of 4");
  }
  for (const auto& b : {std::make_pair("TX", c.tx_phys), std::make_pair("RX", c.rx_phys)}) {
    if (b.second > (1ull << 32) || n > (1ull << 32) - b.second) {
      throw Error(Errc::InvalidArgument, std::string(b.first) + " DMA buffer " + hex(b.second) +
                                             " + " + std::to_string(n) +
                                             " B goes beyond the 32-bit addresses of the AXI DMA");
    }
  }
  if (c.tx_phys < c.rx_phys + n && c.rx_phys < c.tx_phys + n) {
    throw Error(Errc::InvalidArgument, "DMA buffers overlap: TX " + hex(c.tx_phys) + " and RX " +
                                           hex(c.rx_phys) + ", " + std::to_string(n) + " B each");
  }
  if (c.allow_system_ram_buffers || c.iomem_path.empty()) return;
  for (const Range& ram : system_ram(c.iomem_path)) {
    for (const auto& b : {std::make_pair("TX", c.tx_phys), std::make_pair("RX", c.rx_phys)}) {
      if (b.second <= ram.last && ram.first <= b.second + n - 1) {
        throw Error(Errc::InvalidArgument,
                    std::string(b.first) + " DMA buffer " + hex(b.second) + "-" +
                        hex(b.second + n - 1) + " overlaps System RAM " + hex(ram.first) + "-" +
                        hex(ram.last) + " in " + c.iomem_path +
                        ": the kernel may give those pages to any process. Use a reserved-memory "
                        "region (the Zybo device tree reserves 0x30000000-0x37ffffff) or allow it "
                        "explicitly");
      }
    }
  }
}

class Lock {
 public:
  explicit Lock(const std::string& path) {
    if (path.empty()) return;
    // The lock directory (/run/lock) is world-writable and sticky: never follow a symbolic link
    // planted there, and accept only a regular file owned by this user.
    fd_ = ::open(path.c_str(), O_RDWR | O_CREAT | O_CLOEXEC | O_NOFOLLOW, 0644);
    if (fd_ < 0)
      throw Error::system("lock " + path + (errno == ELOOP ? " (a symbolic link)" : ""), errno);
    struct stat st {};
    if (::fstat(fd_, &st) != 0 || !S_ISREG(st.st_mode) || st.st_uid != ::geteuid()) {
      const int err = errno;
      ::close(fd_);
      fd_ = -1;
      throw Error(Errc::SystemError, "lock " + path + " is not a regular file owned by uid " +
                                         std::to_string(::geteuid()) + " (errno " +
                                         std::to_string(err) + ")");
    }
    if (::flock(fd_, LOCK_EX | LOCK_NB) != 0) {
      const int err = errno;
      ::close(fd_);
      fd_ = -1;
      if (err == EWOULDBLOCK) {
        throw Error(Errc::Busy, "accelerator is in use by another process (lock " + path + ")");
      }
      throw Error::system("flock " + path, err);
    }
  }
  ~Lock() {
    if (fd_ >= 0) ::close(fd_);  // closing releases the flock
  }
  Lock(const Lock&) = delete;
  Lock& operator=(const Lock&) = delete;
  Lock(Lock&&) = delete;
  Lock& operator=(Lock&&) = delete;

 private:
  int fd_ = -1;
};

struct DevMemObjects {
  explicit DevMemObjects(const DevMemConfig& c)
      : lock(c.lock_path),
        accel(c.accel_phys, c.accel_bytes, c.device),
        dma(c.dma_phys, c.dma_bytes, c.device),
        gpio(c.gpio_phys, c.gpio_bytes, c.device) {
    if (c.l2c_bytes != 0) {
      l2c_bus = std::make_unique<MmioBus>(c.l2c_phys, c.l2c_bytes, c.device);
      l2c = std::make_unique<Pl310CacheSync>(*l2c_bus, clock);
    }
    tx = std::make_unique<MmioMemory>(c.tx_phys, c.buffer_bytes, l2c.get(), c.device);
    rx = std::make_unique<MmioMemory>(c.rx_phys, c.buffer_bytes, l2c.get(), c.device);
  }
  Lock lock;  // first member: released last
  SteadyClock clock;
  MmioBus accel, dma, gpio;
  std::unique_ptr<MmioBus> l2c_bus;
  std::unique_ptr<Pl310CacheSync> l2c;
  std::unique_ptr<MmioMemory> tx, rx;
};

}  // namespace

Platform open_devmem_platform(const DevMemConfig& config) {
  check_fpga_state(config.fpga_state_path);
  check_buffers(config);
  auto objects = std::make_shared<DevMemObjects>(config);
  Platform p;
  p.accel = &objects->accel;
  p.dma = &objects->dma;
  p.gpio = &objects->gpio;
  p.tx = objects->tx.get();
  p.rx = objects->rx.get();
  p.clock = &objects->clock;
  p.owner = objects;
  return p;
}

}  // namespace hdc::hw
