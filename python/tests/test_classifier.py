# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Tests of hdcref.classifier, including the Iris sanity check (plan item P1.4)."""

import csv
from pathlib import Path

import numpy as np
import pytest

from hdcref import ops
from hdcref.classifier import accumulate, predict, train
from hdcref.encoder import Quantizer, encode, make_base_vectors, make_level_vectors
from hdcref.rng import Xoshiro128ss

REPO_ROOT = Path(__file__).resolve().parents[2]
# The only place that knows where the Iris CSV files are. It points to the legacy v1 copy until
# datasets/iris/ is on this branch (orchestrator ruling for P1.4 / P7); then set it to
# REPO_ROOT / "datasets" / "iris". Both file layouts are understood by iris_files/load_csv.
IRIS_DIR = REPO_ROOT / "lib" / "example" / "Classification" / "Dataset" / "iris"


def iris_files(directory):
    """Return (train, test) paths: datasets/iris (P7) or the legacy v1 names."""
    for train_name, test_name in (("train.csv", "test.csv"),
                                  ("train_preprocessed.csv", "test_preprocessed.csv")):
        if (directory / train_name).is_file() and (directory / test_name).is_file():
            return directory / train_name, directory / test_name
    raise FileNotFoundError(f"no Iris train/test CSV in {directory}")


def load_csv(path):
    """Read a preprocessed CSV in either layout, return (features, labels).

    * datasets/ (P7): ``#`` comment lines, no header, label first;
    * legacy v1: one header line ending with ``class``, label last.
    """
    with open(path, newline="") as handle:
        rows = [row for row in csv.reader(handle) if row and not row[0].startswith("#")]
    if rows[0][-1] == "class":
        body = rows[1:]
        x = np.array([[float(v) for v in row[:-1]] for row in body], dtype=np.float64)
        y = np.array([int(row[-1]) for row in body], dtype=np.int64)
    else:
        x = np.array([[float(v) for v in row[1:]] for row in rows], dtype=np.float64)
        y = np.array([int(row[0]) for row in rows], dtype=np.int64)
    return x, y


def test_load_csv_understands_both_layouts(tmp_path):
    legacy = tmp_path / "legacy.csv"
    legacy.write_text("a,b,class\n0.5,0.25,2\n0.0,1.0,0\n")
    p7 = tmp_path / "p7.csv"
    p7.write_text("# features=2 classes=3\n2,0.5,0.25\n0,0.0,1.0\n")
    for path in (legacy, p7):
        x, y = load_csv(path)
        np.testing.assert_array_equal(x, [[0.5, 0.25], [0.0, 1.0]])
        assert y.tolist() == [2, 0]


def random_hvs(rng, n, d):
    return np.stack([rng.random_hv(d) for _ in range(n)])


# --- accumulate / train ------------------------------------------------------------------------


def test_train_prototype_is_per_class_majority():
    d, cb, n_classes = 256, 8, 3
    rng = Xoshiro128ss(1)
    encoded = random_hvs(rng, 40, d)
    labels = np.array([rng.next_below(n_classes) for _ in range(40)], dtype=np.int64)
    prototypes, counts = train(encoded, labels, n_classes, cb)
    assert prototypes.dtype == np.uint32 and prototypes.shape == (n_classes, d // 32)
    assert counts.tolist() == [int(np.sum(labels == c)) for c in range(n_classes)]
    for c in range(n_classes):
        members = np.array([ops.hv_to_bits(h) for h in encoded[labels == c]], dtype=np.int64)
        expected = ops.bits_to_hv((members.sum(axis=0) > counts[c] // 2).astype(np.uint8))
        np.testing.assert_array_equal(prototypes[c], expected)


def test_accumulate_bundles_in_sample_order():
    d, cb = 256, 16
    rng = Xoshiro128ss(2)
    encoded = random_hvs(rng, 6, d)
    labels = np.array([1, 0, 1, 1, 0, 1])
    counters, counts = accumulate(encoded, labels, 2, cb)
    assert counters.shape == (2, d * cb // 32)
    for c in range(2):
        acc = ops.zero_counters(d, cb)
        for hv in encoded[labels == c]:
            acc, _ = ops.bundle(acc, hv, cb)
        np.testing.assert_array_equal(counters[c], acc)
    assert counts.tolist() == [2, 4]


def test_class_without_samples_has_zero_prototype():
    rng = Xoshiro128ss(3)
    encoded = random_hvs(rng, 4, 256)
    prototypes, counts = train(encoded, np.array([0, 0, 2, 2]), 3, 16)
    assert counts.tolist() == [2, 0, 2]
    assert not prototypes[1].any()


def test_train_rejects_bad_labels():
    encoded = random_hvs(Xoshiro128ss(4), 3, 256)
    with pytest.raises(ValueError):
        train(encoded, np.array([0, 1, 3]), 3, 16)
    with pytest.raises(ValueError):
        train(encoded, np.array([0, -1, 2]), 3, 16)
    with pytest.raises(ValueError):
        train(encoded, np.array([0, 1]), 3, 16)


def test_train_rejects_class_count_not_fitting_cb():
    encoded = random_hvs(Xoshiro128ss(5), 16, 256)
    train(encoded[:15], np.zeros(15, dtype=np.int64), 1, 4)   # 15 = 2**4 - 1 is legal
    with pytest.raises(ValueError):
        train(encoded, np.zeros(16, dtype=np.int64), 1, 4)


# --- predict -----------------------------------------------------------------------------------


def test_predict_returns_class_and_all_distances():
    rng = Xoshiro128ss(6)
    prototypes = random_hvs(rng, 4, 512)
    query = prototypes[2].copy()
    query[0] ^= np.uint32(0b111)
    cls, distances = predict(prototypes, query)
    assert cls == 2
    assert distances.tolist() == [ops.hamming(query, p) for p in prototypes]


def test_predict_ties_go_to_the_lowest_class():
    rng = Xoshiro128ss(7)
    query = rng.random_hv(256)
    prototypes = np.stack([~query, query, query])
    assert predict(prototypes, query)[0] == 1


# --- Iris sanity check -------------------------------------------------------------------------


def run_iris(seed, d=1024, levels=10, cb=16):
    train_csv, test_csv = iris_files(IRIS_DIR)
    x_train, y_train = load_csv(train_csv)
    x_test, y_test = load_csv(test_csv)
    quant = Quantizer.fit(levels, x_train)
    rng = Xoshiro128ss(seed)
    bv = make_base_vectors(rng, x_train.shape[1], d)
    lv = make_level_vectors(rng, levels, d)
    enc_train = np.stack([encode(q, bv, lv, cb) for q in quant(x_train)])
    prototypes, _ = train(enc_train, y_train, 3, cb)
    predictions = [predict(prototypes, encode(q, bv, lv, cb))[0] for q in quant(x_test)]
    return float(np.mean(np.array(predictions) == y_test)), prototypes


def test_iris_csv_is_present_and_well_formed():
    train_csv, test_csv = iris_files(IRIS_DIR)
    x_train, y_train = load_csv(train_csv)
    x_test, y_test = load_csv(test_csv)
    assert x_train.shape == (120, 4) and x_test.shape == (30, 4)
    assert set(y_train.tolist()) == {0, 1, 2} and set(y_test.tolist()) <= {0, 1, 2}


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_iris_sanity_accuracy_above_80_percent(seed):
    # Sanity check of the whole pipeline (quantise, encode, single-pass train, predict) at
    # d = 1024, 10 levels, cb = 16. The 80 % threshold is a smoke test, not a result.
    accuracy, _ = run_iris(seed)
    assert accuracy > 0.80


def test_iris_pipeline_is_deterministic():
    acc_a, protos_a = run_iris(1)
    acc_b, protos_b = run_iris(1)
    assert acc_a == acc_b
    np.testing.assert_array_equal(protos_a, protos_b)


def test_train_error_types():
    encoded = random_hvs(Xoshiro128ss(8), 3, 256)
    labels = np.array([0, 1, 0])
    with pytest.raises(TypeError):
        train(encoded.astype(np.int64), labels, 2, 16)
    with pytest.raises(TypeError):
        train(encoded, labels.astype(np.float64), 2, 16)
    with pytest.raises(TypeError):
        train(encoded, labels, "2", 16)
    with pytest.raises(ValueError):
        train(encoded, labels, 0, 16)
    with pytest.raises(ValueError):
        train(encoded.reshape(-1), labels, 2, 16)
