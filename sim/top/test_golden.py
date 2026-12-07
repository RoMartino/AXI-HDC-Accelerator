# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""The hdcref golden vectors (contract K3, ``tests/vectors/*.hdcvec``) through the RTL.

For the configuration of the run (SIMD, CB, counter layout HDC_LAYOUT) every applicable file is
read with ``hdcref.vectors.read`` and every case is executed on the accelerator; the words read
back must equal the ``out`` entries of the file. Applicable files: BIND, SIM, SEARCH (any SIMD,
D a whole number of rows), BUNDLE and CLIP with this CB and layout, PERM with this SIMD.

Bulk cases (``bulk=1``, item 1.8 of P1) carry only the CRC-32 of thousands of seeded sub-cases.
The first ``HDC_GOLDEN_BULK`` sub-cases of each (default 8) are rebuilt with
``hdcref.vectors.bulk_inputs`` and checked one by one against ``hdcref.vectors.expected_outputs``;
the RTL thus sees exactly the inputs the C++ parity tests use. Bulk cases are always in layout
v2, so BUNDLE and CLIP bulk cases are skipped on an RTL with the v1 counter layout.

Outputs the protocol cannot observe are counted, not checked: on v1 there is no STATUS register,
so the ``overflow`` flag of BUNDLE (audit A.10) and the minimum ``distance`` of SEARCH (a new v2
register) are not visible. A protocol with a status (v2) checks them too.

With the v1 safe protocol the cases outside the safe conditions (docs/verification.md) are
skipped and counted: PERM with k >= R (audit A.7) or R = 1 (AS1), SEARCH with one row per class
(N2) or a minimum distance >= 8192 (A.2), CLIP with an N the v1 operand checks reject (A.3).
Every other protocol runs them all.
"""

from __future__ import annotations

import dataclasses
import os
from pathlib import Path
from typing import Dict, Iterator, List, Tuple

import cocotb
import numpy as np
from hdc_tb import Allocator, HdcEnv, Mismatch
from hdc_tb.bugs import expected_to_fail, pending_output
from hdcref import regmap as rm
from hdcref import vectors

REPO = Path(os.environ.get("HDC_REPO") or Path(__file__).resolve().parents[2])
VECTOR_DIR = REPO / "tests" / "vectors"
OPS = ("bind", "bundle", "clip", "permute", "sim", "search")
BULK_PREFIX = int(os.environ.get("HDC_GOLDEN_BULK", "8"))

# One case to run: (case id, op, params, inputs, expected outputs, D)
Item = Tuple[str, str, Dict[str, int], Dict[str, np.ndarray], Dict[str, object], int]


def applicable(env: HdcEnv) -> List[Path]:
    cfg = env.cfg
    files = []
    for op, d, simd, cb, layout in vectors.index(VECTOR_DIR):
        if op not in OPS or d % cfg.row_bits:
            continue
        if op in ("bundle", "clip") and (cb != cfg.cb or layout != env.layout):
            continue
        if op == "permute" and simd != cfg.simd:
            continue
        files.append(VECTOR_DIR / vectors.file_name(op, d, simd, cb, layout))
    return files


def items(env: HdcEnv, vf, skipped: Dict[str, int]) -> Iterator[Item]:
    """The cases of a file, bulk cases expanded to their first BULK_PREFIX sub-cases."""
    for case in vf.cases:
        if not vectors.is_bulk(case):
            yield case.id, case.op, case.params, case.inputs, case.outputs, vf.config.d
            continue
        d = case.params["d"]
        if case.op in ("bundle", "clip") and env.layout != "v2":
            skipped["bulk BUNDLE/CLIP (layout v2 only)"] = \
                skipped.get("bulk BUNDLE/CLIP (layout v2 only)", 0) + 1
            continue
        if d % env.cfg.row_bits:
            skipped["bulk D not whole rows"] = skipped.get("bulk D not whole rows", 0) + 1
            continue
        sub_config = dataclasses.replace(vf.config, d=d)
        for j in range(min(BULK_PREFIX, case.params["count"])):
            params, inputs = vectors.bulk_inputs(case.op, vf.config, d, case.params["seed"], j)
            expected = vectors.expected_outputs(case.op, sub_config, params, inputs)
            yield f"{case.id}[{j}]", case.op, params, inputs, expected, d


def v1_unsafe(env: HdcEnv, op: str, params: Dict[str, int], expected, d: int) -> str:
    """Why a case is outside the v1 safe conditions ('' if it is inside).

    A reason applies only while the RTL under test still has the defect behind it, that is
    while its bug reproduction is still an expected failure there (``hdc_tb.bugs``).
    """
    if env.protocol.name != "v1safe":
        return ""
    rows = d // env.cfg.row_bits
    if op == "permute" and params["k"] >= rows and rows >= 2 and \
            expected_to_fail("test_bug_A7_perm_k_ge_r"):
        return "PERM k >= R (A.7)"
    if op == "permute" and rows < 2 and expected_to_fail("test_bug_AS1_perm_single_row"):
        return "PERM R = 1 (AS1)"
    if op == "search" and rows < 2 and expected_to_fail("test_bug_N2_search_single_row"):
        return "SEARCH R = 1 (N2)"
    if op == "search" and int(expected["distance"]) >= 8192 and \
            expected_to_fail("test_bug_A2_search_d_over_8192"):
        return "SEARCH minimum distance >= 8192 (A.2)"
    if op == "clip" and expected_to_fail("test_bug_A3_false_exception_clip_scalar"):
        # v1 checks the scalar N like an address (exception_ctrl.vhd:145-213): its "bank"
        # must exist and differ from the counters' bank (1 here), and N + HVSIZE must not
        # cross the end of that bank.
        n, cfg = params["n"], env.cfg
        bank, offset = n >> cfg.aw, n & (cfg.spm_bytes - 1)
        if bank >= cfg.spm_num or bank == 1 or offset + d // 8 > cfg.spm_bytes:
            return "CLIP N rejected by the v1 address checks (A.3)"
    return ""


async def run_case(env: HdcEnv, alloc: Allocator, op: str, params: Dict[str, int],
                   inp: Dict[str, np.ndarray], d: int) -> List[Tuple[str, int, int]]:
    """Place the inputs, run the instruction; return (output name, address, words) to check."""
    cfg = env.cfg
    if op in ("bind", "sim"):
        rs1, rs2 = alloc.alloc(0, d // 8), alloc.alloc(1, d // 8)
        rd = alloc.alloc(2, d // 8)    # SIM writes 4 bytes; v1 checks RD + HVSIZE - 1
        await env.load_region(rs1, inp["a"])
        await env.load_region(rs2, inp["b"])
        await env.execute(op, rd, rs1, rs2, d)
        return [("rd" if op == "bind" else "distance", rd, d // 32 if op == "bind" else 1)]
    if op == "bundle":
        rs1, rs2 = alloc.alloc(1, inp["acc"].size * 4), alloc.alloc(2, d // 8)
        rd = alloc.alloc(3, inp["acc"].size * 4)
        await env.load_region(rs1, inp["acc"])
        await env.load_region(rs2, inp["hv"])
        await env.execute("bundle", rd, rs1, rs2, d)
        return [("rd", rd, inp["acc"].size)]
    if op == "clip":
        rs1, rd = alloc.alloc(1, inp["acc"].size * 4), alloc.alloc(2, d // 8)
        await env.load_region(rs1, inp["acc"])
        await env.execute("clip", rd, rs1, params["n"], d)
        return [("rd", rd, d // 32)]
    if op == "permute":
        rs1, rd = alloc.alloc(0, d // 8), alloc.alloc(2, d // 8)
        await env.load_region(rs1, inp["hv"])
        await env.execute("permute", rd, rs1, params["k"], d)
        return [("rd", rd, d // 32)]
    if op == "search":
        n = params["classes"]
        rs1, rs2 = alloc.alloc(0, d // 8), alloc.alloc(1, n * d // 8)
        rd = alloc.alloc(2, max(cfg.row_bytes, d // 8))   # v1 checks RD + HVSIZE - 1
        await env.load_region(rs1, inp["query"])
        await env.load_region(rs2, inp["classes"])
        await env.execute("search", rd, rs1, rs2, d, classes=n)
        return [("index", rd, 1)]
    raise ValueError(op)


def new_alloc(env: HdcEnv, whole_bank: bool = False) -> Allocator:
    """Allocator over a random window of a quarter of each bank (or the whole bank)."""
    rows = env.cfg.spm_rows if whole_bank else env.cfg.spm_rows // 4
    return Allocator.random(env.cfg, env.rng, rows, guard_rows=0)


def as_words(value) -> np.ndarray:
    if isinstance(value, (int, np.integer)):
        return np.array([int(value)], dtype=np.uint32)
    return np.asarray(value, dtype=np.uint32)


async def check_status_outputs(env: HdcEnv, where: str, op: str, expected,
                               unobserved: Dict[str, int]) -> None:
    """Check BUNDLE overflow and SEARCH distance through the status, when there is one."""
    names = {"bundle": "overflow", "search": "distance"}
    if op not in names:
        return
    st = await env.status()
    if st is None:
        key = f"{op.upper()} {names[op]} (no status register on v1)"
        unobserved[key] = unobserved.get(key, 0) + 1
        return
    await env.write_reg(rm.STATUS, rm.BY_NAME["STATUS"].w1c_mask)     # sticky flags
    if pending_output(f"{op} {names[op]}"):
        key = f"{op.upper()} {names[op]} (not in this RTL yet)"
        unobserved[key] = unobserved.get(key, 0) + 1
        return
    if op == "bundle" and bool(st.overflow) != bool(expected["overflow"]):
        raise Mismatch(f"{where}: overflow flag {st.overflow}, expected {expected['overflow']}")
    if op == "search" and st.distance != int(expected["distance"]):
        raise Mismatch(f"{where}: distance register {st.distance}, "
                       f"expected {expected['distance']}")


@cocotb.test()
async def test_golden_vectors(dut):
    """Every applicable golden case gives the words of its ``out`` entries."""
    env = HdcEnv(dut)
    await env.start()
    files = applicable(env)
    assert files, f"no applicable vector file in {VECTOR_DIR}"
    mutate = env.model.mutate
    ran: Dict[str, int] = {}
    skipped: Dict[str, int] = {}
    unobserved: Dict[str, int] = {}
    for path in files:
        vf = vectors.read(path)
        alloc = new_alloc(env)
        for case_id, op, params, inputs, expected, d in items(env, vf, skipped):
            reason = v1_unsafe(env, op, params, expected, d)
            if reason:
                skipped[reason] = skipped.get(reason, 0) + 1
                continue
            where = f"{path.name} case {case_id}"
            try:
                checks = await run_case(env, alloc, op, params, inputs, d)
            except MemoryError:             # window full: a new one, else the whole bank
                try:
                    alloc = new_alloc(env)
                    checks = await run_case(env, alloc, op, params, inputs, d)
                except MemoryError:
                    alloc = new_alloc(env, whole_bank=True)
                    checks = await run_case(env, alloc, op, params, inputs, d)
            await check_status_outputs(env, where, op, expected, unobserved)
            for name, address, nwords in checks:
                got = await env.store_region(address - address % env.cfg.row_bytes,
                                             max(env.cfg.row_bytes, 4 * nwords))
                got = got[(address % env.cfg.row_bytes) // 4:][:nwords]
                want = as_words(expected[name])
                if mutate:
                    want = want.copy()
                    want[0] ^= np.uint32(1)
                if not np.array_equal(got, want):
                    first = int(np.nonzero(got != want)[0][0])
                    raise Mismatch(f"{where}: output {name!r} differs in "
                                   f"{int(np.count_nonzero(got != want))} of {want.size} words "
                                   f"(word {first}: got {int(got[first]):#010x}, expected "
                                   f"{int(want[first]):#010x})")
            ran[path.name] = ran.get(path.name, 0) + 1
    assert ran, "no golden case ran"
    dut._log.info("golden vectors: %d cases in %d files passed (%s)", sum(ran.values()),
                  len(ran), ", ".join(f"{k}: {v}" for k, v in sorted(ran.items())))
    dut._log.info("skipped outside the v1 safe conditions: %s", skipped or "none")
    dut._log.info("outputs not observable with protocol %s: %s", env.protocol.name,
                  unobserved or "none")
