# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Test context shared by the suites: board, configuration, random source, results file.

A test records one JSON line per verdict::

    {"suite", "test", "hypothesis", "verdict", "observed", "details", "t"}

Verdicts: ``pass`` / ``fail`` (the behaviour the suite expects of correct hardware) and, for
reproductions of known defects, ``bug-confirmed`` / ``bug-not-reproduced``. ``inconclusive``
when a precondition (verified inputs, healthy transfers) did not hold, ``hang`` when the board
had to be recovered.
"""

from __future__ import annotations

import json
import os
import time
import traceback
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np

from . import program as P
from .accel_v1 import V1
from .board import Board, BoardHang
from .config import Config


def jsonable(x: Any) -> Any:
    if isinstance(x, dict):
        return {str(k): jsonable(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [jsonable(v) for v in x]
    if isinstance(x, np.ndarray):
        return [jsonable(v) for v in x.tolist()]
    if isinstance(x, (np.integer,)):
        return int(x)
    if isinstance(x, (np.floating,)):
        return float(x)
    if isinstance(x, (np.bool_,)):
        return bool(x)
    return x


class Context:
    def __init__(self, board: Board, cfg: Config, out_dir: str, seed: int, scale: float) -> None:
        self.board = board
        self.cfg = cfg
        self.out_dir = out_dir
        self.seed = seed
        self.scale = scale
        self.rng = np.random.default_rng(seed)
        self.records = []  # type: List[Dict]
        self._fh = open(os.path.join(out_dir, "results.jsonl"), "a", encoding="utf-8")
        self.suite = ""
        self.hangs = 0

    # -- programs ------------------------------------------------------------------------
    def new(self) -> Tuple[P.Program, V1]:
        prog = P.Program()
        return prog, V1(self.cfg, prog)

    def run(self, prog: P.Program, timeout_s: Optional[float] = None) -> Optional[P.RunResult]:
        """Run ``prog``; on a hang the board is recovered and None is returned."""
        try:
            r = self.board.run(prog, timeout_s=timeout_s)
        except BoardHang as exc:
            self.hangs += 1
            self.last_hang = {"error": str(exc), **exc.info}
            return None
        return r

    def n(self, base: int) -> int:
        """Scaled case count (``--scale``)."""
        return max(1, int(round(base * self.scale)))

    # -- results -------------------------------------------------------------------------
    def record(self, test: str, verdict: str, observed: str, hypothesis: str = "",
               details: Optional[Dict] = None) -> Dict:
        rec = {"suite": self.suite, "test": test, "hypothesis": hypothesis, "verdict": verdict,
               "observed": observed, "details": jsonable(details or {}),
               "t": time.strftime("%Y-%m-%dT%H:%M:%S")}
        self.records.append(rec)
        self._fh.write(json.dumps(rec) + "\n")
        self._fh.flush()
        mark = {"pass": "ok  ", "bug-not-reproduced": "ok  ", "fail": "FAIL", "hang": "HANG",
                "bug-confirmed": "BUG ", "inconclusive": "??  "}.get(verdict, verdict)
        print("  [%s] %-34s %s" % (mark, test, observed[:150]), flush=True)
        return rec

    def guarded(self, name: str, fn: Callable[["Context"], None]) -> None:
        """Run one test function; an exception becomes an ``inconclusive`` record."""
        try:
            fn(self)
        except Exception as exc:  # noqa: BLE001 - a broken test must not stop the campaign
            self.record(name, "inconclusive", "test raised %s: %s" % (type(exc).__name__, exc),
                        details={"traceback": traceback.format_exc()})

    def close(self) -> None:
        self._fh.close()


def words_diff(got: np.ndarray, exp: np.ndarray) -> Dict:
    """Short description of the difference between two word arrays."""
    bad = np.flatnonzero(got != exp)
    if bad.size == 0:
        return {"mismatched_words": 0}
    i = int(bad[0])
    return {"mismatched_words": int(bad.size), "first_bad_word": i,
            "got": "0x%08x" % int(got[i]), "exp": "0x%08x" % int(exp[i])}
