# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Die temperature and supply voltages from the XADC, through the PS-XADC interface of the
Zynq (UG585, "PS-XADC Interface"; the same path the Linux driver ``xilinx-xadc`` uses).

Registers at 0xF8007100: CFG (enable, edges, DCLK divider), MSTS, CMDFIFO, RDFIFO, MCTL (reset).
A command word is ``cmd << 26 | drp_address << 16 | data`` (cmd 1 = read, 0 = no-op); every
command pushes one word into RDFIFO and the data of a read arrive with the next command, so a
read is ``READ, NOP`` followed by two reads of RDFIFO (the second one is the value).
"""

from __future__ import annotations

from typing import Dict

from . import program as P

XADCIF = 0xF8007100
CFG, MSTS, CMDFIFO, RDFIFO, MCTL = 0x00, 0x0C, 0x10, 0x14, 0x18
CFG_ENABLE, CFG_WEDGE, CFG_REDGE, CFG_TCK_DIV16, CFG_IGAP = 1 << 31, 1 << 13, 1 << 12, 3 << 8, 20

TEMP, VCCINT, VCCAUX, VCCBRAM, VCCPINT, VCCPAUX, VCCODDR = 0x00, 0x01, 0x02, 0x06, 0x0D, 0x0E, 0x0F
TEMP_MAX, TEMP_MIN = 0x20, 0x24
NAMES = {TEMP: "temp_c", VCCINT: "vccint_v", VCCAUX: "vccaux_v", VCCBRAM: "vccbram_v",
         VCCPINT: "vccpint_v", VCCPAUX: "vccpaux_v", VCCODDR: "vccoddr_v",
         TEMP_MAX: "temp_max_c", TEMP_MIN: "temp_min_c"}


def setup(p: P.Program) -> None:
    """Reset the command and data FIFOs and enable the interface (DCLK = PCAP clock / 16)."""
    p.wr(XADCIF + MCTL, 0x10)
    p.delay_us(5)
    p.wr(XADCIF + MCTL, 0x0)
    p.wr(XADCIF + CFG, CFG_ENABLE | CFG_WEDGE | CFG_REDGE | CFG_TCK_DIV16 | CFG_IGAP)


def read(p: P.Program, reg: int) -> P.Handle:
    """Read DRP register ``reg``; the handle holds two words (the second is the value)."""
    p.wr(XADCIF + CMDFIFO, (1 << 26) | (reg << 16))
    p.wr(XADCIF + CMDFIFO, 0)
    p.delay_us(30)
    return p.rdblk(XADCIF + RDFIFO, 1), p.rdblk(XADCIF + RDFIFO, 1)


def sample(p: P.Program, regs=(TEMP, VCCINT, VCCAUX, VCCBRAM)) -> Dict[int, object]:
    return {reg: read(p, reg) for reg in regs}


def code_to(reg: int, code: int) -> float:
    adc = (code & 0xFFFF) >> 4
    if reg in (TEMP, TEMP_MAX, TEMP_MIN):
        return adc * 503.975 / 4096.0 - 273.15
    return adc / 4096.0 * 3.0


def decode(r: P.RunResult, handles: Dict[int, object]) -> Dict[str, float]:
    out = {}
    for reg, (_, h2) in handles.items():
        out[NAMES.get(reg, "0x%02X" % reg)] = round(code_to(reg, r.val(h2)), 3)
    return out
