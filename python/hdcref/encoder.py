# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Record-based encoder: quantiser, base and level vectors, encoding with the accelerator ops.

A sample of ``F`` real features is encoded in three steps:

1. :class:`Quantizer` maps every feature to a level in ``[0, levels)`` with uniform intervals.
2. Feature ``f`` at level ``q[f]`` contributes ``bind(BV[f], LV[q[f]])``, where ``BV`` are ``F``
   random base vectors (:func:`make_base_vectors`) and ``LV`` are ``levels`` correlated level
   vectors (:func:`make_level_vectors`).
3. The ``F`` bound vectors are bundled into a counter block and clipped with ``N = F``
   (:func:`encode`).

The order of the operations is the one of the v1 driver, ``HDC_op::accl_encoding`` in
``lib/src/hdc_class.cpp``: for each feature ``i`` in order, ``hvbind(C, LV[q_i], BV[i])``
(line 757) and ``hvbundle(D, D, C)`` into the accumulator, which starts from a zero block for
``i = 0`` (lines 776-785); after the loop ``hvclip(C, D, DS_FEATURE_SIZE)`` with the clip
threshold ``N`` equal to the number of features (line 802). The software path
``HDC_op::encoding`` (lines 372-400) does the same. Every step here is the corresponding
:mod:`hdcref.ops` function, so the hardware and this model execute the same instruction
sequence.

Changes from v1 that alter the numbers but not the principle (design section 8): the quantiser
has uniform intervals (v1's top level was twice as wide, audit B.M4) and the level vectors flip
distinct dimensions so that the first and the last level are exactly ``d / 2`` apart (v1:
``d / (2 * levels)`` bits per level, 459 instead of 512 at ``d = 1024``).
"""

from __future__ import annotations

import numpy as np

from . import ops
from .rng import Xoshiro128ss


def _check_count(value: int, name: str, minimum: int = 1) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, np.integer)):
        raise TypeError(f"{name} must be an integer, got {type(value).__name__}")
    if value < minimum:
        raise ValueError(f"{name} must be >= {minimum}, got {value}")
    return int(value)


def _check_dimension(d: int) -> int:
    d = _check_count(d, "d", ops.WORD_BITS)
    if d % ops.WORD_BITS:
        raise ValueError(f"d must be a positive multiple of {ops.WORD_BITS}, got {d}")
    return d


class Quantizer:
    """Uniform scalar quantiser with one range per feature.

    For feature ``f`` with range ``[lo[f], hi[f]]`` the level of a value ``x`` is::

        q = floor((x - lo[f]) / (hi[f] - lo[f]) * levels)     # IEEE-754 double, in this order
        q = min(max(q, 0), levels - 1)                         # saturation

    so the ``levels`` intervals have equal width ``(hi - lo) / levels``; ``x <= lo`` gives 0 and
    ``x >= hi`` gives ``levels - 1`` (values outside the range saturate, also when ``x - lo``
    overflows to infinity). ``hi - lo`` must be finite. The expression is
    evaluated exactly in that order (subtract, subtract, divide, multiply), which an
    implementation in another language reproduces bit for bit with ``double`` arithmetic.

    Parameters
    ----------
    levels : number of levels, ``>= 1``.
    lo, hi : 1-D arrays of finite floats of the same length ``F`` with ``hi > lo`` elementwise.
    """

    def __init__(self, levels: int, lo: np.ndarray, hi: np.ndarray) -> None:
        levels = _check_count(levels, "levels")
        lo = np.asarray(lo, dtype=np.float64)
        hi = np.asarray(hi, dtype=np.float64)
        if lo.ndim != 1 or lo.size == 0 or lo.shape != hi.shape:
            raise ValueError(f"lo and hi must be 1-D arrays of the same length, "
                             f"got {lo.shape} and {hi.shape}")
        if not (np.all(np.isfinite(lo)) and np.all(np.isfinite(hi))):
            raise ValueError("lo and hi must be finite")
        if np.any(hi <= lo):
            bad = np.flatnonzero(hi <= lo).tolist()
            raise ValueError(f"hi must be greater than lo for every feature; not true for {bad}")
        with np.errstate(over="ignore"):
            width = hi - lo
        if not np.all(np.isfinite(width)):
            bad = np.flatnonzero(~np.isfinite(width)).tolist()
            raise ValueError(f"hi - lo overflows float64 for features {bad}")
        self.levels = levels
        self.lo = lo.copy()
        self.hi = hi.copy()

    @classmethod
    def fit(cls, levels: int, x: np.ndarray) -> Quantizer:
        """Build a quantiser whose ranges are the per-feature minimum and maximum of ``x``.

        ``x`` has shape ``(n_samples, F)`` and must come from the training set only. A constant
        feature (``min == max``) raises :class:`ValueError`.
        """
        x = np.asarray(x, dtype=np.float64)
        if x.ndim != 2 or x.shape[0] == 0:
            raise ValueError(f"x must have shape (n_samples >= 1, F), got {x.shape}")
        return cls(levels, x.min(axis=0), x.max(axis=0))

    @property
    def n_features(self) -> int:
        """Number of features ``F``."""
        return int(self.lo.size)

    def __call__(self, x: np.ndarray) -> np.ndarray:
        """Quantise ``x`` of shape ``(F,)`` or ``(n, F)``; return ``int64`` levels, same shape."""
        x = np.asarray(x, dtype=np.float64)
        if x.ndim not in (1, 2) or x.shape[-1] != self.n_features:
            raise ValueError(f"x must have shape ({self.n_features},) or "
                             f"(n, {self.n_features}), got {x.shape}")
        if not np.all(np.isfinite(x)):
            raise ValueError("x contains NaN or infinite values")
        with np.errstate(over="ignore"):   # x - lo may overflow to +-inf: it saturates
            scaled = np.floor((x - self.lo) / (self.hi - self.lo) * self.levels)
        return np.clip(scaled, 0, self.levels - 1).astype(np.int64)


def make_base_vectors(rng: Xoshiro128ss, n: int, d: int) -> np.ndarray:
    """Return ``n`` random base vectors of shape ``(n, d // 32)``.

    Row ``f`` is the ``f``-th of ``n`` consecutive ``rng.random_hv(d)`` draws.
    """
    n = _check_count(n, "n")
    d = _check_dimension(d)
    return np.stack([rng.random_hv(d) for _ in range(n)])


def level_flip_counts(levels: int, d: int) -> np.ndarray:
    """Return ``c_l``, the number of dimensions in which level ``l`` differs from level 0.

    ``c_l = (l * (d // 2)) // (levels - 1)``: level 0 flips nothing, the last level flips
    ``d // 2`` dimensions; with a single level the result is ``[0]``.
    """
    if levels == 1:
        return np.zeros(1, dtype=np.int64)
    m = d // 2
    return np.array([(level * m) // (levels - 1) for level in range(levels)], dtype=np.int64)


def make_level_vectors(rng: Xoshiro128ss, levels: int, d: int) -> np.ndarray:
    """Return ``levels`` correlated level vectors, shape ``(levels, d // 32)``.

    Algorithm (normative, it fixes the order in which ``rng`` is consumed):

    1. ``L[0] = rng.random_hv(d)``.
    2. If ``levels > 1``: let ``m = d // 2`` and ``idx = [0, 1, ..., d - 1]``; for
       ``i = 0 .. m - 1``: ``j = i + rng.next_below(d - i)``, swap ``idx[i]`` and ``idx[j]``
       (partial Fisher-Yates: ``idx[:m]`` are ``m`` distinct dimensions in random order).
    3. ``L[l]`` is ``L[0]`` with the dimensions ``idx[:c_l]`` inverted, where
       ``c_l = (l * m) // (levels - 1)`` (:func:`level_flip_counts`).

    Every dimension is inverted at most once along the chain, so
    ``hamming(L[a], L[b]) == |c_a - c_b|`` and ``hamming(L[0], L[-1]) == d // 2``.
    ``levels`` must be at most ``d // 2 + 1`` so that consecutive levels differ.
    """
    levels = _check_count(levels, "levels")
    d = _check_dimension(d)
    if levels > d // 2 + 1:
        raise ValueError(f"levels must be at most d // 2 + 1 = {d // 2 + 1}, got {levels}")
    first = rng.random_hv(d)
    out = np.empty((levels, first.size), dtype=np.uint32)
    out[0] = first
    if levels == 1:
        return out
    m = d // 2
    idx = list(range(d))
    for i in range(m):
        j = i + rng.next_below(d - i)
        idx[i], idx[j] = idx[j], idx[i]
    flips = np.array(idx[:m], dtype=np.int64)
    base_bits = ops.hv_to_bits(first)
    for level, count in enumerate(level_flip_counts(levels, d)):
        bits = base_bits.copy()
        bits[flips[:count]] ^= 1
        out[level] = ops.bits_to_hv(bits)
    return out


def encode(q: np.ndarray, bv: np.ndarray, lv: np.ndarray, cb: int) -> np.ndarray:
    """Encode one quantised sample: ``clip(sum over f of bind(BV[f], LV[q[f]]), N = F)``.

    Executes the accelerator instruction sequence of the v1 driver (module docstring):
    starting from a zero counter block, for ``f = 0 .. F-1`` in order
    ``acc = bundle(acc, bind(bv[f], lv[q[f]]), cb)``, then ``clip(acc, F, cb)``. The counters
    cannot wrap because ``F < 2**cb`` is required (CLIP's ``N`` must fit in ``cb`` bits).

    Parameters
    ----------
    q : ``(F,)`` integer levels in ``[0, levels)``.
    bv : ``(F, d // 32)`` base vectors, one per feature.
    lv : ``(levels, d // 32)`` level vectors.
    cb : counter width in bits; ``F < 2**cb``.

    Returns
    -------
    numpy.ndarray
        The encoded HV of ``d`` dimensions.
    """
    q = np.asarray(q)
    if not np.issubdtype(q.dtype, np.integer):
        raise TypeError(f"q must contain integers, got dtype {q.dtype}")
    if q.ndim != 1 or q.size == 0:
        raise ValueError(f"q must be a non-empty 1-D array, got shape {q.shape}")
    for name, arr in (("bv", bv), ("lv", lv)):
        if not isinstance(arr, np.ndarray) or arr.dtype != np.uint32:
            raise TypeError(f"{name} must be a numpy.ndarray of dtype uint32")
        if arr.ndim != 2:
            raise ValueError(f"{name} must be 2-D, got shape {arr.shape}")
    features = q.size
    if bv.shape[0] != features:
        raise ValueError(f"{features} features but {bv.shape[0]} base vectors")
    if bv.shape[1] != lv.shape[1]:
        raise ValueError(f"base vectors have {bv.shape[1]} words, level vectors {lv.shape[1]}")
    if np.any(q < 0) or np.any(q >= lv.shape[0]):
        raise ValueError(f"levels must be in [0, {lv.shape[0]})")
    if features >= 2 ** int(cb):
        raise ValueError(f"F = {features} features do not fit in a {cb}-bit CLIP operand")
    d = ops.WORD_BITS * bv.shape[1]
    acc = ops.zero_counters(d, cb)
    for f in range(features):
        acc, _ = ops.bundle(acc, ops.bind(bv[f], lv[int(q[f])]), cb)
    return ops.clip(acc, features, cb)
