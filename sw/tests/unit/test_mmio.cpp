// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
#include <doctest/doctest.h>
#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>

#include <cstdint>
#include <filesystem>
#include <fstream>
#include <string>
#include <utility>
#include <vector>

#include "hdc/hw/memory.hpp"
#include "hdc/hw/platform.hpp"
#include "hdc/hw/register_bus.hpp"
#include "support/fixtures.hpp"
#include "support/temp_dir.hpp"

using hdc::Errc;
using hdc::hw::MmioBus;
using hdc::hw::MmioMemory;
using hdc::testing::capture_error;
using hdc::testing::contains;
using hdc::testing::TempDir;

// The fake /dev/mem files reach 0xF8F03000: off_t must be 64-bit everywhere (_FILE_OFFSET_BITS).
static_assert(sizeof(off_t) == 8, "build with _FILE_OFFSET_BITS=64");

namespace {

// A sparse regular file of `size` bytes standing in for /dev/mem.
std::string fake_devmem(const TempDir& dir, std::uint64_t size) {
  const std::string path = dir.file("mem");
  const int fd = ::open(path.c_str(), O_RDWR | O_CREAT | O_TRUNC, 0600);
  REQUIRE(fd >= 0);
  REQUIRE(::ftruncate(fd, static_cast<off_t>(size)) == 0);
  ::close(fd);
  return path;
}

std::uint32_t file_word(const std::string& path, std::uint64_t offset) {
  std::ifstream in(path, std::ios::binary);
  in.seekg(static_cast<std::streamoff>(offset));
  unsigned char b[4] = {0, 0, 0, 0};
  in.read(reinterpret_cast<char*>(b), 4);
  return static_cast<std::uint32_t>(b[0]) | (static_cast<std::uint32_t>(b[1]) << 8) |
         (static_cast<std::uint32_t>(b[2]) << 16) | (static_cast<std::uint32_t>(b[3]) << 24);
}

std::size_t open_fds() {
  std::size_t n = 0;
  for (const auto& e : std::filesystem::directory_iterator("/proc/self/fd")) {
    (void)e;
    ++n;
  }
  return n;
}

hdc::hw::DevMemConfig fake_config(const TempDir& dir, const std::string& device) {
  hdc::hw::DevMemConfig c;
  c.device = device;
  c.lock_path = dir.file("lock");
  c.fpga_state_path = dir.file("no-such-state-file");
  c.iomem_path = dir.file("no-such-iomem");  // the host's /proc/iomem must not decide a unit test
  return c;
}

}  // namespace

TEST_SUITE("mmio") {
  TEST_CASE("mmio_bus_maps_regular_file_as_fake_devmem") {
    TempDir dir;
    const std::string mem = fake_devmem(dir, 0x3000);
    {
      MmioBus bus(0x1000, 0x1000, mem);
      CHECK(bus.size() == 0x1000u);
      CHECK(bus.phys_addr() == 0x1000u);
      bus.write32(8, 0xcafef00du);
      CHECK(bus.read32(8) == 0xcafef00du);
      MmioBus unaligned(0x1010, 0x20, mem);  // not page aligned: the mapping is adjusted
      unaligned.write32(4, 0x11223344u);
    }
    CHECK(file_word(mem, 0x1008) == 0xcafef00du);
    CHECK(file_word(mem, 0x1014) == 0x11223344u);
  }

  TEST_CASE("mmio_bus_missing_device_is_system_error") {
    const auto e = capture_error([] { MmioBus bus(0x40000000, 0x1000, "/nonexistent/mem"); });
    CHECK(e.code() == Errc::SystemError);
    CHECK(contains(e.what(), "/nonexistent/mem"));
    CHECK(e.sys_errno() == ENOENT);
  }

  TEST_CASE("mmio_bus_mmap_failure_closes_fd_once") {
    const std::size_t before = open_fds();
    const auto e = capture_error([] { MmioBus bus(0x40000000, 0x1000, "/dev/null"); });
    CHECK(e.code() == Errc::SystemError);
    CHECK(contains(e.what(), "mmap"));
    CHECK(contains(e.what(), "0x40000000"));
    CHECK(open_fds() == before);
  }

  TEST_CASE("mmio_bus_rejects_bad_offset") {
    TempDir dir;
    MmioBus bus(0, 0x100, fake_devmem(dir, 0x1000));
    CHECK(capture_error([&] { (void)bus.read32(0x101); }).code() == Errc::InvalidArgument);
    CHECK(capture_error([&] { bus.write32(0x100, 1); }).code() == Errc::InvalidArgument);
    CHECK(capture_error([&] { MmioBus b(0, 0, "/dev/null"); }).code() == Errc::InvalidArgument);
  }

  TEST_CASE("mmio_bus_rejects_unaligned_phys") {
    TempDir dir;
    const std::string mem = fake_devmem(dir, 0x2000);
    CHECK(capture_error([&] { MmioBus b(0x1002, 0x10, mem); }).code() == Errc::InvalidArgument);
    CHECK(capture_error([&] { MmioMemory m(0x1001, 0x10, nullptr, mem); }).code() ==
          Errc::InvalidArgument);
  }

  TEST_CASE("mmio_bus_move_transfers_ownership") {
    TempDir dir;
    const std::string mem = fake_devmem(dir, 0x2000);
    MmioBus a(0x1000, 0x100, mem);
    a.write32(0, 7);
    MmioBus b(std::move(a));
    CHECK(b.read32(0) == 7u);
    MmioBus c(0, 0x100, mem);
    c = std::move(b);
    CHECK(c.read32(0) == 7u);
    CHECK(c.phys_addr() == 0x1000u);
  }

  TEST_CASE("mmio_moved_from_objects_are_empty") {
    TempDir dir;
    const std::string mem = fake_devmem(dir, 0x3000);
    MmioBus a(0x1000, 0x100, mem);
    MmioBus b(std::move(a));
    CHECK(a.size() == 0u);  // NOLINT(bugprone-use-after-move): the moved-from state is the test
    CHECK(capture_error([&] { (void)a.read32(0); }).code() == Errc::InvalidArgument);
    MmioMemory m(0x2000, 0x100, nullptr, mem);
    MmioMemory n(std::move(m));
    CHECK(m.size() == 0u);
    std::vector<std::uint32_t> w(1);
    CHECK(capture_error([&] { m.read_words(0, w); }).code() == Errc::InvalidArgument);
    MmioBus c(0x1000, 0x100, mem);
    c = std::move(b);
    CHECK(b.size() == 0u);
    CHECK(c.size() == 0x100u);
  }

  TEST_CASE("mmio_memory_word_round_trip") {
    TempDir dir;
    const std::string mem = fake_devmem(dir, 0x3000);
    MmioMemory m(0x2000, 0x100, nullptr, mem);
    CHECK(m.phys_addr() == 0x2000u);
    CHECK(m.size() == 0x100u);
    const std::vector<std::uint32_t> in{0x01020304u, 0xa0b0c0d0u};
    m.write_words(16, in);
    m.sync_for_device();
    std::vector<std::uint32_t> out(2);
    m.sync_for_cpu();
    m.read_words(16, out);
    CHECK(out == in);
    CHECK(file_word(mem, 0x2014) == 0xa0b0c0d0u);
  }

  TEST_CASE("mmio_memory_rejects_unaligned_offset") {
    TempDir dir;
    MmioMemory m(0, 0x100, nullptr, fake_devmem(dir, 0x1000));
    std::vector<std::uint32_t> w(2);
    CHECK(capture_error([&] { m.write_words(2, w); }).code() == Errc::InvalidArgument);
    CHECK(capture_error([&] { m.read_words(0xFC, w); }).code() == Errc::InvalidArgument);
  }

  TEST_CASE("mmio_memory_sync_for_device_calls_outer_sync") {
    struct CountingCache final : hdc::hw::OuterCache {
      int calls = 0;
      void sync() override { ++calls; }
    } cache;
    TempDir dir;
    MmioMemory m(0, 0x100, &cache, fake_devmem(dir, 0x1000));
    m.sync_for_device();
    m.sync_for_device();
    m.sync_for_cpu();
    CHECK(cache.calls == 2);
  }

  TEST_CASE("devmem_platform_maps_all_windows") {
    TempDir dir;
    const std::string mem = fake_devmem(dir, 0xF8F03000ull);
    hdc::hw::DevMemConfig config = fake_config(dir, mem);
    const hdc::hw::Platform p = hdc::hw::open_devmem_platform(config);
    REQUIRE(p.accel != nullptr);
    REQUIRE(p.dma != nullptr);
    REQUIRE(p.gpio != nullptr);
    REQUIRE(p.tx != nullptr);
    REQUIRE(p.rx != nullptr);
    REQUIRE(p.clock != nullptr);
    p.accel->write32(0x4C, 0x48444341u);
    p.dma->write32(0x30, 0x1u);
    p.gpio->write32(0x0, 0x1u);
    p.tx->write_words(0, std::vector<std::uint32_t>{0xaaaa5555u});
    p.rx->write_words(4, std::vector<std::uint32_t>{0x5555aaaau});
    p.tx->sync_for_device();  // goes through the PL310 sync: the fake Cache Sync reads back 0
    CHECK(p.tx->phys_addr() == 0x30000000u);
    CHECK(p.rx->phys_addr() == 0x34000000u);
    CHECK(file_word(mem, 0x4000004C) == 0x48444341u);
    CHECK(file_word(mem, 0x40400030) == 1u);
    CHECK(file_word(mem, 0x41200000) == 1u);
    CHECK(file_word(mem, 0x30000000) == 0xaaaa5555u);
    CHECK(file_word(mem, 0x34000004) == 0x5555aaaau);
  }

  TEST_CASE("devmem_platform_refuses_unprogrammed_pl") {
    TempDir dir;
    { std::ofstream(dir.file("state")) << "unknown\n"; }
    hdc::hw::DevMemConfig config = fake_config(dir, "/nonexistent/mem");
    config.fpga_state_path = dir.file("state");
    const auto e = capture_error([&] { (void)hdc::hw::open_devmem_platform(config); });
    CHECK(e.code() == Errc::WrongBitstream);  // before any mapping: the device is never opened
    CHECK(contains(e.what(), "not programmed"));
    CHECK(contains(e.what(), "unknown"));
    { std::ofstream(dir.file("state")) << "operating\n"; }
    CHECK(capture_error([&] { (void)hdc::hw::open_devmem_platform(config); }).code() ==
          Errc::SystemError);  // state accepted; now the missing device fails
  }

  TEST_CASE("devmem_platform_reports_unreadable_state_file") {
    if (::geteuid() == 0) {
      MESSAGE("running as root: permissions are not enforced, skipped");
      return;
    }
    TempDir dir;
    { std::ofstream(dir.file("state")) << "operating\n"; }
    REQUIRE(::chmod(dir.file("state").c_str(), 0) == 0);
    hdc::hw::DevMemConfig config = fake_config(dir, "/nonexistent/mem");
    config.fpga_state_path = dir.file("state");
    const auto e = capture_error([&] { (void)hdc::hw::open_devmem_platform(config); });
    CHECK(e.code() == Errc::SystemError);
    CHECK(contains(e.what(), "fpga_manager"));
    CHECK(e.sys_errno() == EACCES);
  }

  TEST_CASE("devmem_platform_skips_state_check_when_file_absent") {
    TempDir dir;
    const hdc::hw::DevMemConfig config = fake_config(dir, fake_devmem(dir, 0xF8F03000ull));
    CHECK_NOTHROW((void)hdc::hw::open_devmem_platform(config));
  }

  TEST_CASE("devmem_platform_refuses_second_lock") {
    TempDir dir;
    const hdc::hw::DevMemConfig config = fake_config(dir, fake_devmem(dir, 0xF8F03000ull));
    const hdc::hw::Platform first = hdc::hw::open_devmem_platform(config);
    const auto e = capture_error([&] { (void)hdc::hw::open_devmem_platform(config); });
    CHECK(e.code() == Errc::Busy);
    CHECK(contains(e.what(), "in use by another process"));
  }

  TEST_CASE("devmem_platform_lock_released_on_destruction") {
    TempDir dir;
    const hdc::hw::DevMemConfig config = fake_config(dir, fake_devmem(dir, 0xF8F03000ull));
    { const hdc::hw::Platform first = hdc::hw::open_devmem_platform(config); }
    CHECK_NOTHROW((void)hdc::hw::open_devmem_platform(config));
  }

  // The Zybo image of 11/12 (repo petalinux/) reserves 0x30000000-0x37ffffff (no-map) and leaves
  // 0x38000000-0x3fffffff to the kernel: the 0x3FF00000 buffer of the first Linux campaign lies in
  // free kernel pages there. These iomem lines are the board's.
  TEST_CASE("devmem_platform_refuses_buffers_in_system_ram") {
    TempDir dir;
    {
      std::ofstream(dir.file("iomem")) << "00000000-2fffffff : System RAM\n"
                                          "  00008000-00afffff : Kernel code\n"
                                          "38000000-3fffffff : System RAM\n"
                                          "40400000-4040ffff : 40400000.dma dma@40400000\n";
    }
    hdc::hw::DevMemConfig config = fake_config(dir, fake_devmem(dir, 0xF8F03000ull));
    config.iomem_path = dir.file("iomem");
    CHECK_NOTHROW((void)hdc::hw::open_devmem_platform(config));  // 0x30000000/0x34000000: reserved
    config.tx_phys = 0x3FF00000;
    config.rx_phys = 0x3FF80000;
    config.buffer_bytes = 0x80000;
    const auto e = capture_error([&] { (void)hdc::hw::open_devmem_platform(config); });
    CHECK(e.code() == Errc::InvalidArgument);
    CHECK(contains(e.what(), "TX DMA buffer 0x3ff00000-0x3ff7ffff overlaps System RAM"));
    CHECK(contains(e.what(), "0x38000000-0x3fffffff"));
    config.allow_system_ram_buffers = true;
    CHECK_NOTHROW((void)hdc::hw::open_devmem_platform(config));
    // a buffer that starts in the reserved region and runs into System RAM is refused too
    config.allow_system_ram_buffers = false;
    config.tx_phys = 0x30000000;
    config.rx_phys = 0x37000000;
    config.buffer_bytes = 32u << 20;  // RX 0x37000000-0x38ffffff crosses into 0x38000000
    const auto e2 = capture_error([&] { (void)hdc::hw::open_devmem_platform(config); });
    CHECK(e2.code() == Errc::InvalidArgument);
    CHECK(contains(e2.what(), "RX DMA buffer 0x37000000-0x38ffffff overlaps System RAM"));
  }

  TEST_CASE("devmem_platform_skips_hidden_iomem_and_rejects_overlapping_buffers") {
    TempDir dir;
    {  // what a process without CAP_SYS_ADMIN reads: every range at 0
      std::ofstream(dir.file("iomem")) << "00000000-00000000 : System RAM\n";
    }
    hdc::hw::DevMemConfig config = fake_config(dir, fake_devmem(dir, 0xF8F03000ull));
    config.iomem_path = dir.file("iomem");
    config.tx_phys = 0x3FF00000;
    config.rx_phys = 0x3FF80000;
    config.buffer_bytes = 0x80000;
    CHECK_NOTHROW((void)hdc::hw::open_devmem_platform(config));
    config.rx_phys = 0x3FF40000;
    const auto e = capture_error([&] { (void)hdc::hw::open_devmem_platform(config); });
    CHECK(e.code() == Errc::InvalidArgument);
    CHECK(contains(e.what(), "DMA buffers overlap"));
  }

  TEST_CASE("devmem_platform_rejects_buffers_beyond_32_bits_or_of_odd_size") {
    TempDir dir;
    hdc::hw::DevMemConfig config = fake_config(dir, fake_devmem(dir, 0xF8F03000ull));
    config.rx_phys = 0xFFFFF000;  // 4 MiB from here cross 4 GiB
    auto e = capture_error([&] { (void)hdc::hw::open_devmem_platform(config); });
    CHECK(e.code() == Errc::InvalidArgument);
    CHECK(contains(e.what(), "RX DMA buffer 0xfffff000"));
    config = fake_config(dir, fake_devmem(dir, 0xF8F03000ull));
    config.buffer_bytes = 4096 + 2;
    e = capture_error([&] { (void)hdc::hw::open_devmem_platform(config); });
    CHECK(e.code() == Errc::InvalidArgument);
    CHECK(contains(e.what(), "multiple of 4"));
  }

  TEST_CASE("devmem_platform_lock_refuses_symbolic_links") {
    TempDir dir;
    hdc::hw::DevMemConfig config = fake_config(dir, fake_devmem(dir, 0xF8F03000ull));
    { std::ofstream(dir.file("target")) << ""; }
    REQUIRE(::symlink(dir.file("target").c_str(), dir.file("link").c_str()) == 0);
    config.lock_path = dir.file("link");
    const auto e = capture_error([&] { (void)hdc::hw::open_devmem_platform(config); });
    CHECK(e.code() == Errc::SystemError);
    CHECK(contains(e.what(), "symbolic link"));
    CHECK(hdc::hw::DevMemConfig{}.lock_path == "/run/lock/hdc-accelerator.lock");
  }
}
