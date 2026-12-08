# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Programs for the bare-metal executor (mirror of executor/executor.h).

A :class:`Program` is built on the host, uploaded with its data blobs, run by
the executor and parsed back into a :class:`RunResult`. Every op that produces
results returns a *handle*; ``result[handle]`` gives its values after the run.
"""

from __future__ import annotations

import struct
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

EXEC_VERSION = 4
MBOX_ADDR = 0x00100000
MB_WORDS = 32
MAGIC_IN = 0x48444358
MAGIC_OUT = 0x58444F4B
FLAG_ABORT_ON_TIMEOUT = 1

MB = dict(MAGIC_IN=0, SEQ=1, PROG_ADDR=2, PROG_WORDS=3, RES_ADDR=4, RES_MAX=5, FLAGS=6,
          TIMER_Q16=7, MAGIC_OUT=8, SEQ_OUT=9, STATUS=10, FAIL_PC=11, RES_WORDS=12,
          POLL_TIMEOUTS=13, EXC_TYPE=14, EXC_ADDR=15, EXC_SPSR=16, EXC_DFSR=17, EXC_DFAR=18,
          EXC_IFSR=19, T_START_LO=20, T_START_HI=21, T_END_LO=22, T_END_HI=23, VERSION=24,
          OPS_DONE=25)

STATUS_NAMES = {0: "ok", 1: "poll-timeout", 2: "bad-opcode", 3: "result-overflow",
                4: "exception", 5: "bad-mailbox", 6: "bad-program"}
EXC_NAMES = {1: "undefined", 2: "svc", 3: "prefetch-abort", 4: "data-abort", 5: "reserved",
             6: "irq", 7: "fiq"}

OP_END, OP_WR, OP_RD, OP_POLL, OP_DELAY_US, OP_TS, OP_MARK, OP_SEQ = range(8)
OP_RDBLK, OP_FILL, OP_COPY, OP_DELAY_TICKS, OP_WRBLK, OP_LDM, OP_STM = 8, 9, 10, 11, 12, 13, 14
OP_WRN = 15
SEQ_MAX = 256

SEQ_WR, SEQ_RD, SEQ_TS = 0, 1, 2


class Handle:
    """Position of the results of one op in the result area."""

    __slots__ = ("start", "count", "kind")

    def __init__(self, start: int, count: int, kind: str) -> None:
        self.start, self.count, self.kind = start, count, kind


class Program:
    """Builder of an executor program plus the DDR blobs it needs.

    ``uploads`` are written to DDR before the run, ``downloads`` read after it
    (both as ``(physical address, ...)``).
    """

    def __init__(self) -> None:
        self.words = []  # type: List[int]
        self.nres = 0
        self.uploads = []  # type: List[Tuple[int, bytes]]
        self.downloads = {}  # type: Dict[str, Tuple[int, int]]
        self.marks = []  # type: List[Tuple[int, int]]

    # -- helpers -----------------------------------------------------------------------
    def _emit(self, op: int, *args: int, sub: int = 0) -> None:
        self.words.append((op & 0xFF) | ((sub & 0xFF) << 8))
        for a in args:
            if not 0 <= int(a) <= 0xFFFFFFFF:
                raise ValueError("argument out of 32-bit range: %r" % (a,))
            self.words.append(int(a))

    def _res(self, n: int, kind: str) -> Handle:
        h = Handle(self.nres, n, kind)
        self.nres += n
        return h

    # -- ops -----------------------------------------------------------------------------
    def wr(self, addr: int, val: int) -> None:
        self._emit(OP_WR, addr, val & 0xFFFFFFFF)

    def rd(self, addr: int) -> Handle:
        self._emit(OP_RD, addr)
        return self._res(1, "rd")

    def poll(self, addr: int, mask: int, value: int, timeout_us: int, until_ne: bool = False
             ) -> Handle:
        """Poll until ``(rd & mask) == value`` (or ``!=`` with ``until_ne``).

        Results: last value read, elapsed global-timer ticks, ok (1) / timeout (0). A
        timeout is judged on a read taken after the deadline (a debugger access can stop the
        core for about 1.8 ms between a read and the clock read).
        """
        self._emit(OP_POLL, addr, mask, value, timeout_us, sub=1 if until_ne else 0)
        return self._res(3, "poll")

    def delay_us(self, us: int) -> None:
        self._emit(OP_DELAY_US, us)

    def delay_ticks(self, ticks: int) -> None:
        self._emit(OP_DELAY_TICKS, ticks)

    def ts(self) -> Handle:
        self._emit(OP_TS)
        return self._res(2, "ts")

    def mark(self, ident: int) -> Handle:
        self._emit(OP_MARK, ident)
        h = self._res(1, "mark")
        self.marks.append((h.start, ident))
        return h

    def seq(self, items: Sequence[Tuple[int, int, int]]) -> Handle:
        """Back-to-back micro-ops from on-chip memory: (SEQ_WR|SEQ_RD|SEQ_TS, addr, val)."""
        if not items or len(items) > SEQ_MAX:
            raise ValueError("seq needs 1..%d items" % SEQ_MAX)
        self.words.append(OP_SEQ)
        self.words.append(len(items))
        nout = 0
        for kind, addr, val in items:
            self.words.extend([kind, addr, val & 0xFFFFFFFF])
            nout += kind != SEQ_WR
        return self._res(nout, "seq")

    def rdblk(self, addr: int, n: int) -> Handle:
        self._emit(OP_RDBLK, addr, n)
        return self._res(n, "rdblk")

    def fill(self, dst: int, n: int, value: int, step: int = 0) -> None:
        self._emit(OP_FILL, dst, n, value & 0xFFFFFFFF, step & 0xFFFFFFFF)

    def copy(self, src: int, dst: int, n: int) -> None:
        self._emit(OP_COPY, src, dst, n)

    def wrblk(self, addr: int, vals: Sequence[int]) -> None:
        self.words.append(OP_WRBLK)
        self.words.append(addr)
        self.words.append(len(vals))
        self.words.extend(int(v) & 0xFFFFFFFF for v in vals)

    def ldm(self, addr: int, n: int) -> Handle:
        """One LDM of ``n`` (2, 4, 8) words: a single multi-beat read burst."""
        if n not in (2, 4, 8):
            raise ValueError("ldm of 2, 4 or 8 words")
        self._emit(OP_LDM, addr, sub=n)
        return self._res(n, "ldm")

    def stm(self, addr: int, vals: Sequence[int]) -> None:
        """One STM of 2, 4 or 8 words: a single multi-beat write burst."""
        if len(vals) not in (2, 4, 8):
            raise ValueError("stm of 2, 4 or 8 words")
        self._emit(OP_STM, addr, *[int(v) & 0xFFFFFFFF for v in vals], sub=len(vals))

    def wrn(self, addr: int, val: int, size: int) -> None:
        """A store of ``size`` (1 or 2) bytes: WSTRB is not 0b1111 on the AXI port."""
        if size not in (1, 2):
            raise ValueError("wrn of 1 or 2 bytes")
        self._emit(OP_WRN, addr, val & 0xFFFFFFFF, sub=size)

    def end(self) -> None:
        self._emit(OP_END)

    # -- data ----------------------------------------------------------------------------
    def upload(self, addr: int, data) -> None:
        """Write ``data`` (bytes or uint32 array) to DDR at ``addr`` before the run."""
        if isinstance(data, np.ndarray):
            data = np.ascontiguousarray(data, dtype="<u4").tobytes()
        if addr % 4 or len(data) % 4:
            raise ValueError("uploads must be word aligned")
        self.uploads.append((addr, bytes(data)))

    def download(self, name: str, addr: int, nbytes: int) -> None:
        """Read ``nbytes`` from DDR at ``addr`` after the run, as ``result.blob(name)``."""
        if addr % 4 or nbytes % 4:
            raise ValueError("downloads must be word aligned")
        self.downloads[name] = (addr, nbytes)

    def blob(self) -> bytes:
        return struct.pack("<%dI" % len(self.words), *self.words)


class RunResult:
    def __init__(self, mbox: Sequence[int], res: np.ndarray, blobs: Dict[str, bytes],
                 timer_hz: float, wall_s: float) -> None:
        self.mbox = list(mbox)
        self.res = res
        self.blobs = blobs
        self.timer_hz = timer_hz
        self.wall_s = wall_s

    @property
    def status(self) -> int:
        return self.mbox[MB["STATUS"]]

    @property
    def status_name(self) -> str:
        return STATUS_NAMES.get(self.status, "status-%d" % self.status)

    @property
    def ok(self) -> bool:
        return self.status == 0

    @property
    def poll_timeouts(self) -> int:
        return self.mbox[MB["POLL_TIMEOUTS"]]

    @property
    def run_s(self) -> float:
        t0 = self.mbox[MB["T_START_LO"]] | (self.mbox[MB["T_START_HI"]] << 32)
        t1 = self.mbox[MB["T_END_LO"]] | (self.mbox[MB["T_END_HI"]] << 32)
        return (t1 - t0) / self.timer_hz

    def describe(self) -> str:
        s = "status=%s ops=%d res=%d timeouts=%d run=%.3f s" % (
            self.status_name, self.mbox[MB["OPS_DONE"]], self.mbox[MB["RES_WORDS"]],
            self.poll_timeouts, self.run_s)
        if self.status == 4:
            s += " exc=%s at 0x%08x dfsr=0x%x dfar=0x%08x pc=%d" % (
                EXC_NAMES.get(self.mbox[MB["EXC_TYPE"]], "?"), self.mbox[MB["EXC_ADDR"]],
                self.mbox[MB["EXC_DFSR"]], self.mbox[MB["EXC_DFAR"]], self.mbox[MB["FAIL_PC"]])
        elif self.status != 0:
            s += " fail_pc=%d" % self.mbox[MB["FAIL_PC"]]
        return s

    def __getitem__(self, h: Handle) -> np.ndarray:
        return self.res[h.start:h.start + h.count]

    def val(self, h: Handle) -> int:
        return int(self.res[h.start])

    def poll_ok(self, h: Handle) -> bool:
        return bool(self.res[h.start + 2])

    def poll_us(self, h: Handle) -> float:
        return float(self.res[h.start + 1]) / self.timer_hz * 1e6

    def ts(self, h: Handle) -> int:
        return int(self.res[h.start]) | (int(self.res[h.start + 1]) << 32)

    def blob(self, name: str) -> bytes:
        return self.blobs[name]

    def words(self, name: str) -> np.ndarray:
        return np.frombuffer(self.blobs[name], dtype="<u4").astype(np.uint32)


def check_marks(prog: Program, result: RunResult) -> Optional[str]:
    """Return an error message if the marks are not where the builder put them."""
    for pos, ident in prog.marks:
        if pos >= len(result.res) or int(result.res[pos]) != ident:
            return "mark %d expected at result %d" % (ident, pos)
    return None
