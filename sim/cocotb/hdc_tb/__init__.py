# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""cocotb test-bench library of the AXI-HDC-Accelerator (contract K5).

* :class:`HdcEnv` (:mod:`hdc_tb.env`): clocks, resets, AXI4-Lite, AXI-Stream, scoreboard, and
  the instruction methods ``memld``, ``memstr``, ``bind``, ``bundle``, ``clip``, ``permute``,
  ``sim``, ``search``;
* :class:`V1SafeProtocol` and :class:`V2Protocol` (:mod:`hdc_tb.protocol`): how instructions are
  sequenced on v1 (driver sequences, resets, computed waits) and on v2 (STATUS register);
* :mod:`hdc_tb.stream`: the AXI-Stream FIFOs of the V9 system;
* :mod:`hdc_tb.model`: configuration, scoreboard (``hdcref``) and region allocator;
* :mod:`hdc_tb.regs`: v1 register offsets, opcodes and exception codes;
* :mod:`hdc_tb.cycles`: the cycle formulas of v2 (docs/microarchitecture.md section 12, P4.3);
* :mod:`hdc_tb.trace`: the pin trace replayed on xsim (``HDC_TRACE``, P4.4).
"""

from . import regs
from .env import CLOCK_PERIOD_NS, PORTS, HdcEnv, Ports, ports_for_rtl
from .model import Allocator, HdcConfig, Mismatch, SpmModel
from .protocol import (
    BusyCounter,
    HdcError,
    HdcTimeout,
    InstrRecord,
    Protocol,
    ProtocolError,
    Status,
    V1SafeProtocol,
    V2Protocol,
    is_v2_hardware,
    make_protocol,
)

__all__ = ["CLOCK_PERIOD_NS", "PORTS", "Allocator", "BusyCounter", "HdcConfig", "HdcEnv",
           "HdcError", "HdcTimeout",
           "InstrRecord",
           "Mismatch", "Ports", "Protocol", "ProtocolError", "SpmModel", "Status",
           "V1SafeProtocol", "V2Protocol", "is_v2_hardware", "make_protocol", "ports_for_rtl",
           "regs"]
