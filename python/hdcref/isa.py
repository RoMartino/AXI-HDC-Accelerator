# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""The operand checks of the v2 ISA: which exception an instruction raises, if any.

This is the executable form of the exception rules of the design (section 4) and of
``rtl/regmap.yaml``: the RTL (``rtl/core/hdc_issue.vhd``), the C++ library and the tests apply the
same checks, in the same order, to the same operands. Everything the rules need comes from
:mod:`hdcref.regmap`: the opcodes, the role of every operand register of each opcode
(``OPCODE_USES``), the exception codes, their priority (``EXC_CODE_PRIORITY``) and the operand
reported in EXC_INFO.

Checks, in priority order (the first failing one gives the exception; within one check the
operands are taken in the order RS1, RS2, RD):

1. ``ILLEGAL_INSTRUCTION`` (INSTR): the 32-bit value written to INSTR is not one of the eight
   one-hot opcodes.
2. ``ILLEGAL_VECTOR_SIZE`` (HVSIZE, WSIZE or RSIZE, the ``size`` operand of the opcode): zero,
   not a multiple of the row (``4 * simd`` bytes) or larger than a bank (``2**aw`` bytes).
3. ``ILLEGAL_ADDRESS`` (RS1, RS2, RD): an address operand selects no bank
   (``address >> aw >= spm_num``) or its offset in the bank is not a multiple of the row.
4. ``SCRATCHPAD_OVERFLOW`` (RS1, RS2, RD): the footprint of an address operand ends beyond its
   bank (ending exactly at the end is legal). Footprints: HVSIZE (hypervector),
   ``HVSIZE * cb`` (counter block), ``HVCLASS * HVSIZE`` (classes of SEARCH), 4 bytes (SIM and
   SEARCH result), WSIZE / RSIZE (MEMLD / MEMSTR buffer); computed without wrap-around.
5. ``ILLEGAL_OPERAND``: CLIP with ``N = RS2 >= 2**cb`` (RS2), SEARCH with ``HVCLASS = 0``
   (HVCLASS).
6. ``READ_SAME_SCRATCHPAD`` (RS2): the two sources of BIND, BUNDLE, SIM or SEARCH are in the
   same bank.
7. ``WRITE_SAME_SCRATCHPAD`` (RD): the footprint of RD overlaps a source footprint, except for
   the exact aliases the ISA allows: BIND ``RD = RS1`` or ``RD = RS2``, BUNDLE ``RD = RS1``
   (accumulation in place), SIM and SEARCH ``RD`` = the base address of a source. PERM in
   place, CLIP with RD inside the counters and every partial overlap raise it. RD in the same
   bank as a source without overlap is legal.

PERM's ``k`` (RS2) is any 32-bit value (taken modulo the number of rows); CLIP's ``N = 0`` is
legal.
"""

from __future__ import annotations

from typing import Dict, Mapping, NamedTuple, Optional, Tuple

from . import regmap
from .regmap import ExcCode, ExcOperand, Opcode

OPERAND_REGISTERS = ("HVSIZE", "RS1", "RS2", "RD", "HVCLASS", "RSIZE", "WSIZE")
"""Registers an instruction reads (captured when it is accepted)."""

_ADDRESS_ORDER = ("RS1", "RS2", "RD")
_SOURCES = ("src_hv", "src_counters", "src_classes", "src_buffer")


class Config(NamedTuple):
    """Generics of the accelerator that the checks depend on."""

    simd: int
    spm_num: int
    cb: int
    aw: int

    @property
    def row_bytes(self) -> int:
        """Bytes of a scratchpad row."""
        return 4 * self.simd

    @property
    def bank_bytes(self) -> int:
        """Bytes of a bank."""
        return 1 << self.aw


class Exception_(NamedTuple):
    """An exception: the code (EXC_CODE) and the operand that failed (EXC_INFO.operand)."""

    code: ExcCode
    operand: ExcOperand


def decode_opcode(instr: int) -> Optional[Opcode]:
    """Return the opcode written to INSTR, or None if the value is not one of the eight."""
    try:
        return Opcode(instr)
    except ValueError:
        return None


def footprint(role: str, regs: Mapping[str, int], cfg: Config) -> int:
    """Bytes an operand of ``role`` covers from its address (no wrap-around)."""
    hvsize = regs.get("HVSIZE", 0)
    return {
        "src_hv": hvsize, "dst_hv": hvsize,
        "src_counters": hvsize * cfg.cb, "dst_counters": hvsize * cfg.cb,
        "src_classes": regs.get("HVCLASS", 0) * hvsize,
        "dst_word": 4,
        "src_buffer": regs.get("RSIZE", 0), "dst_buffer": regs.get("WSIZE", 0),
    }[role]


def _bank(address: int, cfg: Config) -> int:
    return address >> cfg.aw


def _offset(address: int, cfg: Config) -> int:
    return address & (cfg.bank_bytes - 1)


def _overlap(a: int, la: int, b: int, lb: int, cfg: Config) -> bool:
    """Footprints [a, a + la) and [b, b + lb) share a byte (same bank, both inside it)."""
    if _bank(a, cfg) != _bank(b, cfg) or la == 0 or lb == 0:
        return False
    oa, ob = _offset(a, cfg), _offset(b, cfg)
    return oa < ob + lb and ob < oa + la


def _exact_alias_allowed(opcode: Opcode, source: str) -> bool:
    """Tell whether the ISA allows RD at exactly the base address of this source."""
    if opcode == Opcode.BIND:
        return source in ("RS1", "RS2")
    if opcode == Opcode.BUNDLE:
        return source == "RS1"
    return opcode in (Opcode.SIM, Opcode.SEARCH)


def check(instr: int, regs: Mapping[str, int], cfg: Config) -> Optional[Exception_]:
    """Return the exception the instruction raises when it is accepted, or None if it runs.

    Parameters
    ----------
    instr : the 32-bit value written to INSTR.
    regs : values of the operand registers (missing ones read 0): ``HVSIZE``, ``RS1``, ``RS2``,
        ``RD``, ``HVCLASS``, ``RSIZE``, ``WSIZE``, unsigned 32-bit integers.
    cfg : the generics (:class:`Config`).
    """
    regs = {name: int(regs.get(name, 0)) & 0xFFFFFFFF for name in OPERAND_REGISTERS}
    opcode = decode_opcode(instr)
    if opcode is None:
        return Exception_(ExcCode.ILLEGAL_INSTRUCTION, ExcOperand.INSTR)
    uses: Dict[str, str] = dict(regmap.OPCODE_USES[opcode])
    addresses = [(name, uses[name]) for name in _ADDRESS_ORDER
                 if name in uses and uses[name] not in ("scalar",)]

    size_reg = next(name for name, role in uses.items() if role == "size")
    size = regs[size_reg]
    if size == 0 or size % cfg.row_bytes or size > cfg.bank_bytes:
        return Exception_(ExcCode.ILLEGAL_VECTOR_SIZE, ExcOperand[size_reg])

    for name, _ in addresses:
        a = regs[name]
        if _bank(a, cfg) >= cfg.spm_num or _offset(a, cfg) % cfg.row_bytes:
            return Exception_(ExcCode.ILLEGAL_ADDRESS, ExcOperand[name])

    for name, role in addresses:
        if _offset(regs[name], cfg) + footprint(role, regs, cfg) > cfg.bank_bytes:
            return Exception_(ExcCode.SCRATCHPAD_OVERFLOW, ExcOperand[name])

    if opcode == Opcode.CLIP and regs["RS2"] >= 1 << cfg.cb:
        return Exception_(ExcCode.ILLEGAL_OPERAND, ExcOperand.RS2)
    if opcode == Opcode.SEARCH and regs["HVCLASS"] == 0:
        return Exception_(ExcCode.ILLEGAL_OPERAND, ExcOperand.HVCLASS)

    sources = [(name, role) for name, role in addresses if role in _SOURCES]
    if len(sources) == 2 and _bank(regs[sources[0][0]], cfg) == _bank(regs[sources[1][0]], cfg):
        return Exception_(ExcCode.READ_SAME_SCRATCHPAD, ExcOperand.RS2)

    dst = next(((name, role) for name, role in addresses if role.startswith("dst_")), None)
    if dst is not None and dst[0] == "RD":
        rd, rd_len = regs["RD"], footprint(dst[1], regs, cfg)
        for name, role in sources:
            if not _overlap(rd, rd_len, regs[name], footprint(role, regs, cfg), cfg):
                continue
            if rd == regs[name] and _exact_alias_allowed(opcode, name):
                continue
            return Exception_(ExcCode.WRITE_SAME_SCRATCHPAD, ExcOperand.RD)
    return None


def exc_info(instr: int, exception: Exception_) -> int:
    """Return the EXC_INFO word: opcode (0 for ILLEGAL_INSTRUCTION) and failing operand."""
    opcode = decode_opcode(instr)
    return (regmap.EXC_INFO_OPCODE.put(int(opcode) if opcode is not None else 0)
            | regmap.EXC_INFO_OPERAND.put(int(exception.operand)))


__all__: Tuple[str, ...] = ("Config", "Exception_", "OPERAND_REGISTERS", "check", "decode_opcode",
                            "exc_info", "footprint")
