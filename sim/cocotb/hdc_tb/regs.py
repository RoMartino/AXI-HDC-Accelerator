# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""AXI4-Lite register map, opcodes and exception codes of the v1 accelerator.

Source: ``hdl/Controllers/axi_regs.vhd`` (write decode l.296-420, read mux l.546-585),
``hdl/Packages/HDC_PKG.vhd`` (opcode bit positions, exception codes) and the v1 driver
``lib/inc/config.hpp``. Contract K4 keeps the v1 offsets 0x00-0x48 and 0x7C unchanged in v2;
the new v2 registers (0x4C-0x78) are defined by P4 in ``rtl/regmap.yaml`` and will be read from
the generated ``hdcref.regmap`` module.
"""

from __future__ import annotations

# --- register offsets (bytes) ------------------------------------------------------------------
HVSIZE = 0x00       # vector size in bytes (D / 8)
HVTYPE = 0x04       # written by nobody, read by nobody in the v1 RTL
RS1 = 0x08          # source 1 address (bank = addr >> ADDR_WIDTH)
RS2 = 0x0C          # source 2 address, or the scalar operand of CLIP (N) and PERM (k)
RD = 0x10           # destination address
INSTR = 0x14        # one-hot opcode; writing it issues the instruction (reads back 0)
HVCLASS = 0x18      # SEARCH: size of the associative memory in bytes (classes x HVSIZE)
HDC_REQ = 0x1C      # unused by the v1 RTL
RSIZE = 0x20        # MEMSTR size in bytes
WSIZE = 0x24        # MEMLD size in bytes
INTERRUPT = 0x28    # bit 1: clear done (the driver writes 0x2 then 0x1 after every instruction)
SIMD = 0x2C         # read only: SIMD generic
SPM_NUM = 0x30      # read only: SPM_NUM generic
PERF_BUNDLE = 0x34  # read only: cycles of the last BUNDLE (PERFORMANCE_COUNTER = true)
PERF_BIND = 0x38
PERF_SIM = 0x3C
PERF_CLIP = 0x40
PERF_PERM = 0x44
PERF_SEARCH = 0x48
TEST = 0x7C         # scratch register

# --- opcodes (one-hot, HDC_PKG bit positions) --------------------------------------------------
OP_BIND = 0x01
OP_BUNDLE = 0x02
OP_CLIP = 0x04
OP_PERM = 0x08
OP_SIM = 0x10
OP_SEARCH = 0x20
OP_MEMLD = 0x40
OP_MEMSTR = 0x80

OPCODES = {
    "bind": OP_BIND, "bundle": OP_BUNDLE, "clip": OP_CLIP, "permute": OP_PERM,
    "sim": OP_SIM, "search": OP_SEARCH, "memld": OP_MEMLD, "memstr": OP_MEMSTR,
}

PERF_COUNTERS = {
    "bind": PERF_BIND, "bundle": PERF_BUNDLE, "clip": PERF_CLIP, "permute": PERF_PERM,
    "sim": PERF_SIM, "search": PERF_SEARCH,
}

# --- exception codes (HDC_PKG.vhd) -------------------------------------------------------------
EXC_ILLEGAL_VECTOR_SIZE = 0x100
EXC_ILLEGAL_ADDRESS = 0x101
EXC_SCRATCHPAD_OVERFLOW = 0x102
EXC_READ_SAME_SCRATCHPAD = 0x103
EXC_WRITE_SAME_SCRATCHPAD = 0x104

# --- INTERRUPT register values written by the v1 driver ----------------------------------------
INTERRUPT_CLEAR_DONE = 0x2
INTERRUPT_ENABLE = 0x1
