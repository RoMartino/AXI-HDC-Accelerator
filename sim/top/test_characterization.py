# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Characterisation of the accelerator under the conditions in which v1 works today (P2.3).

Every test drives the top level through AXI4-Lite and AXI-Stream with the protocol selected by
HDC_PROTOCOL (``v1safe`` on ``hdl/``: the v1 driver sequences, see :mod:`hdc_tb.protocol`) and
compares whole scratchpad regions read back with MEMSTR against the ``hdcref`` scoreboard, with
the counter layout of HDC_LAYOUT (``v1`` on ``hdl/``). The restructured RTL of P3 must pass the
same tests unchanged.

"Safe conditions" (the operand rules the v1 driver obeys, documented in docs/verification.md):

* D is a whole number of rows (HVSIZE a multiple of 4 * SIMD bytes); the random tests stay at
  D <= 4096 to keep the run time short, ``test_char_large_d`` covers D = 8192 and 16384 (no v1
  defect depends on D except SEARCH with every distance >= 8192, audit A.2);
* all addresses are row aligned and every operand lies inside its scratchpad bank, with the
  v1 footprint checks satisfied (``RS1/RS2/RD + HVSIZE - 1`` inside the bank);
* the two sources of BIND, BUNDLE, SIM, SEARCH are in different banks; RD is any bank, either
  disjoint from the sources or exactly aliased where the ISA allows it (BIND, BUNDLE rd = rs1,
  SIM, SEARCH);
* CLIP: ``0 <= N < 2**CB``, ``N + HVSIZE <= 2**AW`` and the counters not in bank 0 (v1 checks
  the scalar N as if it were an address in bank 0, audit A.3);
* PERM: ``0 <= k < R`` and R >= 2 (k >= R writes outside RD, audit A.7; with R = 1 v1 writes
  nothing, AS1);
* SEARCH: R >= 2 (a single-row vector gives wrong indices on v1, finding N2), every class
  inside the bank, and a MEMSTR of the query right before it, as the driver does (the
  protocol does it, see :class:`hdc_tb.protocol.V1SafeProtocol`, findings N1 and N3);
* transfers: at most 1024 beats and 65535 bytes (V9 FIFO and DMA), each followed by a reset.

On v2 hardware (``V2Protocol``, P4.3) the restrictions that only avoid v1 defects are lifted, so
the same random cases become the random suite of v2 (design spec 10.2): CLIP with the counters in
any bank and any ``N < 2**CB``; PERM with R >= 1 and any 32-bit k (k >= R in about a third of the
cases); SEARCH with R >= 1; every batch loads and reads back its spans with random TVALID bubbles
and TREADY backpressure (probability 0, 0.1 or 0.3 each, drawn per batch), with no reset between
transfers and instructions. ``sim/scripts/check_cycles.py`` then requires every instruction
measured here to take the cycles of docs/microarchitecture.md section 12.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

import cocotb
import numpy as np
from hdc_tb import Allocator, HdcEnv, Mismatch
from hdcref import encoder, ops

CASES = int(os.environ.get("HDC_CASES", "200"))
D_MAX = 4096
STREAM_STALLS = (0.0, 0.1, 0.3)
"""TVALID bubble and TREADY backpressure probabilities drawn per batch on v2 (P4.3)."""


def v2_rules(env: HdcEnv) -> bool:
    """True on v2 hardware: the restrictions that only avoid v1 defects are lifted (P4.3)."""
    return env.protocol.name == "v2"


# --- helpers ------------------------------------------------------------------------------------

def dims(env: HdcEnv, rows_min: int = 1, d_max: int = D_MAX) -> List[int]:
    """Every D that is a whole number of rows, from ``rows_min`` rows up to ``d_max``."""
    row = env.cfg.row_bits
    return [r * row for r in range(rows_min, d_max // row + 1)] or [row * rows_min]


def pick_d(env: HdcEnv, rows_min: int = 1, d_max: int = D_MAX) -> int:
    """A random D, biased towards small vectors (cheap) but covering the whole range."""
    choices = dims(env, rows_min, d_max)
    if env.rng.random() < 0.5:
        small = [d for d in choices if d <= 1024] or choices[:1]
        return env.rng.choice(small)
    return env.rng.choice(choices)


def random_counters(env: HdcEnv, d: int, mode: str) -> np.ndarray:
    """A counter block: uniform, near the wrap (2**CB - 1), zero, or small values."""
    cb = env.cfg.cb
    top = (1 << cb) - 1
    if mode == "uniform":
        values = env.np_rng.integers(0, top + 1, size=d)
    elif mode == "wrap":
        values = top - env.np_rng.integers(0, 2, size=d)
    elif mode == "zero":
        values = np.zeros(d, dtype=np.int64)
    else:
        values = env.np_rng.integers(0, min(top, 8) + 1, size=d)
    return ops.counters_from_list(values.astype(np.int64), cb, "v2")


async def fill_spans(env: HdcEnv, alloc: Allocator) -> None:
    """Load random data over every allocated span (operands, results and guards)."""
    for addr, nbytes in alloc.used():
        await env.load_region(addr, env.random_words(nbytes // 4))


async def check_spans(env: HdcEnv, alloc: Allocator, what: str) -> None:
    for addr, nbytes in alloc.used():
        await env.check(addr, nbytes, what)


def record_cycles(env: HdcEnv, test: str) -> None:
    """Append the measured instruction timings to build/sim/cycles/<run>.json."""
    build = os.environ.get("HDC_BUILD")
    run = os.environ.get("HDC_RUN_NAME")
    if not build or not run or not env.records:
        return
    path = Path(build) / "cycles" / f"{run}.json"
    data: Dict[str, object] = {}
    if path.exists():
        data = json.loads(path.read_text())
    data["config"] = {"simd": env.cfg.simd, "cb": env.cfg.cb, "aw": env.cfg.aw,
                      "spm_num": env.cfg.spm_num, "rtl": os.environ.get("HDC_RTL", "?"),
                      "protocol": env.protocol.name}
    table = data.setdefault("instructions", {})
    for r in env.records:
        k_ge_r = r.op == "permute" and r.extra.get("rs2", 0) >= max(1, r.rows)
        key = f"{r.op}/d={r.d}" + (f"/classes={r.classes}" if r.op == "search" else "") + \
            ("/k>=R" if k_ge_r else "")
        entry = table.setdefault(key, {"op": r.op, "d": r.d, "rows": r.rows,
                                       "classes": r.classes, "busy_cycles": [],
                                       "perf_cycles": [], "wait_cycles": r.wait_cycles})
        if k_ge_r:
            entry["k_ge_r"] = True
        if r.busy_cycles not in entry["busy_cycles"]:
            entry["busy_cycles"].append(r.busy_cycles)
        if r.perf_cycles is not None and r.perf_cycles not in entry["perf_cycles"]:
            entry["perf_cycles"].append(r.perf_cycles)
    data.setdefault("tests", [])
    if test not in data["tests"]:
        data["tests"].append(test)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1, sort_keys=True))
    tmp.replace(path)       # atomic: parallel runs merge these files while others write


async def new_env(dut) -> HdcEnv:
    env = HdcEnv(dut)
    await env.start()
    return env


# --- P2.2: transfers ----------------------------------------------------------------------------

@cocotb.test()
async def test_char_memld_memstr_roundtrip(dut):
    """MEMLD then MEMSTR returns exactly what was loaded, and nothing around it changes.

    Every bank, first and last rows, single-row and maximum-size transfers, random sizes and
    addresses. Guard rows around each transfer are loaded first and checked afterwards.
    """
    env = await new_env(dut)
    cfg = env.cfg
    max_rows = env.max_transfer_bytes() // cfg.row_bytes
    plans: List[Tuple[int, int, int]] = []          # (bank, first row, rows)
    for bank in range(cfg.spm_num):
        plans += [(bank, 0, 1), (bank, cfg.spm_rows - 1, 1),
                  (bank, cfg.spm_rows - max_rows, max_rows), (bank, 0, max_rows)]
    for _ in range(max(16, CASES // 8)):
        rows = env.rng.choice([1, 2, 3, env.rng.randint(1, max_rows)])
        plans.append((env.rng.randrange(cfg.spm_num), env.rng.randrange(cfg.spm_rows - rows + 1),
                      rows))
    for bank, row, rows in plans:
        first = max(0, row - 1)                      # guard row before, if any
        last = min(cfg.spm_rows, row + rows + 1)     # guard row after, if any
        base = cfg.base(bank)
        if row > first:
            await env.memld(base + first * cfg.row_bytes, env.random_words(cfg.simd))
        if last > row + rows:
            await env.memld(base + (row + rows) * cfg.row_bytes, env.random_words(cfg.simd))
        addr = base + row * cfg.row_bytes
        await env.memld(addr, env.random_words(rows * cfg.simd))
        await env.check(addr, rows * cfg.row_bytes, f"round trip bank {bank} row {row} x{rows}")
        await env.check(base + first * cfg.row_bytes, (last - first) * cfg.row_bytes,
                        "guard rows around the transfer")
    dut._log.info("%d round trips verified", len(plans))


@cocotb.test()
async def test_char_memld_valid_gaps(dut):
    """MEMLD with random bubbles on TVALID (probability 0.3) loads every row exactly.

    The V9 FIFO is full before the load starts, so the board never shows bubbles; v1 handles
    them anyway, and the restructured RTL must keep doing so.
    """
    env = await new_env(dut)
    env.stream.set_valid_gaps(0.3)
    cfg = env.cfg
    max_rows = env.max_transfer_bytes() // cfg.row_bytes
    cases = 0
    for rows in sorted({1, 2, 3, 7, 16, 64, max_rows} & set(range(1, max_rows + 1))):
        bank = cases % cfg.spm_num
        addr = cfg.base(bank) + (cfg.spm_rows - rows) * cfg.row_bytes   # up to the last row
        await env.memld(addr, env.random_words(rows * cfg.simd))
        await env.check(addr, rows * cfg.row_bytes, f"load with bubbles, {rows} rows")
        cases += 1
    env.stream.set_valid_gaps(0.0)
    dut._log.info("%d loads with TVALID bubbles verified", cases)


# --- P2.3: compute instructions -----------------------------------------------------------------

class Batch:
    """Operands and results of several instructions, laid out in the banks with guard rows.

    All allocated spans are loaded with random data (operands patched in), the instructions
    run back to back with the protocol, and the spans are read back and compared with the
    scoreboard: results, untouched sources, guard rows and canary data must all match.
    """

    def __init__(self, env: HdcEnv, max_cases: int = 24, span_rows: int = 0) -> None:
        self.env = env
        cfg = env.cfg
        # A random window of a quarter of the bank in every bank (anywhere in it, so the middle
        # rows and, at AW 20, the high address bits are used), one time in three against the
        # end of the bank (an operand on its last row). span_rows = spm_rows: the whole bank,
        # for a case that does not fit in a quarter (see run_cases).
        window = span_rows or min(cfg.spm_rows // 4,
                                  4 * env.max_transfer_bytes() // cfg.row_bytes)
        self.alloc = Allocator.random(cfg, env.rng, window, guard_rows=1)
        self.max_cases = max_cases
        self.patches: List[Tuple[int, np.ndarray]] = []
        self.steps: List[Callable] = []
        self.notes: List[Tuple[str, int, int]] = []     # (description, rd, bytes written)

    def full(self) -> bool:
        return len(self.steps) >= self.max_cases

    def place(self, bank: int, words: np.ndarray = None, nbytes: int = 0) -> int:
        """Allocate a region (raises MemoryError when the bank is full) and patch ``words``."""
        size = 4 * words.size if words is not None else nbytes
        addr = self.alloc.alloc(bank, size)
        if words is not None:
            self.patches.append((addr, np.asarray(words, dtype=np.uint32)))
        return addr

    async def run(self, what: str) -> int:
        env = self.env
        if v2_rules(env):     # random bubbles and backpressure on every transfer of the batch
            env.stream.set_valid_gaps(env.rng.choice(STREAM_STALLS))
            env.stream.set_backpressure(env.rng.choice(STREAM_STALLS))
        for span_addr, span_bytes in self.alloc.used():
            image = env.random_words(span_bytes // 4)
            for addr, words in self.patches:
                if span_addr <= addr < span_addr + span_bytes:
                    off = (addr - span_addr) // 4
                    image[off:off + words.size] = words
            await env.load_region(span_addr, image)
        for step in self.steps:
            await step()
        try:
            await check_spans(env, self.alloc, what)
        except Mismatch as exc:
            raise Mismatch(f"{exc}\n{self.explain(str(exc))}") from None
        return len(self.steps)

    def add(self, description: str, rd: int, rd_bytes: int, step: Callable) -> None:
        self.steps.append(step)
        self.notes.append((description, rd, rd_bytes))

    def explain(self, message: str) -> str:
        """Name the instructions whose destination covers the first differing words."""
        lines = []
        for token in message.split():
            if token.startswith("0x") and len(token) == 8:
                addr = int(token, 16)
                for i, (desc, rd, nbytes) in enumerate(self.notes):
                    if rd <= addr < rd + max(nbytes, 4):
                        lines.append(f"  {addr:#08x} is written by step {i}: {desc}")
                        for j in range(max(0, i - 2), i):
                            lines.append(f"    preceded by step {j}: {self.notes[j][0]}")
        return "\n".join(dict.fromkeys(lines)) or "  (no instruction writes there)"


def two_banks(env: HdcEnv, avoid_first_bank0: bool = False) -> Tuple[int, int]:
    banks = list(range(env.cfg.spm_num))
    first = env.rng.choice([b for b in banks if b != 0] if avoid_first_bank0 else banks)
    second = env.rng.choice([b for b in banks if b != first])
    return first, second


def random_hv_pair(env: HdcEnv, d: int) -> Tuple[np.ndarray, np.ndarray]:
    """Two HVs: independent, equal, complementary, near, or with a zero vector."""
    a = env.random_words(d // 32)
    mode = env.rng.random()
    if mode < 0.55:
        b = env.random_words(d // 32)
    elif mode < 0.65:
        b = a.copy()
    elif mode < 0.75:
        b = ~a
    elif mode < 0.9:
        b = a.copy()
        for _ in range(env.rng.randint(1, 8)):
            i = env.rng.randrange(d)
            b[i // 32] ^= np.uint32(1 << (i % 32))
    else:
        b = np.zeros(d // 32, dtype=np.uint32)
    return a, b


def add_bind(env: HdcEnv, batch: Batch, d: Optional[int] = None) -> None:
    d = d or pick_d(env)
    b1, b2 = two_banks(env)
    a, b = random_hv_pair(env, d)
    rs1, rs2 = batch.place(b1, a), batch.place(b2, b)
    alias = env.rng.random()
    rd = rs1 if alias < 0.15 else rs2 if alias < 0.3 else \
        batch.place(env.rng.randrange(env.cfg.spm_num), nbytes=d // 8)
    batch.add(f"BIND d={d} rd={rd:#x} rs1={rs1:#x} rs2={rs2:#x}", rd, d // 8,
              lambda: env.bind(rd, rs1, rs2, d))


def add_bundle(env: HdcEnv, batch: Batch, d: Optional[int] = None) -> None:
    d = d or pick_d(env)
    b1, b2 = two_banks(env)
    acc = random_counters(env, d, env.rng.choice(["uniform", "uniform", "wrap", "zero", "small"]))
    hv = env.random_words(d // 32) if env.rng.random() < 0.85 else \
        np.full(d // 32, env.rng.choice([0, 0xFFFFFFFF]), dtype=np.uint32)
    rs1, rs2 = batch.place(b1, acc), batch.place(b2, hv)
    rd = rs1 if env.rng.random() < 0.3 else \
        batch.place(env.rng.randrange(env.cfg.spm_num), nbytes=d * env.cfg.cb // 8)
    batch.add(f"BUNDLE d={d} rd={rd:#x} rs1={rs1:#x} rs2={rs2:#x}", rd, d * env.cfg.cb // 8,
              lambda: env.bundle(rd, rs1, rs2, d))


def clip_n_max(env: HdcEnv, d: int) -> int:
    """Largest N the v1 checks accept: N < 2**CB and N + HVSIZE <= 2**AW (audit A.3).

    On v2 every N < 2**CB (N >= 2**CB raises ILLEGAL_OPERAND, checked by the contract suite).
    """
    if v2_rules(env):
        return min((1 << env.cfg.cb) - 1, 0xFFFFFFFF)
    return min((1 << env.cfg.cb) - 1, env.cfg.spm_bytes - d // 8)


def add_clip(env: HdcEnv, batch: Batch, d: Optional[int] = None) -> None:
    cfg = env.cfg
    d = d or pick_d(env)
    n_max = clip_n_max(env, d)
    mode = env.rng.random()
    if mode < 0.15:
        n = env.rng.choice([0, 1, 2, n_max, n_max - 1])
    elif mode < 0.6:
        n = env.rng.randint(0, min(n_max, 64))
    else:
        n = env.rng.randint(0, n_max)
    half = n // 2
    kind = env.rng.random()
    if kind < 0.4:      # realistic: counters in [0, n]
        values = env.np_rng.integers(0, n + 1, size=d)
    elif kind < 0.7:    # around the threshold, ties included
        values = np.clip(half + env.np_rng.integers(-2, 3, size=d), 0, (1 << cfg.cb) - 1)
    else:               # uniform
        values = env.np_rng.integers(0, 1 << cfg.cb, size=d)
    acc = ops.counters_from_list(values.astype(np.int64), cfg.cb, "v2")
    b1 = env.rng.choice(range(0 if v2_rules(env) else 1, cfg.spm_num))   # v1: see clip_n_max
    rs1 = batch.place(b1, acc)
    rd = batch.place(env.rng.randrange(cfg.spm_num), nbytes=d // 8)
    batch.add(f"CLIP d={d} rd={rd:#x} rs1={rs1:#x} n={n}", rd, d // 8,
              lambda: env.clip(rd, rs1, n, d))


def add_permute(env: HdcEnv, batch: Batch, d: Optional[int] = None) -> None:
    free = v2_rules(env)            # v2: R >= 1 and any 32-bit k (v1: R >= 2, k < R)
    d = d or pick_d(env, rows_min=1 if free else 2)
    rows = d // env.cfg.row_bits
    k = env.rng.randrange(rows)
    if free and env.rng.random() < 0.35:
        k = env.rng.choice([rows, rows + 1, rows * env.rng.randint(2, 64) + k, 0xFFFFFFFF,
                            env.rng.randint(rows, 0xFFFFFFFF)])
    bank = env.rng.randrange(env.cfg.spm_num)
    rs1 = batch.place(bank, env.random_words(d // 32))
    rd = batch.place(env.rng.randrange(env.cfg.spm_num), nbytes=d // 8)
    batch.add(f"PERM d={d} rd={rd:#x} rs1={rs1:#x} k={k}", rd, d // 8,
              lambda: env.permute(rd, rs1, k, d))


def add_sim(env: HdcEnv, batch: Batch, d: Optional[int] = None) -> None:
    d = d or pick_d(env)
    b1, b2 = two_banks(env)
    a, b = random_hv_pair(env, d)
    rs1, rs2 = batch.place(b1, a), batch.place(b2, b)
    alias = env.rng.random()
    rd = rs1 if alias < 0.15 else rs2 if alias < 0.3 else \
        batch.place(env.rng.randrange(env.cfg.spm_num), nbytes=max(env.cfg.row_bytes, d // 8))
    batch.add(f"SIM d={d} rd={rd:#x} rs1={rs1:#x} rs2={rs2:#x}", rd, 4,
              lambda: env.sim(rd, rs1, rs2, d))


def search_operands(env: HdcEnv, d: int, n: int) -> Tuple[np.ndarray, np.ndarray]:
    """Classes and a query: random, near one class, equal to one, or ties between classes."""
    classes = np.stack([env.random_words(d // 32) for _ in range(n)])
    mode = env.rng.random()
    if mode < 0.3:
        query = env.random_words(d // 32)
    elif mode < 0.7:
        query = classes[env.rng.randrange(n)].copy()
        for _ in range(env.rng.randint(0, d // 8)):
            i = env.rng.randrange(d)
            query[i // 32] ^= np.uint32(1 << (i % 32))
    else:               # duplicated classes: the first one must win
        j = env.rng.randrange(n)
        query = classes[j].copy()
        query[0] ^= np.uint32(0x3)
        for k in env.rng.sample(range(n), min(n, 3)):
            classes[k] = classes[j]
    return classes, query


def add_search(env: HdcEnv, batch: Batch, d: Optional[int] = None) -> None:
    # R = 1 is wrong on v1 (finding N2); at least 4 rows at every SIMD (R = 2 alone at SIMD 32
    # would miss the general case).
    d = d or pick_d(env, rows_min=1 if v2_rules(env) else 2,
                    d_max=max(2048, 4 * env.cfg.row_bits))
    n = env.rng.choice([1, 2, 3, 4, env.rng.randint(1, 8), env.rng.randint(1, 32), 26])
    classes, query = search_operands(env, d, n)
    b1, b2 = two_banks(env)
    rs1, rs2 = batch.place(b1, query), batch.place(b2, classes.reshape(-1))
    alias = env.rng.random()
    rd = rs1 if alias < 0.15 else rs2 if alias < 0.3 else \
        batch.place(env.rng.randrange(env.cfg.spm_num), nbytes=max(env.cfg.row_bytes, d // 8))
    exp = ops.search(query, classes)
    batch.add(f"SEARCH d={d} classes={n} rd={rd:#x} rs1={rs1:#x} rs2={rs2:#x} "
              f"(expected index {exp[0]}, distance {exp[1]}, all distances "
              f"{[ops.hamming(query, c) for c in classes]})", rd, 4,
              lambda: env.search(rd, rs1, rs2, n, d))


ADDERS = {"bind": add_bind, "bundle": add_bundle, "clip": add_clip, "permute": add_permute,
          "sim": add_sim, "search": add_search}


async def run_cases(env: HdcEnv, adders: List[Callable], total: int, what: str) -> int:
    """Run ``total`` random cases, batch after batch."""
    done = 0
    while done < total:
        batch = Batch(env)
        while not batch.full() and done + len(batch.steps) < total:
            try:
                env.rng.choice(adders)(env, batch)
            except MemoryError:
                break
        if not batch.steps:                 # one case larger than a quarter of a bank
            batch = Batch(env, span_rows=env.cfg.spm_rows)
            try:
                env.rng.choice(adders)(env, batch)
            except MemoryError:
                raise RuntimeError("a single case does not fit in a bank") from None
        done += await batch.run(what)
    return done


def char_test(op: str):
    async def run(dut):
        env = await new_env(dut)
        done = await run_cases(env, [ADDERS[op]], CASES, op.upper())
        record_cycles(env, f"test_char_{op}")
        dut._log.info("%s: %d random cases verified (%s, layout %s)", op.upper(), done,
                      env.protocol.name, env.layout)
    run.__name__ = f"test_char_{op}"
    run.__qualname__ = run.__name__
    run.__doc__ = f"{op.upper()}: {CASES} random cases in the safe conditions vs hdcref."
    return cocotb.test()(run)


test_char_bind = char_test("bind")
test_char_bundle = char_test("bundle")
test_char_clip = char_test("clip")
test_char_permute = char_test("permute")
test_char_sim = char_test("sim")
test_char_search = char_test("search")


@cocotb.test()
async def test_char_mixed_sequence(dut):
    """All six operations interleaved in random order without resets between them.

    The driver resets only around transfers: state left by one functional unit (bundle phase
    counter, clip counter, similarity accumulator) must not leak into the next instruction.
    """
    env = await new_env(dut)
    done = await run_cases(env, list(ADDERS.values()), CASES, "mixed")
    record_cycles(env, "test_char_mixed_sequence")
    dut._log.info("mixed sequence: %d instructions verified", done)


@cocotb.test()
async def test_char_chain_bind_bundle_clip(dut):
    """The encoder chain: BIND of base and level vectors, BUNDLE in place, then CLIP.

    Each result feeds the next instruction, as in the driver's ``accl_encoding``. The scoreboard
    checks every region; the final HV must also equal ``hdcref.encoder.encode`` seen through the
    v1 counter layout (pi), which ties the operations to the encoder specification.
    """
    env = await new_env(dut)
    cfg = env.cfg
    samples = max(4, CASES // 50)
    for s in range(samples):
        d = pick_d(env, d_max=2048)
        levels = env.rng.randint(2, 8)
        features = env.rng.randint(2, min(15, (1 << cfg.cb) - 1))
        q = np.array([env.rng.randrange(levels) for _ in range(features)], dtype=np.int64)
        bv = np.stack([env.random_words(d // 32) for _ in range(features)])
        lv = np.stack([env.random_words(d // 32) for _ in range(levels)])
        hv_bytes, acc_bytes = d // 8, d * cfg.cb // 8
        bv_at = cfg.base(0)                              # base vectors in bank 0
        lv_at = cfg.base(1)                              # level vectors in bank 1
        tmp = cfg.base(2)                                # BIND result in bank 2
        out = cfg.base(2) + hv_bytes + cfg.row_bytes     # CLIP result, after a guard row
        acc = cfg.base(3)                                # counters in bank 3
        await env.load_region(bv_at, bv.reshape(-1))
        await env.load_region(lv_at, lv.reshape(-1))
        await env.load_region(tmp, env.random_words(d // 32))
        await env.load_region(out, env.random_words(d // 32))
        await env.load_region(acc, ops.zero_counters(d, cfg.cb))
        for f in range(features):
            await env.bind(tmp, bv_at + f * hv_bytes, lv_at + int(q[f]) * hv_bytes, d)
            await env.bundle(acc, acc, tmp, d)
        expected = await env.clip(out, acc, features, d)
        await env.check(acc, acc_bytes, f"chain sample {s}: counters")
        got = await env.check(out, hv_bytes, f"chain sample {s}: encoded HV")
        if env.layout == "v1":
            spec = ops.pi_v1(encoder.encode(q, bv, lv, cfg.cb), cfg.cb)
        else:
            spec = encoder.encode(q, bv, lv, cfg.cb)
        assert np.array_equal(expected, spec), "scoreboard and hdcref.encoder disagree"
        assert np.array_equal(got, spec), f"chain sample {s}: encoded HV differs from the encoder"
    record_cycles(env, "test_char_chain_bind_bundle_clip")
    dut._log.info("encoder chain: %d samples verified against hdcref.encoder", samples)


LARGE_D = (8192, 16384)
LARGE_D_CASES = int(os.environ.get("HDC_LARGE_D_CASES", "4"))


@cocotb.test()
async def test_char_large_d(dut):
    """Every operation at D = 8192 and 16384 (beyond the D <= 4096 of the random tests).

    Limits that are not v1 defects: a counter block must leave room for a second one in the
    same bank (D * CB / 8 <= bank / 4); SEARCH stays at D <= 8192 here because a random query at
    D = 16384 is about 8192 away from every class, which v1 gets wrong (audit A.2). SEARCH at
    D = 16384 with nearer classes is covered by the golden vectors.
    """
    env = await new_env(dut)
    cfg = env.cfg
    done = 0
    for d in LARGE_D:
        for op, adder in ADDERS.items():
            if op in ("bundle", "clip") and d * cfg.cb // 8 > cfg.spm_bytes // 4:
                continue
            if op == "search" and d > 8192:
                continue
            if d // 8 > env.max_transfer_bytes() * 4:
                continue
            done += await run_cases(
                env, [lambda e, b, a=adder, dd=d: a(e, b, d=dd)], LARGE_D_CASES,
                f"{op.upper()} D={d}")
    record_cycles(env, "test_char_large_d")
    dut._log.info("large D: %d cases verified at D in %s", done, LARGE_D)


@cocotb.test()
async def test_char_permute_direction(dut):
    """PERM direction: with row r of RS1 tagged r, RD row (r + k) mod R holds tag r.

    hdcref (P1) derived ``rd.row[(r + k) mod R] = rs1.row[r]`` from exec_ctrl.vhd; this test
    decodes the tags of every destination row for every k < R and several R, and states which
    direction the RTL implements.
    """
    env = await new_env(dut)
    cfg = env.cfg
    lanes = np.arange(cfg.simd, dtype=np.uint32)
    observed = {}
    for rows in sorted({2, 3, 4, 5, 8} & set(range(2, D_MAX // cfg.row_bits + 1))) or [2]:
        d = rows * cfg.row_bits
        tags = np.concatenate([np.uint32(0xA5000000) | np.uint32(r << 8) | lanes
                               for r in range(rows)])
        src = cfg.base(1)
        await env.memld(src, tags)
        for k in range(rows):
            dst = cfg.base(2) + 8 * cfg.row_bytes
            await env.memld(dst, env.random_words(rows * cfg.simd))
            expected = await env.permute(dst, src, k, d)
            got = await env.store_region(dst, d // 8)
            mapping = {}
            for row in range(rows):
                word = int(got[row * cfg.simd])
                mapping[row] = (word >> 8) & 0xFFFF if word >> 24 == 0xA5 else None
            plus = all(mapping[(r + k) % rows] == r for r in range(rows))
            minus = all(mapping[(r - k) % rows] == r for r in range(rows))
            observed[(rows, k)] = "+k" if plus else "-k" if minus and k else "other"
            assert plus, (f"R={rows} k={k}: destination row -> source tag {mapping}; "
                          f"rd.row[(r+k) mod R] = rs1.row[r] is REFUTED"
                          + ("; the RTL implements rd.row[(r-k) mod R] = rs1.row[r]"
                             if minus else ""))
            assert np.array_equal(got, expected), "PERM result differs from hdcref"
            env.model.check(dst, got, f"PERM R={rows} k={k}")   # the scoreboard agrees too
    dut._log.info("PERM direction confirmed for %d (R, k) pairs: rd.row[(r + k) mod R] = "
                  "rs1.row[r] (%s)", len(observed),
                  ", ".join(f"R={r}:k={k}" for (r, k) in sorted(observed)))
