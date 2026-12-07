# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Tests of hdcref.isa, the operand checks of the v2 ISA (design section 4, rtl/regmap.yaml).

Every expected value is written by hand from the rules, not computed with the code under test.
Configuration of most tests: SIMD 4 (rows of 16 bytes), 4 banks of 64 KiB (aw = 16), CB 16.
"""

import pytest

from hdcref import isa
from hdcref.regmap import ExcCode, ExcOperand, Opcode

CFG = isa.Config(simd=4, spm_num=4, cb=16, aw=16)
BANK = 1 << 16


def bank(b, row=0):
    return b * BANK + 16 * row


def legal(op, **regs):
    base = {"HVSIZE": 64, "RS1": bank(0), "RS2": bank(1), "RD": bank(2), "HVCLASS": 3,
            "RSIZE": 64, "WSIZE": 64}
    if op in (Opcode.CLIP, Opcode.PERM):
        base["RS2"] = 3
    base.update(regs)
    return base


def raises(op, code, operand, **regs):
    assert isa.check(int(op), legal(op, **regs), CFG) == (code, operand)


@pytest.mark.parametrize("op", list(Opcode))
def test_legal_operands_of_every_opcode_run(op):
    assert isa.check(int(op), legal(op), CFG) is None


@pytest.mark.parametrize("value", [0, 3, 0x81, 0x100, 0x101, 0xFFFFFFFF, 0x80000040])
def test_illegal_instruction_values(value):
    assert isa.check(value, legal(Opcode.BIND), CFG) == (ExcCode.ILLEGAL_INSTRUCTION,
                                                        ExcOperand.INSTR)
    assert isa.exc_info(value, isa.check(value, {}, CFG)) == 0x500    # opcode 0, operand INSTR


def test_vector_size_zero_partial_row_and_larger_than_a_bank():
    for size in (0, 4, 24, BANK + 16):
        raises(Opcode.BIND, ExcCode.ILLEGAL_VECTOR_SIZE, ExcOperand.HVSIZE, HVSIZE=size)
    raises(Opcode.MEMLD, ExcCode.ILLEGAL_VECTOR_SIZE, ExcOperand.WSIZE, WSIZE=8)
    raises(Opcode.MEMSTR, ExcCode.ILLEGAL_VECTOR_SIZE, ExcOperand.RSIZE, RSIZE=0)
    # a whole bank is a legal size; the size of MEMLD is WSIZE, not HVSIZE
    assert isa.check(int(Opcode.BIND), legal(Opcode.BIND, HVSIZE=BANK), CFG) is None
    assert isa.check(int(Opcode.MEMLD), legal(Opcode.MEMLD, HVSIZE=0), CFG) is None


def test_illegal_address_bank_and_alignment_in_operand_order():
    raises(Opcode.BIND, ExcCode.ILLEGAL_ADDRESS, ExcOperand.RS1, RS1=bank(4))
    raises(Opcode.BIND, ExcCode.ILLEGAL_ADDRESS, ExcOperand.RS2, RS2=bank(1) + 4)
    raises(Opcode.BIND, ExcCode.ILLEGAL_ADDRESS, ExcOperand.RD, RD=bank(2) + 8)
    raises(Opcode.BIND, ExcCode.ILLEGAL_ADDRESS, ExcOperand.RS1, RS1=bank(9), RD=bank(7))
    # scalars are not addresses: CLIP N and PERM k are not checked as banks
    assert isa.check(int(Opcode.PERM), legal(Opcode.PERM, RS2=0xFFFFFFFF), CFG) is None
    assert isa.check(int(Opcode.CLIP), legal(Opcode.CLIP, RS2=5, RS1=bank(0)), CFG) is None
    # MEMLD reads only RS1 and WSIZE: leftover RS2 and RD are ignored (audit A.3)
    assert isa.check(int(Opcode.MEMLD), legal(Opcode.MEMLD, RS2=bank(0), RD=bank(9)), CFG) is None


def test_scratchpad_overflow_footprints():
    end = BANK - 64
    assert isa.check(int(Opcode.BIND), legal(Opcode.BIND, RS1=bank(0, end // 16)), CFG) is None
    raises(Opcode.BIND, ExcCode.SCRATCHPAD_OVERFLOW, ExcOperand.RS1, RS1=bank(0, end // 16 + 1))
    # counters: HVSIZE * CB = 1 KiB
    raises(Opcode.BUNDLE, ExcCode.SCRATCHPAD_OVERFLOW, ExcOperand.RS1,
           RS1=bank(0) + BANK - 1024 + 16)
    assert isa.check(int(Opcode.BUNDLE), legal(Opcode.BUNDLE, RS1=bank(0) + BANK - 1024,
                                               RD=bank(2) + BANK - 1024), CFG) is None
    raises(Opcode.BUNDLE, ExcCode.SCRATCHPAD_OVERFLOW, ExcOperand.RD, RD=bank(2) + BANK - 1008)
    # SIM and SEARCH write 4 bytes: RD on the last row of a bank is legal
    assert isa.check(int(Opcode.SIM), legal(Opcode.SIM, RD=bank(2) + BANK - 16), CFG) is None
    # SEARCH classes: HVCLASS * HVSIZE
    raises(Opcode.SEARCH, ExcCode.SCRATCHPAD_OVERFLOW, ExcOperand.RS2, RS2=bank(1) + BANK - 128)
    assert isa.check(int(Opcode.SEARCH), legal(Opcode.SEARCH, RS2=bank(1) + BANK - 192),
                     CFG) is None
    # a footprint of a whole bank (N4) is legal; products do not wrap at 32 bits
    assert isa.check(int(Opcode.BUNDLE), legal(Opcode.BUNDLE, HVSIZE=BANK // 16), CFG) is None
    raises(Opcode.SEARCH, ExcCode.SCRATCHPAD_OVERFLOW, ExcOperand.RS2, HVCLASS=2**28, HVSIZE=16)
    raises(Opcode.MEMSTR, ExcCode.SCRATCHPAD_OVERFLOW, ExcOperand.RS1, RS1=bank(3) + BANK - 32)


def test_illegal_operand():
    raises(Opcode.CLIP, ExcCode.ILLEGAL_OPERAND, ExcOperand.RS2, RS2=1 << 16)
    assert isa.check(int(Opcode.CLIP), legal(Opcode.CLIP, RS2=(1 << 16) - 1), CFG) is None
    assert isa.check(int(Opcode.CLIP), legal(Opcode.CLIP, RS2=0), CFG) is None
    raises(Opcode.SEARCH, ExcCode.ILLEGAL_OPERAND, ExcOperand.HVCLASS, HVCLASS=0)


def test_read_same_scratchpad():
    for op in (Opcode.BIND, Opcode.BUNDLE, Opcode.SIM, Opcode.SEARCH):
        raises(op, ExcCode.READ_SAME_SCRATCHPAD, ExcOperand.RS2, RS2=bank(0, 300))
    assert isa.check(int(Opcode.CLIP), legal(Opcode.CLIP, RS1=bank(0), RS2=0), CFG) is None


def test_write_same_scratchpad_and_allowed_aliases():
    ok = [(Opcode.BIND, {"RD": bank(0)}), (Opcode.BIND, {"RD": bank(1)}),
          (Opcode.BUNDLE, {"RD": bank(0)}), (Opcode.SIM, {"RD": bank(0)}),
          (Opcode.SIM, {"RD": bank(1)}), (Opcode.SEARCH, {"RD": bank(1)}),
          (Opcode.BIND, {"RD": bank(0, 4)}),           # same bank, no overlap
          (Opcode.CLIP, {"RS1": bank(1), "RD": bank(1, 64)})]
    for op, regs in ok:
        assert isa.check(int(op), legal(op, **regs), CFG) is None, (op, regs)
    bad = [(Opcode.BIND, {"RD": bank(0, 2)}),            # partial overlap with RS1
           (Opcode.BUNDLE, {"RD": bank(1)}),             # RD (counters) on the HV source
           (Opcode.BUNDLE, {"RD": bank(0, 1)}),          # counters shifted by one row
           (Opcode.PERM, {"RD": bank(0)}),               # PERM in place
           (Opcode.CLIP, {"RS1": bank(1), "RD": bank(1, 8)}),   # RD inside the counters
           (Opcode.SIM, {"RD": bank(1, 1)}),             # inside a source, not at its base
           (Opcode.SEARCH, {"RD": bank(1, 3)})]          # inside the classes
    for op, regs in bad:
        assert isa.check(int(op), legal(op, **regs), CFG) == (ExcCode.WRITE_SAME_SCRATCHPAD,
                                                             ExcOperand.RD), (op, regs)


def test_priority_order():
    # every check fails: the first in priority wins
    regs = {"HVSIZE": 0, "RS1": bank(9) + 4, "RS2": bank(0), "RD": bank(0)}
    assert isa.check(int(Opcode.BIND), legal(Opcode.BIND, **regs), CFG).code == \
        ExcCode.ILLEGAL_VECTOR_SIZE
    regs["HVSIZE"] = 64
    assert isa.check(int(Opcode.BIND), legal(Opcode.BIND, **regs), CFG).code == \
        ExcCode.ILLEGAL_ADDRESS
    # overflow before illegal operand before read-same before write-same
    assert isa.check(int(Opcode.SEARCH), legal(Opcode.SEARCH, HVCLASS=0, RS2=bank(0)),
                     CFG).code == ExcCode.ILLEGAL_OPERAND
    assert isa.check(int(Opcode.BIND), legal(Opcode.BIND, RS2=bank(0, 4), RD=bank(0, 1)),
                     CFG).code == ExcCode.READ_SAME_SCRATCHPAD


def test_exc_info_word():
    exc = isa.check(int(Opcode.SIM), legal(Opcode.SIM, RS2=bank(0)), CFG)
    assert isa.exc_info(int(Opcode.SIM), exc) == 0x310            # operand RS2 (3), opcode 0x10
