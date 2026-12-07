# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""End to end: the Iris classifier computed by the RTL is the golden model, bit by bit.

The whole pipeline of ``hdcref`` (``encoder.encode``, ``classifier.train``, ``classifier.predict``;
the encoding order of the v1 driver) runs twice: once in Python, once on the accelerator through
AXI with the v2 protocol, every operation an instruction of the RTL:

* encode a sample: zero the counter block (MEMLD), then for every feature ``f``
  ``BIND(tmp, BV[f], LV[q_f])`` and ``BUNDLE(acc, acc, tmp)`` in place, then ``CLIP(enc, acc, F)``;
* train: ``BUNDLE`` every encoded training sample into the counter block of its class, then
  ``CLIP`` every class block with ``N`` = its number of samples: the prototypes, contiguous;
* predict: encode the test sample, ``SEARCH`` over the prototypes, and ``SIM`` against each
  prototype for the distances.

The test requires, for every sample: the encoded HV equal to ``hdcref`` (read back from the
scratchpad), the prototypes equal, the predicted class and SEARCH_DIST equal, the SIM distances
equal; and so the accuracy of the RTL equal to the golden accuracy. Data: ``datasets/iris`` (120
training and 30 test samples, features in [0, 1]); D = 1024, 10 levels, seed 1. With CB = 4 a
counter holds at most 15, so each class trains on its first 15 samples (logged); CB >= 8 uses
the whole training set.
"""

from __future__ import annotations

import csv
import os
from pathlib import Path

import cocotb
import numpy as np
from hdc_tb import HdcEnv, is_v2_hardware
from hdcref import ops
from hdcref import regmap as rm
from hdcref.classifier import predict, train
from hdcref.encoder import Quantizer, encode, make_base_vectors, make_level_vectors
from hdcref.rng import Xoshiro128ss

REPO = Path(os.environ.get("HDC_REPO") or Path(__file__).resolve().parents[2])
IRIS = REPO / "datasets" / "iris"
D, LEVELS, SEED = 1024, 10, 1


def load_csv(path: Path):
    """Rows ``label, f0, f1, ...`` after a ``# features=<n> classes=<k>`` header."""
    labels, features = [], []
    with path.open() as fh:
        header = fh.readline()
        n_classes = int(header.split("classes=")[1])
        for row in csv.reader(fh):
            if row:
                labels.append(int(row[0]))
                features.append([float(v) for v in row[1:]])
    return np.array(features), np.array(labels, dtype=np.int64), n_classes


class Layout:
    """Where everything lives in the scratchpad (the sources of each instruction in two banks)."""

    def __init__(self, env: HdcEnv, n_features: int, n_classes: int) -> None:
        cfg = env.cfg
        hv, cnt = D // 8, D * cfg.cb // 8
        self.bv = [cfg.base(0) + f * hv for f in range(n_features)]             # bank 0
        self.lv = [cfg.base(1) + v * hv for v in range(LEVELS)]                 # bank 1
        self.protos = cfg.base(1) + LEVELS * hv                                 # bank 1
        self.acc = cfg.base(2)                                                  # bank 2
        self.classes = [cfg.base(2) + (c + 1) * cnt for c in range(n_classes)]  # bank 2
        self.tmp = cfg.base(3)                                                  # bank 3
        self.enc = cfg.base(3) + hv                                             # bank 3
        self.result = cfg.base(0) + n_features * hv                             # bank 0
        assert self.classes[-1] + cnt <= cfg.base(3) and self.protos + n_classes * hv <= cfg.base(2)


async def encode_on_rtl(env: HdcEnv, lay: Layout, q: np.ndarray) -> np.ndarray:
    """The encoder sequence of the v1 driver, every step an instruction; returns the HV read
    back from the scratchpad."""
    cfg = env.cfg
    await env.load_region(lay.acc, ops.zero_counters(D, cfg.cb))
    for f, level in enumerate(q):
        await env.bind(lay.tmp, lay.bv[f], lay.lv[int(level)], D)
        await env.bundle(lay.acc, lay.acc, lay.tmp, D)
    await env.clip(lay.enc, lay.acc, len(q), D)
    return await env.store_region(lay.enc, D // 8)


@cocotb.test()
async def test_e2e_iris_rtl_equals_golden(dut):
    """Iris: encoded HVs, prototypes, classes and distances of the RTL equal hdcref."""
    env = HdcEnv(dut)
    await env.start()
    assert await is_v2_hardware(env), "the end-to-end test runs on v2 hardware"
    cfg = env.cfg
    x_train, y_train, n_classes = load_csv(IRIS / "train.csv")
    x_test, y_test, _ = load_csv(IRIS / "test.csv")
    n_features = x_train.shape[1]
    limit = (1 << cfg.cb) - 1                       # a class count must fit a counter
    keep, seen = [], {}
    for i, label in enumerate(y_train):
        if seen.get(int(label), 0) < limit:
            keep.append(i)
            seen[int(label)] = seen.get(int(label), 0) + 1
    x_train, y_train = x_train[keep], y_train[keep]
    dut._log.info("Iris: %d training samples (at most %d per class), %d test samples, D=%d",
                  len(y_train), limit, len(y_test), D)

    # golden model
    quant = Quantizer(LEVELS, np.zeros(n_features), np.ones(n_features))
    rng = Xoshiro128ss(SEED)
    bv = make_base_vectors(rng, n_features, D)
    lv = make_level_vectors(rng, LEVELS, D)
    q_train, q_test = quant(x_train), quant(x_test)
    enc_train = np.stack([encode(q, bv, lv, cfg.cb) for q in q_train])
    prototypes, counts = train(enc_train, y_train, n_classes, cfg.cb)
    golden = [predict(prototypes, encode(q, bv, lv, cfg.cb)) for q in q_test]

    # the same on the RTL
    lay = Layout(env, n_features, n_classes)
    for f in range(n_features):
        await env.load_region(lay.bv[f], bv[f])
    for v in range(LEVELS):
        await env.load_region(lay.lv[v], lv[v])
    for c in range(n_classes):
        await env.load_region(lay.classes[c], ops.zero_counters(D, cfg.cb))
    for i, (q, label) in enumerate(zip(q_train, y_train)):
        enc = await encode_on_rtl(env, lay, q)
        assert np.array_equal(enc, enc_train[i]), f"training sample {i}: encoded HV"
        await env.bundle(lay.classes[label], lay.classes[label], lay.enc, D)
    for c in range(n_classes):
        await env.clip(lay.protos + c * D // 8, lay.classes[c], int(counts[c]), D)
    got_protos = (await env.store_region(lay.protos, n_classes * D // 8)).reshape(n_classes, -1)
    assert np.array_equal(got_protos, prototypes), "prototypes"
    correct_rtl = correct_golden = 0
    for i, (q, label) in enumerate(zip(q_test, y_test)):
        enc = await encode_on_rtl(env, lay, q)
        want_class, want_dist = golden[i]
        assert np.array_equal(enc, encode(q, bv, lv, cfg.cb)), f"test sample {i}: encoded HV"
        await env.search(lay.result, lay.enc, lay.protos, n_classes, D)
        got_index = int((await env.store_region(lay.result, cfg.row_bytes))[0])
        got_dist = await env.read_reg(rm.SEARCH_DIST)
        assert (got_index, got_dist) == (want_class, int(want_dist.min())), \
            f"test sample {i}: SEARCH {got_index}/{got_dist}, golden {want_class}/{want_dist}"
        sims = []
        for c in range(n_classes):
            await env.sim(lay.result, lay.enc, lay.protos + c * D // 8, D)
            sims.append(int((await env.store_region(lay.result, cfg.row_bytes))[0]))
        assert sims == want_dist.tolist(), f"test sample {i}: SIM {sims}, golden {want_dist}"
        correct_rtl += int(got_index == label)
        correct_golden += int(want_class == label)
    assert correct_rtl == correct_golden
    dut._log.info("Iris accuracy: RTL %d/%d = %.1f %%, golden %d/%d (identical, sample by "
                  "sample)", correct_rtl, len(y_test), 100.0 * correct_rtl / len(y_test),
                  correct_golden, len(y_test))
