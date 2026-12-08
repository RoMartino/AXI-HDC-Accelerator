# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Register-level driver of the v1 accelerator (V9 bitstream) that emits executor programs.

Nothing runs here: every method appends ops to a :class:`~hdcjtag.program.Program`. The
offsets, opcodes and generics come from the configuration, so the same code works for any
build with the v1 register map.

"Safe" usage of v1 (what the board regression relies on; audit section A explains why each
rule exists):

* a GPIO reset (``rst_ni``) before and after every transfer and before every instruction:
  clears the HVMEMLD write counter/SPM select (A.4), the search state (A.2) and the bundle
  bit phase (A.6);
* HVMEMLD issued before the MM2S transfer starts (FIFO empty in the start cycle, A.4);
* the S2MM channel armed before HVMEMSTR, and stores no larger than the FIFO (A.5);
* a settle delay after each instruction, longer than the instruction (no done/busy, A.1);
  no register is written while an instruction runs;
* no SEARCH right after SEARCH/BUNDLE/CLIP and no instruction first after a PL reset: a
  64-B HVMEMSTR goes in between (N1, AS2, found on the board).

These rules live in :class:`ProtocolV1Safe`, chosen by the ``protocol`` entry of the
configuration; the driver class is chosen by ``driver`` (this module exports ``Driver``). A v2
driver module will bring its own register map and protocol (completion from STATUS, no reset).
"""

from __future__ import annotations

from typing import Dict, Optional, Tuple

import numpy as np

from . import program as P
from .config import Config

# AXI DMA (PG021) in direct register mode
MM2S_DMACR, MM2S_DMASR, MM2S_SA, MM2S_LENGTH = 0x00, 0x04, 0x18, 0x28
S2MM_DMACR, S2MM_DMASR, S2MM_DA, S2MM_LENGTH = 0x30, 0x34, 0x48, 0x58
DMACR_RS, DMACR_RESET = 0x1, 0x4
DMASR_HALTED, DMASR_IDLE = 0x1, 0x2
DMASR_ERR = 0x70           # DMAIntErr | DMASlvErr | DMADecErr
DMASR_DONE_MASK = DMASR_IDLE | DMASR_ERR

SLCR_LOCK, SLCR_UNLOCK, FPGA_RST_CTRL = 0xF8000004, 0xF8000008, 0xF8000240


def dmasr_text(v: int) -> str:
    names = [(0x1, "Halted"), (0x2, "Idle"), (0x8, "SGIncld"), (0x10, "DMAIntErr"),
             (0x20, "DMASlvErr"), (0x40, "DMADecErr"), (0x1000, "IOC"), (0x4000, "Err_Irq")]
    return "|".join(n for b, n in names if v & b) or "0"


class Xfer:
    """Handles of one DMA transfer: the poll on DMASR and the length register read back."""

    def __init__(self, poll: P.Handle, length: Optional[P.Handle] = None,
                 name: Optional[str] = None) -> None:
        self.poll, self.length, self.name = poll, length, name

    def ok(self, r: P.RunResult) -> bool:
        v = r.val(self.poll)
        return r.poll_ok(self.poll) and not (v & DMASR_ERR)

    def describe(self, r: P.RunResult) -> str:
        v = r.val(self.poll)
        s = "DMASR=%s%s" % (dmasr_text(v), "" if r.poll_ok(self.poll) else " (timeout)")
        if self.length is not None:
            s += " len=%d" % r.val(self.length)
        return s


class ProtocolV1Safe:
    """How v1 must be driven to give exact results (configuration ``protocol``, name
    ``v1_safe``). Kept apart from the driver so that a build with another contract (v2: no
    reset, completion read from STATUS) plugs in its own protocol.

    * GPIO reset before and after every transfer and before every instruction;
    * a settle delay after every instruction (no completion flag);
    * guard: a 64-B HVMEMSTR (it writes nothing in the scratchpad) before an instruction in
      ``guard_before`` whose predecessor is in ``guard_after`` (N1: SEARCH after
      SEARCH/BUNDLE/CLIP), and before the first instruction after a PL reset (AS2). At the
      start of a program the predecessor is unknown and counts as one of ``guard_after``.
    """

    name = "v1_safe"

    def __init__(self, spec: Dict) -> None:
        self.guard_before = set(spec.get("guard_before", []))
        self.guard_after = set(spec.get("guard_after", []))
        self.transfer_after_pl_reset = bool(spec.get("transfer_after_pl_reset", False))
        self.last = "UNKNOWN"
        self.need_transfer = False
        self.guards = 0

    def pre_transfer(self, a: "V1") -> None:
        a.gpio_reset()

    def post_transfer(self, a: "V1") -> None:
        a.gpio_reset()
        self.last = "TRANSFER"
        self.need_transfer = False

    def pre_instr(self, a: "V1", op: str) -> None:
        stale = self.last == "UNKNOWN" or self.last in self.guard_after
        if (op in self.guard_before and stale) or self.need_transfer:
            a.guard_transfer()
            self.guards += 1
        a.gpio_reset()

    def wait_instr(self, a: "V1", op: str, hvsize: int, hvclass: int,
                   settle_us: Optional[int]) -> None:
        a.p.delay_us(settle_us if settle_us is not None else a.settle_us(op, hvsize, hvclass))

    def post_instr(self, a: "V1", op: str) -> None:
        self.last = op

    def after_pl_reset(self, a: "V1") -> None:
        self.need_transfer = self.transfer_after_pl_reset
        self.last = "UNKNOWN"


PROTOCOLS = {"v1_safe": ProtocolV1Safe}


def make_protocol(spec: Dict):
    name = spec.get("name", "v1_safe")
    if name not in PROTOCOLS:
        raise SystemExit("protocol %r is not implemented (known: %s); a v2 protocol (poll STATUS, "
                         "no reset) goes in its driver module" % (name, sorted(PROTOCOLS)))
    return PROTOCOLS[name](spec)


class V1:
    def __init__(self, cfg: Config, prog: P.Program) -> None:
        self.cfg = cfg
        self.p = prog
        g = cfg.generics
        self.simd = g["SIMD"]
        self.cb = g["COUNTER_BITS"]
        self.row = 4 * self.simd                         # bytes per row / stream beat
        self.bank_bytes = 1 << g["ADDR_WIDTH"]
        self.spm_num = g["SPM_NUM"]
        self.fifo_beats = g["FIFO_BEATS"]
        self.max_xfer = min((1 << cfg.dma["length_bits"]) - 1, 0xFFFF) // self.row * self.row
        self.dma = cfg.dma["base"]
        self.gpio = cfg.gpio["base"]
        self.tx_base = cfg.mem["tx"]
        self.rx_base = cfg.mem["rx"]
        self.buf_bytes = cfg.mem["buf_bytes"]
        self.tx_ptr = 0
        self.rx_ptr = 0
        self.dma_us = cfg.timeouts.get("dma_us", 200000)
        self._nstore = 0
        self.proto = self.make_protocol(cfg.protocol)

    def make_protocol(self, spec: Dict):
        return make_protocol(spec)

    # -- addresses ---------------------------------------------------------------------------
    def spm(self, bank: int, offset: int = 0) -> int:
        return (bank << self.cfg.generics["ADDR_WIDTH"]) | offset

    def reg(self, name: str) -> int:
        return self.cfg.reg(name)

    # -- registers -----------------------------------------------------------------------
    def set(self, name: str, value: int) -> None:
        self.p.wr(self.reg(name), value)

    def get(self, name: str) -> P.Handle:
        return self.p.rd(self.reg(name))

    def gpio_reset(self, low_us: int = 2, high_us: int = 2) -> None:
        """Pulse rst_ni (AXI GPIO bit): resets the FSMs and engines only."""
        bit = 1 << self.cfg.gpio.get("reset_bit", 0)
        self.p.wr(self.gpio, 0)
        self.p.delay_us(low_us)
        self.p.wr(self.gpio, bit)
        self.p.delay_us(high_us)

    def pl_reset(self) -> None:
        """Reset the whole PL system (FCLK_RESET0_N -> proc_sys_reset): register file, FIFOs,
        DMA, GPIO, interconnects. Not the scratchpad contents. The DMA is reset first so that
        no HP transaction is in flight."""
        self.dma_reset()
        self.p.wr(SLCR_UNLOCK, 0xDF0D)
        self.p.wr(FPGA_RST_CTRL, 0x1)
        self.p.delay_us(10)
        self.p.wr(FPGA_RST_CTRL, 0x0)
        self.p.wr(SLCR_LOCK, 0x767B)
        self.p.delay_us(10)
        bit = 1 << self.cfg.gpio.get("reset_bit", 0)
        self.p.wr(self.gpio, bit)       # GPIO output back to "run" whatever its default is
        self.p.delay_us(2)
        self.proto.after_pl_reset(self)

    # -- DMA -------------------------------------------------------------------------------
    def dma_reset(self) -> P.Handle:
        self.p.wr(self.dma + MM2S_DMACR, DMACR_RESET)
        return self.p.poll(self.dma + MM2S_DMACR, DMACR_RESET, 0, 10000)

    def mm2s_start(self, src: int, nbytes: int) -> None:
        self.p.wr(self.dma + MM2S_DMACR, DMACR_RS)
        self.p.wr(self.dma + MM2S_SA, src)
        self.p.wr(self.dma + MM2S_LENGTH, nbytes)

    def mm2s_wait(self, timeout_us: Optional[int] = None) -> Xfer:
        return Xfer(self.p.poll(self.dma + MM2S_DMASR, DMASR_DONE_MASK, 0,
                                timeout_us or self.dma_us, until_ne=True))

    def s2mm_start(self, dst: int, nbytes: int) -> None:
        self.p.wr(self.dma + S2MM_DMACR, DMACR_RS)
        self.p.wr(self.dma + S2MM_DA, dst)
        self.p.wr(self.dma + S2MM_LENGTH, nbytes)

    def s2mm_wait(self, timeout_us: Optional[int] = None) -> Xfer:
        poll = self.p.poll(self.dma + S2MM_DMASR, DMASR_DONE_MASK, 0,
                           timeout_us or self.dma_us, until_ne=True)
        return Xfer(poll, self.p.rd(self.dma + S2MM_LENGTH))

    # -- DDR buffers -------------------------------------------------------------------------
    def tx_put(self, words: np.ndarray) -> int:
        """Stage ``words`` in the TX buffer; return its physical address."""
        words = np.ascontiguousarray(words, dtype=np.uint32)
        addr = self.tx_base + self.tx_ptr
        self.tx_ptr += (words.nbytes + 63) // 64 * 64
        if self.tx_ptr > self.buf_bytes:
            raise ValueError("TX buffer full")
        self.p.upload(addr, words)
        return addr

    def tx_alloc(self, nbytes: int) -> int:
        """Reserve ``nbytes`` of the TX buffer (filled by the program, not uploaded)."""
        addr = self.tx_base + self.tx_ptr
        self.tx_ptr += (nbytes + 63) // 64 * 64
        if self.tx_ptr > self.buf_bytes:
            raise ValueError("TX buffer full")
        return addr

    def rx_alloc(self, nbytes: int, name: Optional[str] = None, fill: Optional[int] = 0xDEADBEEF
                 ) -> Tuple[int, str]:
        addr = self.rx_base + self.rx_ptr
        self.rx_ptr += (nbytes + 63) // 64 * 64
        if self.rx_ptr > self.buf_bytes:
            raise ValueError("RX buffer full")
        if name is None:
            self._nstore += 1
            name = "st%d" % self._nstore
        if fill is not None:
            self.p.fill(addr, nbytes // 4, fill, 0)
        self.p.download(name, addr, nbytes)
        return addr, name

    # -- transfers -----------------------------------------------------------------------
    def memld_issue(self, spm_addr: int, nbytes: int) -> None:
        self.set("WSIZE", nbytes)
        self.set("RS1", spm_addr)
        self.set("INSTR", self.cfg.op("MEMLD"))

    def memstr_issue(self, spm_addr: int, nbytes: int) -> None:
        self.set("RSIZE", nbytes)
        self.set("RS1", spm_addr)
        self.set("INSTR", self.cfg.op("MEMSTR"))

    def load(self, spm_addr: int, words: np.ndarray, order: str = "safe",
             settle_us: int = 20) -> Xfer:
        """HVMEMLD of ``words``.

        ``order``: ``"safe"`` (reset, HVMEMLD, MM2S, wait, reset), ``"instr_first"`` (the same
        without the resets), ``"driver"`` (MM2S, wait, HVMEMLD, settle, INTERRUPT 2/1, reset:
        exactly ``HDC_op::hvmemld``), ``"driver_noreset"`` (driver order, no reset).
        """
        nbytes = int(np.asarray(words).size) * 4
        src = self.tx_put(words)
        return self._load_from(spm_addr, src, nbytes, order, settle_us)

    def load_fill(self, spm_addr: int, nbytes: int, value: int, step: int = 0,
                  order: str = "safe") -> Xfer:
        """HVMEMLD of a pattern written into the TX buffer by the executor (no upload): used
        for sentinels. Word i = value + i * step."""
        src = self.tx_alloc(nbytes)
        self.p.fill(src, nbytes // 4, value, step)
        return self._load_from(spm_addr, src, nbytes, order, 20)

    def _load_from(self, spm_addr: int, src: int, nbytes: int, order: str,
                   settle_us: int) -> Xfer:
        if order == "safe":
            self.proto.pre_transfer(self)
        if order in ("safe", "instr_first"):
            self.memld_issue(spm_addr, nbytes)
            self.mm2s_start(src, nbytes)
            x = self.mm2s_wait()
            self.p.delay_us(settle_us)
        elif order in ("driver", "driver_noreset"):
            self.mm2s_start(src, nbytes)
            x = self.mm2s_wait()
            self.memld_issue(spm_addr, nbytes)
            self.p.delay_us(settle_us)
            self.set("INTERRUPT", 0x2)
            self.set("INTERRUPT", 0x1)
        else:
            raise ValueError(order)
        if order == "safe":
            self.proto.post_transfer(self)
        elif order == "driver":
            self.gpio_reset()
        return x

    def store(self, spm_addr: int, nbytes: int, order: str = "safe", name: Optional[str] = None,
              settle_us: int = 0, download: bool = True) -> Xfer:
        """HVMEMSTR of ``nbytes``; the data appears as ``result.words(xfer.name)``.

        ``order``: ``"safe"`` (reset, S2MM armed, HVMEMSTR, wait, reset), ``"s2mm_first"``
        (no resets), ``"driver"`` (HVMEMSTR, then S2MM, wait, reset: ``HDC_op::hvmemstr``),
        ``"driver_noreset"``. With ``download=False`` the data goes to a scratch area at the end
        of the RX buffer and is not read back (saves JTAG time).
        """
        if download:
            dst, name = self.rx_alloc(nbytes, name)
        else:
            dst, name = self.rx_base + self.buf_bytes - 0x10000, None
        if order == "safe":
            self.proto.pre_transfer(self)
        if order in ("safe", "s2mm_first"):
            self.s2mm_start(dst, nbytes)
            self.memstr_issue(spm_addr, nbytes)
        elif order in ("driver", "driver_noreset"):
            self.memstr_issue(spm_addr, nbytes)
            self.s2mm_start(dst, nbytes)
        else:
            raise ValueError(order)
        x = self.s2mm_wait()
        x.name = name
        if settle_us:
            self.p.delay_us(settle_us)
        if order == "safe":
            self.proto.post_transfer(self)
        elif order == "driver":
            self.gpio_reset()
        return x

    def guard_transfer(self) -> Xfer:
        """A 64-B HVMEMSTR of SPM row 0 into a scratch DDR area: writes nothing in the
        scratchpad and clears the stale state of the previous instruction (protocol guard)."""
        return self.store(self.spm(0, 0), self.row, order="safe", download=False)

    # -- instructions ----------------------------------------------------------------------
    def issue(self, op: str, rd: int, rs1: int, rs2: int, driver_style: bool = False) -> None:
        self.set("RD", rd)
        self.set("RS1", rs1)
        self.set("RS2", rs2)
        self.set("INSTR", self.cfg.op(op))
        if driver_style:
            self.set("INTERRUPT", 0x2)
            self.set("INTERRUPT", 0x1)

    def settle_us(self, op: str, hvsize: int, hvclass: int = 0) -> int:
        """Generous wait for one instruction (v1 has no completion flag): about 5x the number
        of scratchpad rows it touches at one row per FCLK0 cycle, plus 5 us."""
        rows = hvsize // self.row
        if op == "BUNDLE":
            rows = rows * self.cb * 2
        elif op == "CLIP":
            rows = rows * self.cb + rows
        elif op == "SEARCH":
            rows = max(1, hvclass // self.row) + rows
        else:
            rows = rows * 3
        return 5 + int(rows * 5 / 90.0) + 1

    def hvclass_value(self, hvsize: int, hvclass: int = 0, classes: Optional[int] = None) -> int:
        """Value of HVCLASS for a SEARCH: v1 takes the bytes of the class block. ``classes``
        (a count) or ``hvclass`` (bytes, the v1 convention of the suites) may be given."""
        return classes * hvsize if classes is not None else hvclass

    def execute(self, op: str, rd: int, rs1: int, rs2: int, hvsize: int, hvclass: int = 0,
                settle_us: Optional[int] = None, classes: Optional[int] = None) -> None:
        """One instruction under the protocol: its preamble (v1: guard if needed, GPIO reset),
        HVSIZE (and HVCLASS), the issue, its wait (v1: settle delay). For SEARCH, ``hvclass`` is
        the class block in bytes (v1 register) or ``classes`` the number of classes."""
        self.proto.pre_instr(self, op)
        self.set("HVSIZE", hvsize)
        if op == "SEARCH":
            hvclass = self.hvclass_value(hvsize, hvclass, classes)
            self.set("HVCLASS", hvclass)
        self.issue(op, rd, rs1, rs2)
        self.proto.wait_instr(self, op, hvsize, hvclass, settle_us)
        self.proto.post_instr(self, op)

    exec_safe = execute

    # -- extension points for builds with a status register (v2) ----------------------------
    def status_offset(self) -> Optional[int]:
        """Offset of the status register in the map, or None (v1 has no STATUS)."""
        return None

    def status_read(self) -> Optional[P.Handle]:
        """Read the status register, or None if the build has none."""
        off = self.status_offset()
        return None if off is None else self.p.rd(self.cfg.accel["base"] + off)

    def decode_status_value(self, v: int) -> Dict[str, bool]:
        """Flags of a status value: busy, done, error, overflow, rejected (v2 driver)."""
        raise NotImplementedError("v1 has no status register")

    def decode_status(self, r: P.RunResult, h: P.Handle) -> Dict[str, bool]:
        return self.decode_status_value(r.val(h))

Driver = V1
