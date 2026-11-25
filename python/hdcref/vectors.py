# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Golden-vector generation, verification and command line (contract K3).

The golden vectors tie the Python model, the C++ library (``hdc::testing::read_hdcvec``) and the
RTL tests (cocotb reads them through :func:`read`) to the same expected results. The text format,
its case schema, the parser and the writer are in :mod:`hdcref.hdcvec`; this module re-exports
their public names (``read``, ``loads``, ``dumps``, ``write``, ``index``, ``file_name``,
``parse_file_name``, ``Case``, ``Config``, ``VectorFile``, ``SCHEMA``, ``check_schema``) and adds
the generators. The tracked files are regenerated with::

    PYTHONPATH=python python3 -m hdcref.vectors export --out tests/vectors [--check]

``--check`` regenerates in memory and fails (exit status 1) if a tracked file is missing, stale
or unexpected.

Files and axes
--------------
Files are named ``<op>_d<d>_s<simd>_cb<cb>_<layout>.hdcvec``. An operation gets one file per
value of the axes its result depends on, and only the canonical value ``simd=16``, ``cb=16``,
``layout=v2`` of the others (:data:`AXES`, :func:`matrix`):

* ``bundle`` and ``clip``: ``d`` x ``cb`` x ``layout``;
* ``permute``: ``d`` x ``simd``, only where ``d`` is a whole number of rows (``d = 256`` has
  no file for ``simd`` 16 and 32);
* all the others: ``d`` only. For them ``simd=16`` in the name carries no meaning, and a test
  on hardware must itself skip sizes that are not a whole number of rows of its SIMD (for
  example ``d = 256`` with SIMD 16 or 32). ``encode`` and ``train`` keep ``F <= 15`` features
  and ``<= 15`` samples per class, so their results are valid for every ``cb`` in {4, 8, 16}.

Extra files (:data:`EXTRA_FILES`): ``permute`` at ``d = 4096`` for SIMD 16 and 32 (``R = 8``
and ``4``), because at ``d = 1024`` those widths have ``R = 2`` and ``R = 1``, where a rotation
by ``+k`` equals one by ``-k`` and a reversed direction would go unnoticed (the ``R <= 2``
files stay as degenerate cases: granularity and identity); ``sim`` and ``search`` at
``d = 16384`` with minimum distances above 8192.

:func:`index` lists the ``(op, d, simd, cb, layout)`` available in a directory. Each file has
:func:`default_cases` random cases (:data:`DEFAULT_CASES` = 50; :data:`LARGE_D_CASES` for
``d = 16384``) plus the edge cases of its operation; its inputs are drawn from
``Xoshiro128ss(seed)`` in case order.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np

from . import classifier, encoder, ops
from .hdcvec import (
    CASE_PARAMS,
    FORMAT_VERSION,
    LAYOUTS,
    OPS,
    SCHEMA,
    Case,
    Config,
    Key,
    Value,
    VectorFile,
    check_schema,
    dumps,
    file_name,
    index,
    loads,
    parse_file_name,
    read,
    values_equal,
    write,
)
from .rng import Xoshiro128ss

__all__ = [
    "CASE_PARAMS", "FORMAT_VERSION", "OPS", "SCHEMA", "Case", "Config", "VectorFile",
    "check_schema", "dumps", "file_name", "index", "loads", "parse_file_name", "read", "write",
    "AXES", "DEFAULT_CASES", "DEFAULT_SEED", "EXTRA_FILES", "default_cases", "expected_outputs",
    "generate", "main", "matrix", "verify",
]

DIMENSIONS = (256, 1024)
SIMDS = (4, 8, 16, 32)
COUNTER_BITS = (4, 8, 16)
CANONICAL_SIMD = 16
CANONICAL_CB = 16
CANONICAL_LAYOUT = "v2"
DEFAULT_SEED = 12345
DEFAULT_CASES = 50

EXTRA_FILES = (
    ("permute", 4096, 16), ("permute", 4096, 32),   # R = 8 and 4: the direction is visible
    ("sim", 16384, CANONICAL_SIMD), ("search", 16384, CANONICAL_SIMD),   # D > 8192
)
"""Files beyond the ``DIMENSIONS`` x axes matrix: ``(op, d, simd)``, canonical ``cb``/layout.

With ``R <= 2`` rows a rotation by ``+k`` and by ``-k`` coincide, so the ``d = 1024`` PERM files
at SIMD 16 (``R = 2``) and 32 (``R = 1``) cannot detect a reversed direction; ``d = 4096``
(``R = 8`` and ``4``) can. ``d = 16384`` exercises distances above 8192 (v1's fixed start value
of SEARCH)."""

LARGE_D_CASES = 3
"""Random cases in the files whose ``d`` is not in ``DIMENSIONS`` (``d = 16384``: small)."""


def default_cases(op: str, d: int) -> int:
    """Return the number of random cases of the tracked file of ``op`` at dimension ``d``."""
    if d in DIMENSIONS or op == "permute":
        return DEFAULT_CASES
    return LARGE_D_CASES

AXES = {
    "bind": ("d",),
    "bundle": ("d", "cb", "layout"),
    "clip": ("d", "cb", "layout"),
    "permute": ("d", "simd"),
    "sim": ("d",),
    "search": ("d",),
    "encode": ("d",),
    "train": ("d",),
    "predict": ("d",),
}
"""Axes on which the result of each operation depends (see the module docstring)."""


def matrix() -> List[Key]:
    """Return the ``(op, d, simd, cb, layout)`` combinations the exporter generates."""
    keys: List[Key] = []
    for op, axes in AXES.items():
        for d in DIMENSIONS:
            for simd in SIMDS if "simd" in axes else (CANONICAL_SIMD,):
                if op == "permute" and d % (ops.WORD_BITS * simd):
                    continue
                for cb in COUNTER_BITS if "cb" in axes else (CANONICAL_CB,):
                    for layout in LAYOUTS if "layout" in axes else (CANONICAL_LAYOUT,):
                        keys.append((op, d, simd, cb, layout))
    for op, d, simd in EXTRA_FILES:
        keys.append((op, d, simd, CANONICAL_CB, CANONICAL_LAYOUT))
    return keys


# --- expected outputs and verification ---------------------------------------------------------


def _rows(words: np.ndarray, count: int, d: int, what: str) -> np.ndarray:
    per_row = d // ops.WORD_BITS
    if words.size != count * per_row:
        raise ValueError(f"{what} has {words.size} words, expected {count} x {per_row}")
    return words.reshape(count, per_row)


def expected_outputs(op: str, config: Config, params: Dict[str, int],
                     inputs: Dict[str, np.ndarray]) -> Dict[str, Value]:
    """Compute the outputs of a case with :mod:`hdcref` (the normative definition)."""
    d, cb, layout = config.d, config.cb, config.layout
    if op == "bind":
        return {"rd": ops.bind(inputs["a"], inputs["b"])}
    if op == "bundle":
        rd, overflow = ops.bundle(inputs["acc"], inputs["hv"], cb, layout)
        return {"rd": rd, "overflow": int(overflow)}
    if op == "clip":
        return {"rd": ops.clip(inputs["acc"], params["n"], cb, layout)}
    if op == "permute":
        return {"rd": ops.permute(inputs["hv"], params["k"], config.simd)}
    if op == "sim":
        return {"distance": ops.hamming(inputs["a"], inputs["b"])}
    if op == "search":
        classes = _rows(inputs["classes"], params["classes"], d, "classes")
        best, distance = ops.search(inputs["query"], classes)
        return {"index": best, "distance": distance}
    if op == "encode":
        q = inputs["q"].astype(np.int64)
        if q.size != params["n"]:
            raise ValueError(f"n = {params['n']} but q has {q.size} levels")
        bv = _rows(inputs["bv"], q.size, d, "bv")
        lv = inputs["lv"].reshape(-1, d // ops.WORD_BITS)
        return {"rd": encoder.encode(q, bv, lv, cb)}
    if op == "train":
        labels = inputs["labels"].astype(np.int64)
        encoded = _rows(inputs["encoded"], labels.size, d, "encoded")
        prototypes, counts = classifier.train(encoded, labels, params["classes"], cb)
        return {"prototypes": prototypes.reshape(-1), "counts": counts.astype(np.uint32)}
    if op == "predict":
        prototypes = _rows(inputs["prototypes"], params["classes"], d, "prototypes")
        best, distances = classifier.predict(prototypes, inputs["query"])
        return {"class": best, "distances": distances.astype(np.uint32)}
    raise ValueError(f"unknown op {op!r}")


def verify(vector_file: VectorFile) -> None:
    """Recompute every case with :mod:`hdcref`; raise :class:`AssertionError` on a mismatch.

    Every message starts with ``case <id> (<op>)``: a case that does not follow the schema
    (missing or unexpected parameter, input or output), whose inputs the model rejects (for
    example inconsistent sizes), or whose outputs differ from the model.
    """
    for case in vector_file.cases:
        where = f"case {case.id} ({case.op})"
        try:
            check_schema(case)
        except ValueError as exc:
            raise AssertionError(str(exc)) from None
        try:
            expected = expected_outputs(case.op, vector_file.config, case.params, case.inputs)
        except (TypeError, ValueError) as exc:
            raise AssertionError(f"{where}: the model rejects the inputs: {exc}") from None
        for name, value in expected.items():
            if not values_equal(value, case.outputs[name]):
                raise AssertionError(f"{where}: output {name!r} differs from the model")


# --- generator ---------------------------------------------------------------------------------


class _Builder:
    """Collects the cases of one file, computing the outputs with :func:`expected_outputs`."""

    def __init__(self, op: str, config: Config) -> None:
        self.op = op
        self.config = config
        self.cases: List[Case] = []

    def add(self, case_id: str, inputs: Dict[str, np.ndarray], **params: int) -> None:
        ordered = {key: int(params[key]) for key in CASE_PARAMS if key in params}
        outputs = expected_outputs(self.op, self.config, ordered, inputs)
        self.cases.append(Case(case_id, self.op, ordered, dict(inputs), outputs))


def _flip_random(rng: Xoshiro128ss, hv: np.ndarray, flips: int) -> np.ndarray:
    """Return ``hv`` with ``flips`` random dimensions toggled (positions may repeat)."""
    bits = ops.hv_to_bits(hv)
    for _ in range(flips):
        bits[rng.next_below(bits.size)] ^= 1
    return ops.bits_to_hv(bits)


def _random_counters(rng: Xoshiro128ss, d: int, cb: int) -> np.ndarray:
    """Uniform counters: ``d * cb / 32`` random words (any word is a valid counter block)."""
    return rng.random_hv(d * cb)


def _counters_below(rng: Xoshiro128ss, d: int, cb: int, bound: int,
                    offset: int = 0) -> np.ndarray:
    """Counters uniform in ``[offset, offset + bound)``, packed in natural order."""
    values = np.array([offset + rng.next_below(bound) for _ in range(d)], dtype=np.int64)
    return ops.counters_from_list(values, cb)


def _gen_bind(b: _Builder, rng: Xoshiro128ss, count: int) -> None:
    d = b.config.d
    for i in range(count):
        b.add(f"r{i:03d}", {"a": rng.random_hv(d), "b": rng.random_hv(d)})
    x = rng.random_hv(d)
    b.add("edge-zero", {"a": ops.zero_hv(d), "b": ops.zero_hv(d)})
    b.add("edge-self", {"a": x, "b": x.copy()})
    b.add("edge-complement", {"a": x, "b": ~x})


def _gen_bundle(b: _Builder, rng: Xoshiro128ss, count: int) -> None:
    d, cb = b.config.d, b.config.cb
    full = ops.counters_from_list(np.full(d, 2**cb - 1, dtype=np.int64), cb)
    for i in range(count):
        mode = i % 4
        if mode == 2:     # counters at 2**cb - 1 or 2**cb - 2: overflow likely
            values = (2**cb - 1) - ops.hv_to_bits(rng.random_hv(d)).astype(np.int64)
            acc = ops.counters_from_list(values, cb)
        elif mode == 3:   # first accumulation
            acc = ops.zero_counters(d, cb)
        else:
            acc = _random_counters(rng, d, cb)
        b.add(f"r{i:03d}", {"acc": acc, "hv": rng.random_hv(d)})
    ones = np.full(d // ops.WORD_BITS, 0xFFFFFFFF, dtype=np.uint32)
    b.add("edge-wrap-all", {"acc": full, "hv": ones})
    b.add("edge-full-zero-hv", {"acc": full, "hv": ops.zero_hv(d)})
    b.add("edge-zero-acc", {"acc": ops.zero_counters(d, cb), "hv": rng.random_hv(d)})
    b.add("edge-wrap-some", {"acc": full, "hv": rng.random_hv(d)})


def _gen_clip(b: _Builder, rng: Xoshiro128ss, count: int) -> None:
    d, cb, layout = b.config.d, b.config.cb, b.config.layout
    limit = 2**cb
    for i in range(count):
        mode = i % 3
        if mode == 0:     # uniform counters and threshold
            b.add(f"r{i:03d}", {"acc": _random_counters(rng, d, cb)}, n=rng.next_below(limit))
        elif mode == 1 or layout == "v2":   # realistic: counters in [0, n]
            n = rng.next_below(limit)
            b.add(f"r{i:03d}", {"acc": _counters_below(rng, d, cb, n + 1)}, n=n)
        else:             # v1 only: any 32-bit N, threshold truncated to cb bits
            b.add(f"r{i:03d}", {"acc": _random_counters(rng, d, cb)}, n=rng.next_u32())
    # Counters 4, 5 or 6 with n = 10: 5 is the tie (bit 0), 6 the strict majority (bit 1).
    b.add("edge-tie-even-n", {"acc": _counters_below(rng, d, cb, 3, offset=4)}, n=10)
    b.add("edge-n-zero", {"acc": _counters_below(rng, d, cb, 2)}, n=0)
    b.add("edge-n-max", {"acc": _random_counters(rng, d, cb)}, n=limit - 1)
    acc_once, _ = ops.bundle(ops.zero_counters(d, cb), rng.random_hv(d), cb, layout)
    b.add("edge-bundle-once", {"acc": acc_once}, n=1)
    if layout == "v1":
        b.add("edge-v1-n-truncated", {"acc": _counters_below(rng, d, cb, 6)}, n=2 * limit + 4)
        b.add("edge-v1-n-max", {"acc": _random_counters(rng, d, cb)}, n=ops.OPERAND_MAX)


def _gen_permute(b: _Builder, rng: Xoshiro128ss, count: int) -> None:
    d, simd = b.config.d, b.config.simd
    rows = d // (ops.WORD_BITS * simd)
    for i in range(count):
        k = rng.next_below(2 * rows + 1) if i % 2 == 0 else rng.next_u32()
        b.add(f"r{i:03d}", {"hv": rng.random_hv(d)}, k=k)
    # Each edge operand appears once: with R = 1 or 2 some names would denote the same k
    # (k = 1 is also k = R when R = 1), so the later name is dropped.
    used = set()
    for case_id, k in (("edge-k-zero", 0), ("edge-k-r", rows), ("edge-k-one", 1),
                       ("edge-k-r-minus-1", rows - 1), ("edge-k-r-plus-1", rows + 1),
                       ("edge-k-3r", 3 * rows), ("edge-k-max", ops.OPERAND_MAX)):
        if k in used:
            continue
        used.add(k)
        b.add(case_id, {"hv": rng.random_hv(d)}, k=k)


def _gen_sim(b: _Builder, rng: Xoshiro128ss, count: int) -> None:
    d = b.config.d
    for i in range(count):
        a = rng.random_hv(d)
        other = rng.random_hv(d) if i % 2 == 0 else _flip_random(rng, a, rng.next_below(9))
        b.add(f"r{i:03d}", {"a": a, "b": other})
    x = rng.random_hv(d)
    b.add("edge-equal", {"a": x, "b": x.copy()})
    b.add("edge-complement", {"a": x, "b": ~x})
    if d > 8192:
        far = ~x
        far[:20] = x[:20]                      # distance d - 640 > 8192
        b.add("edge-above-8192", {"a": x, "b": far})


def _near(rng: Xoshiro128ss, hv: np.ndarray) -> np.ndarray:
    return _flip_random(rng, hv, 1 + rng.next_below(hv.size * ops.WORD_BITS // 8))


def _gen_classes_query(rng: Xoshiro128ss, d: int, i: int) -> Tuple[np.ndarray, np.ndarray, int]:
    n = 1 + rng.next_below(4 if d in DIMENSIONS else 3)
    classes = np.stack([rng.random_hv(d) for _ in range(n)])
    query = rng.random_hv(d) if i % 2 == 0 else _near(rng, classes[rng.next_below(n)])
    return classes, query, n


def _tie_classes(rng: Xoshiro128ss, d: int) -> Tuple[np.ndarray, np.ndarray]:
    query = rng.random_hv(d)
    near1, near2 = query.copy(), query.copy()
    near1[0] ^= np.uint32(0x0000000F)
    near2[1] ^= np.uint32(0x000000F0)
    return query, np.stack([~query, near1, near2, near1])


def _gen_search(b: _Builder, rng: Xoshiro128ss, count: int) -> None:
    d = b.config.d
    for i in range(count):
        classes, query, n = _gen_classes_query(rng, d, i)
        b.add(f"r{i:03d}", {"query": query, "classes": classes.reshape(-1)}, classes=n)
    query = rng.random_hv(d)
    b.add("edge-max-distance", {"query": query, "classes": np.concatenate([~query, ~query])},
          classes=2)
    if d > 8192:
        # Large d (kept small): minimum above 8192 at class 1 (v1 started at 8192 and would have
        # returned 0), a tie above 8192 between classes 1 and 2, and an exact match.
        near = ~query
        near[:20] = query[:20]
        b.add("edge-min-above-8192", {"query": query,
                                      "classes": np.concatenate([~query, near])}, classes=2)
        b.add("edge-tie-above-8192", {"query": query,
                                      "classes": np.concatenate([~query, near, near])},
              classes=3)
        b.add("edge-exact", {"query": query, "classes": np.concatenate([near, query])},
              classes=2)
        return
    query, classes = _tie_classes(rng, d)
    b.add("edge-tie", {"query": query, "classes": classes.reshape(-1)}, classes=4)
    query = rng.random_hv(d)
    classes = np.stack([rng.random_hv(d), rng.random_hv(d), query.copy(), query.copy()])
    b.add("edge-exact", {"query": query, "classes": classes.reshape(-1)}, classes=4)
    same = rng.random_hv(d)
    b.add("edge-all-equal", {"query": rng.random_hv(d), "classes": np.tile(same, 4)},
          classes=4)
    b.add("edge-single-class", {"query": rng.random_hv(d), "classes": rng.random_hv(d)},
          classes=1)


def _encode_case(rng: Xoshiro128ss, d: int, features: int, levels: int,
                 same_level: bool = False) -> Dict[str, np.ndarray]:
    bv = encoder.make_base_vectors(rng, features, d)
    lv = encoder.make_level_vectors(rng, levels, d)
    if same_level:
        q = np.full(features, rng.next_below(levels), dtype=np.uint32)
    else:
        q = np.array([rng.next_below(levels) for _ in range(features)], dtype=np.uint32)
    return {"q": q, "bv": bv.reshape(-1), "lv": lv.reshape(-1)}


def _gen_encode(b: _Builder, rng: Xoshiro128ss, count: int) -> None:
    d = b.config.d
    for i in range(count):
        features, levels = 1 + rng.next_below(5), 1 + rng.next_below(4)
        b.add(f"r{i:03d}", _encode_case(rng, d, features, levels), n=features)
    b.add("edge-f-15", _encode_case(rng, d, 15, 10), n=15)
    b.add("edge-single-feature", _encode_case(rng, d, 1, 4), n=1)
    b.add("edge-single-level", _encode_case(rng, d, 6, 1), n=6)
    b.add("edge-same-level", _encode_case(rng, d, 8, 5, same_level=True), n=8)
    b.add("edge-even-f", _encode_case(rng, d, 2, 3), n=2)


def _train_case(rng: Xoshiro128ss, d: int, labels: Sequence[int]) -> Dict[str, np.ndarray]:
    encoded = np.stack([rng.random_hv(d) for _ in labels])
    return {"encoded": encoded.reshape(-1), "labels": np.array(labels, dtype=np.uint32)}


def _gen_train(b: _Builder, rng: Xoshiro128ss, count: int) -> None:
    d = b.config.d
    for i in range(count):
        n_classes, samples = 1 + rng.next_below(3), 1 + rng.next_below(6)
        labels = [rng.next_below(n_classes) for _ in range(samples)]
        b.add(f"r{i:03d}", _train_case(rng, d, labels), classes=n_classes)
    b.add("edge-empty-class", _train_case(rng, d, [0, 2, 0, 2, 2]), classes=3)
    b.add("edge-single-class", _train_case(rng, d, [0, 0, 0]), classes=1)
    b.add("edge-count-15", _train_case(rng, d, [0] * 15 + [1]), classes=2)
    b.add("edge-even-tie", _train_case(rng, d, [0, 0]), classes=1)


def _gen_predict(b: _Builder, rng: Xoshiro128ss, count: int) -> None:
    d = b.config.d
    for i in range(count):
        prototypes, query, n = _gen_classes_query(rng, d, i)
        b.add(f"r{i:03d}", {"prototypes": prototypes.reshape(-1), "query": query}, classes=n)
    query, prototypes = _tie_classes(rng, d)
    b.add("edge-tie", {"prototypes": prototypes.reshape(-1), "query": query}, classes=4)
    query = rng.random_hv(d)
    prototypes = np.stack([rng.random_hv(d), query.copy(), rng.random_hv(d)])
    b.add("edge-exact", {"prototypes": prototypes.reshape(-1), "query": query}, classes=3)


_GENERATORS: Dict[str, Callable[[_Builder, Xoshiro128ss, int], None]] = {
    "bind": _gen_bind, "bundle": _gen_bundle, "clip": _gen_clip, "permute": _gen_permute,
    "sim": _gen_sim, "search": _gen_search, "encode": _gen_encode, "train": _gen_train,
    "predict": _gen_predict,
}


def generate(op: str, d: int, simd: int, cb: int, layout: str, seed: int = DEFAULT_SEED,
             cases: Optional[int] = None) -> VectorFile:
    """Generate the vector file of one ``(op, d, simd, cb, layout)``.

    ``cases`` random cases (``r000`` ...; default :func:`default_cases`) are followed by the edge
    cases of the operation; all inputs are drawn from ``Xoshiro128ss(seed)`` in case order and
    every output is computed by :func:`expected_outputs`.
    """
    if op not in OPS:
        raise ValueError(f"unknown op {op!r}")
    if cases is None:
        cases = default_cases(op, d)
    if isinstance(cases, bool) or not isinstance(cases, int):
        raise TypeError(f"cases must be an int, got {type(cases).__name__}")
    if cases < 0:
        raise ValueError(f"cases must be non-negative, got {cases}")
    if layout not in LAYOUTS:
        raise ValueError(f"layout must be one of {LAYOUTS}, got {layout!r}")
    if layout == "v1" and "layout" not in AXES[op]:
        raise ValueError(f"op {op!r} has no v1 layout variant")
    if op == "permute" and d % (ops.WORD_BITS * simd):
        raise ValueError(f"d = {d} is not a whole number of rows for simd = {simd}")
    config = Config(d=d, simd=simd, cb=cb, layout=layout, seed=seed)
    builder = _Builder(op, config)
    _GENERATORS[op](builder, Xoshiro128ss(seed), cases)
    return VectorFile(config, builder.cases)


# --- command line ------------------------------------------------------------------------------


def _export(out: Path, seed: int, cases: Optional[int], check: bool) -> int:
    option = "" if cases is None else f" --cases {cases}"
    comments = ["SPDX-License-Identifier: Apache-2.0",
                "Copyright (c) 2025-2026 Rocco Martino",
                f"generated by: python3 -m hdcref.vectors export --seed {seed}{option}; "
                f"regenerate, do not edit"]
    expected = {}
    for key in matrix():
        text = dumps(generate(*key, seed=seed, cases=cases), comments=comments)
        expected[file_name(*key)] = text
    present = {p.name for p in out.glob("*.hdcvec")} if out.is_dir() else set()
    extra = sorted(present - set(expected))
    if check:
        problems = [f"missing: {name}" for name in sorted(set(expected) - present)]
        problems += [f"stale: {name}" for name in sorted(present & set(expected))
                     if (out / name).read_text(encoding="ascii") != expected[name]]
        problems += [f"unexpected: {name}" for name in extra]
        for problem in problems:
            print(problem, file=sys.stderr)
        return 1 if problems else 0
    out.mkdir(parents=True, exist_ok=True)
    for name, text in expected.items():
        with open(out / name, "w", encoding="ascii", newline="\n") as handle:
            handle.write(text)
    for name in extra:
        print(f"warning: {out / name} is not generated by this version", file=sys.stderr)
    total = sum((out / name).stat().st_size for name in expected)
    print(f"wrote {len(expected)} files, {total} bytes, to {out}")
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Command-line entry point: ``python3 -m hdcref.vectors export --out DIR [--check]``."""
    parser = argparse.ArgumentParser(prog="python3 -m hdcref.vectors",
                                     description="Export or check the hdcvec golden vectors.")
    sub = parser.add_subparsers(dest="command", required=True)
    export = sub.add_parser("export", help="generate every vector file of matrix()")
    export.add_argument("--out", type=Path, required=True, help="output directory")
    export.add_argument("--seed", type=int, default=DEFAULT_SEED)
    export.add_argument("--cases", type=int, default=None,
                        help="random cases per file (default: default_cases(op, d); edge cases "
                             "are added)")
    export.add_argument("--check", action="store_true",
                        help="do not write; exit 1 if the files differ from a regeneration")
    args = parser.parse_args(argv)
    return _export(args.out, args.seed, args.cases, args.check)


if __name__ == "__main__":
    sys.exit(main())
