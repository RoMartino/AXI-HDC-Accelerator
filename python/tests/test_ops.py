# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Tests of the v2 operations of hdcref.ops (spec section 4, plan item P1.1)."""

import numpy as np
import pytest

from hdcref import ops

CBS = (4, 8, 16)


def random_hv(gen, d):
    return gen.integers(0, 2**32, size=d // 32, dtype=np.uint32)


def random_counters(gen, d, cb):
    values = gen.integers(0, 2**cb, size=d, dtype=np.int64)
    return ops.counters_from_list(values, cb), values


def unit_hv(d, dim):
    hv = np.zeros(d // 32, dtype=np.uint32)
    hv[dim // 32] = np.uint32(1 << (dim % 32))
    return hv


@pytest.fixture
def gen():
    return np.random.default_rng(20261125)


# --- representation helpers --------------------------------------------------------------------


def test_bits_roundtrip(gen):
    hv = random_hv(gen, 256)
    bits = ops.hv_to_bits(hv)
    assert bits.shape == (256,)
    assert int(bits[33]) == (int(hv[1]) >> 1) & 1
    np.testing.assert_array_equal(ops.bits_to_hv(bits), hv)


@pytest.mark.parametrize("cb", CBS + (32,))
def test_counters_roundtrip(gen, cb):
    acc, values = random_counters(gen, 256, cb)
    assert acc.dtype == np.uint32
    assert acc.shape == (256 * cb // 32,)
    np.testing.assert_array_equal(ops.counters_to_list(acc, 256, cb), values)


@pytest.mark.parametrize("cb", CBS)
def test_counter_layout_v2_is_natural(cb):
    # Spec section 4: the counter of dimension i is in word i // (32 / cb), bit field
    # (i mod (32 / cb)) * cb.
    d = 1024
    per_word = 32 // cb
    for dim in (0, 1, per_word - 1, per_word, 37, 511, 1023):
        acc, overflow = ops.bundle(ops.zero_counters(d, cb), unit_hv(d, dim), cb)
        assert not overflow
        expected = np.zeros(d * cb // 32, dtype=np.uint32)
        expected[dim // per_word] = np.uint32(1 << ((dim % per_word) * cb))
        np.testing.assert_array_equal(acc, expected)


def test_counters_from_list_rejects_out_of_range():
    with pytest.raises(ValueError):
        ops.counters_from_list(np.full(32, 16, dtype=np.int64), 4)
    with pytest.raises(ValueError):
        ops.counters_from_list(np.full(32, -1, dtype=np.int64), 4)


# --- BIND --------------------------------------------------------------------------------------


def test_bind_is_xor(gen):
    a, b = random_hv(gen, 1024), random_hv(gen, 1024)
    out = ops.bind(a, b)
    assert out.dtype == np.uint32
    np.testing.assert_array_equal(out, a ^ b)


def test_bind_rejects_shape_mismatch(gen):
    with pytest.raises(ValueError):
        ops.bind(random_hv(gen, 1024), random_hv(gen, 512))


@pytest.mark.parametrize("bad", [np.zeros(4, dtype=np.int64), np.zeros((2, 2), dtype=np.uint32),
                                 [0, 1, 2, 3]])
def test_ops_reject_non_hv_inputs(bad):
    with pytest.raises((TypeError, ValueError)):
        ops.bind(bad, np.zeros(4, dtype=np.uint32))


# --- BUNDLE and CLIP ---------------------------------------------------------------------------


@pytest.mark.parametrize("cb", CBS)
@pytest.mark.parametrize("d", [256, 1024])
def test_clip_of_single_bundle_is_identity_v2(gen, cb, d):
    x = random_hv(gen, d)
    acc, overflow = ops.bundle(ops.zero_counters(d, cb), x, cb)
    assert not overflow
    np.testing.assert_array_equal(ops.clip(acc, 1, cb), x)


@pytest.mark.parametrize("cb", CBS)
def test_bundle_adds_one_per_set_bit(gen, cb):
    d = 256
    acc, values = random_counters(gen, d, cb)
    values = np.minimum(values, 2**cb - 2)  # keep away from the wrap
    acc = ops.counters_from_list(values, cb)
    x = random_hv(gen, d)
    out, overflow = ops.bundle(acc, x, cb)
    assert not overflow
    np.testing.assert_array_equal(ops.counters_to_list(out, d, cb),
                                  values + ops.hv_to_bits(x))


@pytest.mark.parametrize("cb", CBS)
def test_bundle_wraps_modulo_2_cb_with_overflow(gen, cb):
    d = 256
    full = ops.counters_from_list(np.full(d, 2**cb - 1, dtype=np.int64), cb)
    ones = np.full(d // 32, 0xFFFFFFFF, dtype=np.uint32)
    out, overflow = ops.bundle(full, ones, cb)
    assert overflow is True
    np.testing.assert_array_equal(out, ops.zero_counters(d, cb))
    # Only the dimensions whose bit is 1 wrap.
    x = random_hv(gen, d)
    out, overflow = ops.bundle(full, x, cb)
    assert overflow is True
    expected = np.where(ops.hv_to_bits(x) == 1, 0, 2**cb - 1)
    np.testing.assert_array_equal(ops.counters_to_list(out, d, cb), expected)


@pytest.mark.parametrize("cb", CBS)
def test_bundle_full_counters_with_zero_hv_no_overflow(cb):
    d = 256
    full = ops.counters_from_list(np.full(d, 2**cb - 1, dtype=np.int64), cb)
    out, overflow = ops.bundle(full, np.zeros(d // 32, dtype=np.uint32), cb)
    assert overflow is False
    np.testing.assert_array_equal(out, full)


def test_bundle_rejects_wrong_counter_block_size(gen):
    with pytest.raises(ValueError):
        ops.bundle(ops.zero_counters(256, 8), random_hv(gen, 256), 16)


@pytest.mark.parametrize("cb", [0, 3, 5, 12, 64])
def test_unsupported_counter_bits_rejected(cb):
    with pytest.raises(ValueError):
        ops.zero_counters(256, cb)


@pytest.mark.parametrize("cb", CBS)
def test_clip_tie_with_even_n_gives_zero(cb):
    d = 256
    n = 2 if cb == 4 else 10
    values = np.zeros(d, dtype=np.int64)
    values[0] = n // 2        # tie -> 0
    values[1] = n // 2 + 1    # strict majority -> 1
    values[2] = n // 2 - 1    # minority -> 0
    values[3] = n             # all -> 1
    out = ops.clip(ops.counters_from_list(values, cb), n, cb)
    assert ops.hv_to_bits(out)[:4].tolist() == [0, 1, 0, 1]


@pytest.mark.parametrize("cb", CBS)
def test_clip_odd_n_threshold(cb):
    d = 256
    n = 3
    values = np.zeros(d, dtype=np.int64)
    values[0] = 1   # floor(3/2) = 1 -> 0
    values[1] = 2   # > 1 -> 1
    out = ops.clip(ops.counters_from_list(values, cb), n, cb)
    assert ops.hv_to_bits(out)[:2].tolist() == [0, 1]


@pytest.mark.parametrize("cb", CBS)
def test_clip_n_zero_sets_nonzero_counters(cb):
    values = np.zeros(256, dtype=np.int64)
    values[5] = 1
    out = ops.clip(ops.counters_from_list(values, cb), 0, cb)
    assert np.flatnonzero(ops.hv_to_bits(out)).tolist() == [5]


@pytest.mark.parametrize("cb", CBS)
def test_clip_rejects_n_not_fitting_in_cb_bits(cb):
    acc = ops.zero_counters(256, cb)
    ops.clip(acc, 2**cb - 1, cb)  # largest legal N
    with pytest.raises(ValueError):
        ops.clip(acc, 2**cb, cb)
    with pytest.raises(ValueError):
        ops.clip(acc, -1, cb)


def test_unknown_layout_rejected():
    with pytest.raises(ValueError):
        ops.clip(ops.zero_counters(256, 16), 1, 16, layout="v3")


# --- PERM --------------------------------------------------------------------------------------


@pytest.mark.parametrize("simd", [1, 4, 8, 16, 32])
def test_permute_by_r_is_identity(gen, simd):
    d = 1024
    rows = d // (32 * simd)
    x = random_hv(gen, d)
    np.testing.assert_array_equal(ops.permute(x, rows, simd), x)
    np.testing.assert_array_equal(ops.permute(x, 0, simd), x)
    np.testing.assert_array_equal(ops.permute(x, 3 * rows, simd), x)


@pytest.mark.parametrize("a,b", [(0, 1), (1, 1), (2, 5), (7, 9), (31, 2), (100, 1000)])
def test_permute_composes(gen, a, b):
    x = random_hv(gen, 1024)
    np.testing.assert_array_equal(ops.permute(ops.permute(x, a, 4), b, 4),
                                  ops.permute(x, a + b, 4))


def test_permute_granularity_is_a_row(gen):
    # D = 1024, SIMD = 16: a row is 512 bits, R = 2, so rotating by 2 rows is the identity.
    x = random_hv(gen, 1024)
    np.testing.assert_array_equal(ops.permute(x, 2, 16), x)
    swapped = ops.permute(x, 1, 16)
    np.testing.assert_array_equal(swapped[:16], x[16:])
    np.testing.assert_array_equal(swapped[16:], x[:16])


def test_permute_moves_row_r_to_row_r_plus_k(gen):
    # rd.row[(r + k) mod R] = rs1.row[r] (direction of the v1 RTL, see the docstring).
    d, simd, k = 1024, 4, 3
    rows = d // (32 * simd)
    x = random_hv(gen, d)
    out = ops.permute(x, k, simd)
    for r in range(rows):
        dst = (r + k) % rows
        np.testing.assert_array_equal(out[dst * simd:(dst + 1) * simd], x[r * simd:(r + 1) * simd])


def test_permute_rejects_partial_rows(gen):
    with pytest.raises(ValueError):
        ops.permute(random_hv(gen, 256), 1, 16)


@pytest.mark.parametrize("simd", [0, 3, 64])
def test_permute_rejects_bad_simd(gen, simd):
    with pytest.raises(ValueError):
        ops.permute(random_hv(gen, 4096), 1, simd)


@pytest.mark.parametrize("k", [-1, 2**32])
def test_permute_rejects_k_outside_operand_register(gen, k):
    with pytest.raises(ValueError):
        ops.permute(random_hv(gen, 1024), k, 4)


def test_permute_accepts_largest_operand(gen):
    x = random_hv(gen, 1024)
    rows = 1024 // (32 * 4)
    np.testing.assert_array_equal(ops.permute(x, 2**32 - 1, 4),
                                  ops.permute(x, (2**32 - 1) % rows, 4))


# --- SIM (Hamming distance) and SEARCH ---------------------------------------------------------


@pytest.mark.parametrize("d", [256, 1024, 16384])
def test_hamming_self_and_complement(gen, d):
    x = random_hv(gen, d)
    assert ops.hamming(x, x) == 0
    assert ops.hamming(x, ~x) == d
    assert isinstance(ops.hamming(x, x), int)


def test_hamming_counts_differing_bits(gen):
    x = random_hv(gen, 1024)
    y = x.copy()
    y[0] ^= np.uint32(0b1011)
    y[31] ^= np.uint32(0x80000000)
    assert ops.hamming(x, y) == 4


def test_search_returns_first_minimum_on_ties(gen):
    d = 1024
    q = random_hv(gen, d)
    far = ~q
    near1 = q.copy()
    near1[3] ^= np.uint32(0xF)
    near2 = q.copy()
    near2[7] ^= np.uint32(0xF0)
    classes = np.stack([far, near1, near2, near1])
    assert ops.search(q, classes) == (1, 4)


def test_search_exact_match_and_single_class(gen):
    q = random_hv(gen, 256)
    assert ops.search(q, q[np.newaxis, :]) == (0, 0)
    classes = np.stack([~q, q, q])
    assert ops.search(q, classes) == (1, 0)


def test_search_works_beyond_8192_dimensions(gen):
    # v1 started the search at a fixed distance of 8192; v2 has no such cap.
    d = 16384
    q = random_hv(gen, d)
    c1 = ~q
    c1[:20] = q[:20]                 # distance 16384 - 640 = 15744
    c0 = ~q                          # distance 16384
    classes = np.stack([c0, c1])
    assert ops.search(q, classes) == (1, 15744)


def test_search_rejects_bad_classes(gen):
    q = random_hv(gen, 256)
    with pytest.raises(ValueError):
        ops.search(q, np.zeros((0, 8), dtype=np.uint32))
    with pytest.raises(ValueError):
        ops.search(q, np.zeros((2, 4), dtype=np.uint32))


# --- v1 characterisation mode (plan item P1.2) -------------------------------------------------


def pi_index_cb16(p):
    # Audit B.C1 / mappings.vhd:179-183 for COUNTER_BITS = 16 (groups of 2 bits).
    return 30 - p if p % 2 == 0 else 32 - p


def test_v1_pi_mapping():
    # Hardware: clip(bundle(0, x), 1) = pi(x). Bit p of every word of the input goes to bit
    # 30 - p (p even) or 32 - p (p odd) of the same word of the output.
    d, cb = 256, 16
    for word in (0, 3, 7):
        for p in range(32):
            x = unit_hv(d, 32 * word + p)
            acc, overflow = ops.bundle(ops.zero_counters(d, cb), x, cb, layout="v1")
            assert not overflow
            out = ops.clip(acc, 1, cb, layout="v1")
            np.testing.assert_array_equal(out, unit_hv(d, 32 * word + pi_index_cb16(p)))
            np.testing.assert_array_equal(ops.pi_v1(x, cb), out)


def test_v1_pi_groups_for_cb8_and_cb4(gen):
    x = random_hv(gen, 1024)
    # cb = 4: groups of 8 bits, 4 groups reversed -> byte swap of every word.
    np.testing.assert_array_equal(ops.pi_v1(x, 4), x.byteswap())
    # cb = 8: groups of 4 bits, 8 groups reversed -> nibble reversal of every word.
    nibble_reversed = np.zeros_like(x)
    for g in range(8):
        nibble_reversed |= ((x >> np.uint32(4 * g)) & np.uint32(0xF)) << np.uint32(4 * (7 - g))
    np.testing.assert_array_equal(ops.pi_v1(x, 8), nibble_reversed)


@pytest.mark.parametrize("cb", CBS)
def test_v1_pi_is_an_involution(gen, cb):
    x = random_hv(gen, 1024)
    np.testing.assert_array_equal(ops.pi_v1(ops.pi_v1(x, cb), cb), x)


@pytest.mark.parametrize("cb", CBS)
def test_v1_clip_of_bundle_is_pi(gen, cb):
    x = random_hv(gen, 1024)
    acc, _ = ops.bundle(ops.zero_counters(1024, cb), x, cb, layout="v1")
    np.testing.assert_array_equal(ops.clip(acc, 1, cb, layout="v1"), ops.pi_v1(x, cb))


@pytest.mark.parametrize("cb", CBS)
def test_v1_bundle_is_natural_bundle_of_pi(gen, cb):
    d = 1024
    acc, _ = random_counters(gen, d, cb)
    x = random_hv(gen, d)
    v1, overflow_v1 = ops.bundle(acc, x, cb, layout="v1")
    v2, overflow_v2 = ops.bundle(acc, ops.pi_v1(x, cb), cb, layout="v2")
    np.testing.assert_array_equal(v1, v2)
    assert overflow_v1 == overflow_v2


@pytest.mark.parametrize("cb", CBS)
def test_v1_counters_to_list_gives_per_dimension_counts(gen, cb):
    d = 256
    x, y = random_hv(gen, d), random_hv(gen, d)
    acc, _ = ops.bundle(ops.zero_counters(d, cb), x, cb, layout="v1")
    acc, _ = ops.bundle(acc, y, cb, layout="v1")
    expected = ops.hv_to_bits(x).astype(np.int64) + ops.hv_to_bits(y)
    np.testing.assert_array_equal(ops.counters_to_list(acc, d, cb, layout="v1"), expected)
    np.testing.assert_array_equal(ops.counters_from_list(expected, cb, layout="v1"), acc)


@pytest.mark.parametrize("cb", CBS)
def test_v1_clip_reads_counters_in_natural_order(gen, cb):
    acc, _ = random_counters(gen, 1024, cb)
    for n in (0, 1, 2, 2**cb - 1):
        np.testing.assert_array_equal(ops.clip(acc, n, cb, layout="v1"),
                                      ops.clip(acc, n, cb, layout="v2"))


@pytest.mark.parametrize("cb", CBS)
def test_v1_clip_threshold_truncated_to_cb_bits(cb):
    # clipping_unit.vhd:91 keeps only the low CB bits of floor(N/2).
    n = 2 * (2**cb) + 4                    # floor(n/2) = 2**cb + 2 -> truncated to 2
    values = np.zeros(256, dtype=np.int64)
    values[0], values[1] = 2, 3
    acc = ops.counters_from_list(values, cb)
    bits = ops.hv_to_bits(ops.clip(acc, n, cb, layout="v1"))
    assert bits[:2].tolist() == [0, 1]
    ops.clip(acc, 2**32 - 1, cb, layout="v1")     # 32-bit operand register
    with pytest.raises(ValueError):
        ops.clip(acc, 2**32, cb, layout="v1")
    with pytest.raises(ValueError):
        ops.clip(acc, n, cb, layout="v2")


# --- cross-check: literal transliteration of the v1 VHDL index expressions ---------------------


def rtl_v1_mapping_in_bundle(row_bits, simd, cb):
    # mappings.vhd:179-183: v_in_bundle(1)(32i + CN(k+1) - 1 downto 32i + CN k)
    #                         := read(1)(32(i+1) - 1 - CN k downto 32(i+1) - CN(k+1))
    cn = 32 // cb
    out = np.zeros_like(row_bits)
    for i in range(simd):
        for k in range(cb):
            for t in range(cn):
                out[32 * i + cn * k + t] = row_bits[32 * (i + 1) - cn * (k + 1) + t]
    return out


def rtl_v1_bundle(acc, hv, simd, cb):
    # bundling_unit.vhd:78-124: for the CB counter rows s of each HV row, lane i, counter k
    # adds operand(1) bit bundle_offset(i) + k with bundle_offset(i) = CN i + CN SIMD s; the RS2
    # row is held for CB counter rows (exec_ctrl.vhd:341-343). Unsigned add wraps mod 2**CB.
    cn, mask = 32 // cb, (1 << cb) - 1
    hv_rows = ops.hv_to_bits(hv).reshape(-1, 32 * simd)
    words = [int(w) for w in acc]
    for r, row in enumerate(hv_rows):
        op1 = rtl_v1_mapping_in_bundle(row, simd, cb)
        for s in range(cb):
            for i in range(simd):
                w = (cb * r + s) * simd + i
                for k in range(cn):
                    field = (words[w] >> (cb * k)) & mask
                    field = (field + int(op1[cn * i + cn * simd * s + k])) & mask
                    words[w] = (words[w] & ~(mask << (cb * k))) | (field << (cb * k))
    return np.array(words, dtype=np.uint32)


def rtl_v1_clip(acc, n, simd, cb):
    # clipping_unit.vhd:91 thr = resize(N(31 downto 1), CB); :93-106 blk(CN i + k) = c > thr;
    # :120-126 out_r <= block_b & out_r(W-1 downto BLOCK_W) once per counter row.
    cn, mask = 32 // cb, (1 << cb) - 1
    thr = (n >> 1) & mask
    width, block = 32 * simd, simd * cn
    rows = []
    counter_rows = np.asarray(acc).reshape(-1, simd)
    for r in range(counter_rows.shape[0] // cb):
        out = [0] * width
        for s in range(cb):
            blk = [0] * block
            for i in range(simd):
                word = int(counter_rows[cb * r + s, i])
                for k in range(cn):
                    blk[cn * i + k] = 1 if ((word >> (cb * k)) & mask) > thr else 0
            out = out[block:] + blk
        rows.extend(out)
    return ops.bits_to_hv(np.array(rows, dtype=np.uint8))


@pytest.mark.parametrize("cb", CBS)
@pytest.mark.parametrize("simd", [1, 4, 8])
def test_v1_model_matches_transliterated_rtl(gen, cb, simd):
    d = 512
    acc, _ = random_counters(gen, d, cb)
    x = random_hv(gen, d)
    expected, _ = ops.bundle(acc, x, cb, layout="v1")
    np.testing.assert_array_equal(rtl_v1_bundle(acc, x, simd, cb), expected)
    for n in (0, 1, 2, 7, 2**cb - 1, 2**cb + 6, 2**32 - 1):
        np.testing.assert_array_equal(rtl_v1_clip(acc, n, simd, cb),
                                      ops.clip(acc, n, cb, layout="v1"))


# --- package-level properties (plan item P1.6) -------------------------------------------------


def test_results_do_not_alias_inputs(gen):
    d, cb = 1024, 8
    x, y = random_hv(gen, d), random_hv(gen, d)
    acc, _ = random_counters(gen, d, cb)
    snapshot = (x.copy(), y.copy(), acc.copy())
    results = [ops.bind(x, y), ops.bundle(acc, x, cb)[0], ops.clip(acc, 3, cb),
               ops.permute(x, 0, 4), ops.permute(x, 8, 4), ops.permute(x, 3, 4), ops.pi_v1(x, cb)]
    for result in results:
        assert not np.shares_memory(result, x)
        assert not np.shares_memory(result, acc)
    for before, after in zip(snapshot, (x, y, acc)):
        np.testing.assert_array_equal(before, after)


def test_package_imports_its_modules():
    import subprocess
    import sys
    from pathlib import Path

    code = ("import hdcref; hdcref.ops.bind; hdcref.rng.Xoshiro128ss; hdcref.encoder.encode; "
            "hdcref.classifier.train; print(hdcref.__version__)")
    env = {"PYTHONPATH": str(Path(__file__).resolve().parents[1])}
    out = subprocess.run([sys.executable, "-c", code], env=env, check=True,
                         capture_output=True, text=True)
    assert out.stdout.strip() == "2.0.0.dev0"
