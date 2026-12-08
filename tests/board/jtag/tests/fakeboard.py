# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Offline stand-in for the board: the executor and an *ideal* accelerator, in Python.

It runs the very programs the suites build (``hdcjtag.program``), so the suites can be
checked without hardware. Two accelerators:

:class:`FakeBoard` follows the v2 contract on the **v1 register map** (used to prove that the
audit verdicts written on V9 can turn green):

* operands are captured when the instruction is written; the instruction then keeps the core
  busy for about one scratchpad row per FCLK0 cycle; an instruction written while busy is
  rejected (flag), not run;
* illegal instructions are refused and flagged, nothing is written, nothing runs later:
  HVSIZE 0 or not a whole number of rows, unaligned or out-of-range addresses, two sources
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

:class:`FakeBoardV2` is the **v2 accelerator** of ``rtl/regmap.yaml`` as the register map
documents it, with the generics of the configuration (SIMD, COUNTER_BITS, ADDR_WIDTH, SPM_NUM):
STATUS with W1C flags and the ordering guarantee, EXC_CODE/EXC_INFO from :mod:`hdcref.isa`
(first exception kept, cleared with ``error``), INSTR reading the last accepted opcode,
ILLEGAL_INSTRUCTION, ``rejected`` while busy or while the core is in reset, CONTROL (soft reset,
interrupt enables, perf_clear), PERF_* growing by the cycle formula, SEARCH_DIST/SEARCH_IDX,
MEMLD that waits for data with TLAST_MISMATCH (beats after WSIZE stay in the stream), MEMSTR
that waits for room in the output FIFO, SLVERR for writes to read-only/reserved words and for
accesses at 0x80 and above, the interrupt line (seen in the GIC set-pending register of SPI
63), the GPIO reset of the v2 block design (core and both FIFOs; flags and registers kept), and
the PS XADC interface (a constant temperature).

Fault injection: ``mode="garbage"`` writes random data where an instruction writes (also for
instructions that should be refused), ``mode="unwritten"`` makes instructions write nothing;
``mutate={i, j, ...}`` applies the fault only to the i-th, j-th... checked operation (compute
instruction or HVMEMSTR, counted from 0 over the whole life of the board). ``mode="regs"``
breaks what tests observe through registers instead: STATUS and LDM bursts read random values,
and invalid accesses get an error answer only for reads. :class:`FakeBoardV2` adds faults of
the v2 contract: ``exc`` (wrong EXC_CODE/EXC_INFO), ``nodone`` (done never set), ``noslverr``
(writes that must fail answer OKAY), ``noirq`` (the interrupt line stays low), ``late`` (a
rejected instruction runs when the core becomes free, N5), ``perf`` (one cycle too many),
``hang`` (the instruction never ends), ``sticky`` (W1C does not clear the flags), ``softreset``
(the soft reset does nothing), ``tlast`` (no TLAST_MISMATCH), ``noreject`` (a write while busy
is dropped without ``rejected``), ``searchreg`` (SEARCH_DIST/SEARCH_IDX wrong), ``ident``
(identification registers wrong), ``rw`` (read/write registers lose bit 0), and faults of the
platform: ``clock`` (FCLK0 5 % off), ``bus`` (no data abort from an address without a slave, no
hang with the PL held in reset).
"""

from __future__ import annotations

import time
from typing import Dict, List, Optional, Set

import numpy as np
from hdcref import isa, ops
from hdcref import regmap as RM

from hdcjtag import program as P

ACC, DMA, GPIO = 0x40000000, 0x40400000, 0x41200000
NO_SLAVE = 0x43C00000
SLCR_RST = 0xF8000240
GT = 0xF8F00200
GICD = 0xF8F01000
XADCIF = 0xF8007100
REGS = {"HVSIZE": 0x00, "HVTYPE": 0x04, "RS1": 0x08, "RS2": 0x0C, "RD": 0x10, "INSTR": 0x14,
        "HVCLASS": 0x18, "HDC_REQ": 0x1C, "RSIZE": 0x20, "WSIZE": 0x24, "INTERRUPT": 0x28,
        "SIMD": 0x2C, "SPM_NUM": 0x30, "TEST": 0x7C}
OPS = {0x01: "BIND", 0x02: "BUNDLE", 0x04: "CLIP", 0x08: "PERM", 0x10: "SIM", 0x20: "SEARCH",
       0x40: "MEMLD", 0x80: "MEMSTR"}
TEMP_CODE = int((45.0 + 273.15) * 4096 / 503.975) << 4      # 45 C on the XADC
PAGE_WORDS = 1 << 18                                        # 1 MiB DDR pages


class Hang(Exception):
    """An AXI transaction that never completes: the real board needs a recovery."""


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
        if mode == "clock":                    # the PL clock is not the one configured
            self.fclk0_hz *= 1.05
        self.info = {"fpga0_clk_ctrl": "0x00100B00", "fclk0_hz": self.fclk0_hz,
                     "global_timer_hz": self.timer_hz, "bringup_s": 0.0}
        self.recoveries = 0
        self.bringups = 1
        g = cfg.generics
        self.cb = g["COUNTER_BITS"]
        self.simd = g["SIMD"]
        self.row = 4 * self.simd
        self.aw = g["ADDR_WIDTH"]
        self.bank = 1 << self.aw
        self.nbanks = g["SPM_NUM"]
        self.fifo_beats = g.get("FIFO_BEATS", 1024)
        self.layout = cfg.layout
        self.now = 0.0                 # seconds
        self.checked = 0               # checked operations so far (mutation index)
        self.ddr = {}                  # type: Dict[int, np.ndarray]
        self.spm = np.zeros((self.nbanks, self.bank // 4), dtype=np.uint32)
        self.gic_enabled = set()       # type: Set[int]
        self.xadc = {"cfg": 0, "cmd": [], "data": []}
        self.pl_reset()

    # -- state ----------------------------------------------------------------------------
    def pl_reset(self) -> None:
        self.regs = {off: 0 for off in REGS.values()}
        self.regs[REGS["SIMD"]] = self.simd
        self.regs[REGS["SPM_NUM"]] = self.nbanks
        self.flags = {"done": False, "error": False, "overflow": False, "rejected": False}
        self.busy_until = 0.0
        self.fifo_in = []              # beats (SIMD words, last) PS -> PL
        self.fifo_out = []             # beats PL -> PS
        self.load = None               # [spm address, bytes left]
        self.gpio = 1
        self.dma_reset()

    def dma_reset(self) -> None:
        self.mm2s = {"cr": 0, "sa": 0, "len": 0, "sr": 1, "pending": []}
        self.s2mm = {"cr": 0, "da": 0, "len": 0, "sr": 1, "want": 0, "got": 0, "pending": False}

    def accel_reset(self) -> None:
        """GPIO reset: engines and stream FIFOs (v2 block design). Like V9 (and the v2 design,
        where the register file is on the AXI reset), the registers keep their values."""
        self.fifo_in, self.fifo_out, self.load = [], [], None
        self.busy_until = 0.0
        for k in self.flags:
            self.flags[k] = False

    # -- DDR ------------------------------------------------------------------------------
    def _page(self, p: int) -> np.ndarray:
        if p not in self.ddr:
            self.ddr[p] = np.zeros(PAGE_WORDS, dtype=np.uint32)
        return self.ddr[p]

    def ddr_write(self, addr: int, words) -> None:
        words = np.asarray(words, dtype=np.uint32).ravel()
        w = addr >> 2
        i = 0
        while i < words.size:
            p, off = divmod(w + i, PAGE_WORDS)
            n = min(words.size - i, PAGE_WORDS - off)
            self._page(p)[off:off + n] = words[i:i + n]
            i += n

    def ddr_read(self, addr: int, n: int) -> np.ndarray:
        out = np.empty(n, dtype=np.uint32)
        w = addr >> 2
        i = 0
        while i < n:
            p, off = divmod(w + i, PAGE_WORDS)
            k = min(n - i, PAGE_WORDS - off)
            out[i:i + k] = self._page(p)[off:off + k]
            i += k
        return out

    # -- scratchpad -------------------------------------------------------------------------
    def spm_read(self, addr: int, nbytes: int) -> np.ndarray:
        bank, off = addr >> self.aw, addr & (self.bank - 1)
        return self.spm[bank, off // 4:(off + nbytes) // 4].copy()

    def spm_write(self, addr: int, words: np.ndarray) -> None:
        bank, off = addr >> self.aw, addr & (self.bank - 1)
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

    def _fault_on(self, mode: str) -> bool:
        """A fault of ``mode`` applies to the current checked operation (``self.checked - 1``)."""
        return self.mode == mode and (not self.mutate or (self.checked - 1) in self.mutate)

    def _out(self, addr: int, words: np.ndarray, fault: Optional[str]) -> None:
        if fault == "unwritten":
            return
        if fault == "garbage":
            words = self.rng.integers(0, 2**32, len(words), dtype=np.uint64).astype(np.uint32)
        self.spm_write(addr, words)

    # -- the accelerator (v1 map) ---------------------------------------------------------
    def _legal(self, addr: int, nbytes: int, align: Optional[int] = None) -> bool:
        align = self.row if align is None else align
        if addr < 0 or (addr >> self.aw) >= self.nbanks or addr % align:
            return False
        return (addr & (self.bank - 1)) + nbytes <= self.bank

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
        ROW = self.row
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
                ok = (rs1 >> self.aw) != (rs2 >> self.aw)
        if not ok:
            self.flags["error"] = True
            if fault == "garbage" and self._legal(rd & ~(ROW - 1), ROW):
                self._out(rd & ~(ROW - 1), np.zeros(self.simd, np.uint32), fault)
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
            self._out(rd, ops.permute(self.spm_read(rs1, h), rs2, self.simd), fault)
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
            if not (n > 0 and n % self.row == 0 and self._legal(R[0x08], n)):
                self.flags["error"] = True
                return
            self.load = [R[0x08], n]
            self.pump()
        else:
            n = R[0x20]
            if not (n > 0 and n % self.row == 0 and self._legal(R[0x08], n)):
                self.flags["error"] = True
                return
            fault = self._fault()
            data = self.spm_read(R[0x08], n)
            if fault == "garbage":
                data = self.rng.integers(0, 2**32, len(data), dtype=np.uint64).astype(np.uint32)
            beats = data.reshape(-1, self.simd)
            for i, b in enumerate(beats):
                self.fifo_out.append((b.copy(), i == len(beats) - 1))
            self.pump()

    def _mm2s_feed(self) -> None:
        """DMA MM2S -> input FIFO, as long as the FIFO has room."""
        m = self.mm2s
        while m["pending"] and len(self.fifo_in) < self.fifo_beats:
            self.fifo_in.append(m["pending"].pop(0))
        if not m["pending"] and m["sr"] == 0:
            m["sr"] = 0x1002

    def pump(self) -> None:
        """Move stream data: FIFO -> pending load, FIFO -> pending S2MM."""
        self._mm2s_feed()
        while self.load is not None and self.fifo_in:
            beat, last = self.fifo_in.pop(0)
            addr, left = self.load
            self.spm_write(addr, beat)
            addr, left = addr + self.row, left - self.row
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
            self._mm2s_feed()
        self._s2mm_drain()

    def _s2mm_drain(self) -> None:
        s = self.s2mm
        while s["pending"] and self.fifo_out:
            beat, last = self.fifo_out.pop(0)
            if s["got"] < s["want"]:
                self.ddr_write(s["da"] + s["got"], beat)
                s["got"] += self.row
            if last or s["got"] >= s["want"]:
                s["pending"] = False
                s["len"] = s["got"]
                s["sr"] = 0x1002 | (0x4011 if not last else 0)
                break

    # -- register access --------------------------------------------------------------------
    def acc_read(self, addr: int) -> int:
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

    def acc_write(self, addr: int, val: int) -> None:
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

    def dma_lines(self) -> int:
        """ICDISPR word 1 bits of the DMA interrupts: SPI 61 (MM2S), 62 (S2MM)."""
        v = 0
        if self.mm2s["sr"] & 0x1000 and self.mm2s["cr"] & 0x1000:
            v |= 1 << (61 - 32)
        if self.s2mm["sr"] & 0x1000 and self.s2mm["cr"] & 0x1000:
            v |= 1 << (62 - 32)
        return v

    def gic_read(self, addr: int) -> int:
        off = addr - GICD
        if off == 0x204:
            return self.dma_lines()
        return 0

    def gic_write(self, addr: int, val: int) -> None:
        off = addr - GICD
        if 0x100 <= off < 0x180:
            for b in range(32):
                if val >> b & 1:
                    self.gic_enabled.add(32 * ((off - 0x100) // 4) + b)
        elif 0x180 <= off < 0x200:
            for b in range(32):
                if val >> b & 1:
                    self.gic_enabled.discard(32 * ((off - 0x180) // 4) + b)

    def xadc_read(self, addr: int) -> int:
        off = addr - XADCIF
        if off == 0x14:                            # data FIFO
            return self.xadc["data"].pop(0) if self.xadc["data"] else 0
        if off == 0x0C:                            # status: FIFO levels
            return (len(self.xadc["data"]) & 0xF) << 12
        return self.xadc.get(off, 0) if isinstance(self.xadc.get(off), int) else 0

    def xadc_write(self, addr: int, val: int) -> None:
        off = addr - XADCIF
        if off == 0x10:                            # command FIFO: one data word per command
            cmd, reg = (val >> 26) & 0xF, (val >> 16) & 0x3FF
            self.xadc["data"].append(self.xadc.get("last", 0))
            self.xadc["last"] = TEMP_CODE if (cmd == 1 and reg in (0x00, 0x20, 0x24)) else \
                (0x5550 if cmd == 1 else 0)
        elif off == 0x18 and val & 0x10:
            self.xadc["data"], self.xadc["last"] = [], 0

    def read(self, addr: int) -> int:
        if ACC <= addr < ACC + 0x1000:
            if getattr(self, "pl_held", False) and self.mode != "bus":
                raise Hang("accelerator read with the PL held in reset")
            return self.acc_read(addr)
        if addr == NO_SLAVE and self.mode == "bus":
            return 0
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
        if GICD <= addr < GICD + 0x1000:
            return self.gic_read(addr)
        if XADCIF <= addr < XADCIF + 0x20:
            return self.xadc_read(addr)
        if addr >= 0xF8000000:
            return 0
        raise Abort(addr, False)

    def write(self, addr: int, val: int) -> None:
        val &= 0xFFFFFFFF
        if ACC <= addr < ACC + 0x1000:
            return self.acc_write(addr, val)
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
                n = val & ((1 << self.cfg.dma.get("length_bits", 16)) - 1)
                data = self.ddr_read(m["sa"], n // 4)
                beats = data.reshape(-1, self.simd) if n else []
                m["pending"] = [(b.copy(), i == len(beats) - 1) for i, b in enumerate(beats)]
                m["len"], m["sr"] = n, 0
                self.pump()
            elif off == 0x04:
                m["sr"] &= ~(val & 0x7000)
            elif off == 0x30:
                s["cr"] = val
                s["sr"] = 0x2 if val & 1 else 1
            elif off == 0x48:
                s["da"] = val
            elif off == 0x58:
                s.update(want=val & ((1 << self.cfg.dma.get("length_bits", 16)) - 1), got=0,
                         pending=True, sr=0)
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
            self.pl_held = bool(val & 1)
            return
        if 0x30000000 <= addr < 0x40000000:
            self.ddr_write(addr, np.array([val], np.uint32))
            return
        if GICD <= addr < GICD + 0x1000:
            return self.gic_write(addr, val)
        if XADCIF <= addr < XADCIF + 0x20:
            return self.xadc_write(addr, val)
        if addr >= 0xF8000000:
            return
        raise Abort(addr, True)

    def tick(self) -> None:
        """Time passed (hook for the v2 model: instructions that end, streams that move)."""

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
                self.tick()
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
                    start = self.now
                    limit = start + tmo * 1e-6
                    while True:
                        self.tick()
                        v = self.read(addr)
                        good = ((v & mask) != value) if sub else ((v & mask) == value)
                        if good or self.now > limit:
                            break
                        ne = self.next_event()      # the state changes only then
                        self.now = limit + 1e-9 if ne is None or ne > limit else \
                            max(self.now + 0.3e-6, ne)
                    if not good:
                        timeouts += 1
                    el = int((self.now - start) * self.timer_hz)
                    res.extend([v, min(el, 0xFFFFFFFF), int(good)])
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
                        self.tick()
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
                elif op == getattr(P, "OP_WRN", -1):
                    self.write_narrow(w[pc + 1], w[pc + 2], sub)
                    self.now += 0.32e-6
                    pc += 3
                else:
                    raise ValueError("unknown opcode %d" % op)
                nops += 1
        except Abort as a:
            status = 4
            exc = a
        except Hang as h:
            from hdcjtag.board import BoardHang
            self.recoveries += 1
            self.pl_held = False
            self.pl_reset()
            self.spm[:] = 0
            raise BoardHang(str(h), {"recovery_s": 0.0, "recovered": True})
        mb = [0] * P.MB_WORDS
        mb[P.MB["MAGIC_OUT"]] = P.MAGIC_OUT
        mb[P.MB["STATUS"]] = status
        mb[P.MB["RES_WORDS"]] = len(res)
        mb[P.MB["OPS_DONE"]] = nops
        mb[P.MB["POLL_TIMEOUTS"]] = timeouts
        mb[P.MB["VERSION"]] = P.EXEC_VERSION
        t_end = int(self.now * self.timer_hz)
        mb[P.MB["T_START_LO"]] = int(t0 * self.timer_hz) & 0xFFFFFFFF
        mb[P.MB["T_START_HI"]] = int(t0 * self.timer_hz) >> 32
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

    def next_event(self) -> Optional[float]:
        """Time of the next change of state an idle poll can wait for (None: nothing)."""
        return self.busy_until if self.busy_until > self.now else None

    def write_narrow(self, addr: int, val: int, size: int) -> None:
        """A byte or half-word store (WSTRB not 1111)."""
        self.write(addr & ~3, val)

    # board methods the suites use directly
    def mrd(self, addr: int) -> int:
        return self.read(addr)

    def host_sleep(self, seconds: float) -> None:
        """The suites sleep on the host through this (no real wait offline)."""
        self.now += seconds


class FakeBoardV2(FakeBoard):
    """The v2 accelerator (``rtl/regmap.yaml``) with the generics of the configuration."""

    def __init__(self, cfg, mode: str = "ref", mutate: Optional[Set[int]] = None,
                 seed: int = 1) -> None:
        g = cfg.generics
        self.perf_on = bool(g.get("PERF_COUNTERS", True))
        self.isa_cfg = isa.Config(simd=g["SIMD"], spm_num=g["SPM_NUM"], cb=g["COUNTER_BITS"],
                                  aw=g["ADDR_WIDTH"])
        self.perf = {k: 0 for k in ("BIND", "BUNDLE", "CLIP", "PERM", "SIM", "SEARCH")}
        super().__init__(cfg, mode=mode, mutate=mutate, status_offset=RM.STATUS, seed=seed)

    # -- state ------------------------------------------------------------------------------
    def pl_reset(self) -> None:
        self.r = {name: 0 for name in ("HVSIZE", "RS1", "RS2", "RD", "HVCLASS", "RSIZE",
                                       "WSIZE", "TEST", "INSTR")}
        self.control = 0
        self.flags = {"done": False, "error": False, "overflow": False, "rejected": False}
        self.exc_code = self.exc_info = 0
        self.search = (0, 0)
        self.perf = {k: 0 for k in self.perf}
        self.running = None            # compute: (op, end time, cycles, effects)
        self.deferred = None           # fault "late": a rejected instruction waiting
        self.busy_until = 0.0
        self.fifo_in, self.fifo_out = [], []
        self.load = None               # MEMLD: [address, bytes left]
        self.store_q = None            # MEMSTR: list of beats still to push
        self.gpio = 1
        self.dma_reset()

    def accel_reset(self) -> None:
        """GPIO bit low (v2 block design, STREAM_RESET=gpio): the core and both AXI-Stream
        FIFOs; the register file (operands, flags, EXC_*, PERF_*) stays."""
        self.running, self.load, self.store_q, self.deferred = None, None, None, None
        self.busy_until = 0.0
        self.fifo_in, self.fifo_out = [], []

    def soft_reset(self) -> None:
        if self._fault_mode("softreset"):
            return
        self.running, self.load, self.store_q, self.deferred = None, None, None, None
        self.busy_until = 0.0
        for k in self.flags:
            self.flags[k] = False
        self.exc_code = self.exc_info = 0
        self.search = (0, 0)
        self.r["INSTR"] = 0

    def _fault_mode(self, mode: str) -> bool:
        return self.mode == mode and (not self.mutate or self.checked - 1 in self.mutate)

    # -- time -------------------------------------------------------------------------------
    @property
    def busy(self) -> bool:
        return self.running is not None or self.load is not None or self.store_q is not None

    def next_event(self) -> Optional[float]:
        if self.running is not None:
            return self.running[1]
        return None

    def tick(self) -> None:
        if self.running is not None and self.now >= self.running[1]:
            op, _, cycles, effects, nodone = self.running
            self.running = None
            for fn in effects:
                fn()
            if self.perf_on:
                self.perf[op] = (self.perf[op] + cycles) & 0xFFFFFFFF
            if not nodone:
                self.flags["done"] = True
            if self.deferred is not None:
                code, regs = self.deferred
                self.deferred = None
                self.r.update(regs)
                self.issue(code)
        if self.load is not None or self.store_q is not None or self.mm2s["pending"]:
            self.pump()

    # -- issue ------------------------------------------------------------------------------
    def _raise(self, code: int, exc) -> None:
        if not self.flags["error"]:
            self.flags["error"] = True
            c, info = int(exc.code), isa.exc_info(code, exc)
            if self._fault_mode("exc"):
                c, info = c ^ 1, info ^ 0x100
            self.exc_code, self.exc_info = c, info
        else:
            self.flags["error"] = True

    def issue(self, code: int) -> None:
        if self.busy or self.gpio == 0:
            if self.mode == "late" and self.busy and self.deferred is None:
                self.deferred = (code, dict(self.r))
                return
            if self.mode != "noreject":
                self.flags["rejected"] = True
            return
        regs = dict(self.r)
        exc = isa.check(code, regs, self.isa_cfg)
        opcode = isa.decode_opcode(code)
        if exc is not None and exc.code == RM.ExcCode.ILLEGAL_INSTRUCTION:
            self._raise(code, exc)
            return
        self.r["INSTR"] = code
        op = OPS[code]
        fault = self._fault() if op != "MEMLD" else None
        if exc is not None:
            self._raise(code, exc)
            if fault == "garbage" and op not in ("MEMLD", "MEMSTR"):
                rd = regs["RD"] & ~(self.row - 1)
                if self._legal(rd, self.row):
                    self._out(rd, np.zeros(self.simd, np.uint32), fault)
            if op in self.perf and self.perf_on:
                self.perf[op] = (self.perf[op] + 1) & 0xFFFFFFFF
            return
        if op == "MEMLD":
            self.load = [regs["RS1"], regs["WSIZE"]]
            self.pump()
            return
        if op == "MEMSTR":
            data = self.spm_read(regs["RS1"], regs["RSIZE"])
            if fault == "garbage":
                data = self.rng.integers(0, 2**32, len(data), dtype=np.uint64).astype(np.uint32)
            beats = data.reshape(-1, self.simd)
            self.store_q = [(b.copy(), i == len(beats) - 1) for i, b in enumerate(beats)]
            self.pump()
            return
        self._compute(op, regs, fault)
        del opcode

    def _compute(self, op: str, regs: Dict[str, int], fault: Optional[str]) -> None:
        h, rs1, rs2, rd, hc = regs["HVSIZE"], regs["RS1"], regs["RS2"], regs["RD"], regs["HVCLASS"]
        cb, rows = self.cb, regs["HVSIZE"] // self.row
        effects = []
        if op == "BIND":
            res = ops.bind(self.spm_read(rs1, h), self.spm_read(rs2, h))
            cycles = rows + 5
        elif op == "BUNDLE":
            res, ovf = ops.bundle(self.spm_read(rs1, h * cb), self.spm_read(rs2, h), cb, "v2")
            if ovf:
                effects.append(lambda: self.flags.__setitem__("overflow", True))
            cycles = rows * cb + 5
        elif op == "CLIP":
            res = ops.clip(self.spm_read(rs1, h * cb), rs2, cb, "v2")
            cycles = rows * cb + 5
        elif op == "PERM":
            res = ops.permute(self.spm_read(rs1, h), rs2 % rows, self.simd)
            cycles = rows + 4 + (33 if rs2 >= rows else 0)
        elif op == "SIM":
            res = np.array([_ham(self.spm_read(rs1, h), self.spm_read(rs2, h))], np.uint32)
            cycles = rows + 7
        else:
            q = self.spm_read(rs1, h)
            cls = self.spm_read(rs2, hc * h).reshape(hc, h // 4)
            dists = [_ham(q, c) for c in cls]
            idx = int(np.argmin(dists))
            res = np.array([idx], np.uint32)
            sr = (dists[idx], idx) if not self._fault_mode("searchreg") else (dists[idx] + 1, idx)
            effects.append(lambda: setattr(self, "search", sr))
            cycles = rows * hc + 8
        self._out(rd, res, fault)          # sources were read at issue (operands captured)
        if self._fault_mode("perf"):
            cycles += 1
        end = self.now + cycles / self.fclk0_hz
        if self._fault_mode("hang"):
            end = float("inf")
        self.running = (op, end, cycles, effects, self._fault_mode("nodone"))

    # -- streams ----------------------------------------------------------------------------
    def pump(self) -> None:
        while True:
            before = (len(self.fifo_in), len(self.fifo_out), len(self.mm2s["pending"]),
                      self.load is None, self.store_q is None)
            self._pump_once()
            after = (len(self.fifo_in), len(self.fifo_out), len(self.mm2s["pending"]),
                     self.load is None, self.store_q is None)
            if after == before:
                break

    def _pump_once(self) -> None:
        self._mm2s_feed()
        while self.load is not None and self.fifo_in:
            beat, last = self.fifo_in.pop(0)
            addr, left = self.load
            self.spm_write(addr, beat)
            left -= self.row
            if left == 0 or last:
                self.load = None
                if left != 0 or not last:
                    if not self._fault_mode("tlast"):
                        self._raise(int(RM.Opcode.MEMLD),
                                    isa.Exception_(RM.ExcCode.TLAST_MISMATCH,
                                                   RM.ExcOperand.WSIZE))
                else:
                    self.flags["done"] = True
            else:
                self.load = [addr + self.row, left]
            self._mm2s_feed()
        while self.store_q is not None and len(self.fifo_out) < self.fifo_beats:
            self.fifo_out.append(self.store_q.pop(0))
            if not self.store_q:
                self.store_q = None
                self.flags["done"] = True
        self._s2mm_drain()

    # -- registers --------------------------------------------------------------------------
    def irq_line(self) -> bool:
        if self.mode == "noirq":
            return False
        return bool((self.flags["done"] and self.control & 2) or
                    (self.flags["error"] and self.control & 4))

    def status_word(self) -> int:
        f = self.flags
        return (int(self.busy) | f["done"] << 1 | f["error"] << 2 | f["overflow"] << 3 |
                f["rejected"] << 4)

    def acc_read(self, addr: int) -> int:
        off = addr - ACC
        self.tick()
        if off >= 0x80:
            if self.mode in ("noslverr", "regs"):
                return 0
            raise Abort(addr, False)
        reg = RM.BY_OFFSET[off]
        if reg.reserved:
            return 0
        n = reg.name
        if self.mode == "ident" and n in ("ID", "VERSION", "CONFIG", "SIMD", "SPM_NUM"):
            return 0x12345678
        if n in self.r:
            return self.r[n]
        if n == "STATUS":
            if self._broken():
                return int(self.rng.integers(0, 2**32))
            return self.status_word()
        if n == "CONTROL":
            return self.control & (0x2 if self.mode == "rw" else 0x6)
        if n == "SIMD":
            return self.simd
        if n == "SPM_NUM":
            return self.nbanks
        if n.startswith("PERF_"):
            return self.perf[n[5:]] if self.perf_on else 0
        if n == "ID":
            return RM.ID_MAGIC_VALUE
        if n == "VERSION":
            return (RM.VERSION_MAJOR_VALUE << 16) | (RM.VERSION_MINOR_VALUE << 8) | \
                RM.VERSION_PATCH_VALUE
        if n == "CONFIG":
            return RM.pack_config(self.simd, self.nbanks, self.cb, self.aw, self.perf_on)
        if n == "EXC_CODE":
            return self.exc_code
        if n == "EXC_INFO":
            return self.exc_info
        if n == "SEARCH_DIST":
            return self.search[0]
        if n == "SEARCH_IDX":
            return self.search[1]
        raise AssertionError(n)

    def acc_write(self, addr: int, val: int, full: bool = True) -> None:
        off = addr - ACC
        self.tick()
        reg = RM.BY_OFFSET.get(off) if off < 0x80 else None
        writable = reg is not None and not reg.reserved and \
            (reg.rw_mask | reg.w1c_mask | reg.w1p_mask | reg.cmd_mask)
        if not writable or not full:
            if self.mode in ("noslverr", "regs"):
                return
            raise Abort(addr, True)
        n = reg.name
        if n in self.r and n != "INSTR":
            self.r[n] = val & ~1 if self.mode == "rw" else val
        elif n == "INSTR":
            self.issue(val)
        elif n == "STATUS":
            if self.mode != "sticky":
                for bit, k in ((1, "done"), (2, "error"), (3, "overflow"), (4, "rejected")):
                    if val >> bit & 1:
                        self.flags[k] = False
                        if k == "error":
                            self.exc_code = self.exc_info = 0
        elif n == "CONTROL":
            self.control = val & 0x6
            if val & 8:
                self.perf = {k: 0 for k in self.perf}
            if val & 1:
                self.soft_reset()

    def write_narrow(self, addr: int, val: int, size: int) -> None:
        if ACC <= addr < ACC + 0x1000:
            return self.acc_write(addr & ~3, val, full=False)
        self.write(addr & ~3, val)

    def gic_read(self, addr: int) -> int:
        off = addr - GICD
        if 0x200 <= off < 0x280:                    # ICDISPR: level lines are pending
            word = (off - 0x200) // 4
            v = 0
            if word == 1:
                v = self.dma_lines()
                if self.irq_line():
                    v |= 1 << 31                    # SPI 63 = IRQ_F2P[2]
            return v
        return 0


def _ham(a: np.ndarray, b: np.ndarray) -> int:
    return int(np.unpackbits(np.bitwise_xor(a, b).view(np.uint8)).sum())
