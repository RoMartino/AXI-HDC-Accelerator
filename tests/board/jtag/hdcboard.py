#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Run board test suites over JTAG with one command.

    tests/board/jtag/hdcboard.py [--config configs/v9.json] [--set key=value] [--seeds N,M]
                                 [--scale X] SUITE [SUITE ...]

Suites: info, diag, regress, audit, iris, edge (any build), contract, bsc, stress (v2 driver),
all (every suite the driver of the configuration supports). Results go to a new directory
``tests/board/jtag/results/<UTC>-<config>/`` or ``--out`` (results.jsonl, summary.txt,
meta.json with git state and SHA-256 of bitstream, ps7_init, executor and configuration,
xsdb.log). The executor is rebuilt if needed.

Exit status:
  0  every record has the verdict the configuration expects (records without a defect id must
     pass; a record tagged with a defect must be bug-confirmed if the configuration lists that
     defect in ``defects``, bug-not-reproduced otherwise; ``expect`` lists exceptions);
  1  some record differs, or the run produced no record at all;
  2  bad command line, e.g. an unknown name in --only (checked before touching the board).
"""

from __future__ import annotations

import argparse
import hashlib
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
V2_SUITES = ["contract", "bsc", "stress"]          # need the v2 driver (DRIVERS in the module)
ALL = SUITES + V2_SUITES


def suites_for(driver: str):
    """The suites of 'all' for a driver: every suite whose DRIVERS (default: any) lists it."""
    out = []
    for name in ALL:
        mod = importlib.import_module("suites." + name)
        if driver in getattr(mod, "DRIVERS", (driver,)):
            out.append(name)
    return out


def parse_set(items):
    out = {}
    for item in items or []:
        key, _, val = item.partition("=")
        try:
            out[key] = json.loads(val)
        except ValueError:
            out[key] = val
    return out


def git_state() -> dict:
    """Revision, modified tracked files and untracked files of the repository."""
    def run(*a):
        return subprocess.check_output(["git", "-C", REPO] + list(a), universal_newlines=True)
    try:
        rev = run("rev-parse", "--short", "HEAD").strip()
        status = run("status", "--porcelain", "--untracked-files=all").splitlines()
    except (OSError, subprocess.CalledProcessError):
        return {"rev": "unknown", "dirty": True, "modified": [], "untracked": []}
    modified = [ln[3:] for ln in status if not ln.startswith("??")]
    untracked = [ln[3:] for ln in status if ln.startswith("??")]
    return {"rev": rev + ("-dirty" if modified or untracked else ""),
            "dirty": bool(modified or untracked), "modified": modified, "untracked": untracked}


def sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("suites", nargs="+", choices=ALL + ["all"])
    ap.add_argument("--config", default=os.path.join(HERE, "configs", "v9.json"))
    ap.add_argument("--set", action="append", metavar="KEY=VALUE",
                    help="override a configuration value, e.g. fclk0.divisor0=10")
    ap.add_argument("--seeds", default="20261203",
                    help="comma-separated seeds; every suite runs once per seed")
    ap.add_argument("--scale", type=float, default=1.0, help="multiply the case counts")
    ap.add_argument("--only", default="",
                    help="comma-separated test functions to run (e.g. N1_N3_search_after); "
                         "for debugging, not for a campaign")
    ap.add_argument("--out", help="results directory, must not exist "
                                  "(default: results/<UTC>-<name>)")
    args = ap.parse_args()

    cfg = Config(args.config, parse_set(args.set))
    seeds = [int(x, 0) for x in args.seeds.split(",") if x.strip()]
    available = suites_for(cfg.driver)
    suites = available if "all" in args.suites else args.suites
    wrong = [x for x in suites if x not in available]
    if wrong:
        print("suites %s need another driver than %s" % (wrong, cfg.driver), file=sys.stderr)
        return 2
    only = set(x for x in args.only.split(",") if x)
    if only:
        known = set(suites)
        for name in suites:
            mod = importlib.import_module("suites." + name)
            known.update(n for n, _ in getattr(mod, "TESTS", []))
            known.update(getattr(mod, "ONLY_NAMES", ()))
        unknown = sorted(only - known)
        if unknown:
            print("--only: unknown test(s) %s for suites %s (known: %s)"
                  % (unknown, suites, sorted(known)), file=sys.stderr)
            return 2
    partial = bool(only) or set(suites) != set(available) or args.scale < 1.0
    subprocess.check_call(["make", "-s", "-C", os.path.join(HERE, "executor")])
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    out = args.out or os.path.join(HERE, "results", "%s-%s" % (stamp, cfg.name))
    if os.path.exists(out):
        raise SystemExit("%s exists: every run needs a new results directory" % out)
    os.makedirs(out)

    git = git_state()
    if git["dirty"]:
        print("WARNING: the repository has changes not committed (%d modified, %d untracked): "
              "the run is recorded as %s" % (len(git["modified"]), len(git["untracked"]),
                                             git["rev"]), flush=True)
    board = Board(cfg, out)
    t0 = time.monotonic()
    board.open()
    meta = {"started_utc": stamp, "git": git, "seeds": seeds, "scale": args.scale,
            "partial": partial,
            "suites": suites, "overrides": parse_set(args.set), "config": cfg.summary(),
            "board": board.info,
            "sha256": {"bitstream": sha256(cfg.bitstream), "ps7_init": sha256(cfg.ps7_init),
                       "executor_elf": sha256(cfg.executor_elf), "config": sha256(cfg.path),
                       "config_merged": hashlib.sha256(json.dumps(
                           cfg.raw, sort_keys=True).encode()).hexdigest()}}
    print("board up: FCLK0 %.3f MHz, global timer %.3f MHz, bring-up %.1f s" % (
        board.fclk0_hz / 1e6, board.timer_hz / 1e6, board.info["bringup_s"]), flush=True)
    ctx = Context(board, cfg, out, seeds[0], args.scale)
    ctx.only = only
    meta["only"] = sorted(only)
    try:
        for seed in seeds:
            ctx.reseed(seed)
            for name in suites:
                print("== suite %s (seed %d)" % (name, seed), flush=True)
                ts = time.monotonic()
                mod = importlib.import_module("suites." + name)
                ctx.suite = name
                ctx.guarded(name, mod.run)
                print("   (%s: %.1f s)" % (name, time.monotonic() - ts), flush=True)
    finally:
        board.close()
        ctx.close()
    bad = [r for r in ctx.records if not r["as_expected"]]
    meta.update({"elapsed_s": round(time.monotonic() - t0, 1), "recoveries": board.recoveries,
                 "bringups": board.bringups, "hangs": ctx.hangs, "records": len(ctx.records),
                 "not_as_expected": len(bad), "empty_run": not ctx.records,
                 "exit_status": 0 if ctx.records and not bad else 1})
    with open(os.path.join(out, "meta.json"), "w") as fh:
        json.dump(meta, fh, indent=2)
    if not ctx.records:
        bad = [{"suite": "-", "test": "no records", "verdict": "none", "expected": ["records"]}]
    lines = ["PARTIAL RUN (suites %s, only %s, scale %s): not a campaign" % (
        ",".join(suites), ",".join(sorted(only)) or "-", args.scale)] if partial else []
    lines += ["%-8s %-6s %-19s %-3s %-36s %s" % (
        r["suite"], r["seed"], r["verdict"], "" if r["as_expected"] else "!!", r["test"],
        r["observed"]) for r in ctx.records]
    with open(os.path.join(out, "summary.txt"), "w") as fh:
        fh.write("\n".join(lines) + "\n")
    print("results: %s (%d records, %d not as expected, %d recoveries, %.0f s)%s" % (
        out, len(ctx.records), len(bad), board.recoveries, meta["elapsed_s"],
        " - PARTIAL RUN" if partial else ""))
    for r in bad:
        print("  NOT AS EXPECTED: %s/%s: %s (expected %s)" % (r["suite"], r["test"], r["verdict"],
                                                           "/".join(r["expected"])))
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
