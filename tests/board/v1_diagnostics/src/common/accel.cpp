// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
#include "accel.hpp"

#include <sstream>

namespace v1diag {

using namespace v9;

namespace {
std::string fmt_status(const char* what, const DmaStatus& st) { return std::string(what) + ": " + st.describe(); }
}  // namespace

bool Accel::identity_ok(Json& out) {
  Region& a = p_.accel();
  uint32_t simd = a.rd(R_SIMD), spmn = a.rd(R_SPM_NUM);
  uint32_t gpio = gpio_value();
  uint32_t test_saved = a.rd(R_TEST);
  a.wr(R_TEST, 0xA5A55A5Au);
  uint32_t t1 = a.rd(R_TEST);
  a.wr(R_TEST, 0x5A5AA5A5u);
  uint32_t t2 = a.rd(R_TEST);
  a.wr(R_TEST, test_saved);
  uint32_t mm2s = p_.dma().rd(MM2S_DMASR), s2mm = p_.dma().rd(S2MM_DMASR);
  out.set("simd_reg", simd);
  out.set("spm_num_reg", spmn);
  out.set("gpio_data", gpio);
  out.set("test_reg_roundtrip", t1 == 0xA5A55A5Au && t2 == 0x5A5AA5A5u);
  out.set("mm2s_dmasr", decode_dmasr(mm2s));
  out.set("s2mm_dmasr", decode_dmasr(s2mm));
  bool ok = simd == SIMD && spmn == SPM_NUM && t1 == 0xA5A55A5Au && t2 == 0x5A5AA5A5u &&
            !(mm2s & DMASR_SGINCLD) && !(s2mm & DMASR_SGINCLD) && mm2s != 0xFFFFFFFFu;
  out.set("matches_v9", ok);
  return ok;
}

uint32_t Accel::gpio_value() { return p_.gpio().rd(GPIO_DATA) & 1u; }

void Accel::reset_pulse() {
  Region& g = p_.gpio();
  g.wr(GPIO_DATA, 0u);  // rst_ni = 0 (asynchronous reset of the accelerator)
  p_.delay_us(100);
  g.wr(GPIO_DATA, 1u);  // rst_ni = 1
  p_.delay_us(100);
  ++c_.resets;
  uint32_t rb = g.rd(GPIO_DATA) & 1u;
  if (gpio_readback_ < 0) {
    gpio_readback_ = rb ? 1 : 0;  // 0: this AXI GPIO does not read back outputs
  } else if (gpio_readback_ == 1 && rb != 1u) {
    throw HwError("GPIO read-back after reset release is 0 (rst_ni stuck low?)");
  }
}

const char* Accel::gpio_readback() const {
  return gpio_readback_ < 0 ? "unknown" : gpio_readback_ ? "ok" : "unsupported";
}

void Accel::issue(uint32_t op, uint32_t rd, uint32_t rs1, uint32_t rs2, IssueStyle style) {
  Region& a = p_.accel();
  a.wr(R_RD, rd);
  a.wr(R_RS1, rs1);
  a.wr(R_RS2, rs2);
  a.wr(R_INSTR, op);
  if (style == ISSUE_DRIVER) {
    a.wr(R_INTERRUPT, 0x2);
    a.wr(R_INTERRUPT, 0x1);
  }
  ++c_.instrs;
}

void Accel::tx_write(uint32_t off, const Words& w) {
  Region& t = p_.tx();
  for (size_t i = 0; i < w.size(); ++i) t.wr(off + static_cast<uint32_t>(4 * i), w[i]);
}

Words Accel::rx_read(uint32_t off, uint32_t nwords) {
  Region& r = p_.rx();
  Words w(nwords);
  for (uint32_t i = 0; i < nwords; ++i) w[i] = r.rd(off + 4 * i);
  return w;
}

void Accel::rx_fill(uint32_t off, uint32_t nwords, uint32_t pattern) {
  Region& r = p_.rx();
  for (uint32_t i = 0; i < nwords; ++i) r.wr(off + 4 * i, pattern ^ i);
}

static void check_rows(size_t nbytes) {
  if (nbytes == 0 || nbytes % ROW_BYTES != 0 || nbytes > MAX_XFER_BYTES) {
    std::ostringstream os;
    os << "transfer of " << nbytes << " bytes: must be a multiple of 64 in 64.." << MAX_XFER_BYTES;
    throw HwError(os.str());
  }
}

DmaStatus Accel::load(uint32_t spm_addr, const Words& words, LoadOrder order, uint32_t tx_off) {
  uint32_t nbytes = static_cast<uint32_t>(words.size() * 4);
  check_rows(nbytes);
  tx_write(tx_off, words);
  Region& a = p_.accel();
  DmaStatus st;
  if (order == LOAD_DRIVER_ORDER) {
    dma_.mm2s_start(TX_PHYS + tx_off, nbytes);
    st = dma_.mm2s_wait(dma_timeout_us_);
    if (!st.ok()) throw HwError(fmt_status("MM2S (driver order, before HVMEMLD)", st));
    a.wr(R_WSIZE, nbytes);
    a.wr(R_RS1, spm_addr);
    a.wr(R_INSTR, OP_MEMLD);
    settle();
  } else {
    a.wr(R_WSIZE, nbytes);
    a.wr(R_RS1, spm_addr);
    a.wr(R_INSTR, OP_MEMLD);
    dma_.mm2s_start(TX_PHYS + tx_off, nbytes);
    st = dma_.mm2s_wait(dma_timeout_us_);
    if (!st.ok()) throw HwError(fmt_status("MM2S (after HVMEMLD)", st));
    settle();
  }
  a.wr(R_INTERRUPT, 0x2);
  a.wr(R_INTERRUPT, 0x1);
  ++c_.loads;
  return st;
}

void Accel::store_issue_only(uint32_t spm_addr, uint32_t nbytes) {
  check_rows(nbytes);
  Region& a = p_.accel();
  a.wr(R_RSIZE, nbytes);
  a.wr(R_RS1, spm_addr);
  a.wr(R_INSTR, OP_MEMSTR);
  ++c_.stores;
}

DmaStatus Accel::s2mm_collect(uint32_t nbytes, Words& out, uint32_t rx_off, uint32_t timeout_us) {
  rx_fill(rx_off, nbytes / 4, 0xDEADBEEFu);
  dma_.s2mm_start(RX_PHYS + rx_off, nbytes);
  DmaStatus st = dma_.s2mm_wait(timeout_us);
  out = rx_read(rx_off, nbytes / 4);
  return st;
}

DmaStatus Accel::store(uint32_t spm_addr, uint32_t nbytes, Words& out, StoreOrder order, uint32_t rx_off) {
  check_rows(nbytes);
  rx_fill(rx_off, nbytes / 4, 0xDEADBEEFu);
  Region& a = p_.accel();
  if (order == STORE_DRIVER_ORDER) {
    a.wr(R_RSIZE, nbytes);
    a.wr(R_RS1, spm_addr);
    a.wr(R_INSTR, OP_MEMSTR);
    dma_.s2mm_start(RX_PHYS + rx_off, nbytes);
  } else {
    dma_.s2mm_start(RX_PHYS + rx_off, nbytes);
    a.wr(R_RSIZE, nbytes);
    a.wr(R_RS1, spm_addr);
    a.wr(R_INSTR, OP_MEMSTR);
  }
  DmaStatus st = dma_.s2mm_wait(dma_timeout_us_);
  if (!st.ok() || st.length != nbytes) throw HwError(fmt_status("S2MM of HVMEMSTR", st));
  out = rx_read(rx_off, nbytes / 4);
  a.wr(R_INTERRUPT, 0x2);
  a.wr(R_INTERRUPT, 0x1);
  ++c_.stores;
  return st;
}

void Accel::safe_load(uint32_t spm_addr, const Words& words) {
  reset_pulse();
  load(spm_addr, words, LOAD_INSTR_FIRST);
  reset_pulse();
}

void Accel::verified_load(uint32_t spm_addr, const Words& words) {
  safe_load(spm_addr, words);
  Words back = safe_store(spm_addr, static_cast<uint32_t>(words.size() * 4));
  if (back != words) {
    size_t i = 0;
    while (i < words.size() && back[i] == words[i]) ++i;
    std::ostringstream os;
    os << "input load verification failed at " << hex32(spm_addr) << " (first wrong word " << i
       << "): the load/store path is not delivering correct data, see h_baseline";
    throw HwError(os.str());
  }
}

Words Accel::safe_store(uint32_t spm_addr, uint32_t nbytes) {
  reset_pulse();
  Words out;
  store(spm_addr, nbytes, out, STORE_S2MM_FIRST);
  reset_pulse();
  return out;
}

unsigned Accel::drain_output(Json& log) {
  unsigned flushed = 0;
  for (unsigned it = 0; it < 64; ++it) {
    const uint32_t sentinel = 0x5A5A0000u + it;
    rx_fill(SCRATCH_RX_OFF, 1024, sentinel);
    dma_.s2mm_start(RX_PHYS + SCRATCH_RX_OFF, MAX_XFER_BYTES);
    DmaStatus st = dma_.s2mm_wait(5000);
    if (st.ok()) {
      ++flushed;
      log.push(std::string("output packet flushed: ") + st.describe());
      continue;
    }
    bool touched = p_.rx().rd(SCRATCH_RX_OFF) != sentinel;
    dma_.reset();
    ++c_.dma_resets;
    if (st.timed_out && !touched) break;  // nothing arrived: PL->PS FIFO is empty
    ++flushed;
    log.push(std::string(touched ? "partial output packet (no TLAST) flushed: " : "output flush error: ") +
             st.describe());
  }
  return flushed;
}

unsigned Accel::sync_input(Json& log) {
  Region& a = p_.accel();
  Rng rng(p_.now_ns() ^ 0xC0FFEEull);
  Words marker = random_words(rng, ROW_WORDS);
  marker[0] = 0x5EC0FFEEu;
  tx_write(SCRATCH_TX_OFF, marker);
  dma_.mm2s_start(TX_PHYS + SCRATCH_TX_OFF, ROW_BYTES);
  bool pushed = dma_.mm2s_wait(10000).ok();
  reset_pulse();
  Words prev;
  store(SCRATCH_SPM_ADDR, ROW_BYTES, prev, STORE_S2MM_FIRST);
  unsigned flushed = 0;
  for (unsigned it = 0; it < 32; ++it) {
    reset_pulse();
    a.wr(R_WSIZE, MAX_XFER_BYTES);  // consume up to one whole packet (stops at TLAST)
    a.wr(R_RS1, SCRATCH_SPM_ADDR);
    a.wr(R_INSTR, OP_MEMLD);
    p_.delay_us(2000);
    if (!pushed) pushed = dma_.mm2s_wait(10000).ok();
    reset_pulse();  // aborts the load if the FIFO was empty
    Words row;
    store(SCRATCH_SPM_ADDR, ROW_BYTES, row, STORE_S2MM_FIRST);
    if (row == marker) {
      reset_pulse();
      return flushed;
    }
    if (row == prev) {
      // Nothing was consumed: the FIFO is empty but the marker vanished (it was
      // absorbed by a packet without TLAST). Push a fresh marker.
      if (!pushed) throw HwError("MM2S of the input-sync marker never completed");
      marker = random_words(rng, ROW_WORDS);
      marker[0] = 0x5EC0FFEFu + it;
      tx_write(SCRATCH_TX_OFF, marker);
      dma_.mm2s_start(TX_PHYS + SCRATCH_TX_OFF, ROW_BYTES);
      pushed = dma_.mm2s_wait(10000).ok();
      log.push("input marker absorbed by a TLAST-less leftover; pushed a new marker");
    } else {
      ++flushed;
      log.push("input packet flushed, first words: " + hex_words(row, 4));
    }
    prev = row;
  }
  throw HwError("input stream did not resynchronise within 32 iterations");
}

Json Accel::clean_slate() {
  Json h = Json::object();
  Json lo = Json::array(), li = Json::array();
  dma_.reset();
  ++c_.dma_resets;
  reset_pulse();
  unsigned out_n = drain_output(lo);
  dma_.reset();
  ++c_.dma_resets;
  unsigned in_n = sync_input(li);
  reset_pulse();
  dma_.reset();
  ++c_.dma_resets;
  h.set("output_packets_flushed", out_n);
  h.set("input_packets_flushed", in_n);
  if (lo.size()) h.set("output_log", lo);
  if (li.size()) h.set("input_log", li);
  return h;
}

double Accel::axi_write_ns(unsigned n) {
  Region& a = p_.accel();
  uint32_t saved = a.rd(R_TEST);
  uint64_t t0 = p_.now_ns();
  for (unsigned i = 0; i < n; ++i) a.wr(R_TEST, i);
  (void)a.rd(R_TEST);  // the read cannot complete before the writes
  uint64_t t1 = p_.now_ns();
  a.wr(R_TEST, saved);
  return n ? static_cast<double>(t1 - t0) / n : 0.0;
}

Json Accel::counters_json() const {
  Json j = Json::object();
  j.set("gpio_resets", c_.resets);
  j.set("loads", c_.loads);
  j.set("stores", c_.stores);
  j.set("instructions", c_.instrs);
  j.set("dma_resets", c_.dma_resets);
  j.set("gpio_readback", gpio_readback());
  return j;
}

}  // namespace v1diag
