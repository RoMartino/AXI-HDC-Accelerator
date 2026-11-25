// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
#include "hdc/sim/sim_dma.hpp"

#include <algorithm>

namespace hdc::sim {

using hw::DmaChannel;
using namespace hw::axidma;  // NOLINT(google-build-using-namespace): register names

// ---- LoopbackStream ----

void LoopbackStream::push(Span<const std::uint32_t> words, bool last) {
  if (!open_packet_) packets_.emplace_back();
  packets_.back().insert(packets_.back().end(), words.begin(), words.end());
  open_packet_ = !last;
}

std::size_t LoopbackStream::pull(Span<std::uint32_t> out, bool& last) {
  last = false;
  if (packets_.empty() ||
      (packets_.size() == 1 && open_packet_ && read_pos_ == packets_.front().size()))
    return 0;
  std::vector<std::uint32_t>& p = packets_.front();
  const std::size_t n = std::min(out.size(), p.size() - read_pos_);
  std::copy_n(p.begin() + static_cast<std::ptrdiff_t>(read_pos_), n, out.begin());
  read_pos_ += n;
  const bool complete = !(packets_.size() == 1 && open_packet_);
  if (read_pos_ == p.size() && complete) {
    last = true;
    packets_.pop_front();
    read_pos_ = 0;
  }
  return n;
}

// ---- SimDma ----

SimDma::SimDma(hw::FakeBus& regs, hw::HostMemory& tx, hw::HostMemory& rx, StreamPort& stream)
    : regs_(regs), tx_(tx), rx_(rx), stream_(stream) {
  for (DmaChannel ch : {DmaChannel::Mm2s, DmaChannel::S2mm}) {
    const bool mm2s = ch == DmaChannel::Mm2s;
    const std::uint32_t cr = mm2s ? kMm2sDmacr : kS2mmDmacr;
    const std::uint32_t sr = mm2s ? kMm2sDmasr : kS2mmDmasr;
    const std::uint32_t len = mm2s ? kMm2sLength : kS2mmLength;
    regs_.on_write(cr, [this, ch](std::uint32_t, std::uint32_t v) { write_cr(ch, v); });
    regs_.on_read(cr, [this, ch](std::uint32_t, std::uint32_t) { return state(ch).cr; });
    regs_.on_write(sr,
                   [this, ch](std::uint32_t, std::uint32_t v) { state(ch).sr &= ~(v & kSrIrqs); });
    regs_.on_read(sr, [this, ch](std::uint32_t, std::uint32_t) { return read_sr(ch); });
    regs_.on_write(len, [this, ch](std::uint32_t, std::uint32_t v) { start(ch, v); });
    regs_.on_read(len,
                  [this, ch](std::uint32_t, std::uint32_t) { return state(ch).length_readback; });
  }
}

void SimDma::reset_all() {
  for (Channel& c : channels_) {
    const DmaFaults keep = c.faults;
    const std::size_t transfers = c.transfers;
    c = Channel();
    c.faults = keep;
    c.transfers = transfers;
  }
}

void SimDma::write_cr(DmaChannel ch, std::uint32_t value) {
  if ((value & kCrReset) != 0) {  // MM2S or S2MM reset: the whole engine
    reset_all();
    return;
  }
  Channel& c = state(ch);
  c.cr = value;
  if ((value & kCrRunStop) != 0) {
    if ((c.sr & kSrHalted) != 0) c.sr &= ~(kSrHalted | kSrIdle);  // running, no transfer yet
  } else {
    c.sr |= kSrHalted;
  }
}

void SimDma::fail(Channel& c, std::uint32_t bits) {
  c.sr = (c.sr | bits | kSrErrIrq | kSrHalted) & ~kSrIdle;
  c.busy = false;
}

void SimDma::finish(Channel& c, bool ok_ioc) {
  c.sr |= kSrIdle;
  if (ok_ioc && !c.faults.omit_ioc) c.sr |= kSrIoc;
  c.busy = false;
}

void SimDma::start(DmaChannel ch, std::uint32_t bytes) {
  Channel& c = state(ch);
  if ((c.sr & kSrHalted) != 0) return;  // ignored while halted, as the hardware
  const bool mm2s = ch == DmaChannel::Mm2s;
  c.busy = true;
  c.sr &= ~kSrIdle;
  c.bytes = bytes;
  c.addr = regs_.peek(mm2s ? kMm2sSa : kS2mmDa);
  c.polls_left = c.faults.complete_after_polls;
  c.received.clear();
  c.packet_done = false;
  ++c.transfers;
  if (c.faults.error_bits != 0) {
    fail(c, c.faults.error_bits);
    return;
  }
  if (mm2s) {
    hw::HostMemory& m = tx_;
    if (bytes % 4 != 0) {
      fail(c, kSrIntErr);
      return;
    }
    if (c.addr < m.phys_addr() || c.addr - m.phys_addr() + bytes > m.size()) {
      fail(c, kSrDecErr);
      return;
    }
    std::vector<std::uint32_t> words(bytes / 4);
    m.read_words(static_cast<std::size_t>(c.addr - m.phys_addr()), words);  // range checked above
    stream_.push(words, true);
  }
}

std::uint32_t SimDma::read_sr(DmaChannel ch) {
  Channel& c = state(ch);
  if (!c.busy || c.faults.never_complete) return c.sr;
  if (ch == DmaChannel::S2mm && !c.packet_done) {
    const std::size_t capacity = c.bytes / 4;
    if (c.received.size() < capacity) {
      std::vector<std::uint32_t> buf(capacity - c.received.size());
      bool last = false;
      const std::size_t n = stream_.pull(buf, last);
      c.received.insert(c.received.end(), buf.begin(),
                        buf.begin() + static_cast<std::ptrdiff_t>(n));
      c.packet_done = last;
    }
    if (!c.packet_done && c.received.size() == capacity && capacity > 0) {
      bool last = false;
      std::uint32_t extra = 0;
      if (stream_.pull(Span<std::uint32_t>(&extra, 1), last) > 0) {
        fail(c, kSrIntErr);  // packet longer than the buffer
        return c.sr;
      }
    }
    if (!c.packet_done) return c.sr;
  }
  if (c.polls_left > 0) {
    --c.polls_left;
    return c.sr;
  }
  if (ch == DmaChannel::S2mm) {
    hw::HostMemory& m = rx_;
    const std::size_t bytes = c.received.size() * 4;
    if (c.addr < m.phys_addr() || c.addr - m.phys_addr() + bytes > m.size()) {
      fail(c, kSrDecErr);
      return c.sr;
    }
    m.write_words(static_cast<std::size_t>(c.addr - m.phys_addr()),
                  c.received);  // range checked above
    c.length_readback =
        c.faults.s2mm_bytes ? *c.faults.s2mm_bytes : static_cast<std::uint32_t>(bytes);
  }
  finish(c, true);
  return c.sr;
}

}  // namespace hdc::sim
