#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Generate the register-map files of the AXI-HDC-Accelerator from ``rtl/regmap.yaml``.

The YAML file is the single source of the AXI4-Lite register map (its header documents the
schema). This script validates it and writes four files, paths relative to the repository root::

    rtl/hdc_regmap_pkg.vhd       VHDL-2008 package hdc_regmap_pkg
    sw/include/hdc/regmap.hpp    C++17 header, namespace hdc::regmap
    python/hdcref/regmap.py      Python module hdcref.regmap
    docs/register-map.md         documentation page

Usage::

    python3 scripts/gen_regmap.py            # write the files whose content changed
    python3 scripts/gen_regmap.py --check    # verify that every file is up to date

Exit status: 0 success (with ``--check``: every file is up to date); 1 with ``--check``: a file is
missing or differs from what the YAML produces (each one is listed with its first differing
lines); 2 invalid YAML or command line. The output depends only on the YAML (no dates, no
absolute paths), so it is reproducible. Needs Python 3.8 and PyYAML 5.3 or newer.
"""

from __future__ import annotations

import argparse
import difflib
import os
import re
import sys
import textwrap
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

import yaml

DEFAULT_YAML = os.path.join("rtl", "regmap.yaml")
OUTPUTS = (
    ("vhdl", "rtl/hdc_regmap_pkg.vhd"),
    ("cpp", "sw/include/hdc/regmap.hpp"),
    ("python", "python/hdcref/regmap.py"),
    ("markdown", "docs/register-map.md"),
)
SPDX = "SPDX-License-Identifier: Apache-2.0"
COPYRIGHT = "Copyright (c) 2025-2026 Rocco Martino"
WORD_BITS = 32

ACCESS_TYPES = ("rw", "ro", "w1c", "w1p", "cmd")
ACCESS_DOC = {
    "rw": "read/write storage",
    "ro": "read only",
    "w1c": "sticky flag set by the hardware; writing 1 clears it, writing 0 has no effect",
    "w1p": "writing 1 starts an action; reads 0",
    "cmd": "writing issues an instruction (see INSTR); reading returns the last accepted value",
}
SOFT_RESET_VALUES = ("keep", "clear")

# Roles of the registers an opcode reads (enumeration values, key ``uses``). Footprints in bytes;
# a footprint must fit in the bank of its address.
ROLES = {
    "size": "byte count of the operation (HVSIZE, or WSIZE/RSIZE for MEMLD/MEMSTR)",
    "count": "number of classes (HVCLASS)",
    "scalar": "integer operand, not an address (RS2: N for CLIP, k for PERM)",
    "src_hv": "address of a source hypervector; footprint HVSIZE",
    "src_counters": "address of a source counter block; footprint HVSIZE*COUNTER_BITS",
    "src_classes": "address of HVCLASS consecutive source hypervectors; footprint HVCLASS*HVSIZE",
    "src_buffer": "address of the bytes MEMSTR reads; footprint RSIZE",
    "dst_hv": "address of the destination hypervector; footprint HVSIZE",
    "dst_counters": "address of the destination counter block; footprint HVSIZE*COUNTER_BITS",
    "dst_word": "address of a 32-bit result (row aligned); footprint 4",
    "dst_buffer": "address of the bytes MEMLD writes; footprint WSIZE",
}

_UPPER = re.compile(r"^[A-Z][A-Z0-9]*(_[A-Z0-9]+)*$")
_LOWER = re.compile(r"^[a-z][a-z0-9]*(_[a-z0-9]+)*$")
_VERSION = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")

# Words that cannot be used where a YAML name becomes an identifier as it is: register and
# enumeration names (C++ namespaces, Python classes) and generic names (function parameters in
# VHDL, C++ and Python). Compared in lower case.
_KEYWORDS = frozenset(
    [
        "abs",
        "access",
        "after",
        "alias",
        "all",
        "and",
        "architecture",
        "array",
        "assert",
        "assume",
        "attribute",
        "begin",
        "block",
        "body",
        "buffer",
        "bus",
        "case",
        "component",
        "configuration",
        "constant",
        "context",
        "cover",
        "default",
        "disconnect",
        "downto",
        "else",
        "elsif",
        "end",
        "entity",
        "exit",
        "fairness",
        "file",
        "for",
        "force",
        "function",
        "generate",
        "generic",
        "group",
        "guarded",
        "if",
        "impure",
        "in",
        "inertial",
        "inout",
        "is",
        "label",
        "library",
        "linkage",
        "literal",
        "loop",
        "map",
        "mod",
        "nand",
        "new",
        "next",
        "nor",
        "not",
        "null",
        "of",
        "on",
        "open",
        "or",
        "others",
        "out",
        "package",
        "parameter",
        "port",
        "postponed",
        "procedure",
        "process",
        "property",
        "protected",
        "pure",
        "range",
        "record",
        "register",
        "reject",
        "release",
        "rem",
        "report",
        "restrict",
        "return",
        "rol",
        "ror",
        "select",
        "sequence",
        "severity",
        "shared",
        "signal",
        "sla",
        "sll",
        "sra",
        "srl",
        "strong",
        "subtype",
        "then",
        "to",
        "transport",
        "type",
        "unaffected",
        "units",
        "until",
        "use",
        "variable",
        "vmode",
        "vprop",
        "vunit",
        "wait",
        "when",
        "while",
        "with",
        "xnor",
        "xor",
        "alignas",
        "alignof",
        "and_eq",
        "asm",
        "auto",
        "bitand",
        "bitor",
        "bool",
        "break",
        "catch",
        "char",
        "char8_t",
        "char16_t",
        "char32_t",
        "class",
        "compl",
        "concept",
        "const",
        "consteval",
        "constexpr",
        "constinit",
        "const_cast",
        "continue",
        "co_await",
        "co_return",
        "co_yield",
        "decltype",
        "delete",
        "do",
        "double",
        "dynamic_cast",
        "enum",
        "explicit",
        "export",
        "extern",
        "false",
        "float",
        "friend",
        "goto",
        "inline",
        "int",
        "long",
        "mutable",
        "namespace",
        "noexcept",
        "not_eq",
        "nullptr",
        "operator",
        "or_eq",
        "private",
        "public",
        "reinterpret_cast",
        "requires",
        "short",
        "signed",
        "sizeof",
        "static",
        "static_assert",
        "static_cast",
        "struct",
        "switch",
        "template",
        "this",
        "thread_local",
        "throw",
        "true",
        "try",
        "typedef",
        "typeid",
        "typename",
        "union",
        "unsigned",
        "using",
        "virtual",
        "void",
        "volatile",
        "wchar_t",
        "xor_eq",
        "as",
        "async",
        "await",
        "class",
        "def",
        "del",
        "except",
        "finally",
        "from",
        "global",
        "import",
        "lambda",
        "nonlocal",
        "pass",
        "raise",
        "yield",
    ]
)


class RegmapError(Exception):
    """The YAML file is not a valid register map (the message says where and why)."""


# ------------------------------------------------------------------------------------------------
# Loading
# ------------------------------------------------------------------------------------------------


class _UniqueKeyLoader(yaml.SafeLoader):
    """Safe loader that rejects a mapping with a repeated key (PyYAML keeps the last one)."""


def _construct_mapping(loader: yaml.SafeLoader, node: yaml.MappingNode, deep: bool = False) -> Any:
    seen: Set[Any] = set()
    for key_node, _ in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in seen:
            raise yaml.constructor.ConstructorError(
                None, None, f"repeated key {key!r}", key_node.start_mark
            )
        seen.add(key)
    return loader.construct_mapping(node, deep=deep)


_UniqueKeyLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_mapping)


def load_yaml(path: str) -> Any:
    """Return the content of the YAML file at ``path`` (RegmapError if it does not parse)."""
    try:
        with open(path, encoding="utf-8") as stream:
            return yaml.load(stream, Loader=_UniqueKeyLoader)
    except OSError as exc:
        raise RegmapError(f"{path}: {exc.strerror}") from exc
    except yaml.YAMLError as exc:
        raise RegmapError(f"{path}: not valid YAML: {exc}") from exc


# ------------------------------------------------------------------------------------------------
# Model
# ------------------------------------------------------------------------------------------------


class Generic:
    """An RTL generic reported by read-only fields."""

    def __init__(self, name: str, type_: str, max_value: Optional[int], doc: str) -> None:
        self.name = name
        self.type = type_
        self.max = max_value
        self.doc = doc


class EnumValue:
    """A named value of an enumeration."""

    def __init__(
        self,
        name: str,
        value: int,
        doc: str,
        retired: bool,
        v1_name: Optional[str],
        uses: Tuple[Tuple[str, str], ...],
        operands: Tuple[str, ...],
    ) -> None:
        self.name = name
        self.value = value
        self.doc = doc
        self.retired = retired
        self.v1_name = v1_name
        self.uses = uses
        self.operands = operands


class Enum:
    """A named enumeration of field values."""

    def __init__(
        self,
        name: str,
        width: int,
        doc: str,
        onehot: bool,
        register_index: bool,
        values: Tuple[EnumValue, ...],
        priority: Tuple[str, ...],
    ) -> None:
        self.name = name
        self.width = width
        self.doc = doc
        self.onehot = onehot
        self.register_index = register_index
        self.values = values
        self.priority = priority

    def by_name(self, name: str) -> EnumValue:
        """Return the value called ``name``."""
        for value in self.values:
            if value.name == name:
                return value
        raise KeyError(name)


class Field:
    """A bit field of a register."""

    def __init__(
        self,
        register: str,
        name: str,
        msb: int,
        lsb: int,
        access: str,
        doc: str,
        reset: Optional[int],
        soft_reset: Optional[str],
        value: Optional[int],
        generic: Optional[str],
        enum: Optional[str],
    ) -> None:
        self.register = register
        self.name = name
        self.msb = msb
        self.lsb = lsb
        self.access = access
        self.doc = doc
        self.reset = reset
        self.soft_reset = soft_reset
        self.value = value
        self.generic = generic
        self.enum = enum

    @property
    def width(self) -> int:
        """Number of bits."""
        return self.msb - self.lsb + 1

    @property
    def mask(self) -> int:
        """Mask of the field in the register word."""
        return ((1 << self.width) - 1) << self.lsb

    @property
    def reset_value(self) -> int:
        """Value after the hardware reset (0 for a field that reports a generic)."""
        if self.value is not None:
            return self.value
        if self.reset is not None:
            return self.reset
        return 0


class Register:
    """A 32-bit word of the map: a register, a reserved register or an unused word."""

    def __init__(
        self,
        name: str,
        offset: int,
        since: str,
        doc: str,
        v1: Optional[str],
        reserved: bool,
        fields: Tuple[Field, ...],
        gap: bool = False,
    ) -> None:
        self.name = name
        self.offset = offset
        self.since = since
        self.doc = doc
        self.v1 = v1
        self.reserved = reserved
        self.fields = fields
        self.gap = gap

    @property
    def index(self) -> int:
        """Word index (offset / 4)."""
        return self.offset // 4

    def _mask(self, predicate: Any) -> int:
        mask = 0
        for field in self.fields:
            if predicate(field):
                mask |= field.mask
        return mask

    @property
    def reset(self) -> int:
        """Value after the hardware reset; bits that report a generic count as 0."""
        word = 0
        for field in self.fields:
            word |= field.reset_value << field.lsb
        return word

    @property
    def generic_mask(self) -> int:
        """Bits whose value is a generic."""
        return self._mask(lambda f: f.generic is not None)

    def access_mask(self, access: str) -> int:
        """Bits of the fields with the given access type."""
        return self._mask(lambda f: f.access == access)

    @property
    def soft_reset_mask(self) -> int:
        """Bits a soft reset sets back to their reset value."""
        return self._mask(lambda f: f.soft_reset == "clear")

    @property
    def writable(self) -> bool:
        """True if a write to the word has an effect (otherwise it answers SLVERR)."""
        return any(f.access != "ro" for f in self.fields)

    @property
    def access_summary(self) -> str:
        """Access types of the fields, for the summary table."""
        if self.reserved or self.gap:
            return "-"
        kinds: List[str] = []
        for field in sorted(self.fields, key=lambda f: f.lsb):
            if field.access not in kinds:
                kinds.append(field.access)
        return "/".join(kind.upper() for kind in kinds)


class Note:
    """A section of free text for the documentation."""

    def __init__(self, title: str, text: str) -> None:
        self.title = title
        self.text = text


class Regmap:
    """A validated register map."""

    def __init__(
        self,
        version: Tuple[int, int, int],
        data_bits: int,
        map_bytes: int,
        decode_bits: int,
        window: Tuple[int, int],
        generics: Tuple[Generic, ...],
        enums: Tuple[Enum, ...],
        registers: Tuple[Register, ...],
        notes: Tuple[Note, ...],
        source: str,
    ) -> None:
        self.version = version
        self.data_bits = data_bits
        self.map_bytes = map_bytes
        self.decode_bits = decode_bits
        self.window = window
        self.generics = generics
        self.enums = enums
        self.registers = registers
        self.notes = notes
        self.source = source

    @property
    def version_string(self) -> str:
        """Version as "major.minor.patch"."""
        return "{}.{}.{}".format(*self.version)

    @property
    def active(self) -> Tuple[Register, ...]:
        """Registers with fields (neither reserved nor unused words)."""
        return tuple(r for r in self.registers if not r.reserved and not r.gap)

    def words(self) -> Tuple[Register, ...]:
        """One entry per word of the map; unused words are reserved entries with gap=True."""
        by_offset = {r.offset: r for r in self.registers}
        words = []
        for offset in range(0, self.map_bytes, self.data_bits // 8):
            if offset in by_offset:
                words.append(by_offset[offset])
            else:
                words.append(
                    Register("RESERVED", offset, "-", "Reserved.", None, True, (), gap=True)
                )
        return tuple(words)

    def enum(self, name: str) -> Enum:
        """Return the enumeration called ``name``."""
        for enum in self.enums:
            if enum.name == name:
                return enum
        raise KeyError(name)

    def register(self, name: str) -> Register:
        """Return the register called ``name``."""
        for register in self.registers:
            if register.name == name:
                return register
        raise KeyError(name)

    def fields_using_enum(self, name: str) -> List[Field]:
        """Fields whose values belong to the enumeration ``name``."""
        return [f for r in self.active for f in r.fields if f.enum == name]

    def fields_using_generic(self, name: str) -> List[Field]:
        """Fields that report the generic ``name``."""
        return [f for r in self.active for f in r.fields if f.generic == name]


# ------------------------------------------------------------------------------------------------
# Validation
# ------------------------------------------------------------------------------------------------


class _Node:
    """A YAML mapping with a location for error messages and a check of its keys."""

    def __init__(
        self, data: Any, where: str, required: Sequence[str], optional: Sequence[str] = ()
    ) -> None:
        if not isinstance(data, dict):
            raise RegmapError(
                "{}: expected a mapping, found {}".format(where or "top level", _kind(data))
            )
        unknown = sorted(str(k) for k in data if k not in required and k not in optional)
        if unknown:
            raise RegmapError(
                "{}: unknown key(s) {}".format(where or "top level", ", ".join(unknown))
            )
        missing = [k for k in required if k not in data]
        if missing:
            raise RegmapError(
                "{}: missing key(s) {}".format(where or "top level", ", ".join(missing))
            )
        self.data = data
        self.where = where

    def has(self, key: str) -> bool:
        return key in self.data

    def at(self, key: str) -> str:
        return f"{self.where}.{key}" if self.where else key

    def get_int(self, key: str, low: int = 0, high: Optional[int] = None) -> int:
        return _int(self.data[key], self.at(key), low, high)

    def get_str(self, key: str) -> str:
        return _str(self.data[key], self.at(key))

    def get_bool(self, key: str, default: bool = False) -> bool:
        if key not in self.data:
            return default
        value = self.data[key]
        if not isinstance(value, bool):
            raise RegmapError(f"{self.at(key)}: expected true or false, found {_kind(value)}")
        return value

    def get_list(self, key: str) -> List[Any]:
        value = self.data[key]
        if not isinstance(value, list):
            raise RegmapError(f"{self.at(key)}: expected a list, found {_kind(value)}")
        return value

    def names(self, key: str) -> Tuple[str, ...]:
        if key not in self.data:
            return ()
        items = self.get_list(key)
        names = tuple(_str(item, f"{self.at(key)}[{i}]") for i, item in enumerate(items))
        if len(set(names)) != len(names):
            raise RegmapError(f"{self.at(key)}: repeated name")
        return names


def _kind(value: Any) -> str:
    if value is None:
        return "nothing"
    if isinstance(value, bool):
        return f"a boolean ({str(value).lower()})"
    return f"{type(value).__name__} {value!r}"


def _int(value: Any, where: str, low: int = 0, high: Optional[int] = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise RegmapError(f"{where}: expected an integer, found {_kind(value)}")
    if value < low or (high is not None and value > high):
        bound = f"at least {low}" if high is None else f"in {low}..{high}"
        raise RegmapError(f"{where}: {value} is out of range (must be {bound})")
    return value


def _str(value: Any, where: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise RegmapError(f"{where}: expected a non-empty string, found {_kind(value)}")
    return value.strip()


def _name(value: Any, where: str, pattern: re.Pattern[str], what: str, raw: bool = False) -> str:
    name = _str(value, where)
    if not pattern.match(name):
        raise RegmapError(f"{where}: {name!r} is not a valid {what} name")
    if raw and name.lower() in _KEYWORDS:
        raise RegmapError(f"{where}: {name!r} is a reserved word in VHDL, C++ or Python")
    return name


def _unique(names: Iterable[str], where: str, what: str) -> None:
    seen: Set[str] = set()
    for name in names:
        if name in seen:
            raise RegmapError(f"{where}: {what} {name!r} is defined twice")
        seen.add(name)


def _where(base: str, raw: Any, index: int) -> str:
    """Location of a list item: base[name] when the item has a string name, else base[index]."""
    if isinstance(raw, dict) and isinstance(raw.get("name"), str) and raw["name"].strip():
        return "{}[{}]".format(base, raw["name"].strip())
    return f"{base}[{index}]"


def _hex(value: int, digits: int = 2) -> str:
    return "0x{:0{}X}".format(value, digits)


def parse(data: Any, source: str = DEFAULT_YAML) -> Regmap:
    """Validate the YAML content ``data`` and return the register map (RegmapError if invalid).

    ``source`` names the YAML file in the messages and in the headers of the generated files.
    """
    try:
        return _parse(data, source)
    except RegmapError as exc:
        raise RegmapError(f"{source}: {exc}") from None


def _parse(data: Any, source: str) -> Regmap:
    top = _Node(
        data, "", ("schema", "version", "bus", "generics", "enums", "registers"), ("notes",)
    )
    if top.get_int("schema") != 1:
        raise RegmapError(
            "{}: unsupported schema {} (this generator reads schema 1)".format(
                top.at("schema"), top.data["schema"]
            )
        )
    version_match = _VERSION.match(str(top.data["version"]))
    if not version_match:
        raise RegmapError(
            '{}: expected "major.minor.patch", found {}'.format(
                top.at("version"), _kind(top.data["version"])
            )
        )
    version = (
        int(version_match.group(1)),
        int(version_match.group(2)),
        int(version_match.group(3)),
    )

    bus = _Node(
        top.data["bus"],
        top.at("bus"),
        ("data_bits", "map_bytes", "decode_bits", "new_registers_window"),
    )
    data_bits = bus.get_int("data_bits")
    if data_bits != WORD_BITS:
        raise RegmapError("{}: only 32-bit registers are supported".format(bus.at("data_bits")))
    decode_bits = bus.get_int("decode_bits", 2, 32)
    map_bytes = bus.get_int("map_bytes", 4, 1 << decode_bits)
    if map_bytes % 4:
        raise RegmapError("{}: {} is not a multiple of 4".format(bus.at("map_bytes"), map_bytes))
    window_items = bus.get_list("new_registers_window")
    if len(window_items) != 2:
        raise RegmapError("{}: expected [first, last]".format(bus.at("new_registers_window")))
    window = tuple(
        _int(v, "{}[{}]".format(bus.at("new_registers_window"), i), 0, map_bytes - 4)
        for i, v in enumerate(window_items)
    )
    if window[0] % 4 or window[1] % 4 or window[0] > window[1]:
        raise RegmapError(
            "{}: expected two aligned offsets, first <= last".format(bus.at("new_registers_window"))
        )

    generics = _parse_generics(top)
    enums = _parse_enums(top)
    registers = _parse_registers(top, map_bytes, (window[0], window[1]), generics, enums)
    _check_cross_references(top, enums, registers, version)

    notes: List[Note] = []
    if top.has("notes"):
        for i, item in enumerate(top.get_list("notes")):
            node = _Node(item, "{}[{}]".format(top.at("notes"), i), ("title", "text"))
            notes.append(Note(node.get_str("title"), node.get_str("text")))
        _unique((n.title for n in notes), top.at("notes"), "note")

    return Regmap(
        version,
        data_bits,
        map_bytes,
        decode_bits,
        (window[0], window[1]),
        generics,
        enums,
        registers,
        tuple(notes),
        source,
    )


def _parse_generics(top: _Node) -> Tuple[Generic, ...]:
    generics: List[Generic] = []
    for i, item in enumerate(top.get_list("generics")):
        where = _where(top.at("generics"), item, i)
        node = _Node(item, where, ("name", "type", "doc"), ("max",))
        name = _name(node.data["name"], node.at("name"), _UPPER, "generic", raw=True)
        type_ = node.get_str("type")
        if type_ not in ("natural", "boolean"):
            raise RegmapError(f"{where}.type: expected natural or boolean, found {type_!r}")
        if type_ == "natural" and not node.has("max"):
            raise RegmapError(f"{where}: a natural generic needs max")
        if type_ == "boolean" and node.has("max"):
            raise RegmapError(f"{where}: a boolean generic has no max")
        max_value = node.get_int("max", 1) if node.has("max") else None
        generics.append(Generic(name, type_, max_value, node.get_str("doc")))
    _unique((g.name for g in generics), top.at("generics"), "generic")
    return tuple(generics)


def _parse_enums(top: _Node) -> Tuple[Enum, ...]:
    enums: List[Enum] = []
    for i, item in enumerate(top.get_list("enums")):
        where = _where(top.at("enums"), item, i)
        node = _Node(
            item,
            where,
            ("name", "width", "doc", "values"),
            ("onehot", "register_index", "priority"),
        )
        name = _name(node.data["name"], node.at("name"), _LOWER, "enumeration", raw=True)
        width = node.get_int("width", 1, WORD_BITS)
        onehot = node.get_bool("onehot")
        values: List[EnumValue] = []
        for j, raw in enumerate(node.get_list("values")):
            vnode = _Node(
                raw,
                _where(f"{where}.values", raw, j),
                ("name", "value", "doc"),
                ("retired", "v1_name", "uses", "operands"),
            )
            vname = _name(vnode.data["name"], vnode.at("name"), _UPPER, "enumeration value")
            value = vnode.get_int("value", 0, (1 << width) - 1)
            if onehot and (value == 0 or value & (value - 1)):
                raise RegmapError(
                    "{}: {} is not a single bit (onehot enumeration)".format(
                        vnode.at("value"), _hex(value)
                    )
                )
            v1_name = None
            if vnode.has("v1_name"):
                v1_name = _name(vnode.data["v1_name"], vnode.at("v1_name"), _UPPER, "v1")
            values.append(
                EnumValue(
                    vname,
                    value,
                    vnode.get_str("doc"),
                    vnode.get_bool("retired"),
                    v1_name,
                    _parse_uses(vnode),
                    vnode.names("operands"),
                )
            )
        if not values:
            raise RegmapError(f"{where}.values: an enumeration needs at least one value")
        _unique((v.name for v in values), f"{where}.values", "value")
        seen: Dict[int, str] = {}
        for value in values:
            if value.value in seen:
                raise RegmapError(
                    f"{where}.values: {seen[value.value]} and {value.name} have the same value "
                    f"{_hex(value.value)}"
                )
            seen[value.value] = value.name
        priority = node.names("priority")
        known = {v.name: v for v in values}
        for pname in priority:
            if pname not in known:
                raise RegmapError(f"{where}.priority: {pname!r} is not a value of {name}")
            if known[pname].retired:
                raise RegmapError(f"{where}.priority: {pname} is retired")
        enums.append(
            Enum(
                name,
                width,
                node.get_str("doc"),
                onehot,
                node.get_bool("register_index"),
                tuple(values),
                priority,
            )
        )
    _unique((e.name for e in enums), top.at("enums"), "enumeration")
    return tuple(enums)


def _parse_uses(node: _Node) -> Tuple[Tuple[str, str], ...]:
    """Return the (register, role) pairs of ``uses``, a mapping register -> role."""
    if not node.has("uses"):
        return ()
    raw = node.data["uses"]
    where = node.at("uses")
    if not isinstance(raw, dict) or not raw:
        raise RegmapError(f"{where}: expected a mapping register: role, found {_kind(raw)}")
    pairs = []
    for register, role in raw.items():
        register = _str(register, where)
        role = _str(role, f"{where}.{register}")
        if role not in ROLES:
            raise RegmapError(
                f"{where}.{register}: unknown role {role!r} (expected {', '.join(ROLES)})"
            )
        pairs.append((register, role))
    return tuple(pairs)


def _parse_bits(value: Any, where: str) -> Tuple[int, int]:
    if isinstance(value, list):
        if len(value) != 2:
            raise RegmapError(f"{where}: expected a bit number or [msb, lsb]")
        msb = _int(value[0], f"{where}[0]", 0, WORD_BITS - 1)
        lsb = _int(value[1], f"{where}[1]", 0, WORD_BITS - 1)
        if msb < lsb:
            raise RegmapError(f"{where}: msb {msb} is below lsb {lsb}")
        return msb, lsb
    bit = _int(value, where, 0, WORD_BITS - 1)
    return bit, bit


def _parse_field(
    raw: Any, where: str, register: str, generics: Dict[str, Generic], enums: Dict[str, Enum]
) -> Field:
    node = _Node(
        raw,
        where,
        ("name", "bits", "access", "doc"),
        ("reset", "soft_reset", "value", "generic", "enum"),
    )
    name = _name(node.data["name"], node.at("name"), _LOWER, "field")
    msb, lsb = _parse_bits(node.data["bits"], node.at("bits"))
    width = msb - lsb + 1
    access = node.get_str("access")
    if access not in ACCESS_TYPES:
        raise RegmapError(
            "{}: unknown access {!r} (expected {})".format(
                node.at("access"), access, ", ".join(ACCESS_TYPES)
            )
        )

    def forbid(*keys: str) -> None:
        for key in keys:
            if node.has(key):
                raise RegmapError(f"{where}: a {access} field has no {key}")

    def need(*keys: str) -> None:
        for key in keys:
            if not node.has(key):
                raise RegmapError(f"{where}: a {access} field needs {key}")

    if access in ("rw", "w1c", "cmd"):
        need("reset", "soft_reset")
        forbid("value", "generic")
    elif access == "w1p":
        forbid("reset", "soft_reset", "value", "generic", "enum")
    else:  # ro: a constant, a generic or a value driven by the hardware
        sources = [key for key in ("value", "generic", "reset") if node.has(key)]
        if len(sources) != 1:
            raise RegmapError(f"{where}: a ro field needs exactly one of value, generic or reset")
        if node.has("reset"):
            need("soft_reset")
        else:
            forbid("soft_reset")
    if access in ("w1c", "w1p") and width != 1:
        raise RegmapError(f"{where}: a {access} field must be one bit wide")

    high = (1 << width) - 1
    reset = node.get_int("reset", 0, high) if node.has("reset") else None
    if access == "w1c" and reset:
        raise RegmapError(f"{where}: a w1c flag resets to 0")
    value = node.get_int("value", 0, high) if node.has("value") else None
    soft_reset = None
    if node.has("soft_reset"):
        soft_reset = node.get_str("soft_reset")
        if soft_reset not in SOFT_RESET_VALUES:
            raise RegmapError(
                "{}: expected keep or clear, found {!r}".format(node.at("soft_reset"), soft_reset)
            )
    generic = None
    if node.has("generic"):
        generic = node.get_str("generic")
        if generic not in generics:
            raise RegmapError("{}: unknown generic {!r}".format(node.at("generic"), generic))
        info = generics[generic]
        if info.type == "boolean" and width != 1:
            raise RegmapError(f"{where}: the boolean generic {generic} needs a one-bit field")
        if info.max is not None and info.max > high:
            raise RegmapError(f"{where}: {width} bits cannot hold {generic} up to {info.max}")
    enum = None
    if node.has("enum"):
        enum = node.get_str("enum")
        if enum not in enums:
            raise RegmapError("{}: unknown enumeration {!r}".format(node.at("enum"), enum))
        if enums[enum].width > width:
            raise RegmapError(
                f"{where}: the {enums[enum].width}-bit enumeration {enum} does not fit {width} bits"
            )
        if reset is not None and reset != 0 and reset not in {v.value for v in enums[enum].values}:
            raise RegmapError(f"{where}: reset {_hex(reset)} is not a value of {enum}")
    return Field(
        register,
        name,
        msb,
        lsb,
        access,
        node.get_str("doc"),
        reset,
        soft_reset,
        value,
        generic,
        enum,
    )


def _parse_registers(
    top: _Node,
    map_bytes: int,
    window: Tuple[int, int],
    generics: Tuple[Generic, ...],
    enums: Tuple[Enum, ...],
) -> Tuple[Register, ...]:
    generic_map = {g.name: g for g in generics}
    enum_map = {e.name: e for e in enums}
    registers: List[Register] = []
    for i, item in enumerate(top.get_list("registers")):
        where = _where(top.at("registers"), item, i)
        node = _Node(item, where, ("name", "offset", "since", "doc"), ("v1", "reserved", "fields"))
        name = _name(node.data["name"], node.at("name"), _UPPER, "register", raw=True)
        offset = node.get_int("offset", 0)
        if offset % 4:
            raise RegmapError(f"{where}: offset {_hex(offset)} is not a multiple of 4")
        if offset >= map_bytes:
            raise RegmapError(
                f"{where}: offset {_hex(offset)} is outside the map (0x00..{_hex(map_bytes - 4)})"
            )
        since = node.get_str("since")
        if since not in ("v1", "v2"):
            raise RegmapError(f"{where}.since: expected v1 or v2, found {since!r}")
        if since == "v2" and not window[0] <= offset <= window[1]:
            raise RegmapError(
                f"{where}: a register added in v2 must be in the free window "
                f"{_hex(window[0])}..{_hex(window[1])}"
            )
        reserved = node.get_bool("reserved")
        fields: List[Field] = []
        if reserved:
            if node.has("fields"):
                raise RegmapError(f"{where}: a reserved register has no fields")
        else:
            if not node.has("fields") or not node.get_list("fields"):
                raise RegmapError(f"{where}: a register needs at least one field")
            for j, raw in enumerate(node.get_list("fields")):
                fields.append(
                    _parse_field(
                        raw, _where(f"{where}.fields", raw, j), name, generic_map, enum_map
                    )
                )
            _unique((f.name for f in fields), f"{where}.fields", "field")
            for k, field in enumerate(fields):
                for other in fields[:k]:
                    if field.mask & other.mask:
                        first, second = sorted((field.name, other.name))
                        raise RegmapError(f"{where}: fields {first} and {second} overlap")
        v1 = node.get_str("v1") if node.has("v1") else None
        registers.append(
            Register(
                name,
                offset,
                since,
                node.get_str("doc"),
                v1,
                reserved,
                tuple(sorted(fields, key=lambda f: f.lsb)),
            )
        )
    _unique((r.name for r in registers), top.at("registers"), "register")
    by_offset: Dict[int, str] = {}
    for register in registers:
        if register.offset in by_offset:
            raise RegmapError(
                "{}: {} and {} have the same offset {}".format(
                    top.at("registers"),
                    by_offset[register.offset],
                    register.name,
                    _hex(register.offset),
                )
            )
        by_offset[register.offset] = register.name
    return tuple(sorted(registers, key=lambda r: r.offset))


def _check_cross_references(
    top: _Node,
    enums: Tuple[Enum, ...],
    registers: Tuple[Register, ...],
    version: Tuple[int, int, int],
) -> None:
    active = {r.name: r for r in registers if not r.reserved}
    for enum in enums:
        where = "{}[{}]".format(top.at("enums"), enum.name)
        for value in enum.values:
            used = tuple(register for register, _ in value.uses)
            for key, names in (("uses", used), ("operands", value.operands)):
                for reg in names:
                    if reg not in active:
                        raise RegmapError(
                            f"{where}.values[{value.name}].{key}: {reg!r} is not a register"
                        )
            if enum.register_index:
                if value.name not in active:
                    raise RegmapError(
                        f"{where}.values[{value.name}]: register_index: "
                        f"{value.name} is not a register"
                    )
                if value.value != active[value.name].index:
                    raise RegmapError(
                        f"{where}.values[{value.name}]: register_index: value {value.value} "
                        f"but {value.name} is word {active[value.name].index}"
                    )
    if "VERSION" in active:
        consts = {f.name: f.value for f in active["VERSION"].fields}
        found = (consts.get("major"), consts.get("minor"), consts.get("patch"))
        if found != version:
            raise RegmapError(
                "version: VERSION fields major/minor/patch {} do not match {}".format(
                    found, "{}.{}.{}".format(*version)
                )
            )


# ------------------------------------------------------------------------------------------------
# Common helpers of the emitters
# ------------------------------------------------------------------------------------------------


def _camel(name: str) -> str:
    return "".join(part.capitalize() for part in name.lower().split("_"))


def _wrap(text: str, prefix: str, width: int = 100) -> List[str]:
    lines: List[str] = []
    for paragraph in text.split("\n\n"):
        body = " ".join(paragraph.split())
        if not body:
            continue
        if lines:
            lines.append(prefix.rstrip())
        lines.extend(
            textwrap.wrap(
                body,
                width=width,
                initial_indent=prefix,
                subsequent_indent=prefix,
                break_long_words=False,
                break_on_hyphens=False,
            )
        )
    return lines


def _first_sentence(text: str) -> str:
    body = " ".join(text.split())
    match = re.search(r"\.(\s|$)", body)
    return body[: match.start() + 1] if match else body


def _bits_text(field: Field) -> str:
    return str(field.lsb) if field.width == 1 else f"{field.msb}:{field.lsb}"


def _generated_by(regmap: Regmap, comment: str) -> List[str]:
    """Return the "generated file" header lines, each prefixed with ``comment``."""
    return [
        f"{comment}GENERATED FILE - DO NOT EDIT. Source: {regmap.source}.",
        f"{comment}Written by scripts/gen_regmap.py: change the YAML and run",
        f"{comment}`python3 scripts/gen_regmap.py`; `--check` verifies this file.",
    ]


class _Names:
    """Identifiers emitted in one language, to catch collisions."""

    def __init__(self, language: str, case_insensitive: bool = False) -> None:
        self.language = language
        self.fold = case_insensitive
        self.seen: Set[str] = set()

    def add(self, name: str) -> str:
        key = name.upper() if self.fold else name
        if key in self.seen:
            raise RegmapError(f"{self.language}: the generated identifier {name} is defined twice")
        self.seen.add(key)
        return name


def _generic_registers(regmap: Regmap) -> List[Register]:
    return [r for r in regmap.active if r.generic_mask]


def _register_generics(regmap: Regmap, register: Register) -> List[Generic]:
    names = {f.generic for f in register.fields if f.generic}
    return [g for g in regmap.generics if g.name in names]


# ------------------------------------------------------------------------------------------------
# VHDL
# ------------------------------------------------------------------------------------------------


def _vhdl_slv(value: int, width: int) -> str:
    if width % 4 == 0:
        return 'x"{:0{}X}"'.format(value, width // 4)
    return '"{:0{}b}"'.format(value, width)


def emit_vhdl(regmap: Regmap) -> str:
    """Return the VHDL-2008 package hdc_regmap_pkg."""
    names = _Names("VHDL", case_insensitive=True)
    out: List[str] = [
        "-- " + SPDX,
        "-- " + COPYRIGHT,
        "--",
        *_generated_by(regmap, "-- "),
        "--",
        "-- AXI4-Lite register map of the AXI-HDC-Accelerator, "
        f"hardware version {regmap.version_string}.",
        "-- Documentation: docs/register-map.md. Naming: REG_<REGISTER>_OFFSET (byte offset),",
        "-- REG_<REGISTER>_INDEX (word index), REG_<REGISTER>_RESET and the masks of the access",
        "-- types; <REGISTER>_<FIELD>_LSB/_MSB/_WIDTH (and _BIT for one-bit fields, _VALUE for",
        "-- constants); <ENUMERATION>_<VALUE> (and _BIT for one-hot values).",
        "",
        "library ieee;",
        "use ieee.std_logic_1164.all;",
        "use ieee.numeric_std.all;",
        "",
        "package hdc_regmap_pkg is",
        "",
    ]

    def const(name: str, type_: str, value: str, comment: Optional[str] = None) -> None:
        names.add(name)
        if comment:
            out.extend(_wrap(comment, "  -- "))
        out.append(f"  constant {name} : {type_} := {value};")

    word = f"std_logic_vector({regmap.data_bits - 1} downto 0)"
    out.append("  -- Map")
    const("REGMAP_VERSION_MAJOR", "natural", str(regmap.version[0]))
    const("REGMAP_VERSION_MINOR", "natural", str(regmap.version[1]))
    const("REGMAP_VERSION_PATCH", "natural", str(regmap.version[2]))
    const("REGMAP_DATA_BITS", "natural", str(regmap.data_bits))
    const(
        "REGMAP_MAP_BYTES",
        "natural",
        str(regmap.map_bytes),
        "Bytes of the map: the registers are the words at offsets 0 .. REGMAP_MAP_BYTES - 4.",
    )
    const("REGMAP_NUM_WORDS", "natural", str(regmap.map_bytes // 4))
    const(
        "REGMAP_DECODE_BITS",
        "natural",
        str(regmap.decode_bits),
        "Address bits the slave decodes; offsets from REGMAP_MAP_BYTES up answer SLVERR.",
    )
    const(
        "REGMAP_NEW_FIRST_OFFSET",
        "natural",
        f"16#{regmap.window[0]:02X}#",
        "Window of the registers added in v2 (free in v1).",
    )
    const("REGMAP_NEW_LAST_OFFSET", "natural", f"16#{regmap.window[1]:02X}#")

    for enum in regmap.enums:
        prefix = enum.name.upper()
        out.append("")
        out.append(f"  -- Enumeration {enum.name} ({enum.width} bits)")
        out.extend(_wrap(enum.doc, "  -- "))
        const(prefix + "_WIDTH", "natural", str(enum.width))
        etype = f"std_logic_vector({enum.width - 1} downto 0)"
        for value in enum.values:
            if value.retired:
                continue
            const(
                f"{prefix}_{value.name}",
                etype,
                _vhdl_slv(value.value, enum.width),
                _first_sentence(value.doc),
            )
            if enum.onehot:
                const(f"{prefix}_{value.name}_BIT", "natural", str(value.value.bit_length() - 1))
        retired = [v for v in enum.values if v.retired]
        if retired:
            out.extend(
                _wrap(
                    "Retired values (defined by v1, never raised by v2, not reused): "
                    + ", ".join(f"{v.name} {_hex(v.value, 3)}" for v in retired)
                    + ".",
                    "  -- ",
                )
            )

    for register in regmap.active:
        name = register.name
        out.append("")
        out.append(f"  -- {_hex(register.offset)} {name} ({register.since})")
        out.extend(_wrap(register.doc, "  -- "))
        const(f"REG_{name}_OFFSET", "natural", f"16#{register.offset:02X}#")
        const(f"REG_{name}_INDEX", "natural", str(register.index))
        const(f"REG_{name}_RESET", word, _vhdl_slv(register.reset, regmap.data_bits))
        const(f"REG_{name}_GENERIC_MASK", word, _vhdl_slv(register.generic_mask, regmap.data_bits))
        for access in ACCESS_TYPES:
            const(
                f"REG_{name}_{access.upper()}_MASK",
                word,
                _vhdl_slv(register.access_mask(access), regmap.data_bits),
            )
        const(
            f"REG_{name}_SOFT_RESET_MASK",
            word,
            _vhdl_slv(register.soft_reset_mask, regmap.data_bits),
        )
        for field in register.fields:
            base = f"{name}_{field.name.upper()}"
            const(
                base + "_LSB",
                "natural",
                str(field.lsb),
                f"{field.name} [{_bits_text(field)}] {field.access}: {_first_sentence(field.doc)}",
            )
            const(base + "_MSB", "natural", str(field.msb))
            const(base + "_WIDTH", "natural", str(field.width))
            if field.width == 1:
                const(base + "_BIT", "natural", str(field.lsb))
            if field.value is not None:
                const(
                    base + "_VALUE",
                    f"std_logic_vector({field.width - 1} downto 0)",
                    _vhdl_slv(field.value, field.width),
                )

    functions = _generic_registers(regmap)
    for register in functions:
        out.append("")
        out.extend(
            _wrap(
                f"{register.name} word for the given generic values "
                "(failure if a value does not fit "
                "its field).",
                "  -- ",
            )
        )
        out.append("  " + _vhdl_signature(regmap, register) + ";")
    out.append("")
    out.append("end package hdc_regmap_pkg;")

    if functions:
        out.append("")
        out.append("package body hdc_regmap_pkg is")
        for register in functions:
            out.append("")
            out.append("  " + _vhdl_signature(regmap, register) + " is")
            out.append(f"    variable word : {word} := REG_{register.name}_RESET;")
            out.append("  begin")
            for field in sorted(register.fields, key=lambda f: f.lsb):
                if field.generic is None:
                    continue
                param = field.generic.lower()
                base = f"{register.name}_{field.name.upper()}"
                info = next(g for g in regmap.generics if g.name == field.generic)
                if info.type == "boolean":
                    out.append(f"    if {param} then")
                    out.append(f"      word({base}_BIT) := '1';")
                    out.append("    end if;")
                    continue
                if field.width < 31:
                    out.append(f"    assert {param} < 2**{base}_WIDTH")
                    out.append(
                        f'      report "pack_{register.name.lower()}: {param} does not fit '
                        f'{register.name}.{field.name}" severity failure;'
                    )
                out.append(f"    word({base}_MSB downto {base}_LSB) :=")
                out.append(f"      std_logic_vector(to_unsigned({param}, {base}_WIDTH));")
            out.append("    return word;")
            out.append("  end function;")
        out.append("")
        out.append("end package body hdc_regmap_pkg;")
    return "\n".join(out) + "\n"


def _vhdl_signature(regmap: Regmap, register: Register) -> str:
    """Return the declaration of pack_<register>, one parameter per line (no indentation)."""
    generics = _register_generics(regmap, register)
    width = max(len(g.name) for g in generics)
    params = ";\n".join(f"    {g.name.lower().ljust(width)} : {g.type}" for g in generics)
    return f"function pack_{register.name.lower()}(\n{params}\n  ) return std_logic_vector"


# ------------------------------------------------------------------------------------------------
# C++
# ------------------------------------------------------------------------------------------------


def _cpp_hex(value: int, digits: int = 2) -> str:
    return "0x{:0{}X}u".format(value, digits)


def emit_cpp(regmap: Regmap) -> str:
    """Return the C++17 header sw/include/hdc/regmap.hpp."""
    names = _Names("C++")
    for fixed in (
        "Field",
        "EnumEntry",
        "RegisterInfo",
        "Generics",
        "name_of",
        "kRegisters",
        "info",
        "reg",
    ):
        names.add(fixed)
    out: List[str] = [
        "// " + SPDX,
        "// " + COPYRIGHT,
        "//",
        *_generated_by(regmap, "// "),
        "/// @file",
        "/// AXI4-Lite register map of the AXI-HDC-Accelerator, "
        f"hardware version {regmap.version_string}.",
        "///",
        "/// Byte offsets, fields, reset values and enumerations of every register; the meaning of",
        "/// each one is documented in docs/register-map.md. Registers are in "
        "hdc::regmap::reg::<name>",
        "/// (kOffset, kReset, one Field per bit field), enumerations in hdc::regmap::<enum>.",
        "#ifndef HDC_REGMAP_HPP",
        "#define HDC_REGMAP_HPP",
        "",
        "#include <array>",
        "#include <cstddef>",
        "#include <cstdint>",
        "",
        "namespace hdc::regmap {",
        "",
    ]

    def const(
        name: str, value: str, doc: Optional[str] = None, type_: str = "std::uint32_t"
    ) -> None:
        names.add(name)
        if doc:
            out.extend(_wrap(doc, "/// "))
        out.append(f"inline constexpr {type_} {name} = {value};")

    const("kVersionMajor", f"{regmap.version[0]}u", "Hardware version described by this map.")
    const("kVersionMinor", f"{regmap.version[1]}u")
    const("kVersionPatch", f"{regmap.version[2]}u")
    const(
        "kMapBytes",
        _cpp_hex(regmap.map_bytes),
        "Bytes of the map: the registers are the words at offsets 0 .. kMapBytes - 4.",
    )
    const("kNumWords", f"{regmap.map_bytes // 4}u")
    const(
        "kDecodeBits",
        f"{regmap.decode_bits}u",
        "Address bits the slave decodes; offsets from kMapBytes up answer SLVERR.",
    )
    const(
        "kNewFirstOffset",
        _cpp_hex(regmap.window[0]),
        "Window of the registers added in v2 (free in v1).",
    )
    const("kNewLastOffset", _cpp_hex(regmap.window[1]))
    out.append("")
    out.extend(
        [
            "/// A bit field of a register.",
            "struct Field {",
            "  /// Position of the least significant bit.",
            "  std::uint32_t lsb = 0;",
            "  /// Number of bits.",
            "  std::uint32_t width = 0;",
            "",
            "  /// Mask of the field in a register word.",
            "  constexpr std::uint32_t mask() const noexcept {",
            "    return (width >= 32u ? 0xFFFFFFFFu : ((1u << width) - 1u)) << lsb;",
            "  }",
            "  /// Value of the field in a register word.",
            "  constexpr std::uint32_t get(std::uint32_t word) const noexcept { "
            "return (word & mask()) >> lsb; }",
            "  /// The field set to value, other bits 0 "
            "(bits of value beyond the width are dropped).",
            "  constexpr std::uint32_t put(std::uint32_t value) const noexcept {",
            "    return (value << lsb) & mask();",
            "  }",
            "  /// True if value fits the field.",
            "  constexpr bool fits(std::uint32_t value) const noexcept {",
            "    return width >= 32u || value < (1u << width);",
            "  }",
            "};",
            "",
            "/// A named value of an enumeration.",
            "struct EnumEntry {",
            "  std::uint32_t value = 0;",
            "  const char* name = nullptr;",
            "  /// Defined by v1, never raised by v2.",
            "  bool retired = false;",
            "};",
            "",
            "/// Name of value in entries, or nullptr if no entry has that value.",
            "template <std::size_t N>",
            "constexpr const char* name_of(const std::array<EnumEntry, N>& entries,",
            "                              std::uint32_t value) noexcept {",
            "  for (const EnumEntry& entry : entries) {",
            "    if (entry.value == value) {",
            "      return entry.name;",
            "    }",
            "  }",
            "  return nullptr;",
            "}",
            "",
            "/// One 32-bit word of the map (registers, reserved registers and unused words).",
            "struct RegisterInfo {",
            "  std::uint32_t offset = 0;",
            '  /// Register name; "RESERVED" for an unused word.',
            "  const char* name = nullptr;",
            "  /// Reserved word: reads 0, a write answers SLVERR.",
            "  bool reserved = false;",
            "  /// Value after reset; bits that report a generic read as 0 here.",
            "  std::uint32_t reset = 0;",
            "  /// Bits that report a generic.",
            "  std::uint32_t generic_mask = 0;",
            '  /// Bits of each access type (docs/register-map.md, "Access types").',
            "  std::uint32_t rw_mask = 0;",
            "  std::uint32_t ro_mask = 0;",
            "  std::uint32_t w1c_mask = 0;",
            "  std::uint32_t w1p_mask = 0;",
            "  std::uint32_t cmd_mask = 0;",
            "  /// Bits a soft reset sets back to their reset value.",
            "  std::uint32_t soft_reset_mask = 0;",
            "};",
        ]
    )
    generic_regs = _generic_registers(regmap)
    if generic_regs:
        out.append("")
        out.append("/// Values of the RTL generics that read-only fields report.")
        out.append("struct Generics {")
        for generic in regmap.generics:
            out.extend(_wrap(f"{generic.name}: {generic.doc}", "  /// "))
            if generic.type == "boolean":
                out.append(f"  bool {generic.name.lower()} = false;")
            else:
                out.append(f"  std::uint32_t {generic.name.lower()} = 0;")
        out.append("};")

    for enum in regmap.enums:
        out.append("")
        out.extend(_wrap(f"Enumeration {enum.name} ({enum.width} bits). {enum.doc}", "/// "))
        out.append(f"namespace {names.add(enum.name)} {{")
        local = _Names(f"C++ {enum.name}")
        for value in enum.values:
            ident = local.add("k" + _camel(value.name))
            doc = "{}{}: {}".format(
                value.name, " (retired)" if value.retired else "", _first_sentence(value.doc)
            )
            out.extend(_wrap(doc, "/// "))
            out.append(
                f"inline constexpr std::uint32_t {ident} = "
                f"{_cpp_hex(value.value, max(2, (enum.width + 3) // 4))};"
            )
        local.add("kEntries")
        out.append("/// Every value with its name, in the order of the YAML.")
        out.append("// clang-format off")
        out.append(f"inline constexpr std::array<EnumEntry, {len(enum.values)}> kEntries{{{{")
        for value in enum.values:
            out.append(
                '    {{{}, "{}", {}}},'.format(
                    _cpp_hex(value.value, max(2, (enum.width + 3) // 4)),
                    value.name,
                    "true" if value.retired else "false",
                )
            )
        out.append("}};")
        out.append("// clang-format on")
        if enum.priority:
            local.add("kPriority")
            out.append("/// Order of the checks: the first failing one gives the code.")
            out.append("// clang-format off")
            out.append(
                f"inline constexpr std::array<std::uint32_t, {len(enum.priority)}> kPriority{{{{"
            )
            for pname in enum.priority:
                out.append(f"    k{_camel(pname)},")
            out.append("}};")
            out.append("// clang-format on")
        out.append(f"}}  // namespace {enum.name}")

    out.append("")
    out.append("/// Registers, one namespace each.")
    out.append("namespace reg {")
    for register in regmap.active:
        ns = register.name.lower()
        names.add("reg::" + ns)
        local = _Names(f"C++ reg::{ns}")
        out.append("")
        out.extend(
            _wrap(
                f"{_hex(register.offset)} {register.name} ({register.since}). {register.doc}",
                "/// ",
            )
        )
        out.append(f"namespace {ns} {{")
        out.append(
            "inline constexpr std::uint32_t {} = {};".format(
                local.add("kOffset"), _cpp_hex(register.offset)
            )
        )
        out.append(
            "/// Value after reset{}.".format(
                " (bits that report a generic read as 0 here)" if register.generic_mask else ""
            )
        )
        out.append(
            "inline constexpr std::uint32_t {} = {};".format(
                local.add("kReset"), _cpp_hex(register.reset, 8)
            )
        )
        for field in register.fields:
            ident = local.add("k" + _camel(field.name))
            out.extend(_wrap(f"[{_bits_text(field)}] {field.access}: {field.doc}", "/// "))
            out.append(f"inline constexpr Field {ident}{{{field.lsb}u, {field.width}u}};")
            if field.value is not None:
                out.append(
                    "inline constexpr std::uint32_t {} = {};".format(
                        local.add(ident + "Value"),
                        _cpp_hex(field.value, max(2, (field.width + 3) // 4)),
                    )
                )
        if register in generic_regs:
            local.add("pack")
            out.append(f"/// {register.name} word for the given generic values.")
            out.append("constexpr std::uint32_t pack(const Generics& generics) noexcept {")
            out.append("  std::uint32_t word = kReset;")
            for field in sorted(register.fields, key=lambda f: f.lsb):
                if field.generic is None:
                    continue
                info = next(g for g in regmap.generics if g.name == field.generic)
                arg = f"generics.{field.generic.lower()}"
                if info.type == "boolean":
                    arg = f"{arg} ? 1u : 0u"
                out.append(f"  word |= k{_camel(field.name)}.put({arg});")
            out.append("  return word;")
            out.append("}")
        out.append(f"}}  // namespace {ns}")
    out.append("}  // namespace reg")

    words = regmap.words()
    out.append("")
    out.append("/// Every word of the map in offset order, reserved and unused words included.")
    out.append("// clang-format off")
    out.append(f"inline constexpr std::array<RegisterInfo, {len(words)}> kRegisters{{{{")
    out.append(
        "    // offset name                reserved reset        generic      rw           "
        "ro           w1c          w1p          cmd          soft_reset"
    )
    for register in words:
        cells = [
            _cpp_hex(register.offset) + ",",
            f'"{register.name}",'.ljust(21),
            ("true," if register.reserved else "false,").ljust(8),
            _cpp_hex(register.reset, 8) + ",",
            _cpp_hex(register.generic_mask, 8) + ",",
        ]
        cells.extend(_cpp_hex(register.access_mask(a), 8) + "," for a in ACCESS_TYPES)
        cells.append(_cpp_hex(register.soft_reset_mask, 8))
        out.append("    {" + " ".join(cells) + "},")
    out.append("}};")
    out.append("// clang-format on")
    out.append("")
    out.append(
        "/// Description of the word at a byte offset (a multiple of 4 below kMapBytes), e.g."
    )
    out.append("/// info(reg::status::kOffset).w1c_mask.")
    out.append("constexpr const RegisterInfo& info(std::uint32_t offset) noexcept {")
    out.append("  return kRegisters[offset / 4u];")
    out.append("}")
    out.append("")
    out.append("}  // namespace hdc::regmap")
    out.append("")
    out.append("#endif  // HDC_REGMAP_HPP")
    return "\n".join(out) + "\n"


# ------------------------------------------------------------------------------------------------
# Python
# ------------------------------------------------------------------------------------------------


def _py_hex(value: int, digits: int = 2) -> str:
    return "0x{:0{}X}".format(value, digits)


def _py_call(head: str, args: Sequence[str], indent: str = "", tail: str = "") -> List[str]:
    """Return ``head(args)tail`` on one line, or with one argument per line if it is too long."""
    line = "{}{}({}){}".format(indent, head, ", ".join(args), tail)
    if len(line) <= 100:
        return [line]
    return [f"{indent}{head}("] + [f"{indent}    {a}," for a in args] + [f"{indent}){tail}"]


def _py_docstring(summary: str, body: str, indent: str) -> List[str]:
    """Return a numpy-style docstring: one summary line, a blank line, the wrapped body."""
    lines = [f'{indent}"""{summary}']
    if body:
        lines.append("")
        lines.extend(_wrap(body, indent, 96))
        lines.append(f'{indent}"""')
    else:
        lines[0] += '"""'
    return lines


def emit_python(regmap: Regmap) -> str:
    """Return the Python module hdcref/regmap.py."""
    names = _Names("Python")
    for builtin in (
        "Field",
        "Register",
        "IntEnum",
        "NamedTuple",
        "Dict",
        "FrozenSet",
        "Optional",
        "Tuple",
        "annotations",
    ):
        names.add(builtin)
    out: List[str] = [
        "# " + SPDX,
        "# " + COPYRIGHT,
        "#",
        *_generated_by(regmap, "# "),
    ]
    out.extend(
        _py_docstring(
            "AXI4-Lite register map of the AXI-HDC-Accelerator, "
            f"hardware version {regmap.version_string}.",
            "Byte offsets of the registers (``STATUS``), bit fields (``STATUS_DONE``), "
            "constant values "
            "(``ID_MAGIC_VALUE``), enumerations (``Opcode``, ``ExcCode``, ...) "
            "and a description of "
            "every word of the map (``REGISTERS``). The meaning of each register is documented in "
            "``docs/register-map.md``.",
            "",
        )
    )
    out.extend(
        [
            "",
            "from __future__ import annotations",
            "",
            "from enum import IntEnum",
            "from typing import Dict, FrozenSet, NamedTuple, Optional, Tuple",
            "",
        ]
    )

    def const(name: str, value: str, annotation: str = "") -> None:
        names.add(name)
        out.append("{}{} = {}".format(name, ": " + annotation if annotation else "", value))

    def block(name: str, annotation: str, opener: str, items: Sequence[str], closer: str) -> None:
        names.add(name)
        out.append(f"{name}: {annotation} = {opener}")
        out.extend(f"    {item}," for item in items)
        out.append(closer)

    const("HW_VERSION", "({}, {}, {})".format(*regmap.version))
    const("MAP_BYTES", _py_hex(regmap.map_bytes))
    const("NUM_WORDS", str(regmap.map_bytes // 4))
    const("DECODE_BITS", str(regmap.decode_bits))
    const("NEW_REGISTERS_WINDOW", f"({_py_hex(regmap.window[0])}, {_py_hex(regmap.window[1])})")
    out.extend(
        [
            "",
            "",
            "class Field(NamedTuple):",
            '    """A bit field of a register."""',
            "",
            "    register: str",
            "    name: str",
            "    lsb: int",
            "    width: int",
            "    access: str  # rw, ro, w1c, w1p or cmd",
            "    reset: Optional[int]  # None when the field reports a generic",
            "    soft_reset: Optional[str]  # keep, clear or None (constants, generics, w1p)",
            "    generic: Optional[str]",
            "",
            "    def mask(self) -> int:",
            '        """Return the mask of the field in the register word."""',
            "        return ((1 << self.width) - 1) << self.lsb",
            "",
            "    def get(self, word: int) -> int:",
            '        """Return the value of the field in a register word."""',
            "        return (word & self.mask()) >> self.lsb",
            "",
            "    def put(self, value: int) -> int:",
            '        """Return a register word with the field set to ``value`` '
            "and the other bits 0.",
            "",
            "        Raises",
            "        ------",
            "        ValueError",
            "            If ``value`` is negative or does not fit the field.",
            '        """',
            "        if not 0 <= value < (1 << self.width):",
            "            raise ValueError(",
            '                f"{value} does not fit {self.register}.{self.name} '
            '({self.width} bits)"',
            "            )",
            "        return value << self.lsb",
            "",
            "",
            "class Register(NamedTuple):",
            '    """A 32-bit word of the map (register, reserved register or unused word)."""',
            "",
            "    name: str  # RESERVED for an unused word",
            "    offset: int",
            "    reserved: bool  # reads 0, a write answers SLVERR",
            "    reset: int  # bits that report a generic count as 0",
            "    generic_mask: int",
            "    rw_mask: int",
            "    ro_mask: int",
            "    w1c_mask: int",
            "    w1p_mask: int",
            "    cmd_mask: int",
            "    soft_reset_mask: int",
            "    fields: Tuple[Field, ...]",
        ]
    )

    for enum in regmap.enums:
        cls = names.add(_camel(enum.name))
        digits = max(2, (enum.width + 3) // 4)
        out.extend(["", "", f"class {cls}(IntEnum):"])
        out.extend(_py_docstring(f"Enumeration {enum.name} ({enum.width} bits).", enum.doc, "    "))
        out.append("")
        for value in enum.values:
            out.append(f"    {value.name} = {_py_hex(value.value, digits)}")

    out.append("")
    for enum in regmap.enums:
        cls = _camel(enum.name)
        prefix = enum.name.upper()
        retired = [v for v in enum.values if v.retired]
        if retired:
            out.append("")
            out.append("# Values defined by v1 and never raised by v2.")
            names.add(prefix + "_RETIRED")
            out.append(f"{prefix}_RETIRED: FrozenSet[{cls}] = frozenset(")
            out.append("    (")
            out.extend(f"        {cls}.{v.name}," for v in retired)
            out.append("    )")
            out.append(")")
        if enum.priority:
            out.append("")
            out.append("# Order of the checks: the first failing one gives the value.")
            block(
                prefix + "_PRIORITY",
                f"Tuple[{cls}, ...]",
                "(",
                [f"{cls}.{p}" for p in enum.priority],
                ")",
            )
        items = [v for v in enum.values if v.uses]
        if items:
            out.append("")
            out.append("# Registers each value reads and their role (see OPERAND_ROLES), in order.")
            names.add(prefix + "_USES")
            out.append(f"{prefix}_USES: Dict[{cls}, Dict[str, str]] = {{")
            for value in items:
                out.append(f"    {cls}.{value.name}: {{")
                out.extend(f'        "{reg}": "{role}",' for reg, role in value.uses)
                out.append("    },")
            out.append("}")
        items = [v for v in enum.values if v.operands]
        if items:
            out.append("")
            out.append("# Operands each value can report.")
            block(
                f"{prefix}_OPERANDS",
                f"Dict[{cls}, Tuple[str, ...]]",
                "{",
                [
                    "{}.{}: ({}{})".format(
                        cls,
                        v.name,
                        ", ".join(f'"{n}"' for n in v.operands),
                        "," if len(v.operands) == 1 else "",
                    )
                    for v in items
                ],
                "}",
            )
    if any(v.uses for e in regmap.enums for v in e.values):
        out.append("")
        out.append("# Roles of the registers in the *_USES tables.")
        names.add("OPERAND_ROLES")
        out.append("OPERAND_ROLES: Dict[str, str] = {")
        out.extend(f'    "{role}": "{doc}",' for role, doc in ROLES.items())
        out.append("}")

    out.append("")
    out.append("# Byte offsets of the registers.")
    for register in regmap.active:
        const(register.name, _py_hex(register.offset))
    out.append("")
    out.append("# Bit fields and constant values.")
    for register in regmap.active:
        for field in register.fields:
            ident = names.add(f"{register.name}_{field.name.upper()}")
            out.extend(_py_call(ident + " = Field", _py_field_args(field)))
            if field.value is not None:
                const(ident + "_VALUE", _py_hex(field.value, max(2, (field.width + 3) // 4)))

    out.append("")
    out.append("# Every word of the map in offset order, reserved and unused words included.")
    names.add("REGISTERS")
    out.append("REGISTERS: Tuple[Register, ...] = (")
    for register in regmap.words():
        fields = [f"{register.name}_{f.name.upper()}" for f in register.fields]
        args = [
            f'"{register.name}"',
            _py_hex(register.offset),
            str(register.reserved),
            _py_hex(register.reset, 8),
            _py_hex(register.generic_mask, 8),
        ]
        args.extend(_py_hex(register.access_mask(a), 8) for a in ACCESS_TYPES)
        args.append(_py_hex(register.soft_reset_mask, 8))
        args.append("({}{})".format(", ".join(fields), "," if len(fields) == 1 else ""))
        out.extend(_py_call("Register", args, "    ", ","))
    out.append(")")
    const("BY_NAME", "{r.name: r for r in REGISTERS if r.fields}", "Dict[str, Register]")
    const("BY_OFFSET", "{r.offset: r for r in REGISTERS}", "Dict[int, Register]")

    for register in _generic_registers(regmap):
        params = _register_generics(regmap, register)
        fname = names.add(f"pack_{register.name.lower()}")
        args = [
            "{}: {}".format(g.name.lower(), "bool" if g.type == "boolean" else "int")
            for g in params
        ]
        out.extend(["", ""])
        out.extend(_py_call("def " + fname, args, "", " -> int:"))
        out.extend(
            _py_docstring(
                f"Return the {register.name} word for the given generic values.", "", "    "
            )
        )
        out[-1] = out[-1][:-3]
        out.extend(
            [
                "",
                "    Raises",
                "    ------",
                "    ValueError",
                "        If a value does not fit its field.",
                '    """',
            ]
        )
        out.append(f"    word = {_py_hex(register.reset, 8)}")
        for field in sorted(register.fields, key=lambda f: f.lsb):
            if field.generic is None:
                continue
            info = next(g for g in regmap.generics if g.name == field.generic)
            arg = field.generic.lower()
            if info.type == "boolean":
                arg = f"int(bool({arg}))"
            out.append(f"    word |= {register.name}_{field.name.upper()}.put({arg})")
        out.append("    return word")
    return "\n".join(out) + "\n"


def _py_field_args(field: Field) -> List[str]:
    return [
        f'"{field.register}"',
        f'"{field.name}"',
        str(field.lsb),
        str(field.width),
        f'"{field.access}"',
        "None" if field.generic else _py_hex(field.reset_value, 2),
        f'"{field.soft_reset}"' if field.soft_reset else "None",
        f'"{field.generic}"' if field.generic else "None",
    ]


# ------------------------------------------------------------------------------------------------
# Markdown
# ------------------------------------------------------------------------------------------------


def _md(text: str) -> str:
    return " ".join(text.split()).replace("|", "\\|")


def bit_diagram(register: Register) -> List[str]:
    """Return the ASCII bit diagram of a register (bit 31 on the left)."""
    segments: List[Tuple[int, int, str]] = []
    bit = WORD_BITS - 1
    for field in sorted(register.fields, key=lambda f: -f.msb):
        if field.msb < bit:
            segments.append((bit, field.msb + 1, "reserved"))
        segments.append((field.msb, field.lsb, field.name))
        bit = field.lsb - 1
    if bit >= 0:
        segments.append((bit, 0, "reserved"))
    heads: List[str] = []
    bodies: List[str] = []
    rules: List[str] = []
    for msb, lsb, label in segments:
        if msb == lsb:
            inner = max(len(label), len(str(msb)))
            width = inner + 2
            head = str(msb).center(width)
        else:
            inner = max(len(label), len(str(msb)) + 1 + len(str(lsb)))
            width = inner + 2
            head = " " + str(msb).ljust(width - 2 - len(str(lsb))) + str(lsb) + " "
        heads.append(head)
        bodies.append(label.center(width))
        rules.append("-" * width)
    rule = "+" + "+".join(rules) + "+"
    return [(" " + " ".join(heads)).rstrip(), rule, "|" + "|".join(bodies) + "|", rule]


def _md_reset(field: Field) -> str:
    if field.generic is not None:
        return f"`{field.generic}`"
    if field.access == "w1p":
        return "0"
    value = field.reset_value
    return str(value) if field.width <= 4 else _hex(value, max(2, (field.width + 3) // 4))


def _md_register_reset(register: Register) -> str:
    if register.reserved or register.gap:
        return "0x00000000"
    generic_fields = [f for f in register.fields if f.generic]
    if len(register.fields) == 1 and generic_fields:
        return generic_fields[0].generic
    if register.generic_mask == register.access_mask("ro") and register.generic_mask:
        return "generics"
    if register.generic_mask:
        return f"{_hex(register.reset, 8)} + generics"
    return _hex(register.reset, 8)


def emit_markdown(regmap: Regmap) -> str:
    """Return the documentation page docs/register-map.md."""
    words = regmap.words()
    out: List[str] = [
        "<!-- " + SPDX + " -->",
        "<!-- " + COPYRIGHT + " -->",
        "<!-- GENERATED FILE - DO NOT EDIT. Source: " + regmap.source + ". -->",
        "# Register map",
        "",
        "AXI4-Lite register map of the AXI-HDC-Accelerator, "
        f"hardware version {regmap.version_string}.",
        "",
        f"This page is generated from `{regmap.source}` by `scripts/gen_regmap.py`, "
        "which also writes",
        "`rtl/hdc_regmap_pkg.vhd` (VHDL), `sw/include/hdc/regmap.hpp` (C++) and",
        "`python/hdcref/regmap.py` (Python). Edit the YAML and run "
        "`python3 scripts/gen_regmap.py`;",
        "`python3 scripts/gen_regmap.py --check` fails when a generated file is out of date.",
        "",
        "## Contents",
        "",
        "* [Summary](#summary)",
        "* [Access types](#access-types)",
    ]
    for note in regmap.notes:
        out.append(f"* [{note.title}](#{_anchor(note.title)})")
    out.extend(
        [
            "* [Registers](#registers)",
            "* [Enumerations](#enumerations)",
            "* [Generics](#generics)",
            "* [Changes from v1](#changes-from-v1)",
            "",
            "## Summary",
            "",
            "| Offset | Name | Access | Reset | Since | Description |",
            "|---|---|---|---|---|---|",
        ]
    )
    for register in words:
        name = (
            "*reserved*" if register.gap else (f"[{register.name}](#{_register_anchor(register)})")
        )
        if register.reserved and not register.gap:
            name += " (reserved)"
        out.append(
            f"| `{_hex(register.offset)}` | {name} | {register.access_summary} "
            f"| `{_md_register_reset(register)}` | {register.since} "
            f"| {_md(_first_sentence(register.doc))} |"
        )
    out.extend(
        [
            "",
            f"Offsets `{_hex(regmap.window[0])}`-`{_hex(regmap.window[1])}` were free in v1; "
            "every register added in v2 is there.",
            "",
            "## Access types",
            "",
            "| Type | Meaning |",
            "|---|---|",
        ]
    )
    for access in ACCESS_TYPES:
        out.append(f"| {access.upper()} | {ACCESS_DOC[access]} |")
    out.extend(
        [
            "",
            "The **Soft reset** column says what a soft reset (`CONTROL.soft_reset`) does "
            "to a field:",
            "*clear* sets it to its reset value, *keep* leaves it unchanged, `-` means "
            "that the field is",
            "a constant, reports a generic or always reads 0.",
        ]
    )
    for note in regmap.notes:
        out.append("")
        out.append("## " + note.title)
        out.append("")
        out.extend(note.text.rstrip("\n").split("\n"))

    out.extend(["", "## Registers"])
    gap_start: Optional[int] = None
    for i, register in enumerate(words):
        if register.gap:
            if gap_start is None:
                gap_start = register.offset
            if i + 1 < len(words) and words[i + 1].gap:
                continue
            span = (
                _hex(gap_start)
                if gap_start == register.offset
                else f"{_hex(gap_start)}-{_hex(register.offset)}"
            )
            out.extend(
                ["", f"### {span} reserved", "", "Unused words: read 0, a write answers SLVERR."]
            )
            gap_start = None
            continue
        out.extend(
            [
                "",
                "### {} {}{}".format(
                    _hex(register.offset), register.name, " (reserved)" if register.reserved else ""
                ),
                "",
            ]
        )
        out.append(_md(register.doc).replace("\\|", "|"))
        if register.reserved:
            out.extend(["", "Reads 0, a write answers SLVERR."])
        else:
            out.extend(["", "```text"] + bit_diagram(register) + ["```", ""])
            out.append("| Bits | Field | Access | Reset | Soft reset | Description |")
            out.append("|---|---|---|---|---|---|")
            for field in register.fields:
                doc = _md(field.doc)
                if field.enum:
                    doc += " Values: [{}](#{}).".format(
                        field.enum, _anchor("Enumeration " + field.enum)
                    )
                if field.value is not None:
                    doc += " Constant."
                out.append(
                    "| {} | `{}` | {} | {} | {} | {} |".format(
                        _bits_text(field),
                        field.name,
                        field.access.upper(),
                        _md_reset(field),
                        field.soft_reset or "-",
                        doc,
                    )
                )
            reserved_bits = (~sum(f.mask for f in register.fields)) & 0xFFFFFFFF
            if reserved_bits:
                out.extend(
                    ["", "Other bits are reserved: they read 0 and writes to them are ignored."]
                )
        if register.v1:
            out.extend(["", "*v1:* " + _md(register.v1).replace("\\|", "|")])

    out.extend(["", "## Enumerations"])
    for enum in regmap.enums:
        users = ", ".join(f"{f.register}.{f.name}" for f in regmap.fields_using_enum(enum.name))
        out.extend(["", f"### Enumeration {enum.name}", ""])
        out.append(
            "{} bits{}. {}".format(
                enum.width, ", used by " + users if users else "", _md(enum.doc).replace("\\|", "|")
            )
        )
        if enum.priority:
            out.extend(
                ["", "Order of the checks: " + ", ".join(f"`{p}`" for p in enum.priority) + "."]
            )
        out.append("")
        header = ["Value", "Name"]
        if enum.onehot:
            header.insert(1, "Bit")
        if any(v.v1_name for v in enum.values):
            header.append("v1 name")
        if any(v.retired for v in enum.values):
            header.append("Status")
        if any(v.uses for v in enum.values):
            header.append("Registers read (role)")
        if any(v.operands for v in enum.values):
            header.append("Operands reported")
        header.append("Description")
        out.append("| " + " | ".join(header) + " |")
        out.append("|" + "---|" * len(header))
        digits = max(2, (enum.width + 3) // 4)
        for value in enum.values:
            row = [f"`{_hex(value.value, digits)}`", f"`{value.name}`"]
            if enum.onehot:
                row.insert(1, str(value.value.bit_length() - 1))
            if "v1 name" in header:
                row.append(f"`{value.v1_name}`" if value.v1_name else "")
            if "Status" in header:
                row.append("retired" if value.retired else "active")
            if "Registers read (role)" in header:
                row.append(", ".join(f"{reg} ({role})" for reg, role in value.uses))
            if "Operands reported" in header:
                row.append(", ".join(value.operands))
            row.append(_md(value.doc))
            out.append("| " + " | ".join(row) + " |")
    if any(v.uses for e in regmap.enums for v in e.values):
        out.extend(["", "### Operand roles", "", "| Role | Meaning |", "|---|---|"])
        out.extend(f"| `{role}` | {_md(doc)} |" for role, doc in ROLES.items())

    out.extend(
        [
            "",
            "## Generics",
            "",
            "The read-only fields below report generics of the RTL. Max is the largest value "
            "the IP packaging accepts; the fields are wide enough to hold it. The configurations "
            "actually supported are checked by the RTL.",
            "",
            "| Generic | Type | Max | Fields | Description |",
            "|---|---|---|---|---|",
        ]
    )
    for generic in regmap.generics:
        fields = ", ".join(
            f"{f.register}.{f.name}" for f in regmap.fields_using_generic(generic.name)
        )
        out.append(
            "| `{}` | {} | {} | {} | {} |".format(
                generic.name,
                generic.type,
                generic.max if generic.max is not None else "-",
                fields,
                _md(generic.doc),
            )
        )

    out.extend(["", "## Changes from v1", "", "| Offset | Register | v1 |", "|---|---|---|"])
    for register in regmap.registers:
        if register.v1:
            out.append(f"| `{_hex(register.offset)}` | {register.name} | {_md(register.v1)} |")
    added = [r for r in regmap.active if r.since == "v2"]
    if added:
        out.append(
            "| `{}`-`{}` | {} | added in v2, in words that v1 did not use |".format(
                _hex(added[0].offset), _hex(added[-1].offset), ", ".join(r.name for r in added)
            )
        )
    return "\n".join(out) + "\n"


def _anchor(title: str) -> str:
    """GitHub anchor of a heading: lower case, punctuation removed, spaces to hyphens."""
    return re.sub(r"[^a-z0-9 _-]", "", title.lower()).replace(" ", "-")


def _register_anchor(register: Register) -> str:
    return _anchor(
        "{} {}{}".format(
            _hex(register.offset), register.name, " (reserved)" if register.reserved else ""
        )
    )


# ------------------------------------------------------------------------------------------------
# Driver
# ------------------------------------------------------------------------------------------------

EMITTERS = {"vhdl": emit_vhdl, "cpp": emit_cpp, "python": emit_python, "markdown": emit_markdown}


def generate(regmap: Regmap) -> Dict[str, str]:
    """Return the content of every output file, keyed by its path relative to the root."""
    return {path: EMITTERS[kind](regmap) for kind, path in OUTPUTS}


def _source_name(yaml_path: str, root: str) -> str:
    absolute = os.path.abspath(yaml_path)
    relative = os.path.relpath(absolute, os.path.abspath(root))
    if relative.startswith(".."):
        return os.path.basename(absolute)
    return relative.replace(os.sep, "/")


def _read(path: str) -> Optional[str]:
    try:
        with open(path, encoding="utf-8", newline="") as stream:
            return stream.read()
    except FileNotFoundError:
        return None


def check(outputs: Dict[str, str], root: str, out: Any = sys.stdout) -> bool:
    """Compare the outputs with the files under ``root``; report and return True if all match."""
    ok = True
    for relpath, content in outputs.items():
        current = _read(os.path.join(root, relpath))
        if current == content:
            continue
        ok = False
        if current is None:
            out.write(f"missing: {relpath}\n")
            continue
        out.write(f"out of date: {relpath} (differs from what the YAML produces)\n")
        diff = list(
            difflib.unified_diff(
                current.splitlines(),
                content.splitlines(),
                f"{relpath} (on disk)",
                f"{relpath} (generated)",
                lineterm="",
                n=1,
            )
        )
        for line in diff[:24]:
            out.write(f"    {line}\n")
        if len(diff) > 24:
            out.write(f"    ... ({len(diff) - 24} more diff lines)\n")
    if not ok:
        out.write("run `python3 scripts/gen_regmap.py` and commit the result\n")
    return ok


def write(outputs: Dict[str, str], root: str, out: Any = sys.stdout) -> List[str]:
    """Write the outputs that differ from the files under ``root``; return their paths."""
    written = []
    for relpath, content in outputs.items():
        path = os.path.join(root, relpath)
        if _read(path) == content:
            continue
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(content)
        written.append(relpath)
        out.write(f"wrote {relpath}\n")
    if not written:
        out.write(f"all {len(outputs)} generated files are up to date\n")
    return written


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Command-line entry point; returns the exit status."""
    here = os.path.dirname(os.path.abspath(__file__))
    parser = argparse.ArgumentParser(
        description="Generate the register-map files from rtl/regmap.yaml."
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="do not write: exit 1 if a generated file is missing or out of date",
    )
    parser.add_argument(
        "--root",
        default=os.path.dirname(here),
        help="repository root the output paths are relative to (default: the parent of scripts/)",
    )
    parser.add_argument(
        "--yaml", default=None, help="register map to read (default: <root>/rtl/regmap.yaml)"
    )
    args = parser.parse_args(argv)
    yaml_path = args.yaml or os.path.join(args.root, DEFAULT_YAML)
    try:
        regmap = parse(load_yaml(yaml_path), _source_name(yaml_path, args.root))
        outputs = generate(regmap)
    except RegmapError as exc:
        sys.stderr.write(f"gen_regmap.py: error: {exc}\n")
        return 2
    if args.check:
        if check(outputs, args.root):
            sys.stdout.write(f"all {len(outputs)} generated files are up to date\n")
            return 0
        return 1
    write(outputs, args.root)
    return 0


if __name__ == "__main__":
    sys.exit(main())
