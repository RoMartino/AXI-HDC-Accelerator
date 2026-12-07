# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Tests of hdcref.regmap, the Python view of the register map (generated from rtl/regmap.yaml).

The generator and the map itself are tested in scripts/tests/test_gen_regmap.py; these tests pin
the API that cocotb, the board tests and the research code use.
"""

import pytest

from hdcref import regmap


def test_every_word_of_the_map_is_described_once_in_offset_order():
    assert regmap.MAP_BYTES == 0x80
    assert [r.offset for r in regmap.REGISTERS] == list(range(0, regmap.MAP_BYTES, 4))
    assert len(regmap.REGISTERS) == regmap.NUM_WORDS == 32
    assert regmap.BY_OFFSET[regmap.STATUS].name == "STATUS"
    assert "HVTYPE" not in regmap.BY_NAME  # reserved
    assert regmap.BY_OFFSET[0x04].reserved and not regmap.BY_OFFSET[0x04].fields


def test_access_masks_partition_the_implemented_bits():
    for reg in regmap.REGISTERS:
        masks = [reg.rw_mask, reg.ro_mask, reg.w1c_mask, reg.w1p_mask, reg.cmd_mask]
        union = 0
        for mask in masks:
            assert union & mask == 0, reg.name
            union |= mask
        assert union == sum(f.mask() for f in reg.fields), reg.name


def test_field_get_put_and_mask():
    assert regmap.STATUS_DONE.mask() == 0x2
    assert regmap.STATUS_DONE.put(1) == 0x2
    assert regmap.STATUS_ERROR.get(0x1F) == 1
    assert regmap.CONFIG_ADDR_WIDTH.get(0x90100410) == 16
    assert regmap.VERSION_MAJOR.get(regmap.BY_NAME["VERSION"].reset) == 2


@pytest.mark.parametrize("value", [-1, 2])
def test_field_put_rejects_values_that_do_not_fit(value):
    with pytest.raises(ValueError, match="STATUS.done"):
        regmap.STATUS_DONE.put(value)


def test_identity_constants():
    assert regmap.ID_MAGIC_VALUE == 0x48444341
    assert regmap.HW_VERSION == (2, 0, 0)
    assert regmap.BY_NAME["ID"].reset == regmap.ID_MAGIC_VALUE


def test_pack_config_matches_the_fields():
    word = regmap.pack_config(16, 4, 16, 16, True)
    assert word == 0x90100410
    assert regmap.CONFIG_SIMD.get(word) == 16
    assert regmap.CONFIG_SPM_NUM.get(word) == 4
    assert regmap.CONFIG_COUNTER_BITS.get(word) == 16
    assert regmap.CONFIG_PERF_COUNTERS.get(word) == 1
    assert regmap.pack_config(4, 2, 8, 20, False) == 0x14080204
    with pytest.raises(ValueError):
        regmap.pack_config(16, 4, 16, 64, True)  # CONFIG.addr_width has 6 bits


def test_enumerations():
    assert regmap.Opcode.SEARCH == 0x20
    assert regmap.ExcCode(0x104) is regmap.ExcCode.WRITE_SAME_SCRATCHPAD
    assert regmap.ExcCode.SPM_A_OVERFLOW_RS1 in regmap.EXC_CODE_RETIRED
    assert regmap.ExcCode.ILLEGAL_OPERAND not in regmap.EXC_CODE_RETIRED
    assert regmap.EXC_CODE_PRIORITY[0] is regmap.ExcCode.ILLEGAL_INSTRUCTION
    assert regmap.OPCODE_USES[regmap.Opcode.MEMLD] == {"WSIZE": "size", "RS1": "dst_buffer"}
    assert regmap.OPCODE_USES[regmap.Opcode.CLIP]["RS2"] == "scalar"
    assert regmap.OPCODE_USES[regmap.Opcode.BIND]["RS2"] == "src_hv"
    assert set(regmap.OPERAND_ROLES) >= {
        role for uses in regmap.OPCODE_USES.values() for role in uses.values()
    }
    assert regmap.EXC_CODE_OPERANDS[regmap.ExcCode.TLAST_MISMATCH] == ("WSIZE",)
    # EXC_INFO.operand is the word index of the register
    for operand in regmap.ExcOperand:
        assert regmap.BY_NAME[operand.name].offset == 4 * operand


def test_w1c_write_back_clears_exactly_the_flags_read():
    status = regmap.BY_NAME["STATUS"]
    read = regmap.STATUS_BUSY.put(1) | regmap.STATUS_DONE.put(1) | regmap.STATUS_OVERFLOW.put(1)
    cleared = read & status.w1c_mask  # what a write-back of the read value clears
    assert cleared == regmap.STATUS_DONE.mask() | regmap.STATUS_OVERFLOW.mask()
