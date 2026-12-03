# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Tests of hdcref.encoder (plan item P1.4)."""

import numpy as np
import pytest

from hdcref import ops
from hdcref.encoder import Quantizer, encode, make_base_vectors, make_level_vectors
from hdcref.rng import Xoshiro128ss

# --- Quantizer ---------------------------------------------------------------------------------


def test_quantizer_uniform_intervals_and_saturation():
    quant = Quantizer(4, np.array([0.0]), np.array([1.0]))
    x = np.array([[-5.0], [0.0], [0.2499], [0.25], [0.5], [0.7499], [0.75], [1.0], [7.0]])
    assert quant(x)[:, 0].tolist() == [0, 0, 0, 1, 2, 2, 3, 3, 3]


def test_quantizer_per_feature_ranges():
    quant = Quantizer(10, np.array([0.0, -2.0, 10.0]), np.array([1.0, 2.0, 20.0]))
    q = quant(np.array([0.55, 0.0, 19.99]))
    assert q.tolist() == [5, 5, 9]
    assert q.dtype == np.int64


def test_quantizer_formula_is_exact():
    # q = floor((x - lo) / (hi - lo) * levels) in IEEE-754 double, then saturated.
    gen = np.random.default_rng(3)
    lo, hi = np.array([-1.3, 0.1]), np.array([2.7, 0.35])
    x = gen.uniform(-2.0, 3.0, size=(1000, 2))
    quant = Quantizer(7, lo, hi)
    expected = np.clip(np.floor((x - lo) / (hi - lo) * 7), 0, 6).astype(np.int64)
    np.testing.assert_array_equal(quant(x), expected)


def test_quantizer_single_level():
    assert Quantizer(1, np.array([0.0]), np.array([1.0]))(np.array([0.9])).tolist() == [0]


@pytest.mark.parametrize("lo,hi", [([1.0], [1.0]), ([2.0], [1.0]), ([0.0], [np.inf]),
                                   ([np.nan], [1.0]), ([0.0, 0.0], [1.0])])
def test_quantizer_rejects_bad_ranges(lo, hi):
    with pytest.raises(ValueError):
        Quantizer(4, np.array(lo), np.array(hi))


def test_quantizer_rejects_bad_inputs():
    quant = Quantizer(4, np.array([0.0, 0.0]), np.array([1.0, 1.0]))
    with pytest.raises(ValueError):
        quant(np.array([0.5, np.nan]))
    with pytest.raises(ValueError):
        quant(np.array([0.5, 0.5, 0.5]))
    with pytest.raises(ValueError):
        Quantizer(0, np.array([0.0]), np.array([1.0]))


def test_quantizer_fit_uses_training_min_and_max():
    x = np.array([[0.0, 5.0], [2.0, 1.0], [1.0, 3.0]])
    quant = Quantizer.fit(4, x)
    np.testing.assert_array_equal(quant.lo, [0.0, 1.0])
    np.testing.assert_array_equal(quant.hi, [2.0, 5.0])
    with pytest.raises(ValueError):
        Quantizer.fit(4, np.array([[1.0, 0.0], [1.0, 2.0]]))   # constant feature 0


# --- base and level vectors --------------------------------------------------------------------


def test_base_vectors_are_consecutive_random_hvs():
    bv = make_base_vectors(Xoshiro128ss(11), 5, 256)
    ref = Xoshiro128ss(11)
    assert bv.dtype == np.uint32 and bv.shape == (5, 8)
    for row in bv:
        np.testing.assert_array_equal(row, ref.random_hv(256))


@pytest.mark.parametrize("levels,d", [(2, 256), (10, 1024), (4, 1024), (17, 256), (129, 256)])
def test_first_and_last_level_at_distance_d_over_2(levels, d):
    lv = make_level_vectors(Xoshiro128ss(levels * d), levels, d)
    assert lv.shape == (levels, d // 32)
    assert ops.hamming(lv[0], lv[-1]) == d // 2


def test_level_distances_are_linear_in_the_level_index():
    levels, d = 10, 1024
    lv = make_level_vectors(Xoshiro128ss(1), levels, d)
    flips = [(level * (d // 2)) // (levels - 1) for level in range(levels)]
    for a in range(levels):
        for b in range(levels):
            assert ops.hamming(lv[a], lv[b]) == abs(flips[a] - flips[b])


def test_level_vectors_follow_the_specified_algorithm():
    # L[0] = random_hv(d); then a partial Fisher-Yates draws d // 2 distinct dimensions:
    # for i in 0 .. m-1: j = i + next_below(d - i); swap(idx[i], idx[j]).
    # Level l flips the first (l * m) // (levels - 1) dimensions of idx[:m].
    levels, d = 5, 256
    lv = make_level_vectors(Xoshiro128ss(42), levels, d)
    rng = Xoshiro128ss(42)
    first = rng.random_hv(d)
    m = d // 2
    idx = list(range(d))
    for i in range(m):
        j = i + rng.next_below(d - i)
        idx[i], idx[j] = idx[j], idx[i]
    for level in range(levels):
        bits = ops.hv_to_bits(first)
        for dim in idx[:(level * m) // (levels - 1)]:
            bits[dim] ^= 1
        np.testing.assert_array_equal(lv[level], ops.bits_to_hv(bits))


def test_single_level():
    lv = make_level_vectors(Xoshiro128ss(3), 1, 256)
    np.testing.assert_array_equal(lv[0], Xoshiro128ss(3).random_hv(256))


def test_too_many_levels_rejected():
    with pytest.raises(ValueError):
        make_level_vectors(Xoshiro128ss(3), 256 // 2 + 2, 256)


def test_vectors_are_deterministic_per_seed():
    a = make_level_vectors(Xoshiro128ss(5), 8, 512)
    b = make_level_vectors(Xoshiro128ss(5), 8, 512)
    c = make_level_vectors(Xoshiro128ss(6), 8, 512)
    np.testing.assert_array_equal(a, b)
    assert not np.array_equal(a, c)


# --- encode ------------------------------------------------------------------------------------


def majority_reference(q, bv, lv):
    # Independent formulation: bit i is 1 iff more than floor(F / 2) bound vectors have bit i = 1.
    bound = np.array([ops.hv_to_bits(bv[f] ^ lv[q[f]]) for f in range(len(q))], dtype=np.int64)
    return ops.bits_to_hv((bound.sum(axis=0) > len(q) // 2).astype(np.uint8))


@pytest.mark.parametrize("features,cb", [(1, 4), (4, 16), (15, 4), (16, 8), (617, 16)])
def test_encode_is_bundle_of_binds_then_clip(features, cb):
    d, levels = 256, 10
    rng = Xoshiro128ss(features)
    bv = make_base_vectors(rng, features, d)
    lv = make_level_vectors(rng, levels, d)
    q = np.array([rng.next_below(levels) for _ in range(features)], dtype=np.int64)
    hv = encode(q, bv, lv, cb)
    assert hv.dtype == np.uint32 and hv.shape == (d // 32,)
    np.testing.assert_array_equal(hv, majority_reference(q, bv, lv))


def test_encode_rejects_feature_count_not_fitting_cb():
    rng = Xoshiro128ss(1)
    bv = make_base_vectors(rng, 16, 256)
    lv = make_level_vectors(rng, 4, 256)
    with pytest.raises(ValueError):
        encode(np.zeros(16, dtype=np.int64), bv, lv, 4)


def test_encode_rejects_inconsistent_inputs():
    rng = Xoshiro128ss(1)
    bv = make_base_vectors(rng, 4, 256)
    lv = make_level_vectors(rng, 4, 256)
    with pytest.raises(ValueError):
        encode(np.array([0, 1, 2, 4]), bv, lv, 16)        # level out of range
    with pytest.raises(ValueError):
        encode(np.array([0, 1, 2]), bv, lv, 16)           # 3 features, 4 base vectors
    with pytest.raises(ValueError):
        encode(np.array([0, 1, 2, 3]), bv, make_level_vectors(rng, 4, 512), 16)


# --- error types (TypeError for types, ValueError for values and shapes) -----------------------


def test_encode_error_types():
    rng = Xoshiro128ss(1)
    bv = make_base_vectors(rng, 4, 256)
    lv = make_level_vectors(rng, 4, 256)
    q = np.array([0, 1, 2, 3])
    with pytest.raises(TypeError):
        encode(q, bv.astype(np.int64), lv, 16)
    with pytest.raises(TypeError):
        encode(q, bv, lv.astype(np.uint64), 16)
    with pytest.raises(TypeError):
        encode(q.astype(np.float64), bv, lv, 16)
    with pytest.raises(ValueError):
        encode(q, bv.reshape(-1), lv, 16)


def test_generation_error_types():
    with pytest.raises(TypeError):
        make_base_vectors(Xoshiro128ss(1), 1.5, 256)
    with pytest.raises(ValueError):
        make_base_vectors(Xoshiro128ss(1), 0, 256)
    with pytest.raises(TypeError):
        make_level_vectors(Xoshiro128ss(1), "4", 256)
    with pytest.raises(TypeError):
        Quantizer("4", np.array([0.0]), np.array([1.0]))
    with pytest.raises(ValueError):
        Quantizer(0, np.array([0.0]), np.array([1.0]))


def test_quantizer_rejects_a_range_whose_width_overflows():
    # hi - lo = inf would make (x - lo) / (hi - lo) NaN for x = hi.
    with pytest.raises(ValueError):
        Quantizer(4, np.array([-1e308]), np.array([1e308]))


def test_quantizer_saturates_when_x_minus_lo_overflows():
    quant = Quantizer(5, np.array([-1e308]), np.array([0.0]))
    assert quant(np.array([[-1e308], [-5e307], [1e308]]))[:, 0].tolist() == [0, 2, 4]
