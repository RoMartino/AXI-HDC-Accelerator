# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Interrupt lines seen by polling the GIC distributor (no interrupt is ever taken).

The executor runs with IRQ and FIQ masked. To check that a PL interrupt line is asserted, the
program enables the line in the distributor (targeted to CPU 0, CPU interface left off) and
reads its bit in ICDISPR (set-pending). For a level-sensitive SPI the bit follows the line.

Zynq-7000: IRQ_F2P[7:0] are SPI 61..68, IRQ_F2P[15:8] are SPI 84..91 (UG585, table 7-4). On V9
IRQ_F2P[0] = AXI DMA mm2s_introut (61) and IRQ_F2P[1] = s2mm_introut (62); v2 adds the
accelerator on IRQ_F2P[2] (63).
"""

from __future__ import annotations

from typing import Iterable

from . import program as P

GICD = 0xF8F01000
ICDDCR, ICDISER, ICDICER, ICDISPR, ICDICPR = 0x000, 0x100, 0x180, 0x200, 0x280
ICDIPTR, ICDICFR = 0x800, 0xC00


def irq_f2p_id(bit: int) -> int:
    return 61 + bit if bit < 8 else 84 + bit - 8


def setup(p: P.Program, ids: Iterable[int]) -> None:
    """Enable the distributor and the given SPIs (level-sensitive, CPU 0), clear pending."""
    p.wr(GICD + ICDDCR, 1)
    for i in ids:
        word, bit = i // 32, i % 32
        # target CPU 0: one byte per interrupt in ICDIPTR
        addr = GICD + ICDIPTR + (i // 4) * 4
        p.wr(addr, 0x01010101)
        # level-sensitive: bit 2*(i%16)+1 = 0 in ICDICFR
        p.wr(GICD + ICDISER + 4 * word, 1 << bit)
        p.wr(GICD + ICDICPR + 4 * word, 1 << bit)


def pending(p: P.Program, irq_id: int) -> P.Handle:
    """Read the ICDISPR word that holds ``irq_id`` (test bit ``irq_id % 32``)."""
    return p.rd(GICD + ICDISPR + 4 * (irq_id // 32))


def is_pending(r: P.RunResult, h: P.Handle, irq_id: int) -> bool:
    return bool((r.val(h) >> (irq_id % 32)) & 1)


def teardown(p: P.Program, ids: Iterable[int]) -> None:
    for i in ids:
        word, bit = i // 32, i % 32
        p.wr(GICD + ICDICER + 4 * word, 1 << bit)
        p.wr(GICD + ICDICPR + 4 * word, 1 << bit)
