# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Specified pseudo-random generator: xoshiro128** 1.1 seeded with SplitMix64.

Every random quantity of the v2 stack (base and level vectors, test stimuli) is drawn from this
generator, so that Python, C++ (``hdc::Xoshiro128ss``) and the golden vectors agree bit for bit.
It replaces ``rand()`` of the v1 driver, whose bit 31 is always 0 and whose seed came from the
clock (audit B.H2).

Algorithms (D. Blackman and S. Vigna, https://prng.di.unimi.it/, public domain)
------------------------------------------------------------------------------
All arithmetic is unsigned and modulo the word size.

SplitMix64, 64-bit state ``x``::

    x = x + 0x9E3779B97F4A7C15                (mod 2**64)
    z = x
    z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9  (mod 2**64)
    z = (z ^ (z >> 27)) * 0x94D049BB133111EB  (mod 2**64)
    return z ^ (z >> 31)

xoshiro128** 1.1, state ``s[0..3]`` of 32 bits, ``rotl(v, k) = (v << k) | (v >> (32 - k))``::

    result = rotl(s[1] * 5, 7) * 9            (mod 2**32)
    t = s[1] << 9                             (mod 2**32)
    s[2] ^= s[0];  s[3] ^= s[1];  s[1] ^= s[2];  s[0] ^= s[3]
    s[2] ^= t;     s[3] = rotl(s[3], 11)
    return result

Seeding: the seed is an integer in ``[0, 2**64)``. ``a`` and ``b`` are the first two outputs of
SplitMix64 started with state ``x = seed``; then ``s[0] = a mod 2**32``, ``s[1] = a >> 32``,
``s[2] = b mod 2**32``, ``s[3] = b >> 32``. Two consecutive SplitMix64 outputs are never both
zero, so the state is never all zero.

Derived draws (part of the specification):

* :meth:`Xoshiro128ss.random_hv` -- ``d // 32`` consecutive :meth:`~Xoshiro128ss.next_u32`
  outputs, the first one is word 0.
* :meth:`Xoshiro128ss.next_below` -- uniform integer in ``[0, n)`` by rejection:
  ``limit = 2**32 - (2**32 mod n)``; draw ``x = next_u32()`` until ``x < limit``; return
  ``x mod n``.
"""

from __future__ import annotations

from typing import Iterable, Tuple

import numpy as np

_MASK32 = 0xFFFFFFFF
_MASK64 = 0xFFFFFFFFFFFFFFFF


def _rotl32(value: int, shift: int) -> int:
    return ((value << shift) | (value >> (32 - shift))) & _MASK32


def _check_u64(value: int, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, np.integer)):
        raise TypeError(f"{name} must be an integer, got {type(value).__name__}")
    value = int(value)
    if not 0 <= value <= _MASK64:
        raise ValueError(f"{name} must be in [0, 2**64), got {value}")
    return value


class SplitMix64:
    """SplitMix64 generator, used only to expand a 64-bit seed (see the module docstring).

    Parameters
    ----------
    seed : initial 64-bit state, ``0 <= seed < 2**64``.
    """

    def __init__(self, seed: int) -> None:
        self._x = _check_u64(seed, "seed")

    def next_u64(self) -> int:
        """Advance the state and return the next 64-bit output."""
        self._x = (self._x + 0x9E3779B97F4A7C15) & _MASK64
        z = self._x
        z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & _MASK64
        z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & _MASK64
        return z ^ (z >> 31)


class Xoshiro128ss:
    """xoshiro128** 1.1 generator seeded with SplitMix64 (see the module docstring).

    Seed to state: with ``a``, ``b`` the first two outputs of ``SplitMix64(seed)``,
    ``s[0] = a & 0xFFFFFFFF``, ``s[1] = a >> 32``, ``s[2] = b & 0xFFFFFFFF``, ``s[3] = b >> 32``.
    Example: seed 0 gives the state ``(2065550767, 3793791033, 2713282036, 1853398634)`` and
    the first output 3737715805.

    Parameters
    ----------
    seed : 64-bit seed, ``0 <= seed < 2**64``.
    """

    def __init__(self, seed: int) -> None:
        splitmix = SplitMix64(seed)
        a, b = splitmix.next_u64(), splitmix.next_u64()
        self._s = [a & _MASK32, a >> 32, b & _MASK32, b >> 32]

    @classmethod
    def from_state(cls, state: Iterable[int]) -> Xoshiro128ss:
        """Build a generator from an explicit state ``(s[0], s[1], s[2], s[3])``.

        Meant for reference tests; the state must not be all zero.
        """
        words = list(state)
        if any(isinstance(w, bool) or not isinstance(w, (int, np.integer)) for w in words):
            raise TypeError("state must contain integers")
        words = [int(w) for w in words]
        if len(words) != 4 or any(not 0 <= w <= _MASK32 for w in words):
            raise ValueError("state must be four integers in [0, 2**32)")
        if not any(words):
            raise ValueError("the xoshiro128** state must not be all zero")
        rng = cls.__new__(cls)
        rng._s = words
        return rng

    @property
    def state(self) -> Tuple[int, int, int, int]:
        """Current state ``(s[0], s[1], s[2], s[3])``."""
        s = self._s
        return (s[0], s[1], s[2], s[3])

    def next_u32(self) -> int:
        """Advance the state and return the next 32-bit output."""
        s = self._s
        result = (_rotl32((s[1] * 5) & _MASK32, 7) * 9) & _MASK32
        t = (s[1] << 9) & _MASK32
        s[2] ^= s[0]
        s[3] ^= s[1]
        s[1] ^= s[2]
        s[0] ^= s[3]
        s[2] ^= t
        s[3] = _rotl32(s[3], 11)
        return result

    def next_below(self, n: int) -> int:
        """Return a uniform integer in ``[0, n)``, ``1 <= n <= 2**32``, by rejection sampling.

        ``limit = 2**32 - (2**32 mod n)``; outputs ``x >= limit`` are discarded; the result is
        ``x mod n`` of the first accepted output. The number of outputs consumed is therefore
        data-dependent, identically in every implementation.
        """
        if isinstance(n, bool) or not isinstance(n, (int, np.integer)):
            raise TypeError(f"n must be an integer, got {type(n).__name__}")
        n = int(n)
        if not 1 <= n <= 2**32:
            raise ValueError(f"n must be in [1, 2**32], got {n}")
        limit = 2**32 - (2**32 % n)
        x = self.next_u32()
        while x >= limit:
            x = self.next_u32()
        return x % n

    def random_hv(self, d: int) -> np.ndarray:
        """Return a random HV of ``d`` dimensions: ``d // 32`` consecutive outputs, word 0 first.

        ``d`` must be a positive multiple of 32.
        """
        if isinstance(d, bool) or not isinstance(d, (int, np.integer)):
            raise TypeError(f"d must be an integer, got {type(d).__name__}")
        d = int(d)
        if d <= 0 or d % 32:
            raise ValueError(f"d must be a positive multiple of 32, got {d}")
        return np.array([self.next_u32() for _ in range(d // 32)], dtype=np.uint32)
