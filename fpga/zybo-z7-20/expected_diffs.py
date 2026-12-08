# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Expected-difference lists of a build against the V9 export (expected/*.txt).

One entry per line, '#' starts a comment.  Tolerated differences:
  cell  <glob>     IP cell whose presence or VLNV may differ
  param <glob>     IP parameter CELL.PARAM (compare_hwh.py)
  port  <glob>     connectivity edge with an endpoint CELL.PORT matching the glob
  bus   <glob>     bus interface CELL.BUSIF
  addr  <glob>     address map entry
  pcw   <glob>     PS7 parameter PCW_NAME (check_ps7.py)
  ps7init <text>   a code line of the ps7_init files (comments are not compared)
                   that contains <text> on both sides, e.g. the register
                   0XF8000170 or the define FPGA0_FREQ (check_ps7.py)
  utilization skip the ±5 % resource comparison does not apply
Required changes (the check fails when the design does not have them):
  cell|param|pcw <glob> = <value>   every match exists in the design with <value>
  edge <glob> <glob>                the design has this connection
  cut  <glob> <glob>                the V9 connection is gone from the design
${KEY} is replaced by the value of KEY in the build configuration
(OUT/config.txt); STREAM_BITS and STREAM_BYTES are derived from SIMD.
"""
import fnmatch
import re

SECTIONS = ("cell", "param", "port", "bus", "addr", "pcw", "ps7init")
VALUED = ("cell", "param", "pcw")
EDGES = ("edge", "cut")
VARIABLE = re.compile(r"\$\{([A-Za-z0-9_]+)\}")


class InputError(Exception):
    """An input file cannot be read or has an unexpected content."""


def read_lines(path, what):
    try:
        with open(path, encoding="utf-8") as f:
            return f.readlines()
    except IOError as exc:
        raise InputError("%s %s: %s" % (what, path, exc))


def read_config(path):
    """Variables of the build configuration file OUT/config.txt (KEY=VALUE)."""
    variables = {}
    for line in read_lines(path, "configuration file"):
        key, sep, value = line.rstrip("\n").partition("=")
        if sep:
            variables[key] = value
    if "SIMD" in variables:
        try:
            simd = int(variables["SIMD"])
        except ValueError:
            raise InputError("%s: SIMD is not a number" % path)
        variables["STREAM_BITS"] = str(32 * simd)
        variables["STREAM_BYTES"] = str(4 * simd)
    return variables


def read_expected(paths, variables=None):
    variables = variables or {}
    exp = dict((s, []) for s in SECTIONS + EDGES)
    exp["require"] = dict((s, []) for s in VALUED)
    exp["skip_utilization"] = False
    exp["files"] = list(paths)
    for path in paths:
        for n, line in enumerate(read_lines(path, "expected-differences file"), 1):
            where = "%s:%d" % (path, n)

            def substitute(match):
                if match.group(1) not in variables:
                    raise InputError("%s: unknown variable %s (missing --config?)"
                                     % (where, match.group(0)))
                return variables[match.group(1)]

            words = VARIABLE.sub(substitute, line.split("#", 1)[0]).split()
            if not words:
                continue
            if words == ["utilization", "skip"]:
                exp["skip_utilization"] = True
            elif len(words) == 2 and words[0] in SECTIONS:
                exp[words[0]].append(words[1])
            elif len(words) == 4 and words[0] in VALUED and words[2] == "=":
                exp["require"][words[0]].append((words[1], words[3]))
            elif len(words) == 3 and words[0] in EDGES:
                exp[words[0]].append((words[1], words[2]))
            else:
                raise InputError("%s: cannot parse %r" % (where, line.rstrip("\n")))
    return exp


def unmet_values(design, required):
    """[(glob, wanted, found)] of the "= value" entries that DESIGN, a
    {name: value} map, does not satisfy (found None: no such name)."""
    unmet = []
    for glob, wanted in required:
        names = [k for k in design if fnmatch.fnmatchcase(k, glob)]
        if not names:
            unmet.append((glob, wanted, None))
        unmet.extend((k, wanted, design[k]) for k in sorted(names) if design[k] != wanted)
    return unmet


def is_expected(name, design, globs, required):
    """True when a difference on NAME is tolerated by a plain glob, or is the
    change asked for by a "= value" entry."""
    if any(fnmatch.fnmatchcase(name, g) for g in globs):
        return True
    return any(fnmatch.fnmatchcase(name, g) and design.get(name) == v for g, v in required)
