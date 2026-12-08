# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Helpers of the offline tests: a configuration for an ideal build, a driver with a STATUS
register, and runs of one suite test on the fake board."""

from __future__ import annotations

import json
import os
import tempfile
from typing import Dict, List, Optional, Set

from conftest import JTAG
from fakeboard import FakeBoard

from hdcjtag.accel_v1 import V1
from hdcjtag.config import Config
from hdcjtag.suite import Context

STATUS_OFF = 0x4C     # a free offset of the v1 map; v2 will put STATUS in 0x4C-0x78
GREEN = {"pass", "bug-not-reproduced", "info"}


class V1Status(V1):
    """The v1 driver plus the status hooks a v2 driver will have."""

    def status_offset(self):
        return STATUS_OFF

    def decode_status_value(self, v: int) -> Dict[str, bool]:
        return {"busy": bool(v & 1), "done": bool(v & 2), "error": bool(v & 4),
                "overflow": bool(v & 8), "rejected": bool(v & 16)}


def ideal_config(tmp: str, layout: str = "v2") -> Config:
    """configs/v9.json for a build without defects (an ideal v2 on the v1 register map)."""
    with open(os.path.join(JTAG, "configs", "v9.json")) as fh:
        raw = json.load(fh)
    for f in ("bit", "tcl"):
        open(os.path.join(tmp, "dummy." + f), "w").close()
    raw.update({"name": "offline-ideal", "xsa": None, "xilinx_vitis": tmp,
                "bitstream": os.path.join(tmp, "dummy.bit"),
                "ps7_init": os.path.join(tmp, "dummy.tcl"),
                "defects": [], "risk_regions": [], "expect": {}})
    raw["accel"]["layout"] = layout
    path = os.path.join(tmp, "ideal.json")
    with open(path, "w") as fh:
        json.dump(raw, fh)
    return Config(path)


def run_test(cfg: Config, suite, name: str, fn, mode: str = "ref",
             mutate: Optional[Set[int]] = None, seed: int = 7, scale: float = 0.2):
    """Run one test function of ``suite`` on a fresh fake board; return (records, board)."""
    board = FakeBoard(cfg, mode=mode, mutate=mutate, status_offset=STATUS_OFF)
    out = tempfile.mkdtemp(prefix="offline-")
    ctx = Context(board, cfg, out, seed, scale)
    ctx.tags = getattr(suite, "TAGS", {})
    ctx.driver_cls = V1Status
    ctx.suite = suite.__name__.split(".")[-1]
    ctx.guarded(name, fn)
    ctx.close()
    return ctx.records, board


def verdicts(records: List[Dict]) -> Dict[str, List[str]]:
    out = {}  # type: Dict[str, List[str]]
    for r in records:
        out.setdefault(r["test"], []).append(r["verdict"])
    return out


# -- v2 ---------------------------------------------------------------------------------------
def v2_config(tmp: str, simd: int = 16) -> Config:
    """configs/v2[-simdN].json with dummy hardware files (an ideal v2 build of that SIMD)."""
    from hdcjtag.config import load_raw
    name = "v2.json" if simd == 16 else "v2-simd%d.json" % simd
    raw = load_raw(os.path.join(JTAG, "configs", name))
    for f in ("bit", "tcl"):
        open(os.path.join(tmp, "dummy." + f), "w").close()
    raw.update({"name": "offline-" + raw["name"], "xsa": None, "xilinx_vitis": tmp,
                "bitstream": os.path.join(tmp, "dummy.bit"),
                "ps7_init": os.path.join(tmp, "dummy.tcl")})
    path = os.path.join(tmp, "v2-simd%d.json" % simd)
    with open(path, "w") as fh:
        json.dump(raw, fh)
    return Config(path)


def run_v2(cfg: Config, suite, name: str, fn, mode: str = "ref",
           mutate: Optional[Set[int]] = None, seed: int = 7, scale: float = 0.2):
    """Run one test function of ``suite`` on a fresh fake v2 board with the v2 driver."""
    from fakeboard import FakeBoardV2
    board = FakeBoardV2(cfg, mode=mode, mutate=mutate)
    out = tempfile.mkdtemp(prefix="offline-v2-")
    ctx = Context(board, cfg, out, seed, scale)
    ctx.tags = getattr(suite, "TAGS", {})
    ctx.suite = suite.__name__.split(".")[-1]
    ctx.guarded(name, fn)
    ctx.close()
    return ctx.records, board
