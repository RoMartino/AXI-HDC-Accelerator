# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Tests of hdcref.rng (plan item P1.3)."""

import numpy as np
import pytest

from hdcref.rng import SplitMix64, Xoshiro128ss


def test_splitmix64_published_reference():
    # Published test vector of the Rust crate rand_xoshiro (src/splitmix64.rs, test "reference"):
    # "These values were produced with the reference implementation:
    #  http://xoshiro.di.unimi.it/splitmix64.c"
    expected = [
        1985237415132408290, 2979275885539914483, 13511426838097143398, 8488337342461049707,
        15141737807933549159, 17093170987380407015, 16389528042912955399, 13177319091862933652,
        10841969400225389492, 17094824097954834098, 3336622647361835228, 9678412372263018368,
    ]
    sm = SplitMix64(1477776061723855037)
    assert [sm.next_u64() for _ in expected] == expected


def test_xoshiro128ss_published_reference():
    # Published test vector of rand_xoshiro (src/xoshiro128starstar.rs, test "reference"),
    # state s = {1, 2, 3, 4}: "These values were produced with the reference implementation
    # (v1.1): http://xoshiro.di.unimi.it/xoshiro128starstar.c"
    expected = [11520, 0, 5927040, 70819200, 2031721883, 1637235492, 1287239034, 3734860849,
                3729100597, 4258142804]
    rng = Xoshiro128ss.from_state((1, 2, 3, 4))
    assert [rng.next_u32() for _ in expected] == expected


def test_seed_expands_through_splitmix64():
    # s[0], s[1] = low and high halves of the first SplitMix64 output, s[2], s[3] of the second.
    seed = 1477776061723855037
    a, b = 1985237415132408290, 2979275885539914483
    rng = Xoshiro128ss(seed)
    assert rng.state == (a & 0xFFFFFFFF, a >> 32, b & 0xFFFFFFFF, b >> 32)


@pytest.mark.parametrize("seed,state,outputs", [
    # Produced by an independent C program built from the reference splitmix64.c and
    # xoshiro128starstar.c (v1.1) with the seeding rule above.
    (0, (2065550767, 3793791033, 2713282036, 1853398634),
     [3737715805, 2584255861, 2876756834, 3286328325, 1553311962, 1625202774, 3260698944,
      2754151956]),
    (12345, (2849051040, 571572824, 4145281261, 879680741),
     [2314518269, 2498321016, 2055377852, 4042509560, 1267802836, 503974162, 1443322985,
      3447162595]),
    (2**64 - 1, (459615264, 3839455607, 3690365641, 3919575143),
     [477689756, 2493998634, 555695776, 607808419, 61340979, 301466976, 2478485284,
      2565876330]),
])
def test_seeded_outputs_match_c_reference(seed, state, outputs):
    rng = Xoshiro128ss(seed)
    assert rng.state == state
    assert [rng.next_u32() for _ in outputs] == outputs


@pytest.mark.parametrize("seed", [-1, 2**64])
def test_seed_must_be_64_bit(seed):
    with pytest.raises(ValueError):
        Xoshiro128ss(seed)


def test_all_zero_state_rejected():
    with pytest.raises(ValueError):
        Xoshiro128ss.from_state((0, 0, 0, 0))


def test_random_hv_is_consecutive_words():
    a, b = Xoshiro128ss(7), Xoshiro128ss(7)
    hv = a.random_hv(256)
    assert hv.dtype == np.uint32 and hv.shape == (8,)
    assert hv.tolist() == [b.next_u32() for _ in range(8)]
    assert a.state == b.state


def test_bit31_is_not_constant():
    # rand() of glibc never sets bit 31 (audit B.H2); the specified generator must.
    words = Xoshiro128ss(2026).random_hv(32 * 10_000)
    ones = int(np.count_nonzero(words >> np.uint32(31)))
    assert 0 < ones < words.size
    assert 0.45 < ones / words.size < 0.55


def test_random_hv_rejects_bad_dimension():
    with pytest.raises(ValueError):
        Xoshiro128ss(1).random_hv(100)


@pytest.mark.parametrize("n", [1, 2, 3, 10, 1000, 2**31 + 1, 2**32])
def test_next_below_is_rejection_sampling(n):
    # Specified algorithm: limit = 2**32 - (2**32 mod n); draw x = next_u32() until x < limit;
    # return x mod n.
    a, b = Xoshiro128ss(99), Xoshiro128ss(99)
    limit = 2**32 - (2**32 % n)
    for _ in range(50):
        x = b.next_u32()
        while x >= limit:
            x = b.next_u32()
        assert a.next_below(n) == x % n
    assert a.state == b.state


def test_next_below_rejects_a_draw_when_needed():
    # With n = 2**31 + 1 about half of the draws are rejected: check that it really happens.
    rng, probe = Xoshiro128ss(5), Xoshiro128ss(5)
    draws = 0
    for _ in range(20):
        rng.next_below(2**31 + 1)
    while probe.state != rng.state:
        probe.next_u32()
        draws += 1
    assert draws > 20


@pytest.mark.parametrize("n", [0, -3, 2**32 + 1])
def test_next_below_range(n):
    with pytest.raises(ValueError):
        Xoshiro128ss(1).next_below(n)


def test_from_state_error_types():
    with pytest.raises(TypeError):
        Xoshiro128ss.from_state((1.0, 2, 3, 4))
    with pytest.raises(ValueError):
        Xoshiro128ss.from_state((1, 2, 3))
