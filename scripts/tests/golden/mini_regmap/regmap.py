# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
#
# GENERATED FILE - DO NOT EDIT. Source: scripts/tests/data/mini_regmap.yaml.
# Written by scripts/gen_regmap.py: change the YAML and run
# `python3 scripts/gen_regmap.py`; `--check` verifies this file.
"""AXI4-Lite register map of the AXI-HDC-Accelerator, hardware version 1.2.3.

Byte offsets of the registers (``STATUS``), bit fields (``STATUS_DONE``), constant values
(``ID_MAGIC_VALUE``), enumerations (``Opcode``, ``ExcCode``, ...) and a description of every
word of the map (``REGISTERS``). The meaning of each register is documented in
``docs/register-map.md``.
"""

from __future__ import annotations

from enum import IntEnum
from typing import Dict, FrozenSet, NamedTuple, Optional, Tuple

HW_VERSION = (1, 2, 3)
MAP_BYTES = 0x20
NUM_WORDS = 8
DECODE_BITS = 8
NEW_REGISTERS_WINDOW = (0x10, 0x18)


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


class Op(IntEnum):
    """Enumeration op (4 bits).

    Operations.
    """

    ADD = 0x01
    COPY = 0x04


class Err(IntEnum):
    """Enumeration err (8 bits).

    Error codes.
    """

    NONE = 0x00
    OLD = 0x07
    BAD_OP = 0x10
    BAD_SIZE = 0x11


class Which(IntEnum):
    """Enumeration which (3 bits).

    Operand index.
    """

    SIZE = 0x00
    ADDR = 0x01


# Registers each value reads and their role (see OPERAND_ROLES), in order.
OP_USES: Dict[Op, Dict[str, str]] = {
    Op.ADD: {
        "SIZE": "size",
        "ADDR": "src_hv",
    },
    Op.COPY: {
        "ADDR": "dst_buffer",
    },
}

# Values defined by v1 and never raised by v2.
ERR_RETIRED: FrozenSet[Err] = frozenset(
    (
        Err.OLD,
    )
)

# Order of the checks: the first failing one gives the value.
ERR_PRIORITY: Tuple[Err, ...] = (
    Err.BAD_OP,
    Err.BAD_SIZE,
)

# Operands each value can report.
ERR_OPERANDS: Dict[Err, Tuple[str, ...]] = {
    Err.BAD_OP: ("CMD",),
    Err.BAD_SIZE: ("SIZE", "ADDR"),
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
SIZE = 0x00
ADDR = 0x04
CMD = 0x08
VERSION = 0x10
STATE = 0x14
SCRATCH = 0x1C

# Bit fields and constant values.
SIZE_BYTES = Field("SIZE", "bytes", 0, 16, "rw", 0x40, "keep", None)
ADDR_ADDRESS = Field("ADDR", "address", 2, 30, "rw", 0x00, "keep", None)
CMD_OP = Field("CMD", "op", 0, 4, "cmd", 0x00, "clear", None)
VERSION_PATCH = Field("VERSION", "patch", 0, 8, "ro", 0x03, None, None)
VERSION_PATCH_VALUE = 0x03
VERSION_MINOR = Field("VERSION", "minor", 8, 8, "ro", 0x02, None, None)
VERSION_MINOR_VALUE = 0x02
VERSION_MAJOR = Field("VERSION", "major", 16, 8, "ro", 0x01, None, None)
VERSION_MAJOR_VALUE = 0x01
STATE_BUSY = Field("STATE", "busy", 0, 1, "ro", 0x00, "clear", None)
STATE_FAIL = Field("STATE", "fail", 1, 1, "w1c", 0x00, "clear", None)
STATE_GO = Field("STATE", "go", 2, 1, "w1p", 0x00, None, None)
STATE_CODE = Field("STATE", "code", 8, 8, "ro", 0x00, "clear", None)
STATE_LANES = Field("STATE", "lanes", 24, 4, "ro", None, None, "LANES")
STATE_FAST = Field("STATE", "fast", 31, 1, "ro", None, None, "FAST")
SCRATCH_VALUE = Field("SCRATCH", "value", 0, 32, "rw", 0xCAFE, "keep", None)

# Every word of the map in offset order, reserved and unused words included.
REGISTERS: Tuple[Register, ...] = (
    Register(
        "SIZE",
        0x00,
        False,
        0x00000040,
        0x00000000,
        0x0000FFFF,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        (SIZE_BYTES,),
    ),
    Register(
        "ADDR",
        0x04,
        False,
        0x00000000,
        0x00000000,
        0xFFFFFFFC,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        (ADDR_ADDRESS,),
    ),
    Register(
        "CMD",
        0x08,
        False,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        0x0000000F,
        0x0000000F,
        (CMD_OP,),
    ),
    Register(
        "OLDREG",
        0x0C,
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
        "VERSION",
        0x10,
        False,
        0x00010203,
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
        "STATE",
        0x14,
        False,
        0x00000000,
        0x8F000000,
        0x00000000,
        0x8F00FF01,
        0x00000002,
        0x00000004,
        0x00000000,
        0x0000FF03,
        (STATE_BUSY, STATE_FAIL, STATE_GO, STATE_CODE, STATE_LANES, STATE_FAST),
    ),
    Register(
        "RESERVED",
        0x18,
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
        "SCRATCH",
        0x1C,
        False,
        0x0000CAFE,
        0x00000000,
        0xFFFFFFFF,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        0x00000000,
        (SCRATCH_VALUE,),
    ),
)
BY_NAME: Dict[str, Register] = {r.name: r for r in REGISTERS if r.fields}
BY_OFFSET: Dict[int, Register] = {r.offset: r for r in REGISTERS}


def pack_state(lanes: int, fast: bool) -> int:
    """Return the STATE word for the given generic values.

    Raises
    ------
    ValueError
        If a value does not fit its field.
    """
    word = 0x00000000
    word |= STATE_LANES.put(lanes)
    word |= STATE_FAST.put(int(bool(fast)))
    return word
