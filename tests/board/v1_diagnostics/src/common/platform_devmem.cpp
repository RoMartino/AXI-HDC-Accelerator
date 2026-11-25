// /dev/mem backend. Only the V9 allow-list can be mapped; the SLCR window is
// opened O_RDONLY + PROT_READ and reads are further limited to the clock
// registers listed in hwdefs.hpp, so a programming error cannot write it.
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>

#include <fstream>
#include <sstream>
#include <string>

#include "hwdefs.hpp"
#include "platform.hpp"

namespace v1diag {

namespace {

volatile uint32_t* volatile g_emerg_gpio = 0;  // raw pointers for the signal handler
volatile uint32_t* volatile g_emerg_dma = 0;

std::string errno_str(const char* what) {
  std::ostringstream os;
  os << what << ": " << strerror(errno);
  return os.str();
}

class MappedRegion : public Region {
 public:
  MappedRegion(const char* name, int fd, uint32_t phys, uint32_t size, bool writable)
      : name_(name), size_(size), writable_(writable), base_(0) {
    int prot = PROT_READ | (writable ? PROT_WRITE : 0);
    void* p = mmap(0, size, prot, MAP_SHARED, fd, static_cast<off_t>(phys));
    if (p == MAP_FAILED) throw HwError(errno_str((std::string("mmap ") + name).c_str()));
    base_ = static_cast<volatile uint32_t*>(p);
  }
  ~MappedRegion() {
    if (base_) munmap(const_cast<uint32_t*>(base_), size_);
  }
  uint32_t rd(uint32_t off) {
    check(off);
    return base_[off / 4];
  }
  void wr(uint32_t off, uint32_t value) {
    check(off);
    if (!writable_) throw HwError(std::string("write refused on read-only region ") + name_);
    base_[off / 4] = value;
  }
  uint32_t size() const { return size_; }
  const char* name() const { return name_; }
  volatile uint32_t* raw() { return base_; }

 protected:
  void check(uint32_t off) const {
    if ((off & 3u) != 0 || off >= size_) {
      std::ostringstream os;
      os << "bad offset 0x" << std::hex << off << " in region " << name_;
      throw HwError(os.str());
    }
  }

 private:
  MappedRegion(const MappedRegion&);
  MappedRegion& operator=(const MappedRegion&);
  const char* name_;
  uint32_t size_;
  bool writable_;
  volatile uint32_t* base_;
};

class SlcrRegion : public MappedRegion {
 public:
  SlcrRegion(int fd) : MappedRegion("slcr", fd, v9::SLCR_PHYS, v9::REG_WINDOW, false) {}
  uint32_t rd(uint32_t off) {
    if (!v9::slcr_offset_allowed(off)) {
      std::ostringstream os;
      os << "SLCR read of offset 0x" << std::hex << off << " is not in the clock allow-list";
      throw HwError(os.str());
    }
    return MappedRegion::rd(off);
  }
};

std::string read_first_line(const char* path) {
  std::ifstream f(path);
  std::string s;
  if (f) std::getline(f, s);
  return s;
}

class DevMemPlatform : public Platform {
 public:
  DevMemPlatform() : fd_rw_(-1), fd_ro_(-1), accel_(0), dma_(0), gpio_(0), slcr_(0), tx_(0), rx_(0) {
    fd_rw_ = open("/dev/mem", O_RDWR | O_SYNC);
    if (fd_rw_ < 0) throw HwError(errno_str("open /dev/mem (are you root?)"));
    fd_ro_ = open("/dev/mem", O_RDONLY | O_SYNC);
    if (fd_ro_ < 0) {
      close(fd_rw_);
      throw HwError(errno_str("open /dev/mem read-only"));
    }
    try {
      accel_ = new MappedRegion("accel", fd_rw_, v9::ACCEL_PHYS, v9::REG_WINDOW, true);
      dma_ = new MappedRegion("dma", fd_rw_, v9::DMA_PHYS, v9::REG_WINDOW, true);
      gpio_ = new MappedRegion("gpio", fd_rw_, v9::GPIO_PHYS, v9::REG_WINDOW, true);
      slcr_ = new SlcrRegion(fd_ro_);
      tx_ = new MappedRegion("tx", fd_rw_, v9::TX_PHYS, v9::BUF_WINDOW, true);
      rx_ = new MappedRegion("rx", fd_rw_, v9::RX_PHYS, v9::BUF_WINDOW, true);
    } catch (...) {
      release();
      throw;
    }
    g_emerg_gpio = gpio_->raw();
    g_emerg_dma = dma_->raw();
  }
  ~DevMemPlatform() { release(); }

  Region& accel() { return *accel_; }
  Region& dma() { return *dma_; }
  Region& gpio() { return *gpio_; }
  Region& slcr() { return *slcr_; }
  Region& tx() { return *tx_; }
  Region& rx() { return *rx_; }

  void delay_us(uint32_t us) {
    struct timespec ts;
    ts.tv_sec = us / 1000000u;
    ts.tv_nsec = static_cast<long>(us % 1000000u) * 1000L;
    while (nanosleep(&ts, &ts) != 0 && errno == EINTR) {
    }
  }
  uint64_t now_ns() {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return static_cast<uint64_t>(ts.tv_sec) * 1000000000ull + static_cast<uint64_t>(ts.tv_nsec);
  }
  std::string backend() const { return "devmem"; }

  uint64_t os_cpu_hz() {
    const char* paths[] = {"/sys/devices/system/cpu/cpu0/cpufreq/cpuinfo_cur_freq",
                           "/sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq"};
    for (size_t i = 0; i < 2; ++i) {
      std::string s = read_first_line(paths[i]);
      if (!s.empty()) return static_cast<uint64_t>(strtoull(s.c_str(), 0, 10)) * 1000ull;
    }
    return 0;
  }
  uint64_t os_fclk0_hz() {
    std::string s = read_first_line("/sys/kernel/debug/clk/fclk0/clk_rate");
    return s.empty() ? 0 : static_cast<uint64_t>(strtoull(s.c_str(), 0, 10));
  }
  std::string os_notes() {
    std::ostringstream os;
    char buf[256];
    ssize_t n = readlink("/sys/bus/platform/devices/40400000.dma/driver", buf, sizeof(buf) - 1);
    if (n > 0) {
      buf[n] = 0;
      const char* slash = strrchr(buf, '/');
      os << "axi_dma_kernel_driver=" << (slash ? slash + 1 : buf) << "; ";
    } else {
      os << "axi_dma_kernel_driver=none; ";
    }
    std::ifstream f("/proc/interrupts");
    std::string line;
    while (std::getline(f, line)) {
      if (line.find("dma") != std::string::npos || line.find("40400000") != std::string::npos) {
        // collapse whitespace to keep the note short
        std::istringstream ls(line);
        std::string tok, out;
        while (ls >> tok) out += (out.empty() ? "" : " ") + tok;
        os << "irq[" << out << "]; ";
      }
    }
    return os.str();
  }

 private:
  void release() {
    g_emerg_gpio = 0;
    g_emerg_dma = 0;
    delete accel_;
    delete dma_;
    delete gpio_;
    delete slcr_;
    delete tx_;
    delete rx_;
    accel_ = dma_ = gpio_ = tx_ = rx_ = 0;
    slcr_ = 0;
    if (fd_rw_ >= 0) close(fd_rw_);
    if (fd_ro_ >= 0) close(fd_ro_);
    fd_rw_ = fd_ro_ = -1;
  }
  int fd_rw_, fd_ro_;
  MappedRegion *accel_, *dma_, *gpio_;
  SlcrRegion* slcr_;
  MappedRegion *tx_, *rx_;
};

}  // namespace

Platform* open_devmem_platform() { return new DevMemPlatform(); }

void emergency_safe_state() {
  volatile uint32_t* gpio = g_emerg_gpio;
  volatile uint32_t* dma = g_emerg_dma;
  if (gpio) {
    gpio[v9::GPIO_DATA / 4] = 0u;  // assert rst_ni
    for (volatile int i = 0; i < 20000; ++i) {
    }
    gpio[v9::GPIO_DATA / 4] = 1u;  // release: idle, out of reset
  }
  if (dma) dma[v9::MM2S_DMACR / 4] = v9::DMACR_RESET;  // resets both channels
}

}  // namespace v1diag
