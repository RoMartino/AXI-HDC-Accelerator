// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
#include <fcntl.h>
#include <sys/file.h>
#include <unistd.h>

#include <cerrno>
#include <cstdio>
#include <memory>
#include <sstream>
#include <string>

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

class Lock {
 public:
  explicit Lock(const std::string& path) {
    if (path.empty()) return;
    fd_ = ::open(path.c_str(), O_RDWR | O_CREAT | O_CLOEXEC, 0666);
    if (fd_ < 0) throw Error::system("lock " + path, errno);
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
