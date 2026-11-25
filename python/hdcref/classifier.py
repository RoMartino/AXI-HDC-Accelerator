# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Single-pass HDC classifier built from the accelerator operations.

Training is the one the hardware runs (``lib/example/Classification/training.cpp``): each encoded
sample is bundled, in sample order, into the counter block of its class, and every class block is
finally clipped with ``N`` equal to the number of samples of that class (``hvclip`` with
``class_counts[i]``, training.cpp:386-410). Prediction is SEARCH over the class prototypes: the
first class at minimum Hamming distance.

A class with no training sample gets the **all-zero** prototype: its counter block stays zero
and CLIP with ``N = 0`` turns every zero counter into a 0 bit.
"""

from __future__ import annotations

from typing import Tuple

import numpy as np

from . import ops


def _check_samples(encoded: np.ndarray, labels: np.ndarray, n_classes: int) -> np.ndarray:
    if not isinstance(encoded, np.ndarray) or encoded.dtype != np.uint32:
        raise TypeError("encoded must be a numpy.ndarray of dtype uint32")
    if encoded.ndim != 2:
        raise ValueError(f"encoded must have shape (n_samples, d // 32), got {encoded.shape}")
    if isinstance(n_classes, bool) or not isinstance(n_classes, (int, np.integer)):
        raise TypeError(f"n_classes must be an integer, got {type(n_classes).__name__}")
    if n_classes < 1:
        raise ValueError(f"n_classes must be >= 1, got {n_classes}")
    labels = np.asarray(labels)
    if not np.issubdtype(labels.dtype, np.integer):
        raise TypeError(f"labels must be integers, got dtype {labels.dtype}")
    if labels.ndim != 1:
        raise ValueError(f"labels must be 1-D, got shape {labels.shape}")
    if labels.size != encoded.shape[0]:
        raise ValueError(f"{encoded.shape[0]} samples but {labels.size} labels")
    bad = np.flatnonzero((labels < 0) | (labels >= n_classes))
    if bad.size:
        raise ValueError(f"label {int(labels[bad[0]])} of sample {int(bad[0])} is outside "
                         f"[0, {n_classes})")
    return labels.astype(np.int64)


def accumulate(encoded: np.ndarray, labels: np.ndarray, n_classes: int,
               cb: int) -> Tuple[np.ndarray, np.ndarray]:
    """Bundle every encoded sample into the counter block of its class, in sample order.

    Parameters
    ----------
    encoded : ``(n_samples, d // 32)`` encoded HVs.
    labels : ``(n_samples,)`` class indices in ``[0, n_classes)``.
    n_classes : number of classes.
    cb : counter width in bits; no class may have ``2**cb`` samples or more.

    Returns
    -------
    (numpy.ndarray, numpy.ndarray)
        Class counter blocks of shape ``(n_classes, d * cb // 32)`` (layout ``"v2"``) and the
        ``int64`` sample count of every class.
    """
    labels = _check_samples(encoded, labels, n_classes)
    d = ops.WORD_BITS * encoded.shape[1]
    counts = np.bincount(labels, minlength=int(n_classes)).astype(np.int64)
    if np.any(counts >= 2 ** int(cb)):
        worst = int(np.argmax(counts))
        raise ValueError(f"class {worst} has {int(counts[worst])} samples, which do not fit in "
                         f"a {cb}-bit CLIP operand")
    counters = np.stack([ops.zero_counters(d, cb) for _ in range(int(n_classes))])
    for hv, label in zip(encoded, labels):
        counters[label], _ = ops.bundle(counters[label], hv, cb)
    return counters, counts


def train(encoded: np.ndarray, labels: np.ndarray, n_classes: int,
          cb: int) -> Tuple[np.ndarray, np.ndarray]:
    """Single-pass training: :func:`accumulate`, then ``clip(counters[c], counts[c], cb)``.

    A class without samples gets the all-zero HV as prototype (CLIP with ``N = 0`` of a zero
    block: no counter is greater than 0).

    Returns
    -------
    (numpy.ndarray, numpy.ndarray)
        Prototypes of shape ``(n_classes, d // 32)`` and the ``int64`` sample count per class.
    """
    counters, counts = accumulate(encoded, labels, n_classes, cb)
    prototypes = np.stack([ops.clip(counters[c], int(counts[c]), cb)
                           for c in range(int(n_classes))])
    return prototypes, counts


def predict(prototypes: np.ndarray, query: np.ndarray) -> Tuple[int, np.ndarray]:
    """Classify ``query``: SEARCH over ``prototypes`` (first class at minimum distance).

    Returns
    -------
    (int, numpy.ndarray)
        The predicted class and the ``int64`` Hamming distance to every prototype.
    """
    index, _ = ops.search(query, prototypes)
    distances = np.array([ops.hamming(query, p) for p in prototypes], dtype=np.int64)
    return index, distances
