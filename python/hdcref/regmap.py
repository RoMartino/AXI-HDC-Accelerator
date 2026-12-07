# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
#
# GENERATED FILE - DO NOT EDIT. Source: rtl/regmap.yaml.
# Written by scripts/gen_regmap.py: change the YAML and run
# `python3 scripts/gen_regmap.py`; `--check` verifies this file.
"""AXI4-Lite register map of the AXI-HDC-Accelerator, hardware version 2.0.0.

Byte offsets of the registers (``STATUS``), bit fields (``STATUS_DONE``), constant values
(``ID_MAGIC_VALUE``), enumerations (``Opcode``, ``ExcCode``, ...) and a description of every
word of the map (``REGISTERS``). The meaning of each register is documented in
``docs/register-map.md``.
"""

from __future__ import annotations

from enum import IntEnum
from typing import Dict, FrozenSet, NamedTuple, Optional, Tuple

HW_VERSION = (2, 0, 0)
MAP_BYTES = 0x80
NUM_WORDS = 32
DECODE_BITS = 12
NEW_REGISTERS_WINDOW = (0x4C, 0x78)


class Field(NamedTuple):
    """A bit field of a register."""

    register: str
    name: str
    lsb: int
    width: int
    access: str  # rw, ro, w1c, w1p or cmd
    reset: Optional[int]  # None when the field reports a generic
    soft_reset: Optional[str]  # keep, clear or None (constants, generics, w1p)
    generic: Optional[str]

    def mask(self) -> int:
        """Return the mask of the field in the register word."""
        return ((1 << self.width) - 1) << self.lsb

    def get(self, word: int) -> int:
        """Return the value of the field in a register word."""
        return (word & self.mask()) >> self.lsb

    def put(self, value: int) -> int:
        """Return a register word with the field set to ``value`` and the other bits 0.

        Raises
        ------
        ValueError
            If ``value`` is negative or does not fit the field.
        """
        if not 0 <= value < (1 << self.width):
            raise ValueError(
                f"{value} does not fit {self.register}.{self.name} ({self.width} bits)"
            )
        return value << self.lsb


class Register(NamedTuple):
    """A 32-bit word of the map (register, reserved register or unused word)."""

    name: str  # RESERVED for an unused word
    offset: int
    reserved: bool  # reads 0, a write answers SLVERR
    reset: int  # bits that report a generic count as 0
    generic_mask: int
    rw_mask: int
    ro_mask: int
    w1c_mask: int
    w1p_mask: int
    cmd_mask: int
    soft_reset_mask: int
    fields: Tuple[Field, ...]


class Opcode(IntEnum):
    """Enumeration opcode (8 bits).

    Values written to INSTR. Every opcode is a single bit; any other value raises
    ILLEGAL_INSTRUCTION. `uses` lists the registers the instruction reads (captured when it is
    accepted) and the role of each one: RS2 is an address for BIND, BUNDLE, SIM and SEARCH and a
    scalar for CLIP and PERM.
    """

    BIND = 0x01
    BUNDLE = 0x02
    CLIP = 0x04
    PERM = 0x08
    SIM = 0x10
    SEARCH = 0x20
    MEMLD = 0x40
    MEMSTR = 0x80


class ExcCode(IntEnum):
    """Enumeration exc_code (16 bits).

    Exception codes read in EXC_CODE. The checks run when an instruction is accepted, in the
    order of `priority` (operands in the order RS1, RS2, RD); the first failing check gives the
    code. TLAST_MISMATCH is raised at the end of a MEMLD. Retired codes were defined by v1 and
    are never raised by v2; their values are not reused.
    """

    NONE = 0x0000
    ILLEGAL_INSTRUCTION = 0x0002
    LOAD_MISALIGNED = 0x0004
    LOAD_ERROR = 0x0005
    STORE_MISALIGNED = 0x0006
    STORE_ERROR = 0x0007
    ECALL = 0x000B
    ILLEGAL_VECTOR_SIZE = 0x0100
    ILLEGAL_ADDRESS = 0x0101
    SCRATCHPAD_OVERFLOW = 0x0102
    READ_SAME_SCRATCHPAD = 0x0103
    WRITE_SAME_SCRATCHPAD = 0x0104
    ILLEGAL_OPERAND = 0x0105
    TLAST_MISMATCH = 0x0106
    SPM_A_OVERFLOW_RS1 = 0x0110
    SPM_A_OVERFLOW_RS2 = 0x0111
    SPM_A_OVERFLOW_RD = 0x0112
    SPM_B_OVERFLOW_RS1 = 0x0120
    SPM_B_OVERFLOW_RS2 = 0x0121
    SPM_B_OVERFLOW_RD = 0x0122
    SPM_C_OVERFLOW_RS1 = 0x0130
    SPM_C_OVERFLOW_RS2 = 0x0131
    SPM_C_OVERFLOW_RD = 0x0132
    SPM_D_OVERFLOW_RS1 = 0x0140
    SPM_D_OVERFLOW_RS2 = 0x0141
    SPM_D_OVERFLOW_RD = 0x0142


class ExcOperand(IntEnum):
    """Enumeration exc_operand (4 bits).

    Operand that failed the check, read in EXC_INFO.operand: the word index (offset / 4) of the
    register that holds it. READ_SAME_SCRATCHPAD reports RS2, WRITE_SAME_SCRATCHPAD reports RD.
    """

    HVSIZE = 0x00
    RS1 = 0x02
    RS2 = 0x03
    RD = 0x04
    INSTR = 0x05
    HVCLASS = 0x06
    RSIZE = 0x08
    WSIZE = 0x09


# Registers each value reads and their role (see OPERAND_ROLES), in order.
OPCODE_USES: Dict[Opcode, Dict[str, str]] = {
    Opcode.BIND: {
        "HVSIZE": "size",
        "RS1": "src_hv",
        "RS2": "src_hv",
        "RD": "dst_hv",
    },
    Opcode.BUNDLE: {
        "HVSIZE": "size",
        "RS1": "src_counters",
        "RS2": "src_hv",
        "RD": "dst_counters",
    },
    Opcode.CLIP: {
        "HVSIZE": "size",
        "RS1": "src_counters",
        "RS2": "scalar",
        "RD": "dst_hv",
    },
    Opcode.PERM: {
        "HVSIZE": "size",
        "RS1": "src_hv",
        "RS2": "scalar",
        "RD": "dst_hv",
    },
    Opcode.SIM: {
        "HVSIZE": "size",
        "RS1": "src_hv",
        "RS2": "src_hv",
        "RD": "dst_word",
    },
    Opcode.SEARCH: {
        "HVSIZE": "size",
        "HVCLASS": "count",
        "RS1": "src_hv",
        "RS2": "src_classes",
        "RD": "dst_word",
    },
    Opcode.MEMLD: {
        "WSIZE": "size",
        "RS1": "dst_buffer",
    },
    Opcode.MEMSTR: {
        "RSIZE": "size",
        "RS1": "src_buffer",
    },
}

# Values defined by v1 and never raised by v2.
EXC_CODE_RETIRED: FrozenSet[ExcCode] = frozenset(
    (
        ExcCode.LOAD_MISALIGNED,
        ExcCode.LOAD_ERROR,
        ExcCode.STORE_MISALIGNED,
        ExcCode.STORE_ERROR,
        ExcCode.ECALL,
        ExcCode.SPM_A_OVERFLOW_RS1,
        ExcCode.SPM_A_OVERFLOW_RS2,
        ExcCode.SPM_A_OVERFLOW_RD,
        ExcCode.SPM_B_OVERFLOW_RS1,
        ExcCode.SPM_B_OVERFLOW_RS2,
        ExcCode.SPM_B_OVERFLOW_RD,
        ExcCode.SPM_C_OVERFLOW_RS1,
        ExcCode.SPM_C_OVERFLOW_RS2,
        ExcCode.SPM_C_OVERFLOW_RD,
        ExcCode.SPM_D_OVERFLOW_RS1,
        ExcCode.SPM_D_OVERFLOW_RS2,
        ExcCode.SPM_D_OVERFLOW_RD,
    )
)

# Order of the checks: the first failing one gives the value.
EXC_CODE_PRIORITY: Tuple[ExcCode, ...] = (
    ExcCode.ILLEGAL_INSTRUCTION,
    ExcCode.ILLEGAL_VECTOR_SIZE,
    ExcCode.ILLEGAL_ADDRESS,
    ExcCode.SCRATCHPAD_OVERFLOW,
    ExcCode.ILLEGAL_OPERAND,
    ExcCode.READ_SAME_SCRATCHPAD,
    ExcCode.WRITE_SAME_SCRATCHPAD,
)

# Operands each value can report.
EXC_CODE_OPERANDS: Dict[ExcCode, Tuple[str, ...]] = {
    ExcCode.ILLEGAL_INSTRUCTION: ("INSTR",),
    ExcCode.ILLEGAL_VECTOR_SIZE: ("HVSIZE", "WSIZE", "RSIZE"),
    ExcCode.ILLEGAL_ADDRESS: ("RS1", "RS2", "RD"),
    ExcCode.SCRATCHPAD_OVERFLOW: ("RS1", "RS2", "RD"),
    ExcCode.READ_SAME_SCRATCHPAD: ("RS2",),
    ExcCode.WRITE_SAME_SCRATCHPAD: ("RD",),
    ExcCode.ILLEGAL_OPERAND: ("RS2", "HVCLASS"),
    ExcCode.TLAST_MISMATCH: ("WSIZE",),
}

# Roles of the registers in the *_USES tables.
OPERAND_ROLES: Dict[str, str] = {
    "size": "byte count of the operation (HVSIZE, or WSIZE/RSIZE for MEMLD/MEMSTR)",
    "count": "number of classes (HVCLASS)",
    "scalar": "integer operand, not an address (RS2: N for CLIP, k for PERM)",
    "src_hv": "address of a source hypervector; footprint HVSIZE",
    "src_counters": "address of a source counter block; footprint HVSIZE*COUNTER_BITS",
    "src_classes": "address of HVCLASS consecutive source hypervectors; footprint HVCLASS*HVSIZE",
    "src_buffer": "address of the bytes MEMSTR reads; footprint RSIZE",
    "dst_hv": "address of the destination hypervector; footprint HVSIZE",
    "dst_counters": "address of the destination counter block; footprint HVSIZE*COUNTER_BITS",
    "dst_word": "address of a 32-bit result (row aligned); footprint 4",
    "dst_buffer": "address of the bytes MEMLD writes; footprint WSIZE",
}

# Byte offsets of the registers.
HVSIZE = 0x00
RS1 = 0x08
RS2 = 0x0C
RD = 0x10
INSTR = 0x14
HVCLASS = 0x18
RSIZE = 0x20
WSIZE = 0x24
SIMD = 0x2C
SPM_NUM = 0x30
PERF_BUNDLE = 0x34
PERF_BIND = 0x38
PERF_SIM = 0x3C
PERF_CLIP = 0x40
PERF_PERM = 0x44
PERF_SEARCH = 0x48
ID = 0x4C
VERSION = 0x50
CONFIG = 0x54
STATUS = 0x58
CONTROL = 0x5C
EXC_CODE = 0x60
SEARCH_DIST = 0x64
SEARCH_IDX = 0x68
EXC_INFO = 0x6C
TEST = 0x7C

# Bit fields and constant values.
HVSIZE_BYTES = Field("HVSIZE", "bytes", 0, 32, "rw", 0x00, "keep", None)
RS1_ADDRESS = Field("RS1", "address", 0, 32, "rw", 0x00, "keep", None)
RS2_VALUE = Field("RS2", "value", 0, 32, "rw", 0x00, "keep", None)
RD_ADDRESS = Field("RD", "address", 0, 32, "rw", 0x00, "keep", None)
INSTR_OPCODE = Field("INSTR", "opcode", 0, 32, "cmd", 0x00, "clear", None)
HVCLASS_COUNT = Field("HVCLASS", "count", 0, 32, "rw", 0x00, "keep", None)
RSIZE_BYTES = Field("RSIZE", "bytes", 0, 32, "rw", 0x00, "keep", None)
WSIZE_BYTES = Field("WSIZE", "bytes", 0, 32, "rw", 0x00, "keep", None)
SIMD_VALUE = Field("SIMD", "value", 0, 32, "ro", None, None, "SIMD")
SPM_NUM_VALUE = Field("SPM_NUM", "value", 0, 32, "ro", None, None, "SPM_NUM")
PERF_BUNDLE_CYCLES = Field("PERF_BUNDLE", "cycles", 0, 32, "ro", 0x00, "keep", None)
PERF_BIND_CYCLES = Field("PERF_BIND", "cycles", 0, 32, "ro", 0x00, "keep", None)
PERF_SIM_CYCLES = Field("PERF_SIM", "cycles", 0, 32, "ro", 0x00, "keep", None)
PERF_CLIP_CYCLES = Field("PERF_CLIP", "cycles", 0, 32, "ro", 0x00, "keep", None)
PERF_PERM_CYCLES = Field("PERF_PERM", "cycles", 0, 32, "ro", 0x00, "keep", None)
PERF_SEARCH_CYCLES = Field("PERF_SEARCH", "cycles", 0, 32, "ro", 0x00, "keep", None)
ID_MAGIC = Field("ID", "magic", 0, 32, "ro", 0x48444341, None, None)
ID_MAGIC_VALUE = 0x48444341
VERSION_PATCH = Field("VERSION", "patch", 0, 8, "ro", 0x00, None, None)
VERSION_PATCH_VALUE = 0x00
VERSION_MINOR = Field("VERSION", "minor", 8, 8, "ro", 0x00, None, None)
VERSION_MINOR_VALUE = 0x00
VERSION_MAJOR = Field("VERSION", "major", 16, 8, "ro", 0x02, None, None)
VERSION_MAJOR_VALUE = 0x02
CONFIG_SIMD = Field("CONFIG", "simd", 0, 8, "ro", None, None, "SIMD")
CONFIG_SPM_NUM = Field("CONFIG", "spm_num", 8, 8, "ro", None, None, "SPM_NUM")
CONFIG_COUNTER_BITS = Field("CONFIG", "counter_bits", 16, 8, "ro", None, None, "COUNTER_BITS")
CONFIG_ADDR_WIDTH = Field("CONFIG", "addr_width", 24, 6, "ro", None, None, "ADDR_WIDTH")
CONFIG_PERF_COUNTERS = Field("CONFIG", "perf_counters", 31, 1, "ro", None, None, "PERF_COUNTERS")
STATUS_BUSY = Field("STATUS", "busy", 0, 1, "ro", 0x00, "clear", None)
STATUS_DONE = Field("STATUS", "done", 1, 1, "w1c", 0x00, "clear", None)
STATUS_ERROR = Field("STATUS", "error", 2, 1, "w1c", 0x00, "clear", None)
STATUS_OVERFLOW = Field("STATUS", "overflow", 3, 1, "w1c", 0x00, "clear", None)
STATUS_REJECTED = Field("STATUS", "rejected", 4, 1, "w1c", 0x00, "clear", None)
CONTROL_SOFT_RESET = Field("CONTROL", "soft_reset", 0, 1, "w1p", 0x00, None, None)
CONTROL_IRQ_EN_DONE = Field("CONTROL", "irq_en_done", 1, 1, "rw", 0x00, "keep", None)
CONTROL_IRQ_EN_ERROR = Field("CONTROL", "irq_en_error", 2, 1, "rw", 0x00, "keep", None)
CONTROL_PERF_CLEAR = Field("CONTROL", "perf_clear", 3, 1, "w1p", 0x00, None, None)
EXC_CODE_CODE = Field("EXC_CODE", "code", 0, 16, "ro", 0x00, "clear", None)
SEARCH_DIST_DISTANCE = Field("SEARCH_DIST", "distance", 0, 32, "ro", 0x00, "clear", None)
SEARCH_IDX_INDEX = Field("SEARCH_IDX", "index", 0, 32, "ro", 0x00, "clear", None)
EXC_INFO_OPCODE = Field("EXC_INFO", "opcode", 0, 8, "ro", 0x00, "clear", None)
EXC_INFO_OPERAND = Field("EXC_INFO", "operand", 8, 4, "ro", 0x00, "clear", None)
TEST_VALUE = Field("TEST", "value", 0, 32, "rw", 0x00, "keep", None)

# Every word of the map in offset order, reserved and unused words included.
REGISTERS: Tuple[Register, ...] = (
    Register(
        "HVSIZE",
        0x00,
        False,
        0x00000000,
        0x00000000,
        0xFFFFFFFF,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        (HVSIZE_BYTES,),
    ),
    Register(
        "HVTYPE",
        0x04,
        True,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        (),
    ),
    Register(
        "RS1",
        0x08,
        False,
        0x00000000,
        0x00000000,
        0xFFFFFFFF,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        (RS1_ADDRESS,),
    ),
    Register(
        "RS2",
        0x0C,
        False,
        0x00000000,
        0x00000000,
        0xFFFFFFFF,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        (RS2_VALUE,),
    ),
    Register(
        "RD",
        0x10,
        False,
        0x00000000,
        0x00000000,
        0xFFFFFFFF,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        (RD_ADDRESS,),
    ),
    Register(
        "INSTR",
        0x14,
        False,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        0xFFFFFFFF,
        0xFFFFFFFF,
        (INSTR_OPCODE,),
    ),
    Register(
        "HVCLASS",
        0x18,
        False,
        0x00000000,
        0x00000000,
        0xFFFFFFFF,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        (HVCLASS_COUNT,),
    ),
    Register(
        "HDC_REQ",
        0x1C,
        True,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        (),
    ),
    Register(
        "RSIZE",
        0x20,
        False,
        0x00000000,
        0x00000000,
        0xFFFFFFFF,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        (RSIZE_BYTES,),
    ),
    Register(
        "WSIZE",
        0x24,
        False,
        0x00000000,
        0x00000000,
        0xFFFFFFFF,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        (WSIZE_BYTES,),
    ),
    Register(
        "INTERRUPT",
        0x28,
        True,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        (),
    ),
    Register(
        "SIMD",
        0x2C,
        False,
        0x00000000,
        0xFFFFFFFF,
        0x00000000,
        0xFFFFFFFF,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        (SIMD_VALUE,),
    ),
    Register(
        "SPM_NUM",
        0x30,
        False,
        0x00000000,
        0xFFFFFFFF,
        0x00000000,
        0xFFFFFFFF,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        (SPM_NUM_VALUE,),
    ),
    Register(
        "PERF_BUNDLE",
        0x34,
        False,
        0x00000000,
        0x00000000,
        0x00000000,
        0xFFFFFFFF,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        (PERF_BUNDLE_CYCLES,),
    ),
    Register(
        "PERF_BIND",
        0x38,
        False,
        0x00000000,
        0x00000000,
        0x00000000,
        0xFFFFFFFF,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        (PERF_BIND_CYCLES,),
    ),
    Register(
        "PERF_SIM",
        0x3C,
        False,
        0x00000000,
        0x00000000,
        0x00000000,
        0xFFFFFFFF,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        (PERF_SIM_CYCLES,),
    ),
    Register(
        "PERF_CLIP",
        0x40,
        False,
        0x00000000,
        0x00000000,
        0x00000000,
        0xFFFFFFFF,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        (PERF_CLIP_CYCLES,),
    ),
    Register(
        "PERF_PERM",
        0x44,
        False,
        0x00000000,
        0x00000000,
        0x00000000,
        0xFFFFFFFF,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        (PERF_PERM_CYCLES,),
    ),
    Register(
        "PERF_SEARCH",
        0x48,
        False,
        0x00000000,
        0x00000000,
        0x00000000,
        0xFFFFFFFF,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        (PERF_SEARCH_CYCLES,),
    ),
    Register(
        "ID",
        0x4C,
        False,
        0x48444341,
        0x00000000,
        0x00000000,
        0xFFFFFFFF,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        (ID_MAGIC,),
    ),
    Register(
        "VERSION",
        0x50,
        False,
        0x00020000,
        0x00000000,
        0x00000000,
        0x00FFFFFF,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        (VERSION_PATCH, VERSION_MINOR, VERSION_MAJOR),
    ),
    Register(
        "CONFIG",
        0x54,
        False,
        0x00000000,
        0xBFFFFFFF,
        0x00000000,
        0xBFFFFFFF,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        (CONFIG_SIMD, CONFIG_SPM_NUM, CONFIG_COUNTER_BITS, CONFIG_ADDR_WIDTH, CONFIG_PERF_COUNTERS),
    ),
    Register(
        "STATUS",
        0x58,
        False,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000001,
        0x0000001E,
        0x00000000,
        0x00000000,
        0x0000001F,
        (STATUS_BUSY, STATUS_DONE, STATUS_ERROR, STATUS_OVERFLOW, STATUS_REJECTED),
    ),
    Register(
        "CONTROL",
        0x5C,
        False,
        0x00000000,
        0x00000000,
        0x00000006,
        0x00000000,
        0x00000000,
        0x00000009,
        0x00000000,
        0x00000000,
        (CONTROL_SOFT_RESET, CONTROL_IRQ_EN_DONE, CONTROL_IRQ_EN_ERROR, CONTROL_PERF_CLEAR),
    ),
    Register(
        "EXC_CODE",
        0x60,
        False,
        0x00000000,
        0x00000000,
        0x00000000,
        0x0000FFFF,
        0x00000000,
        0x00000000,
        0x00000000,
        0x0000FFFF,
        (EXC_CODE_CODE,),
    ),
    Register(
        "SEARCH_DIST",
        0x64,
        False,
        0x00000000,
        0x00000000,
        0x00000000,
        0xFFFFFFFF,
        0x00000000,
        0x00000000,
        0x00000000,
        0xFFFFFFFF,
        (SEARCH_DIST_DISTANCE,),
    ),
    Register(
        "SEARCH_IDX",
        0x68,
        False,
        0x00000000,
        0x00000000,
        0x00000000,
        0xFFFFFFFF,
        0x00000000,
        0x00000000,
        0x00000000,
        0xFFFFFFFF,
        (SEARCH_IDX_INDEX,),
    ),
    Register(
        "EXC_INFO",
        0x6C,
        False,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000FFF,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000FFF,
        (EXC_INFO_OPCODE, EXC_INFO_OPERAND),
    ),
    Register(
        "RESERVED",
        0x70,
        True,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        (),
    ),
    Register(
        "RESERVED",
        0x74,
        True,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        (),
    ),
    Register(
        "RESERVED",
        0x78,
        True,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        (),
    ),
    Register(
        "TEST",
        0x7C,
        False,
        0x00000000,
        0x00000000,
        0xFFFFFFFF,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        (TEST_VALUE,),
    ),
)
BY_NAME: Dict[str, Register] = {r.name: r for r in REGISTERS if r.fields}
BY_OFFSET: Dict[int, Register] = {r.offset: r for r in REGISTERS}


def pack_simd(simd: int) -> int:
    """Return the SIMD word for the given generic values.

    Raises
    ------
    ValueError
        If a value does not fit its field.
    """
    word = 0x00000000
    word |= SIMD_VALUE.put(simd)
    return word


def pack_spm_num(spm_num: int) -> int:
    """Return the SPM_NUM word for the given generic values.

    Raises
    ------
    ValueError
        If a value does not fit its field.
    """
    word = 0x00000000
    word |= SPM_NUM_VALUE.put(spm_num)
    return word


def pack_config(
    simd: int,
    spm_num: int,
    counter_bits: int,
    addr_width: int,
    perf_counters: bool,
) -> int:
    """Return the CONFIG word for the given generic values.

    Raises
    ------
    ValueError
        If a value does not fit its field.
    """
    word = 0x00000000
    word |= CONFIG_SIMD.put(simd)
    word |= CONFIG_SPM_NUM.put(spm_num)
    word |= CONFIG_COUNTER_BITS.put(counter_bits)
    word |= CONFIG_ADDR_WIDTH.put(addr_width)
    word |= CONFIG_PERF_COUNTERS.put(int(bool(perf_counters)))
    return word
