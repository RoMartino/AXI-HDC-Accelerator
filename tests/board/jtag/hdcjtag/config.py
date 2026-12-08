# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Board configuration: bitstream, ps7_init, FCLK0, address and register map.

A configuration is a JSON file (``configs/*.json``). Numbers may be written as
hexadecimal strings. ``extends`` names another configuration (relative path) whose keys this
one overrides, dictionaries merged key by key (``v2-simd4.json`` extends ``v2.json``). Paths are relative to the repository root unless
absolute. ``xsa`` is unpacked into ``tests/board/jtag/build/<name>/xsa`` and
supplies the bitstream and ``ps7_init.tcl`` unless ``bitstream`` /
``ps7_init`` are given explicitly.
"""

from __future__ import annotations

import json
import os
import zipfile
from typing import Any, Dict, Optional

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # tests/board/jtag
REPO = os.path.abspath(os.path.join(HERE, "..", "..", ".."))


def _num(v: Any) -> Any:
    if isinstance(v, str) and v.lower().startswith("0x"):
        return int(v, 16)
    if isinstance(v, dict):
        return {k: _num(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_num(x) for x in v]
    return v


def _path(p: Optional[str]) -> Optional[str]:
    if not p:
        return None
    p = os.path.expanduser(p)
    return p if os.path.isabs(p) else os.path.join(REPO, p)


def _vitis_from_env_files() -> Optional[str]:
    val = os.environ.get("XILINX_VITIS")
    for f in ("scripts/board/board.env", "scripts/board/board.env.local"):
        path = os.path.join(REPO, f)
        if not os.path.exists(path):
            continue
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line.startswith("XILINX_VITIS="):
                    v = line.split("=", 1)[1].strip().strip('"')
                    if v and "$" not in v:
                        val = v
    return val


def _merge(base: Dict[str, Any], over: Dict[str, Any]) -> Dict[str, Any]:
    """``base`` updated with ``over``: dictionaries merge key by key, other values replace."""
    out = dict(base)
    for key, value in over.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


def load_raw(path: str, depth: int = 0) -> Dict[str, Any]:
    """The JSON of a configuration, with ``extends`` (a configuration file, relative to this
    one) resolved: the base first, then this file's keys on top (dictionaries merged)."""
    with open(path, encoding="utf-8") as fh:
        raw = json.load(fh)
    base = raw.pop("extends", None)
    if base is None:
        return raw
    if depth > 4:
        raise SystemExit("%s: 'extends' nested too deep" % path)
    if not os.path.isabs(base):
        base = os.path.join(os.path.dirname(os.path.abspath(path)), base)
    return _merge(load_raw(base, depth + 1), raw)


class Config:
    def __init__(self, path: str, overrides: Optional[Dict[str, Any]] = None) -> None:
        raw = load_raw(path)
        for key, value in (overrides or {}).items():
            node = raw
            parts = key.split(".")
            for p in parts[:-1]:
                node = node.setdefault(p, {})
            node[parts[-1]] = value
        self.path = path
        self.raw = raw
        c = _num(raw)
        self.c = c
        self.name = c["name"]
        self.build_dir = os.path.join(HERE, "build", self.name)
        os.makedirs(self.build_dir, exist_ok=True)
        vitis = _path(c.get("xilinx_vitis")) or _vitis_from_env_files()
        if not vitis:
            raise SystemExit("XILINX_VITIS is not set (environment, scripts/board/board.env.local "
                             "or 'xilinx_vitis' in the configuration)")
        self.vitis = vitis
        self.xsdb = os.path.join(vitis, "bin", "xsdb")
        self.bitstream, self.ps7_init = self._hw_files()
        self.jtag = c.get("jtag", {})
        self.fclk0 = c.get("fclk0", {})
        self.ps_clk_hz = float(c.get("ps_clk_hz", 33333333))
        self.mem = c["memory"]
        self.accel = c["accel"]
        self.dma = c["dma"]
        self.gpio = c["gpio"]
        self.timeouts = c.get("timeouts", {})
        self.executor_elf = os.path.join(HERE, "executor", "build", "executor.elf")
        # extension points: driver module, protocol of use, counter layout, expected defects
        self.driver = c.get("driver", "accel_v1")
        self.protocol = c.get("protocol", {"name": "v1_safe"})
        self.layout = self.accel.get("layout", "v2")
        if self.layout not in ("v1", "v2"):
            raise SystemExit("accel.layout must be v1 or v2, got %r" % self.layout)
        self.defects = set(c.get("defects", []))
        self.risk_regions = [r for r in c.get("risk_regions", []) if r["defect"] in self.defects]
        # per-test exceptions to the rule below, each with its reason in the JSON
        self.expect = {k: set(v) for k, v in c.get("expect", {}).items() if k != "comment"}

    def _hw_files(self):
        bit = _path(self.c.get("bitstream"))
        ps7 = _path(self.c.get("ps7_init"))
        xsa = _path(self.c.get("xsa"))
        if (bit is None or ps7 is None) and xsa:
            out = os.path.join(self.build_dir, "xsa")
            stamp = os.path.join(out, ".source")
            want = "%s %d" % (xsa, os.path.getmtime(xsa))
            if not (os.path.exists(stamp) and open(stamp).read() == want):
                os.makedirs(out, exist_ok=True)
                with zipfile.ZipFile(xsa) as z:
                    for member in z.namelist():
                        if member.endswith((".bit", "ps7_init.tcl", ".hwh")) and "/" not in member:
                            z.extract(member, out)
                with open(stamp, "w") as fh:
                    fh.write(want)
            if bit is None:
                bits = [f for f in os.listdir(out) if f.endswith(".bit")]
                if len(bits) != 1:
                    raise SystemExit("expected one .bit in %s, found %s" % (xsa, bits))
                bit = os.path.join(out, bits[0])
            if ps7 is None:
                ps7 = os.path.join(out, "ps7_init.tcl")
        if not bit or not os.path.exists(bit):
            raise SystemExit("bitstream not found: %s" % bit)
        if not ps7 or not os.path.exists(ps7):
            raise SystemExit("ps7_init.tcl not found: %s" % ps7)
        return bit, ps7

    def reg(self, name: str) -> int:
        return self.accel["base"] + self.accel["regs"][name]

    def op(self, name: str) -> int:
        return self.accel["opcodes"][name]

    @property
    def generics(self) -> Dict[str, int]:
        return self.accel["generics"]

    def expected_verdicts(self, defect: Optional[str], test: Optional[str] = None):
        """Verdicts that count as success for a record tagged with ``defect``.

        A record without a defect id must pass. A defect listed in ``defects`` (present on
        this build) must be confirmed; any other defect must not be reproduced. So the same
        test that passes on V9 as ``bug-confirmed`` makes a run fail on a build that lists no
        defects (v2). ``expect`` in the configuration overrides the rule for single tests."""
        if test is not None and test in self.expect:
            return set(self.expect[test])
        if defect is None:
            return {"pass", "info"}
        return {"bug-confirmed"} if defect in self.defects else {"bug-not-reproduced"}

    def summary(self) -> Dict[str, Any]:
        return {"name": self.name, "config": os.path.relpath(self.path, REPO),
                "bitstream": self.bitstream, "ps7_init": self.ps7_init,
                "fclk0": self.fclk0, "generics": self.generics, "layout": self.layout,
                "driver": self.driver, "protocol": self.protocol,
                "defects": sorted(self.defects), "risk_regions": self.risk_regions}
