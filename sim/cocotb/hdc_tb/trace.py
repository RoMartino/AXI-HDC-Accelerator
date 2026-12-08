# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Pin-level trace of a cocotb run, replayed by the xsim test bench (P4.4).

cocotb 1.9 does not support the Vivado simulator, so the top-level suites cannot run on xsim
directly. With ``HDC_TRACE=<file>`` (``make -C sim trace``) every :class:`hdc_tb.HdcEnv` of the
run records, on the GHDL simulation of ``rtl/``:

* ``I <t> <clock> <inputs...>``: the value of the clock and of every other input of
  ``hdc_accel_top`` at the end of each time step in which one of them changed;
* ``O <t> <outputs...>``: every output at the end of the time step of each falling clock edge.

``<t>`` is the simulation time in units of 100 ps. Values are written bit by bit (``0``, ``1``,
``U``, ``X``...), most significant bit first, one field per port, in the order of
:data:`INPUTS` and :data:`OUTPUTS`. ``sim/xsim/hdc_replay_tb.vhd`` applies the inputs at the
same times to the design under test (``rtl/`` on xsim, or the post-synthesis netlist) and checks
the outputs at every recorded falling edge, masking the data fields that AXI says are not valid
(read data and response while RVALID is low, write response while BVALID is low, TDATA and TLAST
while TVALID is low). The outputs must then be equal cycle by cycle: the stimulus is the same and
the design is synchronous to one clock.
"""

from __future__ import annotations

import os
from typing import List, Optional, TextIO

import cocotb
import cocotb.utils
from cocotb.triggers import Edge, First, ReadOnly

CLOCK = "s00_axi_aclk"
INPUTS = ("rst_ni", "s00_axi_aresetn", "s_axis_tvalid", "s_axis_tlast", "m_axis_tready",
          "s00_axi_awaddr", "s00_axi_awprot", "s00_axi_awvalid", "s00_axi_wdata",
          "s00_axi_wstrb", "s00_axi_wvalid", "s00_axi_bready", "s00_axi_araddr",
          "s00_axi_arprot", "s00_axi_arvalid", "s00_axi_rready", "s_axis_tdata")
OUTPUTS = ("irq_o", "busy_o", "load_store_busy_o", "s_axis_tready", "m_axis_tvalid",
           "m_axis_tlast", "s00_axi_awready", "s00_axi_wready", "s00_axi_bresp",
           "s00_axi_bvalid", "s00_axi_arready", "s00_axi_rdata", "s00_axi_rresp",
           "s00_axi_rvalid", "m_axis_tdata")
TIME_UNIT_PS = 100

_FILES = {}
"""One line-buffered handle per trace file for the whole run (every test appends to it)."""


def _bits(handle) -> str:
    return handle.value.binstr.upper()


class PinTrace:
    """Record the pins of the top level into a trace file (one file per run, appended)."""

    def __init__(self, dut, path: str) -> None:
        self.dut = dut
        self.path = path
        self.clk = getattr(dut, CLOCK)
        self.inputs = [getattr(dut, n) for n in INPUTS]
        self.outputs = [getattr(dut, n) for n in OUTPUTS]
        self.fh: Optional[TextIO] = None
        self.task = None

    def start(self) -> None:
        new = not os.path.exists(self.path) or os.path.getsize(self.path) == 0
        if self.path not in _FILES:
            _FILES[self.path] = open(self.path, "a", buffering=1)  # noqa: SIM115 (whole run)
        self.fh = _FILES[self.path]
        if new:
            widths = " ".join(f"{n}:{len(getattr(self.dut, n).value.binstr)}"
                              for n in (CLOCK,) + INPUTS + OUTPUTS)
            self.fh.write(f"# hdc_accel_top pin trace, time unit {TIME_UNIT_PS} ps; {widths}\n")
        self.task = cocotb.start_soon(self._run())

    def _now(self) -> int:
        ps = cocotb.utils.get_sim_time("ps")
        return int(ps // TIME_UNIT_PS)

    def _inputs(self) -> List[str]:
        return [_bits(self.clk)] + [_bits(h) for h in self.inputs]

    async def _run(self) -> None:
        fh = self.fh
        await ReadOnly()
        last = self._inputs()
        fh.write(f"I {self._now()} {' '.join(last)}\n")
        edges = [Edge(self.clk)] + [Edge(h) for h in self.inputs]
        while True:
            await First(*edges)
            await ReadOnly()
            now = self._inputs()
            if now != last:
                fh.write(f"I {self._now()} {' '.join(now)}\n")
            if last[0] == "1" and now[0] == "0":
                fh.write(f"O {self._now()} {' '.join(_bits(h) for h in self.outputs)}\n")
            last = now

    def stop(self) -> None:
        if self.task is not None:
            self.task.kill()
        if self.fh is not None:
            self.fh.flush()


def maybe_start(dut) -> Optional[PinTrace]:
    """Start a recorder if HDC_TRACE names a file (v2 top level only)."""
    path = os.environ.get("HDC_TRACE")
    if not path:
        return None
    trace = PinTrace(dut, path)
    trace.start()
    return trace
