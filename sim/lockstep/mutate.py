#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Mutation test of the P3 verification: every mutant of rtl/ must be caught.

Each mutation changes one place of rtl/ (a comparison, a priority, a reset value...). For
each one the script copies the sources (rtl/, hdl/, sim/, python/) into
``build/mutants/<name>/``, applies the change and runs the kill suite, in order, until a step
fails:

1. the lockstep fuzzer, SIMD 4/CB 4, seed 1, 2000 actions;
2. the bug reproductions on the lockstep harness, SIMD 4/CB 4;
3. the unit tests of the functional units of rtl/ (``RTL=v2``);
4. the lockstep fuzzer, SIMD 16/CB 16, seed 1, 2000 actions;
5. the characterisation on the lockstep harness, SIMD 4/CB 4.

A mutant is "killed" only with evidence: a lockstep mismatch or a failed test. A step that fails
for another reason (a mutant that does not compile, a tool error) is reported as such and
counts as not killed. "Survived": every step passes. The script exits with 1 if a mutant is not
killed or if a mutation no longer applies (its anchor text is not found exactly once: update
the table after a change of rtl/). One mutant runs at a time; GHDL 4 must be first in PATH
(``source ~/opt/hdl-tools.env``).

Usage::

    sim/lockstep/mutate.py                 # every mutation
    sim/lockstep/mutate.py M1 M4           # some of them
    sim/lockstep/mutate.py --list
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Tuple

REPO = Path(__file__).resolve().parents[2]

# name: (file, text, replacement, what the mutation means)
MUTATIONS: Dict[str, Tuple[str, str, str, str]] = {
    "M1": ("rtl/fu/hdc_fu_search.vhd", "if best_dist > to_integer(", "if best_dist >= to_integer(",
           "SEARCH tie: the last class at the minimum wins instead of the first"),
    "M2": ("rtl/core/hdc_sequencer.vhd", "if halt = '0' and halt_lat = '1' then", "if false then",
           "after a halt, the data saved at the halt are not written"),
    "M3": ("rtl/core/hdc_sequencer.vhd", "elsif unsigned(HVSIZE_WRITE) <= SIMD_RD_BYTES then",
           "elsif unsigned(HVSIZE_WRITE) < SIMD_RD_BYTES then",
           "recover state cleared one row later"),
    "M4": ("rtl/core/hdc_issue.vhd",
           "      if instr_i(HVBUNDLE_bit_position) = '1' then\n        bundle_en_n <= '1';\n"
           "      elsif instr_i(HVBIND_bit_position) = '1' then\n        bind_en_n <= '1';",
           "      if instr_i(HVBIND_bit_position) = '1' then\n        bind_en_n <= '1';\n"
           "      elsif instr_i(HVBUNDLE_bit_position) = '1' then\n        bundle_en_n <= '1';",
           "BIND armed before BUNDLE for a multi-bit opcode"),
    "M5": ("rtl/core/hdc_core.vhd", "            count(k) <= (others => '0');\n          elsif",
           "            count(k) <= to_unsigned(1, 32);\n          elsif",
           "performance counter starts from 1"),
    "M7": ("rtl/axi/hdc_axil_regs.vhd", "if s_axi_wstrb_i(b) = '1' then", "if true then",
           "AXI write strobes ignored"),
    "M8": ("rtl/core/hdc_issue.vhd",
           "elsif (unsigned(rs1_i(31 downto ADDR_WIDTH)) > SPM_NUM - 1) or",
           "elsif (unsigned(rs1_i(ADDR_WIDTH+7 downto ADDR_WIDTH)) > SPM_NUM - 1) or",
           "bank check of RS1 looks only at 8 address bits"),
    "M9": ("rtl/fu/hdc_fu_sim.vhd",
           "        lanes <= (others => '0');          -- any pause clears the sums (AS3)",
           "        null;", "SIM lane sums not cleared in a pause (AS3 fixed)"),
    "M12": ("rtl/axi/hdc_axil_regs.vhd", "if axi_arready = '0' and s_axi_arvalid_i = '1' then",
            "if axi_arready = '0' and s_axi_arvalid_i = '1' and axi_rvalid = '0' then",
            "ARREADY waits for RVALID (A.8 fixed)"),
    "M13": ("rtl/fu/hdc_fu_search.vhd", "      wb_b  <= wb_a and v1_rd_done_i;",
            "      wb_b  <= wb_a;", "SEARCH write strobe without the last-row tag"),
    "M14": ("rtl/core/hdc_sequencer.vhd", "= COUNTER_BITS - 1 - SPM_READ_LATENCY then",
            "= COUNTER_BITS - 2 - SPM_READ_LATENCY then", "bundle RS2 step one phase early"),
    "M15": ("rtl/fu/hdc_fu_search.vhd", "v1_class_step_o <= valid_i and v1_last_s2_i;",
            "v1_class_step_o <= valid_i and v1_rd_done_i;", "SEARCH class step one stage late"),
    "M16": ("rtl/fu/hdc_fu_search.vhd", "(valid_i = '1' or v1_replay_i = '1') then",
            "(valid_i = '1') then", "SEARCH compare ignores the replay after a halt"),
    "M17": ("rtl/fu/hdc_fu_search.vhd", "en_r2 = '1' and (valid_i", "en_r = '1' and (valid_i",
            "SEARCH compare enabled one cycle earlier (en_r instead of en_r2)"),
}

EQUIVALENT: Dict[str, str] = {}
"""Mutations proven to change nothing observable (none at present), with the argument."""

SUITE: List[Tuple[str, List[str]]] = [
    ("fuzz s4 cb4", ["fuzz", "SIMD=4", "CB=4", "SEED=1", "FUZZ_ACTIONS=2000"]),
    ("bugs lockstep s4 cb4", ["bugs", "RTL=lockstep", "SIMD=4", "CB=4"]),
    ("unit rtl/", ["unit", "RTL=v2", "SIMD=4", "CB=4"]),
    ("fuzz s16 cb16", ["fuzz", "SIMD=16", "CB=16", "SEED=1", "FUZZ_ACTIONS=2000"]),
    ("char lockstep s4 cb4", ["char", "RTL=lockstep", "SIMD=4", "CB=4", "CASES=40"]),
]


def prepare(name: str, out: Path) -> Path:
    path, text, new, _ = MUTATIONS[name]
    dst = out / name
    if dst.exists():
        shutil.rmtree(dst)
    for sub in ("rtl", "hdl", "sim", "python"):
        shutil.copytree(REPO / sub, dst / sub,
                        ignore=shutil.ignore_patterns("build", "__pycache__", "*.pyc"))
    target = dst / path
    src = target.read_text()
    if src.count(text) != 1:
        raise SystemExit(f"{name}: the anchor occurs {src.count(text)} times in {path}; "
                         f"update MUTATIONS")
    target.write_text(src.replace(text, new))
    return dst


def check_tools() -> None:
    """The simulations need GHDL 4 (source ~/opt/hdl-tools.env); GHDL 0.37 cannot compile."""
    try:
        version = subprocess.run(["ghdl", "--version"], capture_output=True, text=True).stdout
    except OSError:
        version = ""
    if not version.startswith("GHDL 4"):
        raise SystemExit("mutate.py: GHDL 4 is not first in PATH; run "
                         "'source ~/opt/hdl-tools.env' first (found: "
                         f"{version.splitlines()[0] if version else 'no ghdl'})")


def evidence(dst: Path, make_log: str) -> str:
    """What made a step fail: a lockstep mismatch or a failed test; '' if neither is found."""
    for logfile in sorted((dst / "build" / "logs").glob("*.log")):
        for line in logfile.read_text(errors="replace").splitlines():
            if "LOCKSTEP MISMATCH" in line:
                return "mismatch: " + line.split("LOCKSTEP MISMATCH:")[1].strip()
    fails = [ln.strip() for ln in make_log.splitlines()
             if ln.startswith("FAIL ") or ln.strip().startswith("failed:")]
    return "; ".join(fails[:2])


def run(name: str, out: Path) -> dict:
    dst = prepare(name, out)
    env = dict(os.environ)
    for step, args in SUITE:
        log = dst / f"{step.replace(' ', '_').replace('/', '')}.log"
        cmd = ["make", "-C", str(dst / "sim"), "--no-print-directory", *args,
               f"BUILD={dst}/build"]
        with open(log, "w") as fh:
            rc = subprocess.call(cmd, stdout=fh, stderr=subprocess.STDOUT, env=env)
        text = log.read_text(errors="replace")
        if "analyse] Err" in text:
            return {"name": name, "result": "does not compile", "step": step}
        if rc != 0:
            detail = evidence(dst, text)
            if not detail:   # a failure without a mismatch or a failed test: not a kill
                return {"name": name, "result": "tool error", "step": step}
            return {"name": name, "result": "killed", "step": step, "detail": detail}
    return {"name": name, "result": "survived", "step": None}


def main(argv: List[str]) -> int:
    if "--list" in argv:
        for k, (f, _, _, what) in MUTATIONS.items():
            print(f"{k:4s} {f:32s} {what}")
        return 0
    names = [a for a in argv if not a.startswith("-")] or list(MUTATIONS)
    check_tools()
    out = REPO / "build" / "mutants"
    out.mkdir(parents=True, exist_ok=True)
    results = []
    for name in names:
        r = run(name, out)
        results.append(r)
        print(f"{name:4s} {r['result']:16s} {r.get('step') or '':22s} {r.get('detail', '')}",
              flush=True)
        if r["result"] == "killed":
            shutil.rmtree(out / name / "build", ignore_errors=True)   # keep the logs only
    (out / "summary.json").write_text(json.dumps(results, indent=1))
    bad = [r["name"] for r in results
           if r["result"] != "killed" and r["name"] not in EQUIVALENT]
    print(f"mutants: {len(results)}, killed {sum(r['result'] == 'killed' for r in results)}, "
          f"not killed {len(bad)}{': ' + ', '.join(bad) if bad else ''}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
