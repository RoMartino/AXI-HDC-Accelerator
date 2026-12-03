# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Scoreboard: the scratchpad image the test bench expects, updated with :mod:`hdcref`.

Every operation the test bench issues is applied to this model with the reference functions of
``hdcref.ops`` (the executable specification). Comparing whole scratchpad regions read back with
MEMSTR against the model checks the result *and* that nothing else was written (guard rows,
sources, neighbouring results).

The model starts all-zero, like the simulated BRAMs. A GPIO reset does not touch it (the
scratchpads are not reset in v1, nor in V9).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import List, Optional, Tuple

import numpy as np
from hdcref import ops

WORD = 4


@dataclass(frozen=True)
class HdcConfig:
    """Generics of the accelerator under test."""

    simd: int
    cb: int
    aw: int
    spm_num: int = 4

    @property
    def row_bytes(self) -> int:
        """Bytes of one scratchpad row (one AXI-Stream beat)."""
        return WORD * self.simd

    @property
    def row_bits(self) -> int:
        return 8 * self.row_bytes

    @property
    def spm_bytes(self) -> int:
        return 1 << self.aw

    @property
    def spm_rows(self) -> int:
        return self.spm_bytes // self.row_bytes

    def base(self, bank: int) -> int:
        """Byte address of row 0 of scratchpad ``bank`` (A = 0, B = 1, ...)."""
        if not 0 <= bank < self.spm_num:
            raise ValueError(f"bank {bank} out of range")
        return bank << self.aw

    def split(self, addr: int) -> Tuple[int, int]:
        """Return (bank, byte offset in the bank)."""
        return addr >> self.aw, addr & (self.spm_bytes - 1)

    @classmethod
    def from_env(cls) -> HdcConfig:
        """Read HDC_SIMD, HDC_CB, HDC_AW, HDC_SPM_NUM (set by sim/Makefile)."""
        return cls(simd=int(os.environ.get("HDC_SIMD") or 16),
                   cb=int(os.environ.get("HDC_CB") or 16),
                   aw=int(os.environ.get("HDC_AW") or 16),
                   spm_num=int(os.environ.get("HDC_SPM_NUM") or 4))


class Mismatch(AssertionError):
    """A region read back from the hardware differs from the model."""


def describe_mismatch(addr: int, got: np.ndarray, exp: np.ndarray, cfg: HdcConfig,
                      limit: int = 8) -> str:
    """Human-readable list of the first differing words."""
    diff = np.nonzero(got != exp)[0]
    lines = [f"{diff.size} of {exp.size} words differ in region {addr:#x}..."
             f"{addr + WORD * exp.size:#x}"]
    for i in diff[:limit]:
        a = addr + WORD * int(i)
        bank, off = cfg.split(a)
        lines.append(f"  word {int(i)} @ {a:#08x} (bank {bank}, row {off // cfg.row_bytes}, "
                     f"lane {(off % cfg.row_bytes) // WORD}): got {int(got[i]):#010x}, "
                     f"expected {int(exp[i]):#010x}")
    return "\n".join(lines)


class SpmModel:
    """Expected contents of the scratchpads, word-addressed per bank."""

    def __init__(self, cfg: HdcConfig) -> None:
        self.cfg = cfg
        self.banks = [np.zeros(cfg.spm_bytes // WORD, dtype=np.uint32)
                      for _ in range(cfg.spm_num)]
        # Words whose content this test knows (written by a MEMLD or by a modelled
        # instruction). The scratchpads keep their contents across the tests of a module, so
        # comparing or computing with any other word would rely on stale state.
        self.known = [np.zeros(cfg.spm_bytes // WORD, dtype=bool) for _ in range(cfg.spm_num)]
        # Self-check of the checker: HDC_TB_MUTATE=1 corrupts every expected value compared
        # (one bit of the first word), so every comparison must fail.
        self.mutate = os.environ.get("HDC_TB_MUTATE", "0") not in ("", "0")

    # --- raw access ----------------------------------------------------------------------------
    def _locate(self, addr: int, nwords: int) -> Tuple[int, int]:
        if addr % WORD:
            raise ValueError(f"address {addr:#x} is not word aligned")
        bank, off = self.cfg.split(addr)
        if not 0 <= bank < self.cfg.spm_num:
            raise ValueError(f"address {addr:#x} is outside the scratchpads")
        if off + WORD * nwords > self.cfg.spm_bytes:
            raise ValueError(f"region {addr:#x} + {WORD * nwords} B crosses the end of bank {bank}")
        return bank, off // WORD

    def read(self, addr: int, nwords: int) -> np.ndarray:
        """Expected words of a region; every word must be known to this test."""
        bank, w = self._locate(addr, nwords)
        if not self.known[bank][w:w + nwords].all():
            raise ValueError(f"region {addr:#x} + {WORD * nwords} B was not written by this "
                             f"test: its contents are not known")
        return self.banks[bank][w:w + nwords].copy()

    def write(self, addr: int, words: np.ndarray) -> None:
        words = np.asarray(words, dtype=np.uint32).ravel()
        bank, w = self._locate(addr, words.size)
        self.banks[bank][w:w + words.size] = words
        self.known[bank][w:w + words.size] = True

    def forget(self, addr: int, nwords: int) -> None:
        """Mark a region as unknown (for example after an instruction known to corrupt it)."""
        bank, w = self._locate(addr, nwords)
        self.known[bank][w:w + nwords] = False

    def expected(self, addr: int, nwords: int) -> np.ndarray:
        """The words a MEMSTR of this region must return (mutated in self-check mode)."""
        exp = self.read(addr, nwords)
        if self.mutate and exp.size:
            exp[0] ^= np.uint32(1)
        return exp

    def check(self, addr: int, got: np.ndarray, what: str = "") -> None:
        """Raise :class:`Mismatch` if ``got`` differs from the model at ``addr``."""
        got = np.asarray(got, dtype=np.uint32).ravel()
        exp = self.expected(addr, got.size)
        if not np.array_equal(got, exp):
            prefix = f"{what}: " if what else ""
            raise Mismatch(prefix + describe_mismatch(addr, got, exp, self.cfg))

    # --- operations (ISA semantics from hdcref) ------------------------------------------------
    def hv(self, addr: int, d: int) -> np.ndarray:
        return self.read(addr, d // 32)

    def counters(self, addr: int, d: int) -> np.ndarray:
        return self.read(addr, d * self.cfg.cb // 32)

    def bind(self, rd: int, rs1: int, rs2: int, d: int) -> np.ndarray:
        res = ops.bind(self.hv(rs1, d), self.hv(rs2, d))
        self.write(rd, res)
        return res

    def bundle(self, rd: int, rs1: int, rs2: int, d: int, layout: str) -> Tuple[np.ndarray, bool]:
        res, overflow = ops.bundle(self.counters(rs1, d), self.hv(rs2, d), self.cfg.cb, layout)
        self.write(rd, res)
        return res, overflow

    def clip(self, rd: int, rs1: int, n: int, d: int, layout: str) -> np.ndarray:
        res = ops.clip(self.counters(rs1, d), n, self.cfg.cb, layout)
        self.write(rd, res)
        return res

    def permute(self, rd: int, rs1: int, k: int, d: int) -> np.ndarray:
        res = ops.permute(self.hv(rs1, d), k, self.cfg.simd)
        self.write(rd, res)
        return res

    def sim(self, rd: int, rs1: int, rs2: int, d: int) -> int:
        distance = ops.hamming(self.hv(rs1, d), self.hv(rs2, d))
        self.write(rd, np.array([distance], dtype=np.uint32))
        return distance

    def search(self, rd: int, rs1: int, rs2: int, n_classes: int, d: int) -> Tuple[int, int]:
        classes = self.read(rs2, n_classes * d // 32).reshape(n_classes, d // 32)
        index, distance = ops.search(self.hv(rs1, d), classes)
        self.write(rd, np.array([index], dtype=np.uint32))
        return index, distance


class Allocator:
    """Row-aligned bump allocator over the banks, with guard rows between allocations."""

    def __init__(self, cfg: HdcConfig, guard_rows: int = 1, start_row: int = 0,
                 end_row: Optional[int] = None) -> None:
        self.cfg = cfg
        self.guard = guard_rows
        self.start = start_row
        self.end = cfg.spm_rows if end_row is None else end_row
        self.cursor = [start_row] * cfg.spm_num

    def fits(self, bank: int, nbytes: int) -> bool:
        rows = -(-nbytes // self.cfg.row_bytes)
        return self.cursor[bank] + rows + self.guard <= self.end

    def alloc(self, bank: int, nbytes: int) -> int:
        """Return the byte address of ``nbytes`` (rounded up to rows) in ``bank``."""
        rows = -(-nbytes // self.cfg.row_bytes)
        if not self.fits(bank, nbytes):
            raise MemoryError(f"bank {bank} full")
        addr = self.cfg.base(bank) + self.cursor[bank] * self.cfg.row_bytes
        self.cursor[bank] += rows + self.guard
        return addr

    def used(self) -> List[Tuple[int, int]]:
        """(byte address, byte length) of the span used in every bank, guards included."""
        spans = []
        for bank, cur in enumerate(self.cursor):
            if cur > self.start:
                spans.append((self.cfg.base(bank) + self.start * self.cfg.row_bytes,
                              (cur - self.start) * self.cfg.row_bytes))
        return spans
