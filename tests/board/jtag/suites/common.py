# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Helpers shared by the suites: bulk transfers, random vectors, reference wrappers."""

from __future__ import annotations

from typing import List, Optional, Sequence, Tuple

import numpy as np
from hdcref import ops

from hdcjtag import program as P
from hdcjtag.accel_v1 import V1, Xfer

A, B, C, D = 0, 1, 2, 3
SENT = 0x5EAF00D5   # sentinel written in every destination before an instruction


def rand_words(rng: np.random.Generator, n: int) -> np.ndarray:
    return rng.integers(0, 2**32, n, dtype=np.uint64).astype(np.uint32)


def rand_counters(rng: np.random.Generator, nwords: int, cb: int, kind: str = "mixed"
                  ) -> np.ndarray:
    """Random counter block (raw words). ``kind``: uniform, small, near-wrap or mixed."""
    per = 32 // cb
    if kind == "mixed":
        kind = rng.choice(["uniform", "small", "wrap"])
    if kind == "uniform":
        return rand_words(rng, nwords)
    hi = (1 << cb) - 1
    if kind == "small":
        vals = rng.integers(0, 64, nwords * per)
    else:   # near the wrap point: hi - 2 .. hi, sometimes 0
        vals = rng.integers(hi - 2, hi + 1, nwords * per)
    shifts = (np.arange(per, dtype=np.uint64) * cb)
    w = (vals.astype(np.uint64).reshape(nwords, per) << shifts).sum(axis=1)
    return w.astype(np.uint32)


def flip_bits(rng: np.random.Generator, hv: np.ndarray, nbits: int) -> np.ndarray:
    out = hv.copy()
    d = 32 * hv.size
    for i in rng.choice(d, size=min(nbits, d), replace=False):
        out[i // 32] ^= np.uint32(1 << (int(i) % 32))
    return out


def chunks(total: int, step: int) -> List[Tuple[int, int]]:
    out = []
    off = 0
    while off < total:
        n = min(step, total - off)
        out.append((off, n))
        off += n
    return out


def bulk_load(a: V1, base: int, words: np.ndarray, order: str = "safe") -> List[Xfer]:
    """Load ``words`` at ``base`` in transfers of at most ``a.max_xfer`` bytes."""
    words = np.ascontiguousarray(words, dtype=np.uint32)
    xs = []
    for off, n in chunks(words.size * 4, a.max_xfer):
        xs.append(a.load(base + off, words[off // 4:(off + n) // 4], order=order))
    return xs


def bulk_store(a: V1, base: int, nbytes: int, order: str = "safe") -> List[Xfer]:
    return [a.store(base + off, n, order=order) for off, n in chunks(nbytes, a.max_xfer)]


def gather(r: P.RunResult, xs: Sequence[Xfer]) -> np.ndarray:
    return np.concatenate([r.words(x.name) for x in xs])


def xfers_ok(r: P.RunResult, xs: Sequence[Xfer]) -> Optional[str]:
    for x in xs:
        if not x.ok(r):
            return x.describe(r)
    return None


def ref_bundle(acc: np.ndarray, hv: np.ndarray, cb: int, layout: str) -> np.ndarray:
    """BUNDLE of hdcref in the counter layout of the build (configuration accel.layout)."""
    return ops.bundle(acc, hv, cb, layout)[0]


def ref_clip(acc: np.ndarray, n: int, cb: int, layout: str) -> np.ndarray:
    return ops.clip(acc, n, cb, layout)


def fill_sentinel(a, addr: int, nbytes: int) -> List[Xfer]:
    """Write the sentinel over ``nbytes`` of scratchpad (pattern made by the executor)."""
    return [a.load_fill(addr + off, n, SENT) for off, n in chunks(nbytes, a.max_xfer)]
