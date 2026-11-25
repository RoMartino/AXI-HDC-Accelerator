// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
#include "sim.hpp"

#include <string.h>

#include <deque>
#include <sstream>
#include <vector>

#include "hwdefs.hpp"
#include "ref.hpp"

namespace v1diag {

using namespace v9;

namespace {

struct Beat {
  uint32_t w[16];
  bool last;
};

struct Chan {
  uint32_t cr, sr, addr, len, done;
  bool active;
  uint64_t next;
  Chan() : cr(0x00010000u), sr(DMASR_HALTED), addr(0), len(0), done(0), active(false), next(0) {}
};

struct RowWrite {
  uint64_t at;
  int latched_spm;
  uint32_t off;        // byte offset in the SPM (row aligned)
  uint32_t words[16];
  uint16_t mask;       // word enables
};

struct Deferred {
  uint32_t op, rd, rs1, rs2, hvsize, hvclass;
};

class Model {
 public:
  Model(SimMode mode, const SimKnobs& k) : mode_(mode), k_(k), cycle_(0), pulse_(0), gpio_(1), mm2s_count_(0) {
    for (int s = 0; s < 4; ++s) spm_[s].assign(SPM_BYTES / 4, 0u);
    tx_.assign(BUF_WINDOW / 4, 0u);
    rx_.assign(BUF_WINDOW / 4, 0u);
    memset(regs_, 0, sizeof(regs_));
    reset_accel();
  }

  // ------------------------------------------------------------- bus side
  uint32_t accel_rd(uint32_t off) {
    advance(k_.axi_read_cycles);
    if (off == R_SIMD) return SIMD;
    if (off == R_SPM_NUM) return SPM_NUM;
    if (off == R_INSTR) return 0;
    return regs_[off / 4];
  }
  void accel_wr(uint32_t off, uint32_t v) {
    advance(k_.axi_write_cycles);
    if (off == R_SIMD || off == R_SPM_NUM) return;
    if (off == R_INSTR) {
      pulse_ = v & 0xFFu;
      replicate_ = pulse_;
      return;
    }
    regs_[off / 4] = v;
  }
  uint32_t gpio_rd(uint32_t off) {
    advance(k_.axi_read_cycles);
    return off == GPIO_DATA ? gpio_ : 0u;
  }
  void gpio_wr(uint32_t off, uint32_t v) {
    advance(k_.axi_write_cycles);
    if (off != GPIO_DATA) return;
    gpio_ = v & 1u;
    if (!gpio_) reset_accel();
  }
  uint32_t dma_rd(uint32_t off) {
    advance(k_.axi_read_cycles);
    switch (off) {
      case MM2S_DMACR: return mm2s_.cr;
      case MM2S_DMASR: return mm2s_.sr;
      case MM2S_SA: return mm2s_.addr;
      case MM2S_LENGTH: return mm2s_.len;
      case S2MM_DMACR: return s2mm_.cr;
      case S2MM_DMASR: return s2mm_.sr;
      case S2MM_DA: return s2mm_.addr;
      case S2MM_LENGTH: return s2mm_.len;
      default: return 0;
    }
  }
  void dma_wr(uint32_t off, uint32_t v) {
    advance(k_.axi_write_cycles);
    Chan* c = (off < 0x30) ? &mm2s_ : &s2mm_;
    switch (off) {
      case MM2S_DMACR:
      case S2MM_DMACR:
        if (v & DMACR_RESET) {
          mm2s_ = Chan();
          s2mm_ = Chan();
          return;
        }
        c->cr = v;
        if (v & DMACR_RS)
          c->sr &= ~DMASR_HALTED;
        else
          c->sr |= DMASR_HALTED;
        return;
      case MM2S_DMASR:
      case S2MM_DMASR:
        c->sr &= ~(v & DMASR_IRQ_MASK);
        return;
      case MM2S_SA:
      case S2MM_DA:
        c->addr = v;
        return;
      case MM2S_LENGTH:
      case S2MM_LENGTH:
        if (!(c->cr & DMACR_RS) || (c->sr & DMASR_HALTED)) return;
        c->len = v & 0xFFFFu;
        c->done = 0;
        c->active = true;
        c->sr &= ~DMASR_IDLE;
        c->next = cycle_;
        return;
      default:
        return;
    }
  }
  uint32_t slcr_rd(uint32_t off) {
    advance(k_.axi_read_cycles);
    bool ideal = mode_ == SIM_IDEAL;
    switch (off) {
      case SLCR_ARM_PLL_CTRL: return 40u << 12;
      case SLCR_DDR_PLL_CTRL: return 32u << 12;
      case SLCR_IO_PLL_CTRL: return (ideal ? 33u : 30u) << 12;
      case SLCR_PLL_STATUS: return 0x3Fu;
      case SLCR_ARM_CLK_CTRL: return 0x1F000200u;
      case SLCR_FPGA0_CLK_CTRL: return ideal ? 0x00100A00u : 0x00100B00u;
      default: return 0x00101800u;
    }
  }
  std::vector<uint32_t>& tx() { return tx_; }
  std::vector<uint32_t>& rx() { return rx_; }

  void delay_us(uint32_t us) { advance(static_cast<uint64_t>(us) * 90909u / 1000u + 1); }
  uint64_t now_ns() const { return cycle_ * 11u; }  // 90.909 MHz

 private:
  static int decode_spm(uint32_t addr) {
    uint32_t s = addr >> 16;
    return s < 4 ? static_cast<int>(s) : -1;
  }

  void reset_accel() {
    w_writing_ = false;
    w_addr_ = w_size_ = w_counter_ = 0;
    w_sel_ = -1;
    w_start_ = false;
    r_reading_ = false;
    r_addr_ = r_size_ = r_counter_ = 0;
    r_sel_ = -1;
    r_valid_ = false;
    r_start_ = false;
    r_prev_sel_ = -1;
    memset(ram_out_, 0, sizeof(ram_out_));
    busy_until_ = 0;
    pend_.clear();
    deferred_.clear();
    best_sim_ = 8192;
    best_idx_ = 0;
    class_base_ = 0;
  }

  // ---------------------------------------------------------- time base
  void advance(uint64_t n) {
    for (uint64_t i = 0; i < n; ++i) {
      if (quiescent()) {
        cycle_ += n - i;
        return;
      }
      step();
    }
  }

  bool ram_matches(int s, uint32_t addr) const {
    return memcmp(ram_out_[s], &spm_[s][(addr & 0xFFC0u) / 4], 64) == 0;
  }

  bool quiescent() const {
    if (pulse_ || w_start_ || r_start_ || !pend_.empty() || !deferred_.empty()) return false;
    if (mm2s_.active && fin_.size() < k_.fifo_beats) return false;
    if (s2mm_.active && !fout_.empty()) return false;
    if (w_writing_ && (!fin_.empty() || w_counter_ >= w_size_)) return false;
    if (r_reading_) {
      if (!r_valid_ || r_counter_ >= r_size_ || fout_.size() < k_.fifo_beats) return false;
      if (mode_ == SIM_RTL && !(r_prev_sel_ == r_sel_ && r_sel_ >= 0 && ram_matches(r_sel_, r_addr_))) return false;
    }
    return true;
  }

  void step() {
    if (pulse_) {
      uint32_t op = pulse_;
      pulse_ = 0;
      if (gpio_) on_instruction(op);
    }
    if (gpio_) {
      if (mode_ == SIM_RTL) {
        write_engine_rtl();
        read_engine_rtl();
      } else {
        write_engine_ideal();
        read_engine_ideal();
      }
      apply_pending();
      if (mode_ == SIM_IDEAL && !deferred_.empty() && cycle_ >= busy_until_) {
        Deferred d = deferred_.front();
        deferred_.pop_front();
        execute(d);
      }
    }
    mm2s_step();
    s2mm_step();
    ++cycle_;
  }

  // ------------------------------------------------------------ DMA IP
  void mm2s_step() {
    Chan& c = mm2s_;
    if (!c.active || cycle_ < c.next || fin_.size() >= k_.fifo_beats) return;
    Beat b;
    memset(&b, 0, sizeof(b));
    uint32_t base = (c.addr - TX_PHYS) / 4 + c.done / 4;
    uint32_t nb = c.len - c.done < 64 ? c.len - c.done : 64;
    for (uint32_t j = 0; j < nb / 4; ++j) b.w[j] = base + j < tx_.size() ? tx_[base + j] : 0;
    c.done += nb;
    b.last = c.done >= c.len;
    bool drop = k_.fault_drop_mm2s_every && !b.last && (++mm2s_count_ % k_.fault_drop_mm2s_every) == 0;
    if (!drop) fin_.push_back(b);
    c.next = cycle_ + k_.mm2s_period;
    if (b.last) {
      c.active = false;
      c.sr |= DMASR_IOC | DMASR_IDLE;
    }
  }
  void s2mm_step() {
    Chan& c = s2mm_;
    if (!c.active || cycle_ < c.next || fout_.empty()) return;
    Beat b = fout_.front();
    fout_.pop_front();
    uint32_t base = (c.addr - RX_PHYS) / 4 + c.done / 4;
    for (uint32_t j = 0; j < 16 && c.done + 4 * j < c.len; ++j)
      if (base + j < rx_.size()) rx_[base + j] = k_.fault_zero_s2mm ? 0u : b.w[j];
    c.done += 64;
    c.next = cycle_ + k_.s2mm_period;
    if (b.last) {
      c.active = false;
      c.len = c.done < c.len ? c.done : c.len;
      c.sr |= DMASR_IOC | DMASR_IDLE;
    } else if (c.done >= c.len) {
      c.active = false;
      c.sr |= DMASR_INTERR | DMASR_ERRIRQ | DMASR_HALTED;
    }
  }

  // --------------------------------------------- SPM interface DMA engines
  void spm_write_row(int s, uint32_t addr, const uint32_t* w) {
    memcpy(&spm_[s][(addr & 0xFFC0u) / 4], w, 64);
  }

  void write_engine_rtl() {
    bool writing_int = w_writing_;
    if (w_counter_ >= w_size_ && w_writing_)
      writing_int = false;
    else if (w_start_ && !w_writing_)
      writing_int = true;
    bool tvalid = !fin_.empty();
    bool head_last = tvalid ? fin_.front().last : false;
    if (writing_int && w_sel_ >= 0 && tvalid) {  // s_axis handshake
      spm_write_row(w_sel_, w_addr_, fin_.front().w);
      fin_.pop_front();
    }
    if (w_counter_ >= w_size_ && w_writing_) {
      w_writing_ = false;
      w_addr_ = w_size_ = w_counter_ = 0;
    } else if (w_start_ && !w_writing_) {
      w_writing_ = true;  // DMA_w_counter is NOT cleared here (RTL)
      w_addr_ = ws_addr_;
      w_size_ = ws_size_;
      w_sel_ = ws_sel_;
    } else if (writing_int && tvalid) {
      uint32_t old = w_counter_;
      w_counter_ += 64;
      w_addr_ = (w_addr_ + 64) & 0xFFFFu;
      if (head_last) {
        w_writing_ = false;  // counter and address keep their values
        w_size_ = (old + 64) & 0xFFFFu;
      }
    }
    w_start_ = false;
  }

  void write_engine_ideal() {
    if (w_start_) {
      w_start_ = false;
      w_writing_ = true;
      w_addr_ = ws_addr_;
      w_size_ = ws_size_;
      w_sel_ = ws_sel_;
      w_counter_ = 0;
      return;
    }
    if (!w_writing_) return;
    if (w_counter_ >= w_size_) {
      w_writing_ = false;
      return;
    }
    if (fin_.empty() || w_sel_ < 0) return;
    bool last = fin_.front().last;
    spm_write_row(w_sel_, w_addr_, fin_.front().w);
    fin_.pop_front();
    w_counter_ += 64;
    w_addr_ = (w_addr_ + 64) & 0xFFFFu;
    if (last) w_writing_ = false;
  }

  void read_engine_rtl() {
    bool reading_int = r_reading_;
    if (r_counter_ >= r_size_ && r_reading_)
      reading_int = false;
    else if (r_start_ && !r_reading_)
      reading_int = true;
    bool tvalid = r_sel_ >= 0 && r_prev_sel_ == r_sel_ && reading_int && r_valid_ && r_counter_ < r_size_;
    bool tlast = reading_int && r_valid_ && (r_counter_ + 64 >= r_size_);
    bool hs = tvalid && fout_.size() < k_.fifo_beats;
    if (hs) {
      Beat b;
      memcpy(b.w, ram_out_[r_sel_], 64);
      b.last = tlast;
      fout_.push_back(b);
    }
    int read_sel_now = (reading_int && r_sel_ >= 0) ? r_sel_ : -1;
    uint32_t addr_comb = r_addr_;
    if (r_counter_ >= r_size_ && r_reading_) {
      r_reading_ = false;
      r_counter_ = 0;
      r_addr_ = 0;
      r_valid_ = false;
    } else if (r_start_ && !r_reading_) {
      r_reading_ = true;
      r_addr_ = rs_addr_;
      r_size_ = rs_size_;
      r_sel_ = rs_sel_;
      r_valid_ = false;
    } else if (reading_int) {
      if (r_reading_ && !r_valid_) {
        r_valid_ = true;
        r_addr_ = (r_addr_ + 64) & 0xFFFFu;
      }
      if (hs && r_counter_ < r_size_) {
        r_counter_ += 64;
        r_addr_ = (r_addr_ + 64) & 0xFFFFu;
      }
    }
    for (int s = 0; s < 4; ++s) {
      uint32_t a = (s == read_sel_now) ? addr_comb : 0u;  // unused SPMs read address 0
      memcpy(ram_out_[s], &spm_[s][(a & 0xFFC0u) / 4], 64);
    }
    r_prev_sel_ = read_sel_now;
    r_start_ = false;
  }

  void read_engine_ideal() {
    if (r_start_) {
      r_start_ = false;
      r_reading_ = true;
      r_addr_ = rs_addr_;
      r_size_ = rs_size_;
      r_sel_ = rs_sel_;
      r_counter_ = 0;
      return;
    }
    if (!r_reading_) return;
    if (r_counter_ >= r_size_) {
      r_reading_ = false;
      return;
    }
    if (fout_.size() >= k_.fifo_beats || r_sel_ < 0) return;
    Beat b;
    memcpy(b.w, &spm_[r_sel_][(r_addr_ & 0xFFC0u) / 4], 64);
    b.last = r_counter_ + 64 >= r_size_;
    fout_.push_back(b);
    r_counter_ += 64;
    r_addr_ = (r_addr_ + 64) & 0xFFFFu;
  }

  // ------------------------------------------------------- instructions
  void on_instruction(uint32_t op) {
    if (op & OP_MEMLD) {
      w_start_ = true;
      ws_addr_ = regs_[R_RS1 / 4] & 0xFFFFu;
      ws_size_ = regs_[R_WSIZE / 4] & 0xFFFFu;
      ws_sel_ = decode_spm(regs_[R_RS1 / 4]);
    }
    if (op & OP_MEMSTR) {
      r_start_ = true;
      rs_addr_ = regs_[R_RS1 / 4] & 0xFFFFu;
      rs_size_ = regs_[R_RSIZE / 4] & 0xFFFFu;
      rs_sel_ = decode_spm(regs_[R_RS1 / 4]);
    }
    uint32_t compute = op & (OP_BIND | OP_BUNDLE | OP_CLIP | OP_PERM | OP_SIM | OP_SEARCH);
    if (!compute) return;
    // pipeline_ctrl priority: BUNDLE, BIND, SIM, CLIP, PERM, SEARCH
    static const uint32_t prio[] = {OP_BUNDLE, OP_BIND, OP_SIM, OP_CLIP, OP_PERM, OP_SEARCH};
    uint32_t sel = 0;
    for (int i = 0; i < 6 && !sel; ++i)
      if (compute & prio[i]) sel = prio[i];
    Deferred d;
    d.op = sel;
    d.rd = regs_[R_RD / 4];
    d.rs1 = regs_[R_RS1 / 4];
    d.rs2 = regs_[R_RS2 / 4];
    d.hvsize = regs_[R_HVSIZE / 4] & 0xFFFFu;
    d.hvclass = regs_[R_HVCLASS / 4];
    if (cycle_ < busy_until_) {
      if (mode_ == SIM_RTL) return;  // FSM not in hdc_init: instruction dropped
      deferred_.push_back(d);
      return;
    }
    execute(d);
  }

  bool exception(const Deferred& d) const {
    if (d.hvsize == 0 || (d.hvsize & 3u)) return true;
    int s1 = decode_spm(d.rs1), s2 = decode_spm(d.rs2), sd = decode_spm(d.rd);
    if (s1 < 0 || s2 < 0 || sd < 0) return true;
    if (s1 == s2 && d.op != OP_PERM) return true;
    if ((d.rs1 & 0xFFFFu) + d.hvsize - 1 > 0xFFFFu) return true;
    if ((d.rs2 & 0xFFFFu) + d.hvsize - 1 > 0xFFFFu) return true;
    if ((d.rd & 0xFFFFu) + d.hvsize - 1 > 0xFFFFu) return true;
    return false;
  }

  Words read_words(int s, uint32_t off, uint32_t nwords) const {
    Words w(nwords);
    for (uint32_t i = 0; i < nwords; ++i) w[i] = spm_[s][((off & 0xFFFFu) / 4 + i) & 0x3FFFu];
    return w;
  }

  void schedule_rows(const Deferred& d, const Words& data, uint64_t start) {
    uint32_t off = d.rd & 0xFFFFu;
    for (size_t r = 0; r * 16 < data.size(); ++r) {
      RowWrite w;
      w.at = start + r;
      w.latched_spm = decode_spm(d.rd);
      w.off = (off + static_cast<uint32_t>(64 * r)) & 0xFFFFu;
      w.mask = 0;
      for (unsigned j = 0; j < 16; ++j) {
        size_t i = r * 16 + j;
        w.words[j] = i < data.size() ? data[i] : 0u;
        if (i < data.size()) w.mask |= static_cast<uint16_t>(1u << j);
      }
      pend_.push_back(w);
    }
  }

  void schedule_word(const Deferred& d, uint32_t value, uint64_t at) {
    RowWrite w;
    memset(&w, 0, sizeof(w));
    w.at = at;
    w.latched_spm = decode_spm(d.rd);
    w.off = d.rd & 0xFFC0u;
    unsigned k = (d.rd & 0x3Fu) / 4;
    w.mask = static_cast<uint16_t>(1u << k);
    // RTL: the result is driven on lane 0 only, but the write enable follows
    // the word offset of RD, so an unaligned RD stores 0. Ideal: the value.
    w.words[k] = (mode_ == SIM_RTL && k != 0) ? 0u : value;
    pend_.push_back(w);
  }

  void execute(const Deferred& d) {
    if (exception(d)) return;
    int s1 = decode_spm(d.rs1), s2 = decode_spm(d.rs2);
    uint32_t hv_words = d.hvsize / 4;
    uint32_t rows = (d.hvsize + 63) / 64;
    uint64_t start = cycle_ + 4;
    uint64_t dur = rows + 8;
    if (d.op == OP_BIND) {
      schedule_rows(d, xor_words(read_words(s1, d.rs1, hv_words), read_words(s2, d.rs2, hv_words)), start);
    } else if (d.op == OP_SIM) {
      dur = rows + 10;
      schedule_word(d, hamming(read_words(s1, d.rs1, hv_words), read_words(s2, d.rs2, hv_words)), cycle_ + dur - 1);
    } else if (d.op == OP_SEARCH) {
      uint32_t n = d.hvsize ? d.hvclass / d.hvsize : 0;
      Words q = read_words(s1, d.rs1, hv_words);
      if (mode_ == SIM_IDEAL) {
        best_sim_ = 8192;
        best_idx_ = 0;
        class_base_ = 0;
      }
      for (uint32_t c = 0; c < n; ++c) {
        uint32_t dist = hamming(q, read_words(s2, d.rs2 + c * d.hvsize, hv_words));
        if (best_sim_ > dist) {
          best_sim_ = dist;
          best_idx_ = class_base_ + c;
        }
      }
      class_base_ += n;
      dur = static_cast<uint64_t>(n) * rows + 12;
      schedule_word(d, best_idx_, cycle_ + dur - 1);
    } else if (d.op == OP_BUNDLE) {
      Words counters = read_words(s1, d.rs1, hv_words * 16);
      Words hv = read_words(s2, d.rs2, hv_words);
      Words res = bundle_ref(counters, hv, mode_ == SIM_RTL);
      dur = hv_words + 8;  // one counter row (64 B) per cycle
      schedule_rows(d, res, start);
    } else if (d.op == OP_CLIP) {
      Words counters = read_words(s1, d.rs1, hv_words * 16);
      dur = hv_words + 8;
      Words res = clip_ref(counters, d.rs2, hv_words);
      schedule_rows(d, res, cycle_ + dur - rows);
    } else {
      return;  // PERM is not modelled
    }
    busy_until_ = cycle_ + dur;
  }

  void apply_pending() {
    while (!pend_.empty() && pend_.front().at <= cycle_) {
      RowWrite w = pend_.front();
      pend_.pop_front();
      // RTL: hdc_sci_we follows hdc_rd_to_sc, re-sampled from the live RD
      // register every cycle in hdc_exec. Ideal: the SPM latched at issue.
      int s = (mode_ == SIM_RTL) ? decode_spm(regs_[R_RD / 4]) : w.latched_spm;
      if (s < 0) continue;
      for (unsigned j = 0; j < 16; ++j)
        if (w.mask & (1u << j)) spm_[s][((w.off & 0xFFC0u) / 4 + j) & 0x3FFFu] = w.words[j];
    }
  }

  SimMode mode_;
  SimKnobs k_;
  uint64_t cycle_;
  uint32_t pulse_, replicate_;
  uint32_t gpio_;
  uint32_t regs_[32];
  std::vector<uint32_t> spm_[4];
  std::vector<uint32_t> tx_, rx_;
  std::deque<Beat> fin_, fout_;
  Chan mm2s_, s2mm_;
  // write engine
  bool w_writing_, w_start_;
  uint32_t w_addr_, w_size_, w_counter_, ws_addr_, ws_size_;
  int w_sel_, ws_sel_;
  // read engine
  bool r_reading_, r_valid_, r_start_;
  uint32_t r_addr_, r_size_, r_counter_, rs_addr_, rs_size_;
  int r_sel_, rs_sel_, r_prev_sel_;
  uint32_t ram_out_[4][16];
  // compute
  uint64_t busy_until_;
  std::deque<RowWrite> pend_;
  std::deque<Deferred> deferred_;
  uint32_t best_sim_, best_idx_, class_base_;
  unsigned long mm2s_count_;
};

class SimRegion : public Region {
 public:
  enum Kind { ACCEL, DMA, GPIO, SLCR, TX, RX };
  SimRegion(Model& m, Kind k, const char* name, uint32_t size) : m_(m), k_(k), name_(name), size_(size) {}
  uint32_t rd(uint32_t off) {
    check(off);
    switch (k_) {
      case ACCEL: return m_.accel_rd(off);
      case DMA: return m_.dma_rd(off);
      case GPIO: return m_.gpio_rd(off);
      case SLCR:
        if (!slcr_offset_allowed(off)) throw HwError("SLCR read outside the clock allow-list");
        return m_.slcr_rd(off);
      case TX: return m_.tx()[off / 4];
      case RX: return m_.rx()[off / 4];
    }
    return 0;
  }
  void wr(uint32_t off, uint32_t v) {
    check(off);
    switch (k_) {
      case ACCEL: m_.accel_wr(off, v); return;
      case DMA: m_.dma_wr(off, v); return;
      case GPIO: m_.gpio_wr(off, v); return;
      case SLCR: throw HwError("write refused on read-only region slcr");
      case TX: m_.tx()[off / 4] = v; return;
      case RX: m_.rx()[off / 4] = v; return;
    }
  }
  uint32_t size() const { return size_; }
  const char* name() const { return name_; }

 private:
  void check(uint32_t off) const {
    if ((off & 3u) || off >= size_) {
      std::ostringstream os;
      os << "bad offset 0x" << std::hex << off << " in sim region " << name_;
      throw HwError(os.str());
    }
  }
  Model& m_;
  Kind k_;
  const char* name_;
  uint32_t size_;
};

class SimPlatform : public Platform {
 public:
  SimPlatform(SimMode mode, const SimKnobs& k)
      : mode_(mode),
        m_(mode, k),
        accel_(m_, SimRegion::ACCEL, "accel", REG_WINDOW),
        dma_(m_, SimRegion::DMA, "dma", REG_WINDOW),
        gpio_(m_, SimRegion::GPIO, "gpio", REG_WINDOW),
        slcr_(m_, SimRegion::SLCR, "slcr", REG_WINDOW),
        tx_(m_, SimRegion::TX, "tx", BUF_WINDOW),
        rx_(m_, SimRegion::RX, "rx", BUF_WINDOW) {}
  Region& accel() { return accel_; }
  Region& dma() { return dma_; }
  Region& gpio() { return gpio_; }
  Region& slcr() { return slcr_; }
  Region& tx() { return tx_; }
  Region& rx() { return rx_; }
  void delay_us(uint32_t us) { m_.delay_us(us); }
  uint64_t now_ns() { return m_.now_ns(); }
  std::string backend() const { return mode_ == SIM_RTL ? "sim-rtl" : "sim-ideal"; }
  uint64_t os_cpu_hz() { return 666666666ull; }

 private:
  SimMode mode_;
  Model m_;
  SimRegion accel_, dma_, gpio_, slcr_, tx_, rx_;
};

}  // namespace

Platform* open_sim_platform(SimMode mode, const SimKnobs& knobs) { return new SimPlatform(mode, knobs); }
Platform* open_sim_platform(SimMode mode) { return new SimPlatform(mode, SimKnobs()); }

}  // namespace v1diag
