# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Offline stand-in for the board: the executor and an *ideal* accelerator, in Python.

It runs the very programs the suites build (``hdcjtag.program``), so the suites can be
checked without hardware. The accelerator follows the v2 contract on the v1 register map:

* operands are captured when the instruction is written; the instruction then keeps the core
  busy for about one scratchpad row per FCLK0 cycle; an instruction written while busy is
  rejected (flag), not run;
* illegal instructions are refused and flagged, nothing is written, nothing runs later:
  HVSIZE 0 or not a whole number of 64-B rows, unaligned or out-of-range addresses, two sources
  in the same bank, a footprint that leaves its bank, CLIP with N >= 2^CB, SEARCH with HVCLASS
  not a positive multiple of HVSIZE;
* results are those of hdcref with the configured counter layout; BUNDLE sets OVERFLOW when a
  counter wraps; SEARCH has no state between instructions;
* HVMEMLD consumes exactly WSIZE bytes; a packet with TLAST before WSIZE stops the load (error);
  extra beats of a longer packet are dropped up to its TLAST; HVMEMSTR emits RSIZE bytes with
  TLAST on the last beat; a GPIO reset empties the stream FIFOs (the v2 block design does);
* writes to read-only registers and accesses outside the register map get an error answer, which
  the executor turns into a data abort; 0x43C00000 (no slave) too.

Optional STATUS register (``status_offset``): bit 0 busy, 1 done, 2 error, 3 overflow,
4 rejected (sticky until a reset).

Fault injection: ``mode="garbage"`` writes random data where an instruction writes (also for
instructions that should be refused), ``mode="unwritten"`` makes instructions write nothing;
``mutate={i, j, ...}`` applies the fault only to the i-th, j-th... checked operation (compute
instruction or HVMEMSTR, counted from 0 over the whole life of the board). ``mode="regs"``
breaks what tests observe through registers instead: STATUS and LDM bursts read random values,
and invalid accesses get an error answer only for reads.
"""

from __future__ import annotations

import time
from typing import Dict, List, Optional, Set

import numpy as np
from hdcref import ops

from hdcjtag import program as P
from hdcjtag.board import BoardHang

ACC, DMA, GPIO = 0x40000000, 0x40400000, 0x41200000
NO_SLAVE = 0x43C00000
SLCR_RST = 0xF8000240
GT = 0xF8F00200
GICD = 0xF8F01000
BANK = 0x10000
ROW = 64
REGS = {"HVSIZE": 0x00, "HVTYPE": 0x04, "RS1": 0x08, "RS2": 0x0C, "RD": 0x10, "INSTR": 0x14,
        "HVCLASS": 0x18, "HDC_REQ": 0x1C, "RSIZE": 0x20, "WSIZE": 0x24, "INTERRUPT": 0x28,
        "SIMD": 0x2C, "SPM_NUM": 0x30, "TEST": 0x7C}
OPS = {0x01: "BIND", 0x02: "BUNDLE", 0x04: "CLIP", 0x08: "PERM", 0x10: "SIM", 0x20: "SEARCH",
       0x40: "MEMLD", 0x80: "MEMSTR"}


class Abort(Exception):
    def __init__(self, addr: int, write: bool) -> None:
        super().__init__("abort")
        self.addr, self.write = addr, write


class FakeBoard:
    def __init__(self, cfg, mode: str = "ref", mutate: Optional[Set[int]] = None,
                 status_offset: Optional[int] = None, seed: int = 1) -> None:
        self.cfg = cfg
        self.mode = mode
        self.mutate = set(mutate or ())
        self.status_offset = status_offset
        self.rng = np.random.default_rng(seed)
        self.timer_hz = 333333333.0
        self.fclk0_hz = float(cfg.fclk0.get("expected_hz") or 90909090)
        self.info = {"fpga0_clk_ctrl": "0x00100B00", "fclk0_hz": self.fclk0_hz,
                     "global_timer_hz": self.timer_hz, "bringup_s": 0.0}
        self.recoveries = 0
        self.bringups = 1
        self.cb = cfg.generics["COUNTER_BITS"]
        self.layout = cfg.layout
        self.now = 0.0                 # seconds
        self.checked = 0               # checked operations so far (mutation index)
        self.ddr = {}                  # type: Dict[int, np.ndarray]
        self.spm = np.zeros((4, BANK // 4), dtype=np.uint32)
        self.pl_reset()

    # -- state ----------------------------------------------------------------------------
    def pl_reset(self) -> None:
        self.regs = {off: 0 for off in REGS.values()}
        self.regs[REGS["SIMD"]] = 16
        self.regs[REGS["SPM_NUM"]] = 4
        self.flags = {"done": False, "error": False, "overflow": False, "rejected": False}
        self.busy_until = 0.0
        self.fifo_in = []              # beats (16 words, last) PS -> PL
        self.fifo_out = []             # beats PL -> PS
        self.load = None               # [spm address, bytes left, written]
        self.gpio = 1
        self.dma_reset()

    def dma_reset(self) -> None:
        self.mm2s = {"cr": 0, "sa": 0, "len": 0, "sr": 1}
        self.s2mm = {"cr": 0, "da": 0, "len": 0, "sr": 1, "want": 0, "got": 0, "pending": False}

    def accel_reset(self) -> None:
        """GPIO reset: engines and stream FIFOs (v2 block design). Like V9 (and the v2 design,
        where the register file is on the AXI reset), the registers keep their values."""
        self.fifo_in, self.fifo_out, self.load = [], [], None
        self.busy_until = 0.0
        for k in self.flags:
            self.flags[k] = False

    # -- DDR ------------------------------------------------------------------------------
    def _page(self, addr: int) -> np.ndarray:
        p = addr >> 12
        if p not in self.ddr:
            self.ddr[p] = np.zeros(1024, dtype=np.uint32)
        return self.ddr[p]

    def ddr_write(self, addr: int, words: np.ndarray) -> None:
        for i, w in enumerate(np.asarray(words, dtype=np.uint32)):
            a = addr + 4 * i
            self._page(a)[(a & 0xFFF) >> 2] = w

    def ddr_read(self, addr: int, n: int) -> np.ndarray:
        out = np.empty(n, dtype=np.uint32)
        for i in range(n):
            a = addr + 4 * i
            out[i] = self._page(a)[(a & 0xFFF) >> 2]
        return out

    # -- scratchpad -------------------------------------------------------------------------
    def spm_read(self, addr: int, nbytes: int) -> np.ndarray:
        bank, off = addr >> 16, addr & 0xFFFF
        return self.spm[bank, off // 4:(off + nbytes) // 4].copy()

    def spm_write(self, addr: int, words: np.ndarray) -> None:
        bank, off = addr >> 16, addr & 0xFFFF
        self.spm[bank, off // 4:off // 4 + len(words)] = words

    def _broken(self) -> bool:
        """``regs`` mode: register-level observations are broken."""
        return self.mode == "regs"

    def _fault(self) -> Optional[str]:
        i = self.checked
        self.checked += 1
        if self.mode in ("garbage", "unwritten") and (not self.mutate or i in self.mutate):
            return self.mode
        return None

    def _out(self, addr: int, words: np.ndarray, fault: Optional[str]) -> None:
        if fault == "unwritten":
            return
        if fault == "garbage":
            words = self.rng.integers(0, 2**32, len(words), dtype=np.uint64).astype(np.uint32)
        self.spm_write(addr, words)

    # -- the accelerator --------------------------------------------------------------------
    def _legal(self, addr: int, nbytes: int, align: int = ROW) -> bool:
        if addr < 0 or (addr >> 16) > 3 or addr % align:
            return False
        return (addr & 0xFFFF) + nbytes <= BANK

    def instr(self, code: int) -> None:
        op = OPS.get(code)
        if op is None:
            return
        if op in ("MEMLD", "MEMSTR"):
            return self.transfer(op)
        if self.now < self.busy_until:
            self.flags["rejected"] = True
            return
        R = self.regs
        h, rs1, rs2, rd = R[0x00], R[0x08], R[0x0C], R[0x10]
        hc = R[0x18]
        fault = self._fault()
        cb = self.cb
        ok = h > 0 and h % ROW == 0
        if ok:
            if op == "BIND":
                ok = self._legal(rs1, h) and self._legal(rs2, h) and self._legal(rd, h)
            elif op == "BUNDLE":
                ok = self._legal(rs1, h * cb) and self._legal(rs2, h) and self._legal(rd, h * cb)
            elif op == "CLIP":
                ok = self._legal(rs1, h * cb) and self._legal(rd, h) and rs2 < (1 << cb)
            elif op == "PERM":
                ok = self._legal(rs1, h) and self._legal(rd, h)
            elif op == "SIM":
                ok = self._legal(rs1, h) and self._legal(rs2, h) and self._legal(rd, 4)
            else:
                ok = (hc > 0 and hc % h == 0 and self._legal(rs1, h) and self._legal(rs2, hc)
                      and self._legal(rd, 4))
            if ok and op in ("BIND", "BUNDLE", "SIM", "SEARCH"):
                ok = (rs1 >> 16) != (rs2 >> 16)
        if not ok:
            self.flags["error"] = True
            if fault == "garbage" and self._legal(rd & ~0x3F, ROW):
                self._out(rd & ~0x3F, np.zeros(16, np.uint32), fault)
            return
        rows = h // ROW
        if op == "BIND":
            self._out(rd, ops.bind(self.spm_read(rs1, h), self.spm_read(rs2, h)), fault)
        elif op == "BUNDLE":
            acc, ovf = ops.bundle(self.spm_read(rs1, h * cb), self.spm_read(rs2, h), cb,
                                  self.layout)
            self.flags["overflow"] |= ovf
            self._out(rd, acc, fault)
            rows = h * cb // ROW
        elif op == "CLIP":
            self._out(rd, ops.clip(self.spm_read(rs1, h * cb), rs2, cb, self.layout), fault)
            rows = h * cb // ROW
        elif op == "PERM":
            self._out(rd, ops.permute(self.spm_read(rs1, h), rs2, 16), fault)
        elif op == "SIM":
            self._out(rd, np.array([_ham(self.spm_read(rs1, h), self.spm_read(rs2, h))],
                                   np.uint32), fault)
        else:
            q = self.spm_read(rs1, h)
            cls = self.spm_read(rs2, hc).reshape(hc // h, h // 4)
            dists = [_ham(q, c) for c in cls]
            self._out(rd, np.array([int(np.argmin(dists))], np.uint32), fault)
            rows = hc // ROW + h // ROW
        self.flags["done"] = True
        self.busy_until = self.now + (rows + 10) / self.fclk0_hz

    def transfer(self, op: str) -> None:
        R = self.regs
        if op == "MEMLD":
            n = R[0x24]
            if not (n > 0 and n % ROW == 0 and self._legal(R[0x08], n)):
                self.flags["error"] = True
                return
            self.load = [R[0x08], n]
            self.pump()
        else:
            n = R[0x20]
            if not (n > 0 and n % ROW == 0 and self._legal(R[0x08], n)):
                self.flags["error"] = True
                return
            fault = self._fault()
            data = self.spm_read(R[0x08], n)
            if fault == "garbage":
                data = self.rng.integers(0, 2**32, len(data), dtype=np.uint64).astype(np.uint32)
            beats = data.reshape(-1, 16)
            for i, b in enumerate(beats):
                self.fifo_out.append((b.copy(), i == len(beats) - 1))
            self.pump()

    def pump(self) -> None:
        """Move stream data: FIFO -> pending load, FIFO -> pending S2MM."""
        while self.load is not None and self.fifo_in:
            beat, last = self.fifo_in.pop(0)
            addr, left = self.load
            self.spm_write(addr, beat)
            addr, left = addr + ROW, left - ROW
            if left == 0:
                self.load = None
                if not last:                       # drop the rest of a longer packet
                    self.flags["error"] = True
                    while self.fifo_in:
                        b, l2 = self.fifo_in.pop(0)
                        if l2:
                            break
            elif last:                             # packet shorter than WSIZE
                self.flags["error"] = True
                self.load = None
            else:
                self.load = [addr, left]
        s = self.s2mm
        while s["pending"] and self.fifo_out:
            beat, last = self.fifo_out.pop(0)
            if s["got"] < s["want"]:
                self.ddr_write(s["da"] + s["got"], beat)
                s["got"] += ROW
            if last or s["got"] >= s["want"]:
                s["pending"] = False
                s["len"] = s["got"]
                s["sr"] = 0x1002 | (0x4011 if not last else 0)
                break

    # -- register access --------------------------------------------------------------------
    def read(self, addr: int) -> int:
        if ACC <= addr < ACC + 0x1000:
            off = addr - ACC
            if off == self.status_offset:
                if self._broken():
                    return int(self.rng.integers(0, 2**32))
                busy = self.now < self.busy_until
                v = (int(busy) | self.flags["done"] << 1 | self.flags["error"] << 2 |
                     self.flags["overflow"] << 3 | self.flags["rejected"] << 4)
                return v
            if off not in self.regs:
                if off < 0x80:
                    return 0                       # reserved offsets of the map read as 0
                raise Abort(addr, False)
            return 0 if off == 0x14 else self.regs[off]
        if DMA <= addr < DMA + 0x100:
            off = addr - DMA
            if off == 0x00:
                return self.mm2s["cr"]
            if off == 0x04:
                return self.mm2s["sr"]
            if off == 0x28:
                return self.mm2s["len"]
            if off == 0x30:
                return self.s2mm["cr"]
            if off == 0x34:
                return self.s2mm["sr"]
            if off == 0x58:
                return self.s2mm["len"]
            return 0
        if addr in (GPIO, GPIO + 8):
            return self.gpio if addr == GPIO else 0
        if addr in (GT, GT + 4):
            t = int(self.now * self.timer_hz)
            return t & 0xFFFFFFFF if addr == GT else t >> 32
        if 0x30000000 <= addr < 0x40000000:
            return int(self.ddr_read(addr, 1)[0])
        if addr >= 0xF8000000:
            return 0
        raise Abort(addr, False)

    def write(self, addr: int, val: int) -> None:
        val &= 0xFFFFFFFF
        if ACC <= addr < ACC + 0x1000:
            off = addr - ACC
            if off in (REGS["SIMD"], REGS["SPM_NUM"]) or off == self.status_offset or off >= 0x80:
                if self._broken():
                    return                         # broken build: no error answer to writes
                raise Abort(addr, True)
            if off not in self.regs:
                return                             # reserved offsets: writes ignored
            self.regs[off] = val
            if off == REGS["INSTR"]:
                self.instr(val)
            return
        if DMA <= addr < DMA + 0x100:
            off = addr - DMA
            m, s = self.mm2s, self.s2mm
            if off in (0x00, 0x30) and val & 4:
                self.dma_reset()
            elif off == 0x00:
                m["cr"] = val
                m["sr"] = 0x2 if val & 1 else 1
            elif off == 0x18:
                m["sa"] = val
            elif off == 0x28:
                n = val & 0xFFFF
                data = self.ddr_read(m["sa"], n // 4)
                beats = data.reshape(-1, 16) if n else []
                for i, b in enumerate(beats):
                    self.fifo_in.append((b.copy(), i == len(beats) - 1))
                m["len"], m["sr"] = n, 0x1002
                self.pump()
            elif off == 0x04:
                m["sr"] &= ~(val & 0x7000)
            elif off == 0x30:
                s["cr"] = val
                s["sr"] = 0x2 if val & 1 else 1
            elif off == 0x48:
                s["da"] = val
            elif off == 0x58:
                s.update(want=val & 0xFFFF, got=0, pending=True, sr=0)
                self.pump()
            elif off == 0x34:
                s["sr"] &= ~(val & 0x7000)
            return
        if addr == GPIO:
            if (self.gpio & 1) and not (val & 1):
                self.accel_reset()
            self.gpio = val & 1
            return
        if addr == GPIO + 8:
            return                                  # single-channel GPIO: no channel 2
        if addr == SLCR_RST:
            if val & 1:
                self.pl_reset()
            return
        if 0x30000000 <= addr < 0x40000000:
            self.ddr_write(addr, np.array([val], np.uint32))
            return
        if addr >= 0xF8000000:
            return
        raise Abort(addr, True)

    # -- the executor -------------------------------------------------------------------------
    def run(self, prog: P.Program, timeout_s: Optional[float] = None,
            abort_on_timeout: bool = False) -> P.RunResult:
        t_wall = time.monotonic()
        if not prog.words or prog.words[-1] != P.OP_END:
            prog.end()
        for addr, data in prog.uploads:
            self.ddr_write(addr, np.frombuffer(data, dtype="<u4"))
        res = []                      # type: List[int]
        status, exc = 0, None
        w = prog.words
        pc, nops, timeouts = 0, 0, 0
        t0 = self.now
        try:
            while pc < len(w):
                op, sub = w[pc] & 0xFF, (w[pc] >> 8) & 0xFF
                self.now += 0.2e-6
                if op == P.OP_END:
                    break
                if op == P.OP_WR:
                    self.write(w[pc + 1], w[pc + 2])
                    self.now += 0.32e-6
                    pc += 3
                elif op == P.OP_RD:
                    res.append(self.read(w[pc + 1]))
                    self.now += 0.3e-6
                    pc += 2
                elif op == P.OP_POLL:
                    addr, mask, value, tmo = w[pc + 1:pc + 5]
                    v = self.read(addr)
                    good = ((v & mask) != value) if sub else ((v & mask) == value)
                    if not good:
                        self.now += tmo * 1e-6
                        timeouts += 1
                    res.extend([v, 100, int(good)])
                    pc += 5
                elif op == P.OP_DELAY_US:
                    self.now += w[pc + 1] * 1e-6
                    pc += 2
                elif op == P.OP_DELAY_TICKS:
                    self.now += w[pc + 1] / self.timer_hz
                    pc += 2
                elif op == P.OP_TS:
                    t = int(self.now * self.timer_hz)
                    res.extend([t & 0xFFFFFFFF, t >> 32])
                    pc += 1
                elif op == P.OP_MARK:
                    res.append(w[pc + 1])
                    pc += 2
                elif op == P.OP_SEQ:
                    n = w[pc + 1]
                    out = []
                    for i in range(n):
                        kind, addr, val = w[pc + 2 + 3 * i:pc + 5 + 3 * i]
                        if kind == P.SEQ_WR:
                            self.write(addr, val)
                            self.now += 0.32e-6
                        elif kind == P.SEQ_RD:
                            out.append(self.read(addr))
                            self.now += 0.3e-6
                        else:
                            out.append(int(self.now * self.timer_hz) & 0xFFFFFFFF)
                    res.extend(out)
                    pc += 2 + 3 * n
                elif op == P.OP_RDBLK:
                    addr, n = w[pc + 1], w[pc + 2]
                    for i in range(n):
                        res.append(self.read(addr + 4 * i))
                        self.now += 0.3e-6
                    pc += 3
                elif op == P.OP_FILL:
                    dst, n, value, step = w[pc + 1:pc + 5]
                    self.ddr_write(dst, (value + np.arange(n, dtype=np.uint64) * step)
                                   .astype(np.uint64) & 0xFFFFFFFF)
                    pc += 5
                elif op == P.OP_COPY:
                    src, dst, n = w[pc + 1:pc + 4]
                    self.ddr_write(dst, self.ddr_read(src, n))
                    pc += 4
                elif op == P.OP_WRBLK:
                    addr, n = w[pc + 1], w[pc + 2]
                    for i in range(n):
                        self.write(addr + 4 * i, w[pc + 3 + i])
                    pc += 3 + n
                elif op == P.OP_LDM:
                    for i in range(sub):
                        v = self.read(w[pc + 1] + 4 * i)
                        res.append(int(self.rng.integers(0, 2**32)) if self._broken() else v)
                    pc += 2
                elif op == P.OP_STM:
                    for i in range(sub):
                        self.write(w[pc + 1] + 4 * i, w[pc + 2 + i])
                    pc += 2 + sub
                else:
                    raise ValueError("unknown opcode %d" % op)
                nops += 1
        except Abort as a:
            status = 4
            exc = a
        mb = [0] * P.MB_WORDS
        mb[P.MB["MAGIC_OUT"]] = P.MAGIC_OUT
        mb[P.MB["STATUS"]] = status
        mb[P.MB["RES_WORDS"]] = len(res)
        mb[P.MB["OPS_DONE"]] = nops
        mb[P.MB["POLL_TIMEOUTS"]] = timeouts
        mb[P.MB["VERSION"]] = P.EXEC_VERSION
        t_end = int(self.now * self.timer_hz)
        mb[P.MB["T_START_LO"]] = int(t0 * self.timer_hz) & 0xFFFFFFFF
        mb[P.MB["T_END_LO"]] = t_end & 0xFFFFFFFF
        mb[P.MB["T_END_HI"]] = t_end >> 32
        if exc is not None:
            mb[P.MB["EXC_TYPE"]] = 4
            mb[P.MB["EXC_DFSR"]] = 0x406 if exc.write else 0x8
            mb[P.MB["EXC_DFAR"]] = exc.addr
            mb[P.MB["FAIL_PC"]] = pc
        blobs = {}
        if status in (0, 4):
            for name, (addr, nbytes) in prog.downloads.items():
                blobs[name] = self.ddr_read(addr, nbytes // 4).astype("<u4").tobytes()
        return P.RunResult(mb, np.array(res, dtype=np.uint32), blobs, self.timer_hz,
                           time.monotonic() - t_wall)


def _ham(a: np.ndarray, b: np.ndarray) -> int:
    return int(np.unpackbits(np.bitwise_xor(a, b).view(np.uint8)).sum())
