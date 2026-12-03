# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Test context shared by the suites: board, configuration, random source, results file.

A test records one JSON line per verdict::

    {"suite", "test", "hypothesis", "verdict", "observed", "details", "t"}

Verdicts: ``pass`` / ``fail`` (the behaviour the suite expects of correct hardware), ``info``
(a measurement, no judgement) and, for reproductions of defects, ``bug-confirmed`` (the
predicted signature was observed) / ``bug-not-reproduced`` (the provoking sequence gave the
correct result). ``inconclusive`` when a precondition did not hold, ``hang`` when the board had
to be recovered.

A record may carry a ``defect`` id. The configuration lists the defects present on the build;
:meth:`Config.expected_verdicts` turns that into the verdicts that count as success, and every
record stores ``expected`` and ``as_expected``. The run fails if any record is not as expected:
a ``bug-confirmed`` on a build that lists no defects is a failure.
"""

from __future__ import annotations

import json
import os
import time
import traceback
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np

import importlib

from . import program as P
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
        self.last_hang = {}  # type: Dict
        self.driver_cls = importlib.import_module("hdcjtag." + cfg.driver).Driver
        self.tags = {}  # type: Dict[str, str]   # test name -> defect id, set by each suite
        self.only = set()  # type: set           # --only: test functions to run (empty: all)

    def reseed(self, seed: int) -> None:
        self.seed = seed
        self.rng = np.random.default_rng(seed)

    # -- programs ------------------------------------------------------------------------
    def new(self):
        """A new program and the driver (configuration ``driver``) that writes into it."""
        prog = P.Program()
        return prog, self.driver_cls(self.cfg, prog)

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
               details: Optional[Dict] = None, defect: Optional[str] = None,
               expected: Optional[set] = None) -> Dict:
        if defect is None:
            defect = self.tags.get(test)
        exp = (set(expected) if expected is not None
               else self.cfg.expected_verdicts(defect, test))
        ok = verdict in exp
        rec = {"suite": self.suite, "test": test, "seed": self.seed, "defect": defect,
               "hypothesis": hypothesis, "verdict": verdict, "expected": sorted(exp),
               "as_expected": ok, "observed": observed, "details": jsonable(details or {}),
               "t": time.strftime("%Y-%m-%dT%H:%M:%S")}
        self.records.append(rec)
        self._fh.write(json.dumps(rec) + "\n")
        self._fh.flush()
        mark = {"pass": "ok", "bug-not-reproduced": "no-bug", "fail": "FAIL", "hang": "HANG",
                "bug-confirmed": "BUG", "inconclusive": "??", "info": "info"}.get(verdict, verdict)
        print("  [%-6s %s] %-34s %s" % (mark, "  " if ok else "!!", test, observed[:140]),
              flush=True)
        return rec

    def guarded(self, name: str, fn: Callable[["Context"], None]) -> None:
        """Run one test function; an exception becomes an ``inconclusive`` record."""
        if self.only and name != self.suite and name not in self.only:
            return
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
