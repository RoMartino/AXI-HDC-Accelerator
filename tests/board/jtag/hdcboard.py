#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Run board test suites over JTAG with one command.

    tests/board/jtag/hdcboard.py [--config configs/v9.json] [--set key=value] [--seed N]
                                 [--scale X] SUITE [SUITE ...]

Suites: info, diag, regress, audit, iris, edge, all. Results go to
``tests/board/jtag/results/<UTC>-<config>/`` (results.jsonl, summary.txt, meta.json,
xsdb.log). The executor is rebuilt if needed. Exit status: 0 if every record is pass /
bug-confirmed / bug-not-reproduced, 1 otherwise.
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "..", "..", "python"))

from hdcjtag.board import Board  # noqa: E402
from hdcjtag.config import REPO, Config  # noqa: E402
from hdcjtag.suite import Context  # noqa: E402

SUITES = ["info", "diag", "regress", "audit", "iris", "edge"]


def parse_set(items):
    out = {}
    for item in items or []:
        key, _, val = item.partition("=")
        try:
            out[key] = json.loads(val)
        except ValueError:
            out[key] = val
    return out


def git_rev() -> str:
    try:
        rev = subprocess.check_output(["git", "-C", REPO, "rev-parse", "--short", "HEAD"],
                                      universal_newlines=True).strip()
        dirty = subprocess.call(["git", "-C", REPO, "diff", "--quiet", "HEAD"]) != 0
        return rev + ("-dirty" if dirty else "")
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("suites", nargs="+", choices=SUITES + ["all"])
    ap.add_argument("--config", default=os.path.join(HERE, "configs", "v9.json"))
    ap.add_argument("--set", action="append", metavar="KEY=VALUE",
                    help="override a configuration value, e.g. fclk0.divisor0=10")
    ap.add_argument("--seed", type=int, default=20261203)
    ap.add_argument("--scale", type=float, default=1.0, help="multiply the case counts")
    ap.add_argument("--out", help="results directory (default: results/<UTC>-<name>)")
    args = ap.parse_args()

    cfg = Config(args.config, parse_set(args.set))
    subprocess.check_call(["make", "-s", "-C", os.path.join(HERE, "executor")])
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    out = args.out or os.path.join(HERE, "results", "%s-%s" % (stamp, cfg.name))
    os.makedirs(out, exist_ok=True)
    suites = SUITES if "all" in args.suites else args.suites

    board = Board(cfg, out)
    t0 = time.monotonic()
    board.open()
    meta = {"started_utc": stamp, "git": git_rev(), "seed": args.seed, "scale": args.scale,
            "suites": suites, "config": cfg.summary(), "board": board.info}
    print("board up: FCLK0 %.3f MHz, global timer %.3f MHz, bring-up %.1f s" % (
        board.fclk0_hz / 1e6, board.timer_hz / 1e6, board.info["bringup_s"]), flush=True)
    ctx = Context(board, cfg, out, args.seed, args.scale)
    try:
        for name in suites:
            print("== suite %s" % name, flush=True)
            ts = time.monotonic()
            mod = importlib.import_module("suites." + name)
            ctx.suite = name
            ctx.guarded(name, mod.run)
            print("   (%s: %.1f s)" % (name, time.monotonic() - ts), flush=True)
    finally:
        board.close()
        ctx.close()
    meta.update({"elapsed_s": round(time.monotonic() - t0, 1), "recoveries": board.recoveries,
                 "bringups": board.bringups, "hangs": ctx.hangs})
    with open(os.path.join(out, "meta.json"), "w") as fh:
        json.dump(meta, fh, indent=2)
    good = {"pass", "bug-confirmed", "bug-not-reproduced"}
    lines = ["%-8s %-10s %-36s %s" % (r["suite"], r["verdict"], r["test"], r["observed"])
             for r in ctx.records]
    with open(os.path.join(out, "summary.txt"), "w") as fh:
        fh.write("\n".join(lines) + "\n")
    bad = [r for r in ctx.records if r["verdict"] not in good]
    print("results: %s (%d records, %d not pass/confirmed, %d recoveries, %.0f s)" % (
        out, len(ctx.records), len(bad), board.recoveries, meta["elapsed_s"]))
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
