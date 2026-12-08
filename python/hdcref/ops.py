# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Bit-exact model of the six compute operations of the AXI-HDC-Accelerator (ISA v2).

This module is the normative reference for section 4 of the v2 design ("ISA v2"). Every function
computes exactly what the hardware writes to the scratchpad; nothing is approximated.

Representation
--------------
Hypervector (HV)
    ``numpy.ndarray`` of ``dtype=uint32`` and shape ``(d // 32,)``. Bit ``j`` (LSB = 0) of word
    ``w`` is dimension ``i = 32 * w + j``. Word 0 is the word at the lowest scratchpad address
    (the scratchpad is little-endian), so the array is exactly the memory image of the vector.
Row
    The scratchpad is ``SIMD`` words wide; a row is ``SIMD`` consecutive words
    (``32 * SIMD`` dimensions). Only :func:`permute` depends on ``SIMD``.
Counter block
    Result of BUNDLE: one unsigned counter of ``cb`` bits (``cb`` = COUNTER_BITS) per dimension,
    packed ``32 // cb`` counters per ``uint32`` word, shape ``(d * cb // 32,)``, that is
    ``d * cb / 8`` bytes in the scratchpad.

    Layout ``"v2"`` (natural, normative): the counter of dimension ``i`` is in word
    ``i // (32 // cb)``, bit field ``[(i % (32 // cb)) * cb, (i % (32 // cb)) * cb + cb - 1]``.

    Layout ``"v1"`` (characterisation of the v1 RTL only, not part of ISA v2): before adding, the
    v1 BUNDLE datapath reverses the order of the bit groups inside every 32-bit word of the HV
    operand. With ``G = 32 // cb`` bits per group and ``cb`` groups per word, output group ``k``
    takes input group ``cb - 1 - k`` (``hdl/Controllers/mappings.vhd:177-184``, where
    ``COUNTERS_NUMBER = 32 / COUNTER_BITS``, ``hdl/HDC_HW_Accelerator_v1_0_S00_AXI.vhd:151``).
    This permutation is called pi (:func:`pi_v1`). The v1 bundling unit then accumulates in
    natural order (``hdl/FUs/bundling_unit.vhd:78-124``), so in a v1 block the counter of
    dimension ``32 * w + b`` sits in the natural slot of dimension ``32 * w + pi(b)``. The v1
    clipping unit reads the counters in natural order (``hdl/FUs/clipping_unit.vhd:93-126``) and
    does not undo pi, hence ``clip(bundle(0, x)) == pi(x)`` on v1 hardware (audit items A.13 and
    B.C1). The v1 software model in ``lib/src/hdc_class.cpp:269-330`` does the same.

Supported parameters: ``cb`` in :data:`SUPPORTED_COUNTER_BITS`, ``simd`` in
:data:`SUPPORTED_SIMD`, ``d`` any positive multiple of 32 (a multiple of ``32 * simd`` where a
row structure is needed). No dimension limit is built in (v1 hard-coded 8192 in SEARCH).

All functions validate their inputs and raise :class:`TypeError` (not a ``uint32`` ndarray) or
:class:`ValueError` (wrong shape or out-of-range scalar) instead of guessing. Inputs are never
modified; every result is a new array. The functions are pure: where the result lands in the
scratchpad, and which overlaps of RD with a source are allowed (design section 4, "aliasing"),
is the business of the caller that models the memory (cocotb scoreboard, C++ simulator).
"""

from __future__ import annotations

from typing import Tuple

import numpy as np

WORD_BITS = 32
"""Width of a scratchpad word and of every ``uint32`` element of an HV."""

SUPPORTED_COUNTER_BITS = (4, 8, 16, 32)
"""Counter widths modelled; the v2 RTL accepts all four (32 since P4.3, after its matrix)."""

SUPPORTED_SIMD = (1, 2, 4, 8, 16, 32)
"""Row widths (in 32-bit words) modelled: powers of two up to 32."""

LAYOUTS = ("v1", "v2")
"""Counter-block layouts understood by the functions that take a ``layout`` argument."""

OPERAND_MAX = 2**32 - 1
"""Largest value of a 32-bit scalar operand register (RS2 used as K or N)."""

_U32 = np.uint32
_BIT_INDEX = np.arange(WORD_BITS, dtype=np.uint32)


# --- validation helpers ------------------------------------------------------------------------


def _check_hv(x: np.ndarray, name: str = "hv") -> int:
    """Validate an HV and return its dimension ``d``."""
    if not isinstance(x, np.ndarray):
        raise TypeError(f"{name} must be a numpy.ndarray of dtype uint32, got {type(x).__name__}")
    if x.dtype != _U32:
        raise TypeError(f"{name} must have dtype uint32, got {x.dtype}")
    if x.ndim != 1 or x.size == 0:
        raise ValueError(f"{name} must be a non-empty 1-D array, got shape {x.shape}")
    return WORD_BITS * x.size


def _check_cb(cb: int) -> int:
    """Validate a counter width and return the number of counters per word."""
    if isinstance(cb, bool) or not isinstance(cb, (int, np.integer)):
        raise TypeError(f"cb must be an integer, got {type(cb).__name__}")
    if int(cb) not in SUPPORTED_COUNTER_BITS:
        raise ValueError(f"cb must be one of {SUPPORTED_COUNTER_BITS}, got {cb}")
    return WORD_BITS // int(cb)


def _check_layout(layout: str) -> None:
    if layout not in LAYOUTS:
        raise ValueError(f"layout must be one of {LAYOUTS}, got {layout!r}")


def _check_int(value: int, name: str, lo: int, hi: int) -> int:
    """Validate an integer scalar in the closed range ``[lo, hi]``."""
    if isinstance(value, bool) or not isinstance(value, (int, np.integer)):
        raise TypeError(f"{name} must be an integer, got {type(value).__name__}")
    value = int(value)
    if not lo <= value <= hi:
        raise ValueError(f"{name} must be in [{lo}, {hi}], got {value}")
    return value


def _check_d(d: int) -> int:
    d = _check_int(d, "d", WORD_BITS, 2**40)
    if d % WORD_BITS:
        raise ValueError(f"d must be a multiple of {WORD_BITS}, got {d}")
    return d


def _check_counters(acc: np.ndarray, d: int, cb: int) -> None:
    if not isinstance(acc, np.ndarray):
        raise TypeError(f"acc must be a numpy.ndarray of dtype uint32, got {type(acc).__name__}")
    if acc.dtype != _U32:
        raise TypeError(f"acc must have dtype uint32, got {acc.dtype}")
    expected = (d * cb // WORD_BITS,)
    if acc.shape != expected:
        raise ValueError(
            f"a counter block for d={d}, cb={cb} has shape {expected}, got {acc.shape}"
        )


def pi_v1_index(cb: int) -> np.ndarray:
    """Return the v1 bit-group reversal pi as an index table ``t`` of 32 entries.

    Bit ``b`` of a word moves to bit ``t[b] = G * (cb - 1 - b // G) + b % G`` with
    ``G = 32 // cb`` (``hdl/Controllers/mappings.vhd:179-183``). For ``cb = 16`` this is
    ``t[p] = 30 - p`` for even ``p`` and ``32 - p`` for odd ``p``; for ``cb = 8`` it reverses the
    nibbles of the word, for ``cb = 4`` it swaps the bytes, for ``cb = 32`` it reverses the bits.
    pi is an involution (``t[t[b]] == b``).
    """
    group = _check_cb(cb)   # G = 32 // cb bits per group, cb groups per word
    b = np.arange(WORD_BITS, dtype=np.int64)
    return group * (int(cb) - 1 - b // group) + b % group


# --- representation helpers --------------------------------------------------------------------


def hv_to_bits(hv: np.ndarray) -> np.ndarray:
    """Return the dimensions of ``hv`` as a ``(d,)`` ``uint8`` array of 0/1 (dimension order)."""
    _check_hv(hv)
    return ((hv[:, np.newaxis] >> _BIT_INDEX) & _U32(1)).astype(np.uint8).reshape(-1)


def bits_to_hv(bits: np.ndarray) -> np.ndarray:
    """Pack a ``(d,)`` array of 0/1 (``d`` a multiple of 32) into an HV.

    Inverse of :func:`hv_to_bits`.
    """
    bits = np.asarray(bits)
    if bits.ndim != 1 or bits.size == 0 or bits.size % WORD_BITS:
        raise ValueError(f"bits must be a 1-D array whose length is a multiple of 32, "
                         f"got shape {bits.shape}")
    if np.any((bits != 0) & (bits != 1)):
        raise ValueError("bits must contain only 0 and 1")
    weights = np.uint64(1) << _BIT_INDEX.astype(np.uint64)
    words = (bits.astype(np.uint64).reshape(-1, WORD_BITS) * weights).sum(axis=1)
    return words.astype(_U32)


def zero_hv(d: int) -> np.ndarray:
    """Return the all-zero HV of ``d`` dimensions."""
    return np.zeros(_check_d(d) // WORD_BITS, dtype=_U32)


def zero_counters(d: int, cb: int) -> np.ndarray:
    """Return the all-zero counter block for ``d`` dimensions and ``cb``-bit counters."""
    d = _check_d(d)
    _check_cb(cb)
    return np.zeros(d * int(cb) // WORD_BITS, dtype=_U32)


def counters_to_list(acc: np.ndarray, d: int, cb: int, layout: str = "v2") -> np.ndarray:
    """Unpack a counter block into the ``(d,)`` ``int64`` array of per-dimension counter values.

    Element ``i`` of the result is the counter of dimension ``i`` according to ``layout`` (see the
    module docstring): for ``"v2"`` the natural slot ``i``; for ``"v1"`` the natural slot
    ``32 * (i // 32) + pi(i % 32)`` where the v1 BUNDLE path accumulated dimension ``i``.
    """
    d = _check_d(d)
    per_word = _check_cb(cb)
    cb = int(cb)
    _check_layout(layout)
    _check_counters(acc, d, cb)
    shifts = np.arange(per_word, dtype=np.int64) * cb
    mask = (1 << cb) - 1
    natural = ((acc.astype(np.int64)[:, np.newaxis] >> shifts) & mask).reshape(-1)
    return _natural_to_layout(natural, cb, layout)


def counters_from_list(values: np.ndarray, cb: int, layout: str = "v2") -> np.ndarray:
    """Pack ``(d,)`` per-dimension counter values in ``[0, 2**cb)`` into a counter block.

    Inverse of :func:`counters_to_list`; ``d = len(values)`` must be a multiple of 32.
    """
    per_word = _check_cb(cb)
    cb = int(cb)
    _check_layout(layout)
    values = np.asarray(values)
    if values.ndim != 1 or values.size == 0 or values.size % WORD_BITS:
        raise ValueError(f"values must be a 1-D array whose length is a multiple of 32, "
                         f"got shape {values.shape}")
    if not np.issubdtype(values.dtype, np.integer):
        raise TypeError(f"values must be integers, got dtype {values.dtype}")
    values = values.astype(np.int64)
    if np.any(values < 0) or np.any(values >= (1 << cb)):
        raise ValueError(f"counter values must be in [0, 2**{cb})")
    values = _natural_to_layout(values, cb, layout)
    shifts = (np.arange(per_word, dtype=np.uint64) * np.uint64(cb))
    words = (values.astype(np.uint64).reshape(-1, per_word) << shifts).sum(axis=1)
    return words.astype(_U32)


def pi_v1(hv: np.ndarray, cb: int) -> np.ndarray:
    """Apply the v1 bit-group reversal pi (:func:`pi_v1_index`) to every word of ``hv``.

    This is the transformation the v1 BUNDLE datapath applies to its HV operand
    (``hdl/Controllers/mappings.vhd:177-184``); on v1 hardware ``clip(bundle(0, x), 1)`` returns
    ``pi_v1(x, cb)``. Not part of ISA v2.
    """
    d = _check_hv(hv)
    table = pi_v1_index(cb)
    bits = hv_to_bits(hv).reshape(-1, WORD_BITS)
    out = np.empty_like(bits)
    out[:, table] = bits
    return bits_to_hv(out.reshape(d))


def _natural_to_layout(values: np.ndarray, cb: int, layout: str) -> np.ndarray:
    """Reorder per-dimension values between natural order and ``layout`` order.

    For ``"v1"`` the value of dimension ``32 * w + b`` is in the natural slot
    ``32 * w + pi(b)``; pi is an involution, so the same reordering converts in both directions.
    """
    if layout == "v2":
        return values
    return values.reshape(-1, WORD_BITS)[:, pi_v1_index(cb)].reshape(-1)


# --- the operations ----------------------------------------------------------------------------


def bind(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """BIND: ``rd[i] = rs1[i] XOR rs2[i]`` for every dimension ``i``.

    Parameters
    ----------
    a, b : HVs of the same dimension (RS1 and RS2).

    Returns
    -------
    numpy.ndarray
        The bound HV (RD).
    """
    da, db = _check_hv(a, "a"), _check_hv(b, "b")
    if da != db:
        raise ValueError(f"bind operands differ in dimension: {da} != {db}")
    return np.bitwise_xor(a, b)


def bundle(acc: np.ndarray, hv: np.ndarray, cb: int,
           layout: str = "v2") -> Tuple[np.ndarray, bool]:
    """BUNDLE: add one HV to a counter block, ``rd.c[i] = (rs1.c[i] + rs2[i]) mod 2**cb``.

    Each counter of ``acc`` (RS1) is incremented by the corresponding bit of ``hv`` (RS2) and wraps
    modulo ``2**cb`` (the hardware wraps too; it does not saturate).

    Parameters
    ----------
    acc : counter block of shape ``(d * cb // 32,)`` (RS1).
    hv : HV of ``d`` dimensions (RS2).
    cb : counter width in bits (COUNTER_BITS).
    layout : ``"v2"`` (natural, normative) or ``"v1"`` (the v1 RTL: dimension ``i`` of ``hv`` is
        added to the counter in natural slot ``32 * (i // 32) + pi(i % 32)``, which equals
        ``bundle(acc, pi_v1(hv, cb), cb, "v2")``).

    Returns
    -------
    (numpy.ndarray, bool)
        The new counter block (RD) and the overflow flag: ``True`` if and only if at least one
        counter wrapped from ``2**cb - 1`` to 0 in this operation. The hardware ORs this flag into
        the sticky ``OVERFLOW`` bit of ``STATUS``.
    """
    d = _check_hv(hv)
    _check_cb(cb)
    cb = int(cb)
    _check_layout(layout)
    _check_counters(acc, d, cb)
    total = counters_to_list(acc, d, cb, layout) + hv_to_bits(hv)
    limit = 1 << cb
    overflow = bool(np.any(total >= limit))
    return counters_from_list(total % limit, cb, layout), overflow


def clip(acc: np.ndarray, n: int, cb: int, layout: str = "v2") -> np.ndarray:
    """CLIP: majority rule, ``rd[i] = 1`` if and only if ``rs1.c[i] > floor(n / 2)``.

    ``n`` is the number of HVs accumulated in the counter block (scalar operand in RS2). Tie rule:
    when ``n`` is even and a counter equals ``n / 2`` exactly, the bit is **0**. With ``n = 0``
    every non-zero counter gives 1.

    Parameters
    ----------
    acc : counter block of shape ``(d * cb // 32,)`` (RS1).
    n : number of accumulated HVs; must fit in ``cb`` bits, ``0 <= n < 2**cb``, otherwise the
        hardware raises an exception and this function raises :class:`ValueError`.
    cb : counter width in bits.
    layout : ``"v2"`` (natural, normative) or ``"v1"``. In ``"v1"`` mode the function reproduces
        the v1 clipping unit, which (a) reads the counters in natural order whatever the layout
        of the block, so output bit ``i`` comes from natural slot ``i``
        (``hdl/FUs/clipping_unit.vhd:93-126``), and (b) truncates the threshold to ``cb`` bits:
        ``threshold = (n >> 1) mod 2**cb`` with ``n`` any 32-bit value
        (``clipping_unit.vhd:91``). Hence ``clip(bundle(0, x, cb, "v1")[0], 1, cb, "v1")`` is
        ``pi_v1(x, cb)``, as on v1 hardware.

    Returns
    -------
    numpy.ndarray
        The clipped HV of ``d = acc.size * 32 // cb`` dimensions (RD).
    """
    _check_cb(cb)
    cb = int(cb)
    _check_layout(layout)
    if not isinstance(acc, np.ndarray):
        raise TypeError(f"acc must be a numpy.ndarray of dtype uint32, got {type(acc).__name__}")
    if acc.ndim != 1 or acc.size == 0 or acc.size % cb:
        raise ValueError(f"acc must be a 1-D counter block whose length is a multiple of cb={cb}")
    d = acc.size * WORD_BITS // cb
    _check_counters(acc, d, cb)
    if layout == "v2":
        n = _check_int(n, "n", 0, (1 << cb) - 1)
        threshold = n >> 1
    else:
        n = _check_int(n, "n", 0, OPERAND_MAX)
        threshold = (n >> 1) & ((1 << cb) - 1)
    counters = counters_to_list(acc, d, cb, "v2")   # both RTL versions read in natural order
    return bits_to_hv((counters > threshold).astype(np.uint8))


def permute(hv: np.ndarray, k: int, simd: int) -> np.ndarray:
    """PERM: cyclic rotation of whole rows, ``rd.row[(r + k) mod R] = rs1.row[r]``.

    A row is ``simd`` words (``32 * simd`` dimensions) and ``R = d / (32 * simd)``. The rotation
    granularity is a whole row: this is the principle of operation of the hardware, not a
    simplification (with ``d = 1024`` and ``simd = 16``, ``R = 2`` and ``k = 2`` is the identity).
    In dimension terms, dimension ``i`` moves to ``(i + 32 * simd * k) mod d``: the rotation goes
    towards higher addresses and higher dimension indices.

    The direction is the one of the v1 RTL, derived from ``hdl/Controllers/exec_ctrl.vhd``
    (to be confirmed in simulation by the characterisation tests of P2):

    * lines 191-192: when PERM is issued the write pointer starts at
      ``AXI_RD + SIMD_RD_BYTES * AXI_RS2_lat_r``, that is ``k`` rows above the destination base;
    * lines 224/266 and 323-337: the read pointer starts at RS1 and advances by one row
      (``SIMD_RD_BYTES``) per read, so the source rows are read in order ``0 .. R-1``;
    * lines 295-300: after each write-back the write pointer advances by one row, and when the
      remaining read count ``HVSIZE_READ_lat_r`` equals ``SIMD_RD_BYTES * AXI_RS2`` (``k`` rows
      left) it is reset to ``AXI_RD``, so the last ``k`` source rows land in destination rows
      ``0 .. k-1``.

    Source row ``r`` is therefore written to destination row ``(r + k) mod R``. Differences from
    v1 (audit A.7 and B.S2): v1 did not reduce ``k`` modulo ``R`` (for ``k >= R`` it wrote outside
    the destination vector) and line 192 used the RS2 latched by the previous instruction. The v1
    software routine ``HDC_op::permutation`` (``lib/src/hdc_class.cpp:240-267``) is not a usable
    reference: whenever ``k`` is not a multiple of ``R`` it shifts 32-bit words by
    ``32 * SIMD * k mod d >= 32`` bits, which is undefined behaviour in C++ (audit B.H1).

    Parameters
    ----------
    hv : HV of ``d`` dimensions, ``d`` a positive multiple of ``32 * simd`` (RS1).
    k : rotation in rows (scalar operand in RS2, ``0 <= k <= 2**32 - 1``); taken modulo ``R``.
    simd : row width in words, one of :data:`SUPPORTED_SIMD`.

    Returns
    -------
    numpy.ndarray
        The rotated HV (RD).
    """
    words = _check_hv(hv) // WORD_BITS
    simd = _check_int(simd, "simd", 1, max(SUPPORTED_SIMD))
    if simd not in SUPPORTED_SIMD:
        raise ValueError(f"simd must be one of {SUPPORTED_SIMD}, got {simd}")
    if words % simd:
        raise ValueError(f"d = {WORD_BITS * words} is not a whole number of rows of "
                         f"{simd} words (hardware exception ILLEGAL_VECTOR_SIZE)")
    k = _check_int(k, "k", 0, OPERAND_MAX)
    rows = words // simd
    return np.roll(hv.reshape(rows, simd), k % rows, axis=0).reshape(-1)


def hamming(a: np.ndarray, b: np.ndarray) -> int:
    """Hamming distance: number of dimensions in which ``a`` and ``b`` differ.

    This is the value SIM writes (``rd = sum over the lanes of popcount(rs1 XOR rs2)`` over all
    ``d`` bits) and the distance SEARCH minimises. SIM stores it as one 32-bit word at RD; the
    rest of RD's row is left unchanged (design section 4).
    """
    da, db = _check_hv(a, "a"), _check_hv(b, "b")
    if da != db:
        raise ValueError(f"hamming operands differ in dimension: {da} != {db}")
    return int(hv_to_bits(np.bitwise_xor(a, b)).sum(dtype=np.int64))


def search(query: np.ndarray, classes: np.ndarray) -> Tuple[int, int]:
    """SEARCH: index of the **first** class at minimum Hamming distance from ``query``.

    The classes are scanned in index order and the best index changes only when a distance is
    strictly smaller than the best so far, so on ties the lowest index wins. There is no initial
    distance cap (v1 started at 8192, which broke ``d > 8192``).

    Parameters
    ----------
    query : HV of ``d`` dimensions (RS1).
    classes : ``uint32`` array of shape ``(n, d // 32)``, ``n >= 1``; row ``c`` is class ``c``
        (the hardware reads ``n`` contiguous HVs starting at RS2).

    Returns
    -------
    (int, int)
        ``(index, distance)``: the index written to RD and the minimum distance (readable in a
        register in v2).
    """
    d = _check_hv(query, "query")
    if not isinstance(classes, np.ndarray) or classes.dtype != _U32:
        raise TypeError("classes must be a numpy.ndarray of dtype uint32")
    if classes.ndim != 2 or classes.shape[0] < 1 or classes.shape[1] != d // WORD_BITS:
        raise ValueError(f"classes must have shape (n >= 1, {d // WORD_BITS}), "
                         f"got {classes.shape}")
    best_index, best_distance = 0, hamming(query, classes[0])
    for index in range(1, classes.shape[0]):
        distance = hamming(query, classes[index])
        if distance < best_distance:
            best_index, best_distance = index, distance
    return best_index, best_distance
