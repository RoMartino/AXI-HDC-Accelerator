// Register-level access to the board, with two backends:
//   * DevMemPlatform: RAII mmap of /dev/mem, restricted to the V9 allow-list
//     (accelerator, AXI DMA, AXI GPIO, the two reserved DDR buffers, and the
//     SLCR clock registers mapped read-only);
//   * SimPlatform (sim.hpp): a behavioural model of the V9 design used to test
//     the diagnostics on the host.
#ifndef V1DIAG_PLATFORM_HPP
#define V1DIAG_PLATFORM_HPP

#include <stdint.h>

#include <stdexcept>
#include <string>

namespace v1diag {

// Raised for hardware problems (timeouts, DMA errors, refused accesses).
class HwError : public std::runtime_error {
 public:
  explicit HwError(const std::string& what) : std::runtime_error(what) {}
};

class Region {
 public:
  virtual ~Region() {}
  virtual uint32_t rd(uint32_t off) = 0;
  virtual void wr(uint32_t off, uint32_t value) = 0;
  virtual uint32_t size() const = 0;
  virtual const char* name() const = 0;
};

class Platform {
 public:
  virtual ~Platform() {}
  virtual Region& accel() = 0;
  virtual Region& dma() = 0;
  virtual Region& gpio() = 0;
  virtual Region& slcr() = 0;  // read-only, clock registers only
  virtual Region& tx() = 0;    // MM2S source buffer (CPU view)
  virtual Region& rx() = 0;    // S2MM destination buffer (CPU view)
  virtual void delay_us(uint32_t us) = 0;
  virtual uint64_t now_ns() = 0;
  virtual std::string backend() const = 0;
  // CPU clock reported by the OS (cpufreq), 0 if unknown. Used by diag a.
  virtual uint64_t os_cpu_hz() { return 0; }
  // PL clock reported by the Linux clock framework (debugfs), 0 if unknown.
  virtual uint64_t os_fclk0_hz() { return 0; }
  // Free-form facts about the OS side (kernel DMA driver binding, ...).
  virtual std::string os_notes() { return std::string(); }
};

// Opens /dev/mem and maps the allow-listed windows. Throws HwError.
Platform* open_devmem_platform();

// Emergency path used by signal handlers / watchdog: pulses the accelerator
// reset and resets the AXI DMA using raw pointers (async-signal-safe).
void emergency_safe_state();

}  // namespace v1diag

#endif
