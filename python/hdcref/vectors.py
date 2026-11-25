# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Golden vectors: the ``hdcvec`` text format (contract K3), its parser and the exporter.

The golden vectors tie the Python model, the C++ library (``hdc::testing::read_hdcvec``) and the
RTL tests (cocotb reads them through this module) to the same expected results. They are
generated from :mod:`hdcref` with::

    PYTHONPATH=python python3 -m hdcref.vectors export --out tests/vectors [--check]

``--check`` regenerates in memory and fails (exit status 1) if a tracked file is missing, stale
or unexpected.

Format ``hdcvec`` version 1
---------------------------
ASCII text, LF line ends, one entry per line, tokens separated by single spaces::

    hdcvec 1
    config d=1024 simd=16 cb=16 layout=v2 seed=12345
    case <id> op=<op> [k=<int>] [n=<int>] [classes=<int>]
    in <name> <words>
    out <name> <words>
    out <name> int <decimal>
    end

where ``<op>`` is one of ``bind bundle clip permute sim search encode train predict``.

* Blank lines and lines whose first non-blank character is ``#`` are ignored. Readers split
  lines on any run of white space, so trailing white space (including CR) is tolerated;
  writers emit single spaces and LF only.
* ``hdcvec 1`` must be the first entry and ``config`` the second; ``config`` carries exactly the
  keys ``d``, ``simd``, ``cb``, ``layout`` (``v1`` or ``v2``) and ``seed`` (decimal integers).
* ``<id>`` is a token of ``[A-Za-z0-9_.:+-]`` characters, unique in the file. Random cases are
  ``r000``, ``r001``, ...; edge cases start with ``edge-``.
* ``op=`` comes right after the id; the optional parameters ``k``, ``n``, ``classes`` (decimal,
  non-negative, each at most once) follow in any order; writers emit them in that order.
* ``<words>`` is one or more 32-bit words of exactly 8 hexadecimal digits (writers use lower
  case), word 0 first: the scratchpad image of the operand (HV, counter block, several HVs
  back to back, or a list of 32-bit integers).
* ``out <name> int <decimal>`` is a scalar result (non-negative decimal integer).
* Names are unique within the inputs and within the outputs of a case.

Case schema (``H`` = ``d / 32`` words, ``C`` = ``d * cb / 32`` words of a counter block)
------------------------------------------------------------------------------------------
=========  ==============  ========================================  ===========================
op         parameters      in                                        out
=========  ==============  ========================================  ===========================
bind       --              ``a`` (H), ``b`` (H)                      ``rd`` (H)
bundle     --              ``acc`` (C), ``hv`` (H)                   ``rd`` (C), ``overflow`` int
clip       ``n``           ``acc`` (C)                               ``rd`` (H)
permute    ``k``           ``hv`` (H)                                ``rd`` (H)
sim        --              ``a`` (H), ``b`` (H)                      ``distance`` int
search     ``classes``     ``query`` (H), ``classes`` (classes x H)  ``index`` int, ``distance`` int
encode     ``n`` (= F)     ``q`` (F levels), ``bv`` (F x H),         ``rd`` (H)
                           ``lv`` (levels x H)
train      ``classes``     ``encoded`` (samples x H),                ``prototypes`` (classes x H),
                           ``labels`` (samples)                      ``counts`` (classes)
predict    ``classes``     ``prototypes`` (classes x H), ``query``   ``class`` int,
                           (H)                                       ``distances`` (classes)
=========  ==============  ========================================  ===========================

The expected outputs are the :mod:`hdcref` functions (:func:`expected_outputs`): ``ops.bind``,
``ops.bundle`` (with ``layout``), ``ops.clip`` (with ``layout``), ``ops.permute`` (with
``simd``), ``ops.hamming``, ``ops.search``, ``encoder.encode``, ``classifier.train`` and
``classifier.predict``.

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

:func:`index` lists the ``(op, d, simd, cb, layout)`` available in a directory. Each file has
:data:`DEFAULT_CASES` random cases plus the edge cases of its operation; its inputs are drawn
from ``Xoshiro128ss(seed)`` in case order.
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple, Union

import numpy as np

from . import classifier, encoder, ops
from .rng import Xoshiro128ss

FORMAT_VERSION = 1
"""Version written in the ``hdcvec`` header line."""

OPS = ("bind", "bundle", "clip", "permute", "sim", "search", "encode", "train", "predict")
"""Operations that can appear in a case."""

CASE_PARAMS = ("k", "n", "classes")
"""Optional integer parameters of a case line, in the order writers emit them."""

CONFIG_KEYS = ("d", "simd", "cb", "layout", "seed")
"""Keys of the ``config`` line, in the order writers emit them."""

DIMENSIONS = (256, 1024)
SIMDS = (4, 8, 16, 32)
COUNTER_BITS = (4, 8, 16)
LAYOUTS = ("v1", "v2")
CANONICAL_SIMD = 16
CANONICAL_CB = 16
CANONICAL_LAYOUT = "v2"
DEFAULT_SEED = 12345
DEFAULT_CASES = 50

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

Value = Union[np.ndarray, int]
Key = Tuple[str, int, int, int, str]

_TOKEN = re.compile(r"[A-Za-z0-9_.:+-]+\Z")
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
_WORD = re.compile(r"[0-9a-fA-F]{8}\Z")
_DECIMAL = re.compile(r"[0-9]+\Z")
_FILE_NAME = re.compile(r"(?P<op>[a-z]+)_d(?P<d>[0-9]+)_s(?P<simd>[0-9]+)_cb(?P<cb>[0-9]+)_"
                        r"(?P<layout>v[0-9]+)\.hdcvec\Z")


@dataclass(frozen=True)
class Config:
    """The ``config`` line of a vector file."""

    d: int
    simd: int
    cb: int
    layout: str
    seed: int


def _values_equal(a: Value, b: Value) -> bool:
    if isinstance(a, np.ndarray) and isinstance(b, np.ndarray):
        return a.dtype == b.dtype and a.shape == b.shape and bool(np.array_equal(a, b))
    if isinstance(a, np.ndarray) or isinstance(b, np.ndarray):
        return False
    return int(a) == int(b)


def _dicts_equal(a: Dict[str, Value], b: Dict[str, Value]) -> bool:
    return list(a) == list(b) and all(_values_equal(a[k], b[k]) for k in a)


@dataclass(eq=False)
class Case:
    """One case: operation, parameters, named inputs and expected outputs.

    Word lists are ``uint32`` arrays; scalar outputs (``out <name> int``) are Python ints.
    Dictionaries keep the file order.
    """

    id: str
    op: str
    params: Dict[str, int] = field(default_factory=dict)
    inputs: Dict[str, np.ndarray] = field(default_factory=dict)
    outputs: Dict[str, Value] = field(default_factory=dict)

    def __eq__(self, other: object) -> bool:
        """Compare field by field, arrays by dtype, shape and content."""
        if not isinstance(other, Case):
            return NotImplemented
        return (self.id == other.id and self.op == other.op and self.params == other.params
                and _dicts_equal(self.inputs, other.inputs)
                and _dicts_equal(self.outputs, other.outputs))


@dataclass
class VectorFile:
    """A parsed vector file: its configuration and its cases in file order."""

    config: Config
    cases: List[Case]


# --- parser and writer -------------------------------------------------------------------------


class _Parser:
    def __init__(self, source: str) -> None:
        self.source = source
        self.lineno = 0

    def error(self, message: str) -> ValueError:
        return ValueError(f"{self.source}, line {self.lineno}: {message}")

    def integer(self, text: str, what: str) -> int:
        if not _DECIMAL.match(text):
            raise self.error(f"{what} must be a non-negative decimal integer, got {text!r}")
        return int(text)

    def key_values(self, tokens: Sequence[str], allowed: Sequence[str]) -> Dict[str, str]:
        result: Dict[str, str] = {}
        for token in tokens:
            key, sep, value = token.partition("=")
            if not sep or not value:
                raise self.error(f"expected key=value, got {token!r}")
            if key not in allowed:
                raise self.error(f"unknown key {key!r} (allowed: {', '.join(allowed)})")
            if key in result:
                raise self.error(f"duplicate key {key!r}")
            result[key] = value
        return result

    def parse_config(self, tokens: Sequence[str]) -> Config:
        if not tokens or tokens[0] != "config":
            raise self.error("expected the 'config' line")
        values = self.key_values(tokens[1:], CONFIG_KEYS)
        missing = [key for key in CONFIG_KEYS if key not in values]
        if missing:
            raise self.error(f"config is missing {', '.join(missing)}")
        config = Config(d=self.integer(values["d"], "d"), simd=self.integer(values["simd"], "simd"),
                        cb=self.integer(values["cb"], "cb"), layout=values["layout"],
                        seed=self.integer(values["seed"], "seed"))
        if config.d == 0 or config.d % ops.WORD_BITS:
            raise self.error(f"d must be a positive multiple of 32, got {config.d}")
        if config.simd not in ops.SUPPORTED_SIMD:
            raise self.error(f"simd must be one of {ops.SUPPORTED_SIMD}, got {config.simd}")
        if config.cb not in ops.SUPPORTED_COUNTER_BITS:
            raise self.error(f"cb must be one of {ops.SUPPORTED_COUNTER_BITS}, got {config.cb}")
        if config.layout not in LAYOUTS:
            raise self.error(f"layout must be one of {LAYOUTS}, got {config.layout!r}")
        return config

    def parse_case(self, tokens: Sequence[str]) -> Case:
        if len(tokens) < 3 or not tokens[2].startswith("op="):
            raise self.error("expected 'case <id> op=<op> [k=..] [n=..] [classes=..]'")
        case_id, op = tokens[1], tokens[2][3:]
        if not _TOKEN.match(case_id) or "=" in case_id:
            raise self.error(f"invalid case id {case_id!r}")
        if op not in OPS:
            raise self.error(f"unknown op {op!r}")
        params = {key: self.integer(value, key)
                  for key, value in self.key_values(tokens[3:], CASE_PARAMS).items()}
        ordered = {key: params[key] for key in CASE_PARAMS if key in params}
        return Case(case_id, op, ordered)

    def parse_entry(self, case: Case, tokens: Sequence[str]) -> None:
        kind = tokens[0]
        if len(tokens) < 3:
            raise self.error(f"'{kind}' needs a name and at least one value")
        name = tokens[1]
        if not _NAME.match(name):
            raise self.error(f"invalid name {name!r}")
        target = case.inputs if kind == "in" else case.outputs
        if name in target:
            raise self.error(f"duplicate {kind} {name!r} in case {case.id!r}")
        if kind == "out" and tokens[2] == "int":
            if len(tokens) != 4:
                raise self.error("expected 'out <name> int <decimal>'")
            target[name] = self.integer(tokens[3], name)
            return
        for word in tokens[2:]:
            if not _WORD.match(word):
                raise self.error(f"expected a word of 8 hexadecimal digits, got {word!r}")
        target[name] = np.array([int(word, 16) for word in tokens[2:]], dtype=np.uint32)

    def parse(self, text: str) -> VectorFile:
        config: Optional[Config] = None
        cases: List[Case] = []
        seen_ids = set()
        current: Optional[Case] = None
        header = False
        for self.lineno, raw in enumerate(text.split("\n"), start=1):
            tokens = raw.split()
            if not tokens or tokens[0].startswith("#"):
                continue
            if not header:
                if tokens[0] != "hdcvec" or len(tokens) != 2:
                    raise self.error("expected the header 'hdcvec 1'")
                if tokens[1] != str(FORMAT_VERSION):
                    raise self.error(f"unsupported hdcvec version {tokens[1]!r}")
                header = True
            elif config is None:
                config = self.parse_config(tokens)
            elif current is None:
                if tokens[0] != "case":
                    raise self.error(f"expected 'case', got {tokens[0]!r}")
                current = self.parse_case(tokens)
                if current.id in seen_ids:
                    raise self.error(f"duplicate case id {current.id!r}")
                seen_ids.add(current.id)
            elif tokens[0] in ("in", "out"):
                self.parse_entry(current, tokens)
            elif tokens == ["end"]:
                cases.append(current)
                current = None
            else:
                raise self.error(f"expected 'in', 'out' or 'end' in case {current.id!r}, "
                                 f"got {tokens[0]!r}")
        if not header or config is None:
            raise ValueError(f"{self.source}: unexpected end of file before the header and "
                             f"the config line")
        if current is not None:
            raise ValueError(f"{self.source}: unexpected end of file inside case {current.id!r}")
        return VectorFile(config, cases)


def loads(text: str, source: str = "<string>") -> VectorFile:
    """Parse the text of a vector file; errors are :class:`ValueError` citing the line."""
    return _Parser(source).parse(text)


def read(path: Union[str, Path]) -> VectorFile:
    """Read and parse a vector file."""
    path = Path(path)
    return loads(path.read_text(encoding="ascii"), source=str(path))


def _format_words(values: np.ndarray) -> str:
    return " ".join(f"{int(w):08x}" for w in values)


def dumps(vector_file: VectorFile, comments: Sequence[str] = ()) -> str:
    """Serialise a :class:`VectorFile`; ``comments`` become ``#`` lines after the config."""
    cfg = vector_file.config
    lines = [f"hdcvec {FORMAT_VERSION}",
             f"config d={cfg.d} simd={cfg.simd} cb={cfg.cb} layout={cfg.layout} seed={cfg.seed}"]
    lines.extend(f"# {comment}" for comment in comments)
    for case in vector_file.cases:
        params = "".join(f" {key}={case.params[key]}" for key in CASE_PARAMS
                         if key in case.params)
        lines.append(f"case {case.id} op={case.op}{params}")
        for name, words in case.inputs.items():
            lines.append(f"in {name} {_format_words(words)}")
        for name, value in case.outputs.items():
            if isinstance(value, np.ndarray):
                lines.append(f"out {name} {_format_words(value)}")
            else:
                lines.append(f"out {name} int {int(value)}")
        lines.append("end")
    return "\n".join(lines) + "\n"


def write(path: Union[str, Path], vector_file: VectorFile, comments: Sequence[str] = ()) -> None:
    """Write a vector file (ASCII, LF line ends)."""
    with open(path, "w", encoding="ascii", newline="\n") as handle:
        handle.write(dumps(vector_file, comments))


# --- file names, matrix and index --------------------------------------------------------------


def file_name(op: str, d: int, simd: int, cb: int, layout: str) -> str:
    """Return ``<op>_d<d>_s<simd>_cb<cb>_<layout>.hdcvec``."""
    return f"{op}_d{d}_s{simd}_cb{cb}_{layout}.hdcvec"


def parse_file_name(name: str) -> Key:
    """Inverse of :func:`file_name`: ``(op, d, simd, cb, layout)``."""
    match = _FILE_NAME.match(name)
    if not match or match.group("op") not in OPS:
        raise ValueError(f"not a vector file name: {name!r}")
    return (match.group("op"), int(match.group("d")), int(match.group("simd")),
            int(match.group("cb")), match.group("layout"))


def index(path: Union[str, Path]) -> List[Key]:
    """List the sorted ``(op, d, simd, cb, layout)`` of the ``*.hdcvec`` files in a directory."""
    return sorted(parse_file_name(p.name) for p in Path(path).glob("*.hdcvec"))


def matrix() -> List[Key]:
    """Return the ``(op, d, simd, cb, layout)`` combinations the exporter generates."""
    keys: List[Key] = []
    for op in OPS:
        axes = AXES[op]
        for d in DIMENSIONS:
            for simd in SIMDS if "simd" in axes else (CANONICAL_SIMD,):
                if op == "permute" and d % (ops.WORD_BITS * simd):
                    continue
                for cb in COUNTER_BITS if "cb" in axes else (CANONICAL_CB,):
                    for layout in LAYOUTS if "layout" in axes else (CANONICAL_LAYOUT,):
                        keys.append((op, d, simd, cb, layout))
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
    """Recompute every case with :mod:`hdcref`; raise :class:`AssertionError` on a mismatch."""
    for case in vector_file.cases:
        expected = expected_outputs(case.op, vector_file.config, case.params, case.inputs)
        if list(expected) != list(case.outputs):
            raise AssertionError(f"case {case.id} ({case.op}): outputs {list(case.outputs)}, "
                                 f"expected {list(expected)}")
        for name, value in expected.items():
            if not _values_equal(value, case.outputs[name]):
                raise AssertionError(f"case {case.id} ({case.op}): output {name!r} differs "
                                     f"from the model")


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
    for case_id, k in (("edge-k-zero", 0), ("edge-k-one", 1), ("edge-k-r", rows),
                       ("edge-k-r-plus-1", rows + 1), ("edge-k-3r", 3 * rows),
                       ("edge-k-max", ops.OPERAND_MAX)):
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


def _near(rng: Xoshiro128ss, hv: np.ndarray) -> np.ndarray:
    return _flip_random(rng, hv, 1 + rng.next_below(hv.size * ops.WORD_BITS // 8))


def _gen_classes_query(rng: Xoshiro128ss, d: int, i: int) -> Tuple[np.ndarray, np.ndarray, int]:
    n = 1 + rng.next_below(8)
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
    query = rng.random_hv(d)
    b.add("edge-max-distance", {"query": query, "classes": np.concatenate([~query, ~query])},
          classes=2)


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
        features, levels = 1 + rng.next_below(8), 1 + rng.next_below(6)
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
        n_classes, samples = 1 + rng.next_below(4), 1 + rng.next_below(8)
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
             cases: int = DEFAULT_CASES) -> VectorFile:
    """Generate the vector file of one ``(op, d, simd, cb, layout)``.

    ``cases`` random cases (``r000`` ...) are followed by the edge cases of the operation; all
    inputs are drawn from ``Xoshiro128ss(seed)`` in case order and every output is computed by
    :func:`expected_outputs`.
    """
    if op not in OPS:
        raise ValueError(f"unknown op {op!r}")
    if isinstance(cases, bool) or not isinstance(cases, int) or cases < 0:
        raise ValueError(f"cases must be a non-negative integer, got {cases!r}")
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


def _export(out: Path, seed: int, cases: int, check: bool) -> int:
    comments = ["SPDX-License-Identifier: Apache-2.0",
                "Copyright (c) 2025-2026 Rocco Martino",
                f"generated by: python3 -m hdcref.vectors export --seed {seed} --cases {cases}; "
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
    export.add_argument("--cases", type=int, default=DEFAULT_CASES,
                        help="random cases per file (edge cases are added)")
    export.add_argument("--check", action="store_true",
                        help="do not write; exit 1 if the files differ from a regeneration")
    args = parser.parse_args(argv)
    return _export(args.out, args.seed, args.cases, args.check)


if __name__ == "__main__":
    sys.exit(main())
