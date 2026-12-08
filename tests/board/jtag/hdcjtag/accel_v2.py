# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Register-level driver of the v2 accelerator (``rtl/``, map ``rtl/regmap.yaml``) that emits
executor programs. Nothing runs here: every method appends ops to a
:class:`~hdcjtag.program.Program`.

The v2 protocol (configuration ``protocol``, name ``v2``) is the driver sequence of
``docs/register-map.md`` ("Issuing an instruction"), one instruction after the other, with no
reset anywhere:

1. read STATUS until ``busy`` = 0 (the previous instruction has ended);
2. clear the sticky flags with one write of ``0x1E`` to STATUS (write 1 to clear);
3. write the operand registers of the opcode;
4. write the opcode to INSTR;
5. read STATUS until ``busy`` = 0 (poll with a timeout from the cycle formula);
6. read EXC_CODE and EXC_INFO **before** the next write that clears ``error`` (step 2 of the
   next instruction), and the performance counter of the opcode.

The program is linear (the executor has no branches), so steps 5-6 always happen and the
outcome is judged on the host: :meth:`V2.check` compares every instruction issued through the
protocol with the prediction of :mod:`hdcref.isa` (done, or error with that EXC_CODE and
EXC_INFO), with ``rejected`` = 0, and the growth of its PERF_* counter with the cycle formula
of ``docs/microarchitecture.md`` section 12 (1 cycle for an instruction that raises).

Transfers are instructions too: MEMLD is issued, then the MM2S DMA starts and the protocol
waits for the DMA and for STATUS; for MEMSTR the S2MM channel is armed first. A transfer's
:class:`XferV2` is ``ok`` only if both the DMA and the instruction ended well.

The driver keeps the method names of :class:`~hdcjtag.accel_v1.V1`, so the suites written for
v1 run on v2 too: ``execute`` follows the v2 protocol, ``issue`` writes an instruction without
waiting (the race tests use it), ``hvclass`` in bytes (the v1 convention of the suites) is
converted to the number of classes v2 takes, ``driver_style`` writes nothing (INTERRUPT does
not exist in v2), ``gpio_reset`` pulses the GPIO bit, which in the v2 block design resets the
core and both stream FIFOs (``STREAM_RESET=gpio``). The protocol itself never resets.
"""

from __future__ import annotations

from typing import Dict, List, Optional

import numpy as np
from hdcref import isa
from hdcref import regmap as RM

from . import gic
from . import program as P
from .accel_v1 import V1, Xfer
from .config import Config

STATUS_W1C = RM.BY_NAME["STATUS"].w1c_mask          # 0x1E
BUSY = RM.STATUS_BUSY.mask()
FLAGS = ("busy", "done", "error", "overflow", "rejected")
PERF_REG = {"BIND": "PERF_BIND", "BUNDLE": "PERF_BUNDLE", "CLIP": "PERF_CLIP",
            "PERM": "PERF_PERM", "SIM": "PERF_SIM", "SEARCH": "PERF_SEARCH"}
COMPUTE = tuple(PERF_REG)

# cycles of docs/microarchitecture.md section 12 (copy of sim/cocotb/hdc_tb/cycles.py; an
# offline test checks that the two agree)
PERM_MOD_CYCLES = 33
EXCEPTION_CYCLES = 1


def busy_cycles(op: str, rows: int, cb: int, classes: int = 1, k: int = 0) -> int:
    """Busy cycles (= PERF_* growth) of a compute instruction that ends with done."""
    if op == "BIND":
        return rows + 5
    if op in ("BUNDLE", "CLIP"):
        return rows * cb + 5
    if op == "PERM":
        return rows + 4 + (PERM_MOD_CYCLES if k >= rows else 0)
    if op == "SIM":
        return rows + 7
    if op == "SEARCH":
        return rows * classes + 8
    raise ValueError("no cycle formula for %r" % op)


def decode_status(v: int) -> Dict[str, bool]:
    return {"busy": bool(RM.STATUS_BUSY.get(v)), "done": bool(RM.STATUS_DONE.get(v)),
            "error": bool(RM.STATUS_ERROR.get(v)), "overflow": bool(RM.STATUS_OVERFLOW.get(v)),
            "rejected": bool(RM.STATUS_REJECTED.get(v))}


def exc_text(code: int, info: int = 0) -> str:
    try:
        name = RM.ExcCode(code).name
    except ValueError:
        name = "0x%04X" % code
    if not code:
        return "NONE"
    opc = RM.EXC_INFO_OPCODE.get(info)
    opd = RM.EXC_INFO_OPERAND.get(info)
    try:
        opn = RM.ExcOperand(opd).name
    except ValueError:
        opn = str(opd)
    try:
        opcn = RM.Opcode(opc).name if opc else "-"
    except ValueError:
        opcn = "0x%02X" % opc
    return "%s(%s, %s)" % (name, opcn, opn)


class Instr:
    """An instruction issued under the v2 protocol: its operands, the predicted outcome and the
    handles of the reads that follow it."""

    __slots__ = ("op", "code", "regs", "expect", "known", "cycles", "idle", "status", "exc_code",
                 "exc_info", "perf", "perf_prev", "overflow", "note")

    def __init__(self, op: str, code: int, regs: Dict[str, int], expect, known: bool,
                 cycles: Optional[int]) -> None:
        self.op, self.code, self.regs = op, code, regs
        self.expect = expect          # None (runs) or isa.Exception_
        self.known = known            # all the operands the opcode uses were written
        self.cycles = cycles          # predicted PERF growth (compute instructions)
        self.idle = None              # type: Optional[P.Handle]
        self.status = None            # type: Optional[P.Handle]
        self.exc_code = None          # type: Optional[P.Handle]
        self.exc_info = None          # type: Optional[P.Handle]
        self.perf = None              # type: Optional[P.Handle]
        self.perf_prev = None         # type: Optional[P.Handle]
        self.overflow = None          # type: Optional[bool]  (BUNDLE: expected by the caller)
        self.note = ""

    def label(self) -> str:
        ops = " ".join("%s=0x%X" % (k, v) for k, v in sorted(self.regs.items()))
        return "%s %s" % (self.op, ops)


class XferV2(Xfer):
    """DMA transfer plus the MEMLD/MEMSTR instruction that moved the data."""

    def __init__(self, poll: P.Handle, length: Optional[P.Handle] = None,
                 name: Optional[str] = None, instr: Optional[Instr] = None, drv=None) -> None:
        super().__init__(poll, length, name)
        self.instr, self.drv = instr, drv

    def ok(self, r: P.RunResult) -> bool:
        if not super().ok(r):
            return False
        return self.instr is None or not self.drv.problems(r, self.instr)

    def describe(self, r: P.RunResult) -> str:
        s = super().describe(r)
        if self.instr is not None:
            o = self.drv.outcome(r, self.instr)
            s += " STATUS=0x%02X %s" % (o["status"], exc_text(o["exc_code"], o["exc_info"]))
            pr = self.drv.problems(r, self.instr)
            if pr:
                s += " (" + "; ".join(pr) + ")"
        return s


class ProtocolV2:
    """Configuration ``protocol`` of a v2 build: ``{"name": "v2", "read_perf": true,
    "poll_margin_us": 100}``. No guards, no resets, no settle delays."""

    name = "v2"

    def __init__(self, spec: Dict) -> None:
        self.read_perf = bool(spec.get("read_perf", True))
        self.margin_us = int(spec.get("poll_margin_us", 100))
        self.guards = 0

    # the hooks of the v1 protocol, for code written against it
    def pre_transfer(self, a: "V2") -> None:
        pass

    def post_transfer(self, a: "V2") -> None:
        pass

    def after_pl_reset(self, a: "V2") -> None:
        a.forget(reset=True)


class V2(V1):
    def make_protocol(self, spec: Dict):
        if spec.get("name") != "v2":
            raise SystemExit("driver accel_v2 needs protocol 'v2', got %r" % spec.get("name"))
        return ProtocolV2(spec)

    def __init__(self, cfg: Config, prog: P.Program) -> None:
        super().__init__(cfg, prog)
        g = cfg.generics
        self.aw = g["ADDR_WIDTH"]
        self.isa_cfg = isa.Config(simd=self.simd, spm_num=self.spm_num, cb=self.cb, aw=self.aw)
        self.max_xfer = min((1 << cfg.dma["length_bits"]) - 1, self.bank_bytes) // self.row \
            * self.row
        self.fclk_hz = float(cfg.fclk0.get("expected_hz") or 90909090)
        self.irq_id = gic.irq_f2p_id(int(cfg.c.get("irq", {}).get("f2p_bit", 2)))
        self.shadow = {}      # type: Dict[str, Optional[int]]  values written in this program
        self.shadow["INSTR"] = None
        self.log = []         # type: List[Instr]
        self.perf_last = {}   # type: Dict[str, P.Handle]
        self.forget(reset=False)

    # -- register shadow ---------------------------------------------------------------------
    def forget(self, reset: bool) -> None:
        """After a PL reset every register holds its reset value; at the start of a program the
        values are unknown (the hardware keeps them between programs)."""
        for name in isa.OPERAND_REGISTERS + ("INSTR",):
            self.shadow[name] = 0 if reset else None
        self.perf_last = {}

    def set(self, name: str, value: int) -> None:
        if name not in self.cfg.accel["regs"]:
            raise KeyError("register %s is not in the v2 map (configuration accel.regs)" % name)
        self.p.wr(self.reg(name), value)
        if name in self.shadow:
            self.shadow[name] = value & 0xFFFFFFFF

    # -- resets ------------------------------------------------------------------------------
    def soft_reset(self) -> None:
        """CONTROL.soft_reset: aborts the running instruction, clears STATUS, EXC_*, SEARCH_*."""
        self.p.wr(self.reg("CONTROL"), RM.CONTROL_SOFT_RESET.mask())
        self.shadow["INSTR"] = 0
        self.perf_last = {}

    def stream_reset(self) -> None:
        """Recovery of the stream path (register map, "Recovery"): DMA reset, the GPIO bit
        (in the v2 block design it resets the core and both AXI-Stream FIFOs), DMA reset again.

        The order matters (measured on the board, P8.3): an S2MM channel that is running and
        idle, or that comes out of a reset, takes the first beats waiting in the PL->PS FIFO
        into its own buffer, where the GPIO reset does not reach them; DMA then GPIO leaves them
        there, GPIO then DMA (or DMA, GPIO, DMA) clears everything."""
        self.dma_reset()
        self.gpio_reset()
        self.dma_reset()
        self.perf_last = {}

    def gpio_reset(self, low_us: int = 2, high_us: int = 2) -> None:
        super().gpio_reset(low_us, high_us)
        self.perf_last = {}

    # -- the protocol --------------------------------------------------------------------------
    def _pre(self) -> P.Handle:
        """Steps 1-2: wait for the previous instruction, clear the flags."""
        idle = self.p.poll(self.reg("STATUS"), BUSY, 0, 1000)
        self.p.wr(self.reg("STATUS"), STATUS_W1C)
        return idle

    def _predict(self, op: str, code: Optional[int] = None):
        code = int(self.cfg.op(op)) if code is None else code
        opcode = isa.decode_opcode(code)
        uses = RM.OPCODE_USES[opcode] if opcode is not None else {}
        regs = {n: self.shadow.get(n) for n in isa.OPERAND_REGISTERS}
        known = all(regs.get(n) is not None for n in uses)
        regs = {n: (v or 0) for n, v in regs.items()}
        exp = isa.check(code, regs, self.isa_cfg)
        cycles = None
        if op in COMPUTE:
            if exp is not None:
                cycles = EXCEPTION_CYCLES
            else:
                rows = regs["HVSIZE"] // self.row
                cycles = busy_cycles(op, rows, self.cb, regs["HVCLASS"], regs["RS2"])
        used = {n: regs[n] for n in uses}
        return code, used, exp, known, cycles

    def _issue(self, op: str, idle: Optional[P.Handle], code: Optional[int] = None) -> Instr:
        code, used, exp, known, cycles = self._predict(op, code)
        ins = Instr(op, code, used, exp, known, cycles)
        ins.idle = idle
        self.p.wr(self.reg("INSTR"), code)
        if isa.decode_opcode(code) is not None:
            self.shadow["INSTR"] = code
        return ins

    def execute_regs(self, code: int, regs: Dict[str, int]) -> Instr:
        """Any 32-bit value written to INSTR (also an illegal one) with the given operand
        registers, under the protocol; the outcome is predicted by hdcref.isa. Used for the
        exception tests: an instruction predicted to run must not be a MEMLD (it would wait
        for data)."""
        opcode = isa.decode_opcode(code)
        op = opcode.name if opcode is not None else "ILLEGAL"
        idle = self._pre()
        for name, value in regs.items():
            self.set(name, value)
        return self._wait(self._issue(op, idle, code))

    def _wait(self, ins: Instr, timeout_us: Optional[int] = None) -> Instr:
        if timeout_us is None:
            cyc = ins.cycles or 1
            timeout_us = self.proto.margin_us + int(4 * cyc / self.fclk_hz * 1e6)
        ins.status = self.p.poll(self.reg("STATUS"), BUSY, 0, timeout_us)
        ins.exc_code = self.p.rd(self.reg("EXC_CODE"))
        ins.exc_info = self.p.rd(self.reg("EXC_INFO"))
        if self.proto.read_perf and ins.op in PERF_REG:
            ins.perf = self.p.rd(self.reg(PERF_REG[ins.op]))
            ins.perf_prev = self.perf_last.get(ins.op)
            self.perf_last[ins.op] = ins.perf
        self.log.append(ins)
        return ins

    def execute(self, op: str, rd: int, rs1: int, rs2: int, hvsize: int, hvclass: int = 0,
                settle_us: Optional[int] = None, classes: Optional[int] = None) -> Instr:
        """One compute instruction under the v2 protocol (``settle_us`` is ignored: completion
        comes from STATUS). For SEARCH give ``classes`` (count) or ``hvclass`` (bytes, v1)."""
        idle = self._pre()
        self.set("HVSIZE", hvsize)
        if op == "SEARCH":
            self.set("HVCLASS", self.hvclass_value(hvsize, hvclass, classes))
        self.set("RD", rd)
        self.set("RS1", rs1)
        self.set("RS2", rs2)
        return self._wait(self._issue(op, idle))

    exec_safe = execute

    def hvclass_value(self, hvsize: int, hvclass: int = 0, classes: Optional[int] = None) -> int:
        """v2 HVCLASS is the number of classes; ``hvclass`` (bytes, v1 convention) is divided
        by HVSIZE."""
        if classes is not None:
            return classes
        return hvclass // hvsize if hvsize else hvclass

    def issue(self, op: str, rd: int, rs1: int, rs2: int, driver_style: bool = False) -> None:
        """Write RD, RS1, RS2 and INSTR with no wait and no flag handling (race tests). v2 has
        no INTERRUPT register: ``driver_style`` adds nothing."""
        self.set("RD", rd)
        self.set("RS1", rs1)
        self.set("RS2", rs2)
        self.set("INSTR", self.cfg.op(op))
        self.perf_last = {}

    def settle_us(self, op: str, hvsize: int, hvclass: int = 0) -> int:
        """A wait four times the cycle formula plus 5 us (for instructions written by hand)."""
        rows = max(1, hvsize // self.row)
        if op in COMPUTE:
            cls = max(1, hvclass // hvsize) if (op == "SEARCH" and hvsize) else 1
            cyc = busy_cycles(op, rows, self.cb, cls, 0) + PERM_MOD_CYCLES
        else:
            cyc = rows
        return 5 + int(4 * cyc / self.fclk_hz * 1e6) + 1

    # -- transfers ---------------------------------------------------------------------------
    def _load_from(self, spm_addr: int, src: int, nbytes: int, order: str,
                   settle_us: int) -> Xfer:
        """MEMLD. ``"safe"``: the v2 protocol (MEMLD, MM2S, wait for both). ``"instr_first"``:
        MEMLD then MM2S, no STATUS handling. ``"driver"``/``"driver_noreset"``: MM2S first (the
        data wait in the FIFO), then MEMLD and a settle delay, no STATUS handling."""
        if order == "safe":
            idle = self._pre()
            self.set("WSIZE", nbytes)
            self.set("RS1", spm_addr)
            ins = self._issue("MEMLD", idle)
            self.mm2s_start(src, nbytes)
            x = self.mm2s_wait()
            self._wait(ins, timeout_us=1000 + nbytes // 8)
            return XferV2(x.poll, None, None, ins, self)
        if order == "instr_first":
            self.memld_issue(spm_addr, nbytes)
            self.mm2s_start(src, nbytes)
            x = self.mm2s_wait()
        elif order in ("driver", "driver_noreset"):
            self.mm2s_start(src, nbytes)
            x = self.mm2s_wait()
            self.memld_issue(spm_addr, nbytes)
        else:
            raise ValueError(order)
        self.p.delay_us(settle_us)
        self.perf_last = {}
        return x

    def store(self, spm_addr: int, nbytes: int, order: str = "safe", name: Optional[str] = None,
              settle_us: int = 0, download: bool = True) -> Xfer:
        """MEMSTR of ``nbytes``; the data appear as ``result.words(xfer.name)``. ``"safe"``: the
        v2 protocol (S2MM armed, MEMSTR, wait for both). ``"s2mm_first"``: the same without
        STATUS handling; ``"driver"``/``"driver_noreset"``: MEMSTR first, then S2MM."""
        if download:
            dst, name = self.rx_alloc(nbytes, name)
        else:
            dst, name = self.rx_base + self.buf_bytes - 0x20000, None
        if order == "safe":
            idle = self._pre()
            self.s2mm_start(dst, nbytes)
            self.set("RSIZE", nbytes)
            self.set("RS1", spm_addr)
            ins = self._issue("MEMSTR", idle)
            x = self.s2mm_wait()
            self._wait(ins, timeout_us=1000 + nbytes // 8)
            out = XferV2(x.poll, x.length, name, ins, self)
            if settle_us:
                self.p.delay_us(settle_us)
            return out
        if order == "s2mm_first":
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
        self.perf_last = {}
        return x

    def guard_transfer(self) -> Xfer:
        return self.store(self.spm(0, 0), self.row, download=False)

    # -- outcome --------------------------------------------------------------------------------
    def status_offset(self) -> Optional[int]:
        return self.cfg.accel["regs"]["STATUS"]

    def decode_status_value(self, v: int) -> Dict[str, bool]:
        return decode_status(v)

    def outcome(self, r: P.RunResult, ins: Instr) -> Dict:
        st = r.val(ins.status) if ins.status is not None else 0
        o = {"status": st, "poll_ok": r.poll_ok(ins.status) if ins.status is not None else False,
             "exc_code": r.val(ins.exc_code) if ins.exc_code is not None else 0,
             "exc_info": r.val(ins.exc_info) if ins.exc_info is not None else 0,
             "busy_us": r.poll_us(ins.status) if ins.status is not None else None}
        o.update(decode_status(st))
        if ins.perf is not None:
            o["perf"] = r.val(ins.perf)
            if ins.perf_prev is not None:
                o["perf_delta"] = (r.val(ins.perf) - r.val(ins.perf_prev)) & 0xFFFFFFFF
        return o

    def problems(self, r: P.RunResult, ins: Instr) -> List[str]:
        """Differences between the outcome of ``ins`` and the prediction (empty: as predicted)."""
        o = self.outcome(r, ins)
        out = []
        if not o["poll_ok"]:
            out.append("still busy after the timeout (STATUS 0x%02X after %.1f us)" % (
                o["status"], o["busy_us"] or -1))
            return out
        if o["rejected"]:
            out.append("STATUS.rejected set")
        if ins.known:
            if ins.expect is None:
                if not o["done"] or o["error"] or o["exc_code"]:
                    out.append("expected done, got STATUS 0x%02X %s" % (
                        o["status"], exc_text(o["exc_code"], o["exc_info"])))
            else:
                want = int(ins.expect.code)
                winfo = isa.exc_info(ins.code, ins.expect)
                if not o["error"] or o["done"] or o["exc_code"] != want or o["exc_info"] != winfo:
                    out.append("expected error %s, got STATUS 0x%02X %s" % (
                        exc_text(want, winfo), o["status"], exc_text(o["exc_code"],
                                                                     o["exc_info"])))
        elif o["error"] != bool(o["exc_code"]):
            out.append("error flag and EXC_CODE disagree")
        if ins.op != "BUNDLE" and o["overflow"]:
            out.append("STATUS.overflow set by %s" % ins.op)
        if ins.overflow is not None and o["overflow"] != ins.overflow:
            out.append("STATUS.overflow %d, expected %d" % (o["overflow"], ins.overflow))
        if "perf_delta" in o and ins.cycles is not None and ins.known \
                and o["perf_delta"] != ins.cycles:
            out.append("%s grew by %d cycles, formula %d" % (PERF_REG[ins.op], o["perf_delta"],
                                                            ins.cycles))
        return out

    def check(self, r: P.RunResult, instrs: Optional[List[Instr]] = None) -> List[str]:
        """Problems of every instruction issued under the protocol in this program."""
        out = []
        for i, ins in enumerate(self.log if instrs is None else instrs):
            for pr in self.problems(r, ins):
                out.append("#%d %s: %s" % (i, ins.label(), pr))
        return out

    def stats(self, r: P.RunResult) -> Dict:
        """Counts of the outcomes, for the records."""
        n = len(self.log)
        bad = sum(1 for ins in self.log if self.problems(r, ins))
        perf = sum(1 for ins in self.log if ins.perf_prev is not None and ins.known)
        errs = sum(1 for ins in self.log if ins.expect is not None)
        return {"instructions": n, "not_as_predicted": bad, "perf_checked": perf,
                "expected_exceptions": errs}

    # -- interrupt ---------------------------------------------------------------------------
    def irq_setup(self) -> None:
        gic.setup(self.p, [self.irq_id])

    def irq_pending(self) -> P.Handle:
        return gic.pending(self.p, self.irq_id)

    def irq_is_pending(self, r: P.RunResult, h: P.Handle) -> bool:
        return gic.is_pending(r, h, self.irq_id)

    def irq_teardown(self) -> None:
        gic.teardown(self.p, [self.irq_id])


Driver = V2

__all__ = ["V2", "Driver", "Instr", "XferV2", "ProtocolV2", "busy_cycles", "decode_status",
           "exc_text", "STATUS_W1C", "PERF_REG"]

_ = np  # numpy is used by the inherited helpers
