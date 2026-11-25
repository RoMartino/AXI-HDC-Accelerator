# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""The ``hdcvec`` golden-vector text format (contract K3): grammar, case schema, parser, writer.

This module is the part of the golden-vector machinery that the other consumers depend on: the
C++ parser ``hdc::testing::read_hdcvec`` (``sw/tests/``) implements the same grammar, and the
cocotb tests read the files through :func:`read`. It depends only on numpy and the standard
library. The generators and the command line are in :mod:`hdcref.vectors`, which re-exports the
public names of this module (``hdcref.vectors.read``, ``hdcref.vectors.index``, ...).

Grammar, version 1
------------------
ASCII text, LF line ends, one entry per line, tokens separated by single spaces::

    hdcvec 1
    config d=1024 simd=16 cb=16 layout=v2 seed=12345
    case <id> op=<op> [k=<int>] [n=<int>] [classes=<int>]
    in <name> <words>
    out <name> <words>
    out <name> int <decimal>
    end
    case <id> op=<op> bulk=1 seed=<int> count=<int> d=<int>
    out crc32 int <decimal>
    end

* Blank lines and lines whose first non-blank character is ``#`` are ignored. Readers split
  lines on any run of white space, so trailing white space (including CR) is tolerated;
  writers emit single spaces and LF only.
* ``hdcvec 1`` must be the first entry and ``config`` the second; ``config`` carries exactly the
  keys ``d`` (positive multiple of 32), ``simd`` (1, 2, 4, 8, 16, 32), ``cb`` (4, 8, 16, 32),
  ``layout`` (``v1`` or ``v2``) and ``seed`` (``0 <= seed < 2**64``), integers in decimal.
* ``<id>`` is a token of ``[A-Za-z0-9_.:+-]`` characters, unique in the file.
* ``<op>`` is one of :data:`OPS`; ``op=`` comes right after the id; the optional parameters
  ``k``, ``n``, ``classes``, ``bulk``, ``seed``, ``count``, ``d`` (non-negative decimal, each at
  most once; ``seed < 2**64``, the others ``< 2**32``) follow in any order; writers emit them in
  that order.
* ``<name>`` matches ``[A-Za-z_][A-Za-z0-9_]*`` and is unique within the inputs and within the
  outputs of a case.
* ``<words>`` is one or more 32-bit words of exactly 8 hexadecimal digits (writers use lower
  case), word 0 first: the little-endian memory image of the operand (an HV, a counter block,
  several HVs back to back, a list of 32-bit integers, or the encodings below).
* ``out <name> int <decimal>`` is a scalar result (non-negative decimal integer).

Encodings of non-word values (inputs of the generator, quantiser and encoder-setup cases):
a 64-bit seed is two words, low word first; a float64 is the two words of its IEEE-754
binary64 bit pattern, low word first (so ``x`` with ``F`` values is ``2 * F`` words).

Bulk cases (item 1.8)
---------------------
A case with ``bulk=1`` stands for ``count`` sub-cases of a :data:`BULK_OPS` operation at
dimension ``d`` (the ``d`` of the case, not of the config; ``simd``, ``cb`` and ``layout`` come
from the config). It has no inputs: sub-case ``j`` (``0 <= j < count``) draws its inputs from
``Xoshiro128ss((seed + j) mod 2**64)`` in the order specified in :mod:`hdcref.vectors`
("Bulk cases"), so both sides generate the same inputs. Its only output, ``crc32``, is the
CRC-32 of zlib (``zlib.crc32``: polynomial 0x04C11DB7 reflected, initial value 0xFFFFFFFF,
final XOR 0xFFFFFFFF; ``crc32(b"123456789") = 0xCBF43926``) over the byte string obtained by
concatenating, for ``j = 0 .. count-1`` and for each output of the op in schema order, the
output's bytes: a word list as its words, word 0 first, each word as 4 bytes little-endian; an
``int`` output as a 32-bit unsigned integer, 4 bytes little-endian.

Case schema
-----------
``H`` = ``d / 32`` words, ``C`` = ``d * cb / 32`` words (a counter block); ``int`` marks a
scalar output. Every case of an op has exactly these parameters, inputs and outputs
(:data:`SCHEMA`, :func:`check_schema`).

::

    op           params     in                                   out
    bind         -          a (H), b (H)                         rd (H)
    bundle       -          acc (C), hv (H)                      rd (C), overflow int (0 or 1)
    clip         n          acc (C)                              rd (H)
    permute      k          hv (H)                               rd (H)
    sim          -          a (H), b (H)                         distance int
    search       classes    query (H), classes (classes x H)     index int, distance int
    encode       n (= F)    q (F levels), bv (F x H),            rd (H)
                            lv (levels x H)
    train        classes    encoded (samples x H),               prototypes (classes x H),
                            labels (samples)                     counts (classes)
    predict      classes    prototypes (classes x H), query (H)  class int, distances (classes)
    rng          n          seed (2)                             state (4), outputs (n)
    next_below   n          seed (2), bounds (n)                 values (n), state (4)
    quantize     n (= F)    levels (1), lo (2F), hi (2F),        q (samples x F)
                            x (samples x 2F)
    base_vectors n          seed (2)                             bv (n x H)
    level_vectors n         seed (2)                             lv (n x H)

A bulk case has the parameters ``bulk`` (= 1), ``seed``, ``count``, ``d``, no input and the
single output ``crc32`` (int).

Meaning of the expected outputs (computed by :func:`hdcref.vectors.expected_outputs`):
``bind``, ``bundle``, ``clip``, ``permute``, ``sim``, ``search`` are the functions of
:mod:`hdcref.ops` (``bundle`` and ``clip`` with the file's ``layout``, ``permute`` with its
``simd``, ``sim`` is ``ops.hamming``); ``encode``, ``train``, ``predict`` are
:func:`hdcref.encoder.encode`, :func:`hdcref.classifier.train` and
:func:`hdcref.classifier.predict` with the file's ``cb``. For the specified generator, every
case starts from a fresh ``Xoshiro128ss(seed)``: ``rng`` gives its state right after seeding
and its first ``n`` outputs of ``next_u32``; ``next_below`` gives ``next_below(bounds[i])`` for
``i = 0 .. n-1`` drawn in order from one generator, then the final state (which pins down how
many draws were rejected); ``base_vectors`` and ``level_vectors`` are
:func:`hdcref.encoder.make_base_vectors` / :func:`hdcref.encoder.make_level_vectors` with
``n`` vectors (levels) of the file's ``d``. ``quantize`` is :class:`hdcref.encoder.Quantizer`
with ``levels`` levels and ranges ``lo``, ``hi`` applied to the ``samples`` rows of ``x``
(row-major, ``F`` values per row).
"""

from __future__ import annotations

import re
import warnings
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple, Union

import numpy as np

FORMAT_VERSION = 1
"""Version written in the ``hdcvec`` header line."""

OPS = ("bind", "bundle", "clip", "permute", "sim", "search", "encode", "train", "predict",
       "rng", "next_below", "quantize", "base_vectors", "level_vectors")
"""Operations that can appear in a case."""

CASE_PARAMS = ("k", "n", "classes", "bulk", "seed", "count", "d")
"""Optional integer parameters of a case line, in the order writers emit them."""

PARAM_MAX = {"seed": 2**64 - 1}
"""Largest value of each parameter; the others are 32-bit (``2**32 - 1``)."""

BULK_OPS = ("bind", "bundle", "clip", "permute", "sim", "search", "encode")
"""Operations that have a seeded bulk form (``bulk=1``)."""

CONFIG_KEYS = ("d", "simd", "cb", "layout", "seed")
"""Keys of the ``config`` line, in the order writers emit them."""

LAYOUTS = ("v1", "v2")
CONFIG_SIMD = (1, 2, 4, 8, 16, 32)
CONFIG_CB = (4, 8, 16, 32)
SEED_MAX = 2**64 - 1


@dataclass(frozen=True)
class OpSchema:
    """Parameters, inputs and outputs (name, ``"words"`` or ``"int"``) of the cases of an op."""

    params: Tuple[str, ...]
    inputs: Tuple[str, ...]
    outputs: Tuple[Tuple[str, str], ...]


_W, _I = "words", "int"
SCHEMA: Dict[str, OpSchema] = {
    "bind": OpSchema((), ("a", "b"), (("rd", _W),)),
    "bundle": OpSchema((), ("acc", "hv"), (("rd", _W), ("overflow", _I))),
    "clip": OpSchema(("n",), ("acc",), (("rd", _W),)),
    "permute": OpSchema(("k",), ("hv",), (("rd", _W),)),
    "sim": OpSchema((), ("a", "b"), (("distance", _I),)),
    "search": OpSchema(("classes",), ("query", "classes"), (("index", _I), ("distance", _I))),
    "encode": OpSchema(("n",), ("q", "bv", "lv"), (("rd", _W),)),
    "train": OpSchema(("classes",), ("encoded", "labels"), (("prototypes", _W), ("counts", _W))),
    "predict": OpSchema(("classes",), ("prototypes", "query"), (("class", _I), ("distances", _W))),
    "rng": OpSchema(("n",), ("seed",), (("state", _W), ("outputs", _W))),
    "next_below": OpSchema(("n",), ("seed", "bounds"), (("values", _W), ("state", _W))),
    "quantize": OpSchema(("n",), ("levels", "lo", "hi", "x"), (("q", _W),)),
    "base_vectors": OpSchema(("n",), ("seed",), (("bv", _W),)),
    "level_vectors": OpSchema(("n",), ("seed",), (("lv", _W),)),
}
"""Case schema of every op (see the module docstring)."""

BULK_SCHEMA = OpSchema(("bulk", "seed", "count", "d"), (), (("crc32", _I),))
"""Schema of every bulk case."""

Value = Union[np.ndarray, int]
Key = Tuple[str, int, int, int, str]

_TOKEN = re.compile(r"[A-Za-z0-9_.:+-]+\Z")
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
_WORD = re.compile(r"[0-9a-fA-F]{8}\Z")
_DECIMAL = re.compile(r"[0-9]+\Z")
_FILE_NAME = re.compile(r"(?P<op>[a-z_]+)_d(?P<d>[0-9]+)_s(?P<simd>[0-9]+)_cb(?P<cb>[0-9]+)_"
                        r"(?P<layout>v[0-9]+)\.hdcvec\Z")


@dataclass(frozen=True)
class Config:
    """The ``config`` line of a vector file."""

    d: int
    simd: int
    cb: int
    layout: str
    seed: int


def values_equal(a: Value, b: Value) -> bool:
    """Compare two case values: arrays by dtype, shape and content, scalars by value."""
    if isinstance(a, np.ndarray) and isinstance(b, np.ndarray):
        return a.dtype == b.dtype and a.shape == b.shape and bool(np.array_equal(a, b))
    if isinstance(a, np.ndarray) or isinstance(b, np.ndarray):
        return False
    return int(a) == int(b)


def _dicts_equal(a: Dict[str, Value], b: Dict[str, Value]) -> bool:
    return list(a) == list(b) and all(values_equal(a[k], b[k]) for k in a)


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


def is_bulk(case: Case) -> bool:
    """Return ``True`` for a seeded bulk case (parameter ``bulk`` present)."""
    return "bulk" in case.params


def check_config(config: Config) -> None:
    """Raise :class:`ValueError` if ``config`` violates the grammar (types: :class:`TypeError`)."""
    for key in ("d", "simd", "cb", "seed"):
        value = getattr(config, key)
        if isinstance(value, bool) or not isinstance(value, int):
            raise TypeError(f"config {key} must be an int, got {type(value).__name__}")
    if config.d <= 0 or config.d % 32:
        raise ValueError(f"d must be a positive multiple of 32, got {config.d}")
    if config.simd not in CONFIG_SIMD:
        raise ValueError(f"simd must be one of {CONFIG_SIMD}, got {config.simd}")
    if config.cb not in CONFIG_CB:
        raise ValueError(f"cb must be one of {CONFIG_CB}, got {config.cb}")
    if config.layout not in LAYOUTS:
        raise ValueError(f"layout must be one of {LAYOUTS}, got {config.layout!r}")
    if not 0 <= config.seed <= SEED_MAX:
        raise ValueError(f"seed must be in [0, 2**64), got {config.seed}")


def check_case_syntax(case: Case) -> None:
    """Raise if ``case`` cannot be written in the grammar (``ValueError``; types: ``TypeError``)."""
    if not isinstance(case.id, str) or not _TOKEN.match(case.id):
        raise ValueError(f"invalid case id {case.id!r}")
    where = f"case {case.id}"
    if case.op not in OPS:
        raise ValueError(f"{where}: unknown op {case.op!r}")
    for key, value in case.params.items():
        if key not in CASE_PARAMS:
            raise ValueError(f"{where}: unknown parameter {key!r}")
        if isinstance(value, bool) or not isinstance(value, (int, np.integer)):
            raise TypeError(f"{where}: parameter {key} must be an integer")
        if not 0 <= value <= PARAM_MAX.get(key, 2**32 - 1):
            raise ValueError(f"{where}: parameter {key} out of range: {value}")
    for kind, values in (("in", case.inputs), ("out", case.outputs)):
        for name, value in values.items():
            if not isinstance(name, str) or not _NAME.match(name):
                raise ValueError(f"{where}: invalid {kind} name {name!r}")
            if isinstance(value, np.ndarray):
                if value.dtype != np.uint32:
                    raise TypeError(f"{where}: {kind} {name} must be uint32 words, "
                                    f"got {value.dtype}")
                if value.ndim != 1 or value.size == 0:
                    raise ValueError(f"{where}: {kind} {name} must be a non-empty 1-D array")
            elif kind == "out" and isinstance(value, (int, np.integer)) \
                    and not isinstance(value, bool):
                if value < 0:
                    raise ValueError(f"{where}: out {name} must be non-negative, got {value}")
            else:
                raise TypeError(f"{where}: {kind} {name} has unsupported type "
                                f"{type(value).__name__}")


def check_schema(case: Case) -> None:
    """Raise :class:`ValueError`, citing the case id, if ``case`` does not follow :data:`SCHEMA`."""
    where = f"case {case.id} ({case.op})"
    if case.op not in SCHEMA:
        raise ValueError(f"{where}: unknown op")
    schema = SCHEMA[case.op]
    if is_bulk(case):
        if case.op not in BULK_OPS:
            raise ValueError(f"{where}: op {case.op!r} has no bulk form")
        if case.params["bulk"] != 1:
            raise ValueError(f"{where}: bulk must be 1")
        schema = BULK_SCHEMA
    for kind, have, want in (("parameter", set(case.params), set(schema.params)),
                             ("input", set(case.inputs), set(schema.inputs)),
                             ("output", set(case.outputs), {n for n, _ in schema.outputs})):
        missing, extra = sorted(want - have), sorted(have - want)
        if missing:
            raise ValueError(f"{where}: missing {kind} {', '.join(missing)}")
        if extra:
            raise ValueError(f"{where}: unexpected {kind} {', '.join(extra)}")
    for name, kind in schema.outputs:
        is_words = isinstance(case.outputs[name], np.ndarray)
        if is_words != (kind == _W):
            raise ValueError(f"{where}: output {name} must be {kind}")
    if is_bulk(case) and (case.params["d"] == 0 or case.params["d"] % 32):
        raise ValueError(f"{where}: bulk d must be a positive multiple of 32, "
                         f"got {case.params['d']}")


def encode_seed(seed: int) -> np.ndarray:
    """Encode a 64-bit seed as two words, low word first."""
    if isinstance(seed, bool) or not isinstance(seed, (int, np.integer)):
        raise TypeError(f"seed must be an integer, got {type(seed).__name__}")
    seed = int(seed)
    if not 0 <= seed <= SEED_MAX:
        raise ValueError(f"seed must be in [0, 2**64), got {seed}")
    return np.array([seed & 0xFFFFFFFF, seed >> 32], dtype=np.uint32)


def decode_seed(words: np.ndarray) -> int:
    """Decode two words (low word first) into a 64-bit seed; inverse of :func:`encode_seed`."""
    if words.size != 2:
        raise ValueError(f"a seed is 2 words, got {words.size}")
    return int(words[0]) | (int(words[1]) << 32)


def encode_f64(values: np.ndarray) -> np.ndarray:
    """Encode float64 values as words: the IEEE-754 binary64 bit pattern, low word first."""
    return np.ascontiguousarray(np.asarray(values, dtype="<f8").reshape(-1)).view("<u4") \
        .astype(np.uint32)


def decode_f64(words: np.ndarray) -> np.ndarray:
    """Decode words (pairs, low word first) into float64 values; inverse of :func:`encode_f64`."""
    if words.size % 2:
        raise ValueError(f"float64 values take 2 words each, got {words.size} words")
    return np.ascontiguousarray(words.astype("<u4")).view("<f8").astype(np.float64)


# --- parser ------------------------------------------------------------------------------------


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
        try:
            check_config(config)
        except ValueError as exc:
            raise self.error(str(exc)) from None
        return config

    def parse_case(self, tokens: Sequence[str]) -> Case:
        if len(tokens) < 3 or not tokens[2].startswith("op="):
            raise self.error("expected 'case <id> op=<op> [k=..] [n=..] [classes=..]'")
        case_id, op = tokens[1], tokens[2][3:]
        if not _TOKEN.match(case_id):
            raise self.error(f"invalid case id {case_id!r}")
        if op not in OPS:
            raise self.error(f"unknown op {op!r}")
        params = {key: self.integer(value, key)
                  for key, value in self.key_values(tokens[3:], CASE_PARAMS).items()}
        for key, value in params.items():
            if value > PARAM_MAX.get(key, 2**32 - 1):
                raise self.error(f"parameter {key} out of range: {value}")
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


# --- writer ------------------------------------------------------------------------------------


def _format_words(values: np.ndarray) -> str:
    return " ".join(f"{int(w):08x}" for w in values)


def dumps(vector_file: VectorFile, comments: Sequence[str] = ()) -> str:
    """Serialise a :class:`VectorFile`; ``comments`` become ``#`` lines after the config.

    The configuration and every case are checked against the grammar first
    (:func:`check_config`, :func:`check_case_syntax`, unique ids), so that
    ``loads(dumps(x)) == x`` always holds; violations raise :class:`ValueError`
    (:class:`TypeError` for a value of the wrong type).
    """
    cfg = vector_file.config
    check_config(cfg)
    seen = set()
    for case in vector_file.cases:
        check_case_syntax(case)
        if case.id in seen:
            raise ValueError(f"duplicate case id {case.id!r}")
        seen.add(case.id)
    for comment in comments:
        if "\n" in comment or "\r" in comment:
            raise ValueError("a comment must be a single line")
    lines = [f"hdcvec {FORMAT_VERSION}",
             f"config d={cfg.d} simd={cfg.simd} cb={cfg.cb} layout={cfg.layout} seed={cfg.seed}"]
    lines.extend(f"# {comment}" for comment in comments)
    for case in vector_file.cases:
        params = "".join(f" {key}={int(case.params[key])}" for key in CASE_PARAMS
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
    text = dumps(vector_file, comments)
    with open(path, "w", encoding="ascii", newline="\n") as handle:
        handle.write(text)


# --- file names and index ----------------------------------------------------------------------


def file_name(op: str, d: int, simd: int, cb: int, layout: str) -> str:
    """Return ``<op>_d<d>_s<simd>_cb<cb>_<layout>.hdcvec``."""
    return f"{op}_d{d}_s{simd}_cb{cb}_{layout}.hdcvec"


def parse_file_name(name: str) -> Key:
    """Inverse of :func:`file_name`: ``(op, d, simd, cb, layout)``; :class:`ValueError` if not."""
    match = _FILE_NAME.match(name)
    if not match or match.group("op") not in OPS:
        raise ValueError(f"not a vector file name: {name!r}")
    return (match.group("op"), int(match.group("d")), int(match.group("simd")),
            int(match.group("cb")), match.group("layout"))


def index(path: Union[str, Path]) -> List[Key]:
    """List the sorted ``(op, d, simd, cb, layout)`` of the vector files in a directory.

    A ``*.hdcvec`` file whose name does not follow :func:`file_name` is skipped with a
    :class:`UserWarning` (``python -m hdcref.vectors export --check`` reports it as unexpected).
    """
    keys = []
    for p in sorted(Path(path).glob("*.hdcvec")):
        try:
            keys.append(parse_file_name(p.name))
        except ValueError:
            warnings.warn(f"ignoring {p.name}: not a vector file name", stacklevel=2)
    return sorted(keys)
