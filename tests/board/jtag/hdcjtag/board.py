# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Zynq board over JTAG: bring-up, program runs, timeouts and recovery.

Bring-up (also the recovery path): ``rst -system`` -> ``fpga -file`` ->
``ps7_init`` + ``ps7_post_config`` -> optional FCLK0 divisors (PL held in
reset while the clock changes) -> executor ELF into OCM.

Each :meth:`Board.run` uploads the data blobs and the program, writes the
mailbox, starts core 0 at ``_start`` and waits with ``con -block -timeout``.
If the core does not stop in time (an AXI transaction that never completes,
a runaway program) or xsdb stops answering, the board is recovered with a new
xsdb session and a full bring-up, and :class:`BoardHang` is raised.

Nothing here writes non-volatile memory: the bitstream goes to the PL
configuration memory (volatile), the executor to OCM.
"""

from __future__ import annotations

import os
import struct
import tempfile
import time
from typing import Dict, Optional

import numpy as np

from . import program as P
from .config import Config
from .xsdb import XsdbError, XsdbSession, XsdbTimeout

SLCR_LOCK, SLCR_UNLOCK, UNLOCK_KEY = 0xF8000004, 0xF8000008, 0xDF0D
ARM_PLL_CTRL, IO_PLL_CTRL, ARM_CLK_CTRL = 0xF8000100, 0xF8000108, 0xF8000120
FPGA0_CLK_CTRL, FPGA_RST_CTRL, BOOT_MODE = 0xF8000170, 0xF8000240, 0xF800025C
PSS_IDCODE = 0xF8000530


class BoardHang(RuntimeError):
    """The batch did not finish; the board has been recovered."""

    def __init__(self, msg: str, info: Dict) -> None:
        super().__init__(msg)
        self.info = info


class Board:
    def __init__(self, cfg: Config, log_dir: str) -> None:
        self.cfg = cfg
        self.log_dir = log_dir
        os.makedirs(log_dir, exist_ok=True)
        self.tmp = tempfile.mkdtemp(prefix="hdcjtag-", dir=cfg.build_dir)
        self.xsdb = None  # type: Optional[XsdbSession]
        self.seq = 0
        self.timer_hz = 0.0
        self.fclk0_hz = 0.0
        self.info = {}  # type: Dict
        self.recoveries = 0
        self.bringups = 0

    # -- low level ------------------------------------------------------------------------
    def E(self, cmd: str, timeout: float = 30.0) -> str:
        assert self.xsdb is not None
        return self.xsdb.eval(cmd, timeout=timeout)

    def _select(self, pattern: str) -> None:
        serial = self.cfg.jtag.get("cable_serial", "")
        flt = 'name =~ "%s"' % pattern
        if serial:
            flt = 'jtag_cable_serial =~ "%s*" && %s' % (serial, flt)
        self.E("targets -set -nocase -filter {%s}" % flt)

    def mrd(self, addr: int) -> int:
        out = self.E("mrd -force -value 0x%08X" % addr)
        return int(out.split()[0], 0)

    def mwr(self, addr: int, val: int) -> None:
        self.E("mwr -force 0x%08X 0x%08X" % (addr, val & 0xFFFFFFFF))

    def write_bytes(self, addr: int, data: bytes) -> None:
        if not data:
            return
        path = os.path.join(self.tmp, "up.bin")
        with open(path, "wb") as fh:
            fh.write(data)
        n = len(data) // 4
        self.E("mwr -force -bin -file {%s} 0x%08X %d" % (path, addr, n),
               timeout=60 + len(data) / 100e3)

    def read_bytes(self, addr: int, nbytes: int) -> bytes:
        if nbytes == 0:
            return b""
        path = os.path.join(self.tmp, "down.bin")
        if os.path.exists(path):
            os.remove(path)
        self.E("mrd -force -bin -file {%s} 0x%08X %d" % (path, addr, nbytes // 4),
               timeout=60 + nbytes / 100e3)
        with open(path, "rb") as fh:
            data = fh.read()
        if len(data) != nbytes:
            raise XsdbError("mrd returned %d bytes instead of %d" % (len(data), nbytes))
        return data

    # -- session and bring-up --------------------------------------------------------------
    def open(self) -> None:
        self._new_session()
        self.bringup()

    def _new_session(self) -> None:
        if self.xsdb is not None:
            self.xsdb.kill()
        self.xsdb = XsdbSession(self.cfg.xsdb, log_path=os.path.join(self.log_dir, "xsdb.log"))
        url = self.cfg.jtag.get("url")
        self.E("connect" + (" -url %s" % url if url else ""), timeout=60)
        fpga = self.cfg.jtag.get("fpga", "xc7z020")
        # right after another session the cable may take a moment to enumerate its targets
        for attempt in range(6):
            listing = self.E("targets")
            if fpga in listing:
                break
            time.sleep(2.0)
        else:
            raise SystemExit("no %s on the JTAG chain:\n%s" % (fpga, listing))

    def bringup(self) -> None:
        t0 = time.monotonic()
        self._select("*A9*#0")
        self.E("rst -system", timeout=60)
        time.sleep(1.0)
        self._select("*A9*#0")
        self.E("catch {stop}")
        self._select(self.cfg.jtag.get("fpga", "xc7z020") + "*")
        self.E("fpga -file {%s}" % self.cfg.bitstream, timeout=180)
        self._select("APU*")
        self.E("source {%s}" % self.cfg.ps7_init)
        self.E("ps7_init", timeout=120)
        self.E("ps7_post_config", timeout=60)
        self._select("*A9*#0")
        self.E("catch {stop}")
        self._set_fclk0()
        self.E("dow {%s}" % self.cfg.executor_elf, timeout=60)
        self.timer_hz = self._timer_hz()
        self.fclk0_hz = self._fclk0_hz()
        self.info = {
            "fpga0_clk_ctrl": "0x%08X" % self.mrd(FPGA0_CLK_CTRL),
            "fclk0_hz": self.fclk0_hz,
            "global_timer_hz": self.timer_hz,
            "boot_mode": "0x%08X" % self.mrd(BOOT_MODE),
            "pss_idcode": "0x%08X" % self.mrd(PSS_IDCODE),
            "bitstream": self.cfg.bitstream,
            "bringup_s": round(time.monotonic() - t0, 2),
        }
        self.bringups += 1

    def _set_fclk0(self) -> None:
        d0 = self.cfg.fclk0.get("divisor0")
        d1 = self.cfg.fclk0.get("divisor1")
        if d0 is None and d1 is None:
            return
        cur = self.mrd(FPGA0_CLK_CTRL)
        new = cur
        if d0 is not None:
            new = (new & ~(0x3F << 8)) | ((int(d0) & 0x3F) << 8)
        if d1 is not None:
            new = (new & ~(0x3F << 20)) | ((int(d1) & 0x3F) << 20)
        self.mwr(SLCR_UNLOCK, UNLOCK_KEY)
        self.mwr(FPGA_RST_CTRL, 0xF)          # hold the PL resets while the clock changes
        self.mwr(FPGA0_CLK_CTRL, new)
        time.sleep(0.01)
        self.mwr(FPGA_RST_CTRL, 0x0)
        self.mwr(SLCR_LOCK, 0x767B)

    def _pll_hz(self, ctrl_addr: int) -> float:
        fdiv = (self.mrd(ctrl_addr) >> 12) & 0x7F
        return self.cfg.ps_clk_hz * fdiv

    def _timer_hz(self) -> float:
        ctrl = self.mrd(ARM_CLK_CTRL)
        src = (ctrl >> 4) & 3
        div = (ctrl >> 8) & 0x3F
        pll = {0: ARM_PLL_CTRL, 1: ARM_PLL_CTRL, 2: 0xF8000104, 3: IO_PLL_CTRL}[src]
        cpu = self._pll_hz(pll) / div
        return cpu / 2.0   # global timer: CPU_3x2x

    def _fclk0_hz(self) -> float:
        ctrl = self.mrd(FPGA0_CLK_CTRL)
        src = (ctrl >> 4) & 3
        d0, d1 = (ctrl >> 8) & 0x3F, (ctrl >> 20) & 0x3F
        pll = {0: IO_PLL_CTRL, 1: IO_PLL_CTRL, 2: ARM_PLL_CTRL, 3: 0xF8000104}[src]
        return self._pll_hz(pll) / d0 / d1

    def close(self) -> None:
        if self.xsdb is not None:
            try:
                self._select("*A9*#0")
                self.E("catch {stop}")
            except Exception:  # noqa: BLE001
                pass
            self.xsdb.close()
            self.xsdb = None

    # -- running programs ----------------------------------------------------------------------
    def run(self, prog: P.Program, timeout_s: Optional[float] = None,
            abort_on_timeout: bool = False) -> P.RunResult:
        mem = self.cfg.mem
        if not prog.words or prog.words[-1] != P.OP_END:
            prog.end()
        blob = prog.blob()
        if len(blob) > mem["prog_max_bytes"]:
            raise ValueError("program too large: %d bytes" % len(blob))
        if prog.nres * 4 > mem["res_max_bytes"]:
            raise ValueError("too many results: %d words" % prog.nres)
        timeout_s = timeout_s or self.cfg.timeouts.get("batch_s", 120)
        self.seq += 1
        t_wall = time.monotonic()
        try:
            for addr, data in prog.uploads:
                self.write_bytes(addr, data)
            self.write_bytes(mem["prog"], blob)
            mbox = [0] * P.MB_WORDS
            mbox[P.MB["MAGIC_IN"]] = P.MAGIC_IN
            mbox[P.MB["SEQ"]] = self.seq
            mbox[P.MB["PROG_ADDR"]] = mem["prog"]
            mbox[P.MB["PROG_WORDS"]] = len(prog.words)
            mbox[P.MB["RES_ADDR"]] = mem["res"]
            mbox[P.MB["RES_MAX"]] = mem["res_max_bytes"] // 4
            mbox[P.MB["FLAGS"]] = P.FLAG_ABORT_ON_TIMEOUT if abort_on_timeout else 0
            mbox[P.MB["TIMER_Q16"]] = int(round(self.timer_hz / 1e6 * 65536))
            self.write_bytes(P.MBOX_ADDR, struct.pack("<32I", *mbox))
            self.E("catch {stop}")
            # SVC mode, IRQ and FIQ masked, asynchronous aborts NOT masked: an error answer
            # (SLVERR/DECERR) to a store becomes a data abort that the executor records
            self.E("rwr cpsr 0xD3")
            self.E("rwr pc 0x%X" % self._entry())
            self.E("con")
            # The executor parks in a WFE loop when done: watch the mailbox in DDR
            # (read through the debug port while the core runs).
            deadline = time.monotonic() + timeout_s
            interval = 0.002
            while True:
                try:
                    out = struct.unpack("<32I", self.read_bytes(P.MBOX_ADDR, 128))
                except XsdbError as exc:
                    # xsdb reads memory through the core: if the core is stuck on a bus
                    # transaction that never completes, memory reads fail too
                    raise BoardHang("memory not readable while batch %d runs (%s)"
                                    % (self.seq, exc), {})
                if out[P.MB["MAGIC_OUT"]] == P.MAGIC_OUT and out[P.MB["SEQ_OUT"]] == self.seq:
                    break
                if time.monotonic() > deadline:
                    raise BoardHang("executor did not finish batch %d within %.0f s"
                                    % (self.seq, timeout_s), {})
                time.sleep(interval)
                interval = min(interval * 2, 0.2)
            self.E("stop")
            if out[P.MB["VERSION"]] != P.EXEC_VERSION:
                raise SystemExit("executor version %d on the board, host expects %d: rebuild "
                                 "(make -C tests/board/jtag/executor)"
                                 % (out[P.MB["VERSION"]], P.EXEC_VERSION))
            nres = out[P.MB["RES_WORDS"]]
            res = np.frombuffer(self.read_bytes(mem["res"], 4 * nres), dtype="<u4").astype(np.uint32)
            blobs = {}
            if out[P.MB["STATUS"]] in (0, 1, 4):
                for name, (addr, nbytes) in prog.downloads.items():
                    blobs[name] = self.read_bytes(addr, nbytes)
            result = P.RunResult(out, res, blobs, self.timer_hz, time.monotonic() - t_wall)
            bad = P.check_marks(prog, result) if result.ok else None
            if bad:
                raise RuntimeError("result stream misaligned: " + bad)
            return result
        except (BoardHang, XsdbTimeout) as exc:
            info = self._diagnose_and_recover(str(exc))
            raise BoardHang(str(exc), info) from exc

    def _entry(self) -> int:
        """Entry point (_start) read from the ELF header of the executor."""
        if not hasattr(self, "_entry_addr"):
            with open(self.cfg.executor_elf, "rb") as fh:
                head = fh.read(52)
            if head[:4] != b"\x7fELF" or head[4] != 1 or head[5] != 1:
                raise SystemExit("%s is not a 32-bit little-endian ELF" % self.cfg.executor_elf)
            self._entry_addr = struct.unpack_from("<I", head, 24)[0]
        return self._entry_addr

    def _diagnose_and_recover(self, why: str) -> Dict:
        info = {"reason": why}
        try:
            if self.xsdb is not None and self.xsdb.alive():
                try:
                    self.E("stop", timeout=15)
                    info["pc_after_stop"] = self.E("rrd pc", timeout=15).strip()
                    info["state"] = self.E("state", timeout=15).strip()
                except (XsdbError, XsdbTimeout) as exc:
                    info["stop"] = "failed: %s" % exc
        except Exception as exc:  # noqa: BLE001
            info["stop"] = "failed: %s" % exc
        self.recoveries += 1
        t0 = time.monotonic()
        self._new_session()
        self.bringup()
        info["recovery_s"] = round(time.monotonic() - t0, 2)
        info["recovered"] = True
        return info
