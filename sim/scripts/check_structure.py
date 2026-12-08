#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Structural checks of rtl/ (P4.2.10): what the v2 rework removed stays removed.

* every file of rtl/sources.f starts with the SPDX line and declares one entity, or one
  package, with the name of the file;
* the code (comments excluded) has no v1 compatibility port (``v1_*``), nothing of the v1
  halt/recover path (``halt``, ``recover``, ``saved_wdata``), no ``busy_lat``, no v1 exception
  constant (``*_EXCEPT_CODE``), no unused core state (``HDC_HALT_HART``) and no magic 8192.

Usage: ``python3 sim/scripts/check_structure.py [<repo>]``; exit status 1 on any finding.
"""

import re
import sys
from pathlib import Path

FORBIDDEN = [
    (re.compile(r"\bv1_\w+", re.I), "v1 compatibility identifier"),
    (re.compile(r"\b(halt\w*|recover\w*|saved_wdata)\b", re.I), "v1 halt/recover path"),
    (re.compile(r"\bbusy_lat\w*\b", re.I), "busy of the previous cycle (v1 guard)"),
    (re.compile(r"\w+_EXCEPT_CODE\b", re.I), "v1 exception constant"),
    (re.compile(r"\bHDC_HALT_HART\b", re.I), "unused core state"),
    (re.compile(r"\b8192\b"), "magic number 8192"),
]


def code_lines(text: str):
    for number, line in enumerate(text.splitlines(), 1):
        yield number, line.split("--", 1)[0]


def main() -> int:
    repo = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).resolve().parents[2])
    rtl = repo / "rtl"
    files = [rtl / line.strip() for line in (rtl / "sources.f").read_text().splitlines()
             if line.strip() and not line.startswith("#")]
    findings = []
    for path in files:
        text = path.read_text()
        name = path.stem
        if not text.startswith("-- SPDX-License-Identifier:"):
            findings.append(f"{path.relative_to(repo)}: no SPDX header")
        units = re.findall(r"^\s*(entity|package)\s+(\w+)\s+is", text, re.I | re.M)
        if len(units) != 1 or units[0][1].lower() != name.lower():
            findings.append(f"{path.relative_to(repo)}: declares {units}, expected one unit "
                            f"named {name}")
        for number, line in code_lines(text):
            for pattern, what in FORBIDDEN:
                match = pattern.search(line)
                if match:
                    findings.append(f"{path.relative_to(repo)}:{number}: {what}: "
                                    f"{match.group(0)}")
    for finding in findings:
        print(finding)
    if findings:
        print(f"structure: FAIL ({len(findings)} findings)")
        return 1
    print(f"structure: {len(files)} files, one unit each named as the file, no v1 leftovers")
    return 0


if __name__ == "__main__":
    sys.exit(main())
