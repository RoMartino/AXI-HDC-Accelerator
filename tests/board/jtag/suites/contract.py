# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""(v2) The contract of the register map and of the errors, on silicon.

Every rule tested here is written in ``docs/register-map.md`` (generated from
``rtl/regmap.yaml``); the exceptions are predicted by :mod:`hdcref.isa`, the cycles by the
formulas of ``docs/microarchitecture.md`` section 12. Every instruction issued through the v2
protocol is also checked by :meth:`hdcjtag.accel_v2.V2.check` (outcome, EXC_CODE, EXC_INFO,
``rejected`` = 0, growth of PERF_*).

Tests: identity and reset values; read/write registers; bus errors (SLVERR on writes to
read-only and reserved words, on narrow writes and at 0x80 and above, on reads at 0x80 and
above); the sticky W1C flags of STATUS; the ordering guarantee (busy or the outcome is visible
right after the write of INSTR); INSTR written while busy (rejected, never runs: A.1, N5);
every exception code with its operand, without side effects; an instruction that raised never
runs later (N5); ILLEGAL_INSTRUCTION; the first exception is kept; the soft reset (a MEMLD
waiting for data, a long BUNDLE, a MEMSTR blocked by the stream); the performance counters;
SEARCH_DIST/SEARCH_IDX; the interrupt line through the GIC; TLAST_MISMATCH and the recovery of
the stream path; transfers of a whole bank; the GPIO reset of the v2 block design.
"""

from __future__ import annotations

from typing import Dict, List, Optional, Tuple

import numpy as np
from hdcref import isa, ops
from hdcref import regmap as RM

from hdcjtag import program as P
from hdcjtag.accel_v2 import STATUS_W1C, busy_cycles, decode_status, exc_text
from hdcjtag.suite import Context

from .common import lone_access, rand_counters, rand_words

DRIVERS = ("accel_v2",)
BUSY = RM.STATUS_BUSY.mask()
SENT = 0x5EAF00D5


# -- helpers ---------------------------------------------------------------------------------
def new(ctx: Context):
    p, a = ctx.new()
    a.pl_reset()
    return p, a


def go(ctx: Context, p: P.Program, test: str) -> Optional[P.RunResult]:
    r = ctx.run(p)
    if r is None:
        ctx.record(test, "hang", "board recovered: %s" % ctx.last_hang)
        return None
    if not r.ok:
        ctx.record(test, "fail", "batch failed: %s" % r.describe())
        return None
    return r


def reg(a, name: str) -> int:
    return a.reg(name)


def status(p: P.Program, a) -> P.Handle:
    return p.rd(a.reg("STATUS"))


def flags(r: P.RunResult, h: P.Handle) -> Dict[str, bool]:
    return decode_status(r.val(h))


def fstr(v: int) -> str:
    f = decode_status(v)
    return "0x%02X(%s)" % (v, ",".join(k for k in ("busy", "done", "error", "overflow",
                                                    "rejected") if f[k]) or "-")


def raw(a, op: str, rd: int, rs1: int, rs2: int, hvsize: int, classes: int = 0,
        wait: bool = True) -> None:
    """Write the operands and INSTR without the protocol (no W1C, no poll), then (``wait``)
    a delay longer than the instruction."""
    a.set("HVSIZE", hvsize)
    if op == "SEARCH":
        a.set("HVCLASS", classes)
    a.issue(op, rd, rs1, rs2)
    if wait:
        a.p.delay_us(a.settle_us(op, hvsize, classes * hvsize))


def predicted_problems(ctx: Context, a, r: P.RunResult) -> List[str]:
    return a.check(r)


def verdict(ok: bool) -> str:
    return "pass" if ok else "fail"


def expected_reset(a, reg_: RM.Register) -> int:
    g = a.cfg.generics
    if reg_.name == "SIMD":
        return g["SIMD"]
    if reg_.name == "SPM_NUM":
        return g["SPM_NUM"]
    if reg_.name == "CONFIG":
        return RM.pack_config(g["SIMD"], g["SPM_NUM"], g["COUNTER_BITS"], g["ADDR_WIDTH"],
                              bool(g.get("PERF_COUNTERS", True)))
    return reg_.reset


# -- identity, reset values, read/write ---------------------------------------------------------
def t_identity(ctx: Context) -> None:
    p, a = new(ctx)
    base = ctx.cfg.accel["base"]
    words = p.rdblk(base, 32)
    r = go(ctx, p, "identity")
    if r is None:
        return
    v = [int(x) for x in r[words]]
    g = ctx.cfg.generics
    ident = v[RM.ID // 4]
    ver = v[RM.VERSION // 4]
    cfgw = v[RM.CONFIG // 4]
    got = {"simd": RM.CONFIG_SIMD.get(cfgw), "spm_num": RM.CONFIG_SPM_NUM.get(cfgw),
           "counter_bits": RM.CONFIG_COUNTER_BITS.get(cfgw),
           "addr_width": RM.CONFIG_ADDR_WIDTH.get(cfgw),
           "perf_counters": RM.CONFIG_PERF_COUNTERS.get(cfgw)}
    want = {"simd": g["SIMD"], "spm_num": g["SPM_NUM"], "counter_bits": g["COUNTER_BITS"],
            "addr_width": g["ADDR_WIDTH"], "perf_counters": int(bool(g.get("PERF_COUNTERS",
                                                                             True)))}
    ok = (ident == RM.ID_MAGIC_VALUE and RM.VERSION_MAJOR.get(ver) == 2 and got == want and
          v[RM.SIMD // 4] == g["SIMD"] and v[RM.SPM_NUM // 4] == g["SPM_NUM"])
    ctx.record("identity", verdict(ok),
               "ID 0x%08X, VERSION %d.%d.%d, CONFIG 0x%08X = %s (configuration %s), SIMD %d, "
               "SPM_NUM %d" % (ident, RM.VERSION_MAJOR.get(ver), RM.VERSION_MINOR.get(ver),
                               RM.VERSION_PATCH.get(ver), cfgw, got, want, v[RM.SIMD // 4],
                               v[RM.SPM_NUM // 4]),
               hypothesis="the bitstream is a v2 accelerator with the generics of the "
                          "configuration (register map, 'Identifying the hardware')")


def t_reset_values(ctx: Context) -> None:
    p, a = new(ctx)
    base = ctx.cfg.accel["base"]
    words = p.rdblk(base, 32)
    r = go(ctx, p, "reset_values")
    if r is None:
        return
    v = [int(x) for x in r[words]]
    bad = []
    for reg_ in RM.REGISTERS:
        exp = expected_reset(a, reg_)
        if v[reg_.offset // 4] != exp:
            bad.append("%s@0x%02X=0x%08X (reset 0x%08X)" % (reg_.name, reg_.offset,
                                                             v[reg_.offset // 4], exp))
    ctx.record("reset_values", verdict(not bad),
               "%d/32 words at their reset value after a PL reset%s" % (
                   32 - len(bad), ": " + "; ".join(bad) if bad else ""),
               hypothesis="the hardware reset sets every field to the Reset column of the map")


def t_rw_registers(ctx: Context) -> None:
    p, a = new(ctx)
    pats = [0xFFFFFFFF, 0x00000000, 0xA5A5A5A5, 0x5A5A5A5A, 0x80000001, 0x00010000]
    names = [r_.name for r_ in RM.REGISTERS if r_.rw_mask == 0xFFFFFFFF]
    hs = []
    for name in names:
        for v in pats:
            a.set(name, v)
            hs.append((name, v, p.rd(a.reg(name))))
    for v in (0xFFFFFFF6, 0x0, 0x2, 0x4, 0x6):            # never bit 0 (soft reset), bit 3
        p.wr(a.reg("CONTROL"), v)
        hs.append(("CONTROL", v & 0x6, p.rd(a.reg("CONTROL"))))
    a.pl_reset()
    r = go(ctx, p, "rw_registers")
    if r is None:
        return
    bad = ["%s wrote 0x%08X read 0x%08X" % (n, v, r.val(h)) for n, v, h in hs if r.val(h) != v]
    ctx.record("rw_registers", verdict(not bad),
               "%d/%d write-read round trips exact on %s and CONTROL (irq enables)%s" % (
                   len(hs) - len(bad), len(hs), ",".join(names),
                   ": " + "; ".join(bad[:6]) if bad else ""),
               hypothesis="read/write fields keep what is written; reserved bits read 0")


# -- bus errors --------------------------------------------------------------------------------
def t_bus_errors(ctx: Context) -> None:
    base = ctx.cfg.accel["base"]
    ro = [r_ for r_ in RM.REGISTERS
          if not (r_.rw_mask | r_.w1c_mask | r_.w1p_mask | r_.cmd_mask)]
    cases = [("w", base + r_.offset, 4, "%s (%s)" % (r_.name, "reserved" if r_.reserved
                                                      else "read only")) for r_ in ro]
    cases += [("w", base + off, 4, "0x%03X (outside the map)" % off) for off in (0x80, 0x84,
                                                                                   0xFFC)]
    cases += [("r", base + off, 4, "0x%03X (outside the map)" % off) for off in (0x80, 0xFFC)]
    cases += [("w", base + RM.TEST, 1, "TEST byte store"), ("w", base + RM.HVSIZE, 2,
                                                             "HVSIZE half-word store"),
              ("w", base + RM.INSTR, 1, "INSTR byte store (0x01)"),
              ("w", base + RM.STATUS, 1, "STATUS byte store")]
    # state before: known values in TEST and HVSIZE, a done flag set, INSTR = BIND
    p, a = new(ctx)
    a.set("TEST", 0xC0FFEE00)
    a.set("HVSIZE", 0x40)
    regs_before = p.rdblk(base, 32)
    r0 = go(ctx, p, "bus_errors")
    if r0 is None:
        return
    before = [int(x) for x in r0[regs_before]]
    answers = []
    for kind, addr, size, what in cases:
        ans, _ = lone_access(ctx, kind, addr, value=0x01 if "INSTR" in what else 0x5A5A5A5A,
                             size=size)
        answers.append((what, kind, size, ans))
    # the words after the failed writes: unchanged, nothing issued
    p, a = ctx.new()
    after_h = p.rdblk(base, 32)
    r1 = go(ctx, p, "bus_errors")
    if r1 is None:
        return
    after = [int(x) for x in r1[after_h]]
    changed = ["0x%02X 0x%08X->0x%08X" % (4 * i, b, c) for i, (b, c) in enumerate(zip(before,
                                                                                    after))
               if b != c]
    control, _ = lone_access(ctx, "r", 0x43C00000)
    okays = []
    for off in [r_.offset for r_ in RM.REGISTERS if r_.reserved] + [RM.TEST]:
        ans, vals = lone_access(ctx, "r", base + off, reads=[base + off])
        okays.append((off, ans, list(vals.values())))
    good_ok = all(ans == "OKAY" for _, ans, _ in okays) and \
        all(v == [0] for off, _, v in okays if off != RM.TEST)
    bad = [x for x in answers if x[3] != "abort"]
    ok = control == "abort" and not bad and not changed and good_ok
    ctx.record("bus_errors", verdict(ok) if control == "abort" else "inconclusive",
               "%d/%d invalid accesses answered with an error (data abort)%s; registers after "
               "them unchanged: %s; reads of reserved words and TEST: OKAY%s; control (no slave "
               "at 0x43C00000): %s" % (
                   len(answers) - len(bad), len(answers),
                   " - answered OKAY: " + "; ".join("%s %s%s" % (k, w, "/%dB" % s if s < 4
                                                                   else "")
                                                     for w, k, s, _ in bad) if bad else "",
                   "yes" if not changed else ", ".join(changed),
                   "" if good_ok else " - NOT: %s" % okays, control),
               hypothesis="a write answers SLVERR and changes nothing at 0x80 and above, on a "
                          "word without writable fields or with WSTRB != 1111; a read at 0x80 "
                          "and above answers SLVERR; every read below 0x80 answers OKAY",
               details={"answers": answers, "reads": okays, "changed": changed})


# -- STATUS flags -------------------------------------------------------------------------------
def _operands(ctx: Context, a, h: int):
    """Two random hypervectors in banks 0 and 1 (offset 0)."""
    x, y = rand_words(ctx.rng, h // 4), rand_words(ctx.rng, h // 4)
    xs = a.load(a.spm(0), x), a.load(a.spm(1), y)
    return x, y, list(xs)


def t_status_flags(ctx: Context) -> None:
    p, a = new(ctx)
    h = 2 * a.row
    cb = a.cb
    x, y, xs = _operands(ctx, a, h)
    near = rand_counters(ctx.rng, h * cb // 4, cb, "wrap")
    near[:] = 0xFFFFFFFF if cb == 32 else near
    xs.append(a.load(a.spm(2, 0x1000), ops.counters_from_list(
        np.full(8 * h, (1 << cb) - 1, dtype=np.uint64), cb, "v2")))
    xs.append(a.load(a.spm(3), np.full(h // 4, 0xFFFFFFFF, np.uint32)))
    xs.append(a.load(a.spm(3, h), np.zeros(h // 4, np.uint32)))
    steps = []

    def look(what, exp):
        steps.append((what, exp, status(p, a), p.rd(a.reg("EXC_CODE")), p.rd(a.reg("EXC_INFO"))))

    a.execute("BIND", a.spm(2), a.spm(0), a.spm(1), h)
    look("after a BIND (protocol)", {"done": True, "error": False})
    p.wr(a.reg("STATUS"), 0)
    look("write 0 to STATUS", {"done": True})
    raw(a, "BIND", a.spm(2), a.spm(0), a.spm(1), h)
    look("second BIND without clearing", {"done": True})
    p.wr(a.reg("STATUS"), RM.STATUS_DONE.mask())
    look("W1C done", {"done": False})
    raw(a, "BIND", a.spm(2), a.spm(0), a.spm(0, h), h)          # READ_SAME_SCRATCHPAD
    look("BIND with both sources in bank 0", {"error": True, "done": False, "code": 0x0103})
    p.wr(a.reg("STATUS"), RM.STATUS_DONE.mask())
    look("W1C done only", {"error": True, "code": 0x0103})
    p.wr(a.reg("STATUS"), RM.STATUS_ERROR.mask())
    look("W1C error", {"error": False, "code": 0})
    raw(a, "BUNDLE", a.spm(2, 0x1000), a.spm(2, 0x1000), a.spm(3), h)   # every counter wraps
    look("BUNDLE that wraps", {"overflow": True, "done": True})
    p.wr(a.reg("STATUS"), RM.STATUS_DONE.mask())
    raw(a, "BUNDLE", a.spm(2, 0x1000), a.spm(2, 0x1000), a.spm(3, h), h)   # adds zeros
    look("BUNDLE without wrap after it", {"overflow": True, "done": True})
    p.wr(a.reg("STATUS"), RM.STATUS_OVERFLOW.mask())
    look("W1C overflow", {"overflow": False, "done": True})
    raw(a, "BIND", a.spm(2), a.spm(0), a.spm(0, h), h)
    look("exception with done set", {"error": True, "done": True, "code": 0x0103})
    p.wr(a.reg("STATUS"), STATUS_W1C)
    look("W1C 0x1E", {"error": False, "done": False, "overflow": False, "rejected": False,
                      "code": 0})
    r = go(ctx, p, "status_flags")
    if r is None:
        return
    bad = []
    for what, exp, hs, hc, hi in steps:
        f = flags(r, hs)
        code, info = r.val(hc), r.val(hi)
        f["code"] = code
        for k, v in exp.items():
            if f[k] != v:
                bad.append("%s: %s=%s (expected %s), STATUS %s %s" % (
                    what, k, f[k], v, fstr(r.val(hs)), exc_text(code, info)))
        if bool(code) != f["error"]:
            bad.append("%s: EXC_CODE 0x%X with error=%d" % (what, code, f["error"]))
        if f["busy"]:
            bad.append("%s: still busy" % what)
    xbad = [x.describe(r) for x in xs if not x.ok(r)]
    ctx.record("status_flags", verdict(not bad and not xbad),
               "%d steps: %s" % (len(steps), "; ".join(bad + xbad) if bad or xbad else
                                 "done/error/overflow sticky, cleared only by W1C of their own "
                                 "bit; issuing does not clear; EXC_CODE != 0 iff error"),
               hypothesis="STATUS flags are sticky, set by the hardware, cleared only by "
                          "writing 1 to them (register map, STATUS)",
               details={"steps": [(w, {k: str(v) for k, v in e.items()}) for w, e, _, _, _
                                  in steps]})


def t_ordering(ctx: Context) -> None:
    """A read of STATUS right after the write of INSTR sees busy or the outcome."""
    p, a = new(ctx)
    R = a.reg
    big = min(a.bank_bytes // a.cb, 64 * a.row)
    x, y, xs = _operands(ctx, a, big)
    xs.append(a.load(a.spm(2, 0x0), np.zeros(big * a.cb // 4 if big * a.cb <= a.bank_bytes
                                            else a.bank_bytes // 4, np.uint32)))
    cases = []
    for rep in range(10):
        for what, op, h, rd, rs1, rs2 in (
                ("BIND of one row", "BIND", a.row, a.spm(3), a.spm(0), a.spm(1)),
                ("BUNDLE of %d counter rows" % (big // a.row * a.cb), "BUNDLE", big, a.spm(2),
                 a.spm(2), a.spm(1)),
                ("BIND raising READ_SAME_SCRATCHPAD", "BIND", a.row, a.spm(3), a.spm(0),
                 a.spm(0, a.row))):
            p.poll(R("STATUS"), BUSY, 0, 1000)
            p.wr(R("STATUS"), STATUS_W1C)
            a.set("HVSIZE", h)
            a.set("RD", rd)
            a.set("RS1", rs1)
            a.set("RS2", rs2)
            hs = p.seq([(P.SEQ_WR, R("INSTR"), ctx.cfg.op(op)), (P.SEQ_RD, R("STATUS"), 0)])
            cases.append((what, hs))
    p.poll(R("STATUS"), BUSY, 0, 1000)
    r = go(ctx, p, "ordering")
    if r is None:
        return
    seen = {}
    bad = 0
    for what, hs in cases:
        v = int(r[hs][0])
        f = decode_status(v)
        ok = f["busy"] or f["done"] or f["error"]
        bad += not ok
        seen.setdefault(what, set()).add(fstr(v))
    ctx.record("ordering", verdict(bad == 0),
               "%d/%d reads of STATUS right after INSTR showed busy or the outcome; seen: %s" % (
                   len(cases) - bad, len(cases), {k: sorted(v) for k, v in seen.items()}),
               hypothesis="a read of STATUS whose address handshake follows the write response "
                          "of INSTR sees busy = 1 or the outcome (register map, ordering "
                          "guarantee)")


# -- rejected while busy --------------------------------------------------------------------
def t_reject_while_busy(ctx: Context) -> None:
    p, a = new(ctx)
    R = a.reg
    cb = a.cb
    h = min(a.bank_bytes // cb, 32 * a.row)          # 32 rows: R*CB + 5 cycles
    acc = rand_counters(ctx.rng, h * cb // 4, cb, "small")
    hv = rand_words(ctx.rng, h // 4)
    px, py = rand_words(ctx.rng, a.row // 4), rand_words(ctx.rng, a.row // 4)
    xs = [a.load(a.spm(0), acc), a.load(a.spm(1), hv), a.load(a.spm(2, 0x8000 % a.bank_bytes),
                                                             px),
          a.load(a.spm(1, a.bank_bytes - a.row), py)]
    xs += [a.load(a.spm(3), np.full(h * cb // 4, SENT, np.uint32))]
    xs += [a.load(a.spm(2), np.full(a.row // 4, SENT, np.uint32))]
    p.poll(R("STATUS"), BUSY, 0, 1000)
    p.wr(R("STATUS"), STATUS_W1C)
    a.set("HVSIZE", h)
    seq = [(P.SEQ_WR, R("RD"), a.spm(3)), (P.SEQ_WR, R("RS1"), a.spm(0)),
           (P.SEQ_WR, R("RS2"), a.spm(1)), (P.SEQ_WR, R("INSTR"), ctx.cfg.op("BUNDLE")),
           # a BIND written at once: new operands (captured ones must not change), its INSTR
           (P.SEQ_WR, R("RD"), a.spm(2)), (P.SEQ_WR, R("RS1"), a.spm(2, 0x8000 % a.bank_bytes)),
           (P.SEQ_WR, R("RS2"), a.spm(1, a.bank_bytes - a.row)),
           (P.SEQ_WR, R("HVSIZE"), a.row),
           (P.SEQ_WR, R("INSTR"), ctx.cfg.op("BIND")), (P.SEQ_RD, R("STATUS"), 0)]
    hs = p.seq(seq)
    end = p.poll(R("STATUS"), BUSY, 0, 2000)
    instr_h = p.rd(R("INSTR"))
    p.delay_us(200)
    a.set("TEST", 1)                 # a later register write must not start the BIND either
    p.delay_us(50)
    late = status(p, a)
    st_bundle = a.store(a.spm(3), h * cb)
    st_bind = a.store(a.spm(2), a.row)
    after = a.execute("BIND", a.spm(2), a.spm(2, 0x8000 % a.bank_bytes),
                      a.spm(1, a.bank_bytes - a.row), a.row)
    st_after = a.store(a.spm(2), a.row)
    r = go(ctx, p, "reject_while_busy")
    if r is None:
        return
    during = flags(r, hs)
    fin = decode_status(r.val(end))
    bundle_ok = np.array_equal(r.words(st_bundle.name), ops.bundle(acc, hv, cb, "v2")[0])
    bind_never = bool(np.all(r.words(st_bind.name) == SENT))
    after_ok = np.array_equal(r.words(st_after.name), ops.bind(px, py))
    lf = flags(r, late)
    probs = a.check(r, [after])
    xbad = [x.describe(r) for x in xs + [st_bundle, st_bind] if not x.ok(r)]
    ok = (during["busy"] and fin["done"] and fin["rejected"] and not fin["error"] and bundle_ok
          and bind_never and r.val(instr_h) == ctx.cfg.op("BUNDLE") and not lf["busy"]
          and after_ok and not probs and not xbad)
    ctx.record("reject_while_busy", verdict(ok),
               "INSTR=BIND written during a BUNDLE of %d counter rows (with new RD/RS1/RS2/HVSIZE): "
               "STATUS during %s, at the end %s; BUNDLE result exact %s; BIND destination never "
               "written (also after 250 us and another register write) %s; INSTR reads 0x%02X; "
               "the next BIND under the protocol exact %s%s" % (
                   h * cb // a.row, fstr(int(r[hs][0])), fstr(r.val(end)), bundle_ok, bind_never,
                   r.val(instr_h), after_ok, "; " + "; ".join(probs + xbad) if probs or xbad
                   else ""),
               hypothesis="v2 captures the operands at issue; INSTR written while busy sets "
                          "rejected and the instruction never runs (A.1, N5 fixed)")


# -- exceptions -----------------------------------------------------------------------------------
def _candidates(a, rng: np.random.Generator, n: int):
    """Random operand sets biased towards the edges of every check."""
    row, bank, nb, cb = a.row, a.bank_bytes, a.spm_num, a.cb
    sizes = [0, 4, row // 2 if row > 4 else 8, row, row + 4, 2 * row, 3 * row, bank // cb,
             bank // cb + row, bank, bank + row, 1 << 31, 0xFFFFFFC0 // row * row]

    def addr():
        u = rng.random()
        b = int(rng.integers(0, nb))
        if u < 0.08:
            return (nb + int(rng.integers(0, 3))) << a.aw          # no such bank
        if u < 0.16:
            return (b << a.aw) + int(rng.integers(0, bank // row)) * row + 4 * int(
                rng.integers(1, row // 4)) if row > 4 else (b << a.aw) + 2
        if u < 0.4:
            return (b << a.aw) + bank - row * int(rng.integers(1, 4))   # near the end
        return (b << a.aw) + int(rng.integers(0, 16)) * row

    for _ in range(n):
        regs = {"HVSIZE": int(rng.choice(sizes)) if rng.random() < 0.6 else
                int(rng.integers(1, 9)) * row,
                "RS1": addr(), "RS2": addr(), "RD": addr(),
                "HVCLASS": int(rng.choice([0, 1, 2, 3, 17, bank // row, 1 << 20, 0xFFFFFFFF])),
                "RSIZE": int(rng.choice(sizes)), "WSIZE": int(rng.choice(sizes))}
        u = rng.random()
        if u < 0.25:                                   # same bank sources / overlaps
            regs["RS2"] = (regs["RS1"] & ~(bank - 1)) + int(rng.integers(0, 8)) * row
        elif u < 0.4:
            regs["RD"] = regs["RS1"] + int(rng.integers(0, 3)) * row
        op = str(rng.choice(["BIND", "BUNDLE", "CLIP", "PERM", "SIM", "SEARCH", "MEMLD",
                             "MEMSTR"]))
        if op == "CLIP":
            regs["RS2"] = int(rng.choice([0, 1, 7, (1 << cb) - 1, 1 << cb, (1 << cb) + 4,
                                          0xFFFFFFFF])) if cb < 32 else int(
                rng.choice([0, 1, 0xFFFFFFFF]))
        elif op == "PERM":
            regs["RS2"] = int(rng.choice([0, 1, 5, 0xFFFFFFFF]))
        yield op, regs


def t_exceptions(ctx: Context) -> None:
    """Coverage-driven: random operand sets classified by hdcref.isa; up to two per (opcode,
    code, operand) bucket, only those that raise (a run would change the scratchpad)."""
    p, a = new(ctx)
    buckets = {}  # type: Dict[Tuple[str, int, int], List[Dict]]
    rng = np.random.default_rng(ctx.seed ^ 0xE1)
    for op, regs in _candidates(a, rng, 20000):
        code = int(ctx.cfg.op(op))
        full = {k: regs.get(k, 0) for k in isa.OPERAND_REGISTERS}
        exc = isa.check(code, full, a.isa_cfg)
        if exc is None:
            continue
        key = (op, int(exc.code), int(exc.operand))
        if len(buckets.setdefault(key, [])) < 2:
            buckets[key].append(full)
    # every bank holds a distinct pattern: nothing may change
    from .common import chunks
    fills = []
    for b in range(a.spm_num):
        for off, nbytes in chunks(a.bank_bytes, a.max_xfer):
            src = a.tx_alloc(nbytes)
            p.fill(src, nbytes // 4, (0x5E000000 | (b << 20)) + off // 4, 1)
            fills.append(a._load_from(a.spm(b, off), src, nbytes, "safe", 0))
    instrs = []
    for key in sorted(buckets):
        for regs in buckets[key]:
            instrs.append((key, a.execute_regs(int(ctx.cfg.op(key[0])), regs)))
    # the core is idle and works after all of them
    x, y = rand_words(ctx.rng, a.row // 4), rand_words(ctx.rng, a.row // 4)
    stores = []
    for b in range(a.spm_num):
        from .common import bulk_store
        stores.append(bulk_store(a, a.spm(b), a.bank_bytes))
    r = go(ctx, p, "exceptions")
    if r is None:
        return
    bad = []
    for key, ins in instrs:
        for pr in a.problems(r, ins):
            bad.append("%s %s: %s" % (key[0], ins.label(), pr))
    changed = []
    for b in range(a.spm_num):
        got = np.concatenate([r.words(s.name) for s in stores[b]])
        exp = ((0x5E000000 | (b << 20)) + np.arange(a.bank_bytes // 4, dtype=np.uint64)) \
            .astype(np.uint32)
        nbad = int(np.sum(got != exp))
        if nbad:
            changed.append("bank %d: %d words changed (first at byte 0x%X)" % (
                b, nbad, 4 * int(np.flatnonzero(got != exp)[0])))
    xbad = [f.describe(r) for f in fills if not f.ok(r)]
    covered = sorted({(k[0], RM.ExcCode(k[1]).name, RM.ExcOperand(k[2]).name) for k in buckets})
    ctx.record("exceptions", verdict(not bad and not changed and not xbad),
               "%d instructions raising %d (opcode, code, operand) combinations: %s; outcome "
               "as predicted by hdcref.isa (STATUS.error, EXC_CODE, EXC_INFO, PERF +1, core idle) "
               "%d/%d; scratchpad unchanged: %s" % (
                   len(instrs), len(buckets),
                   ", ".join("%s:%s/%s" % c for c in covered[:60]),
                   len(instrs) - len({b.split(":")[0] for b in bad}), len(instrs),
                   "yes" if not changed else "; ".join(changed)),
               hypothesis="the operand checks of hdcref.isa run at issue in priority order; the "
                          "instruction has no effect, the core is idle again",
               details={"problems": bad[:20], "combinations": covered, "fills": xbad})


def t_no_restart(ctx: Context) -> None:
    """N5 on v2: an instruction that raised never runs later, even when its operands become
    legal; the rejected BIND of V9 ran with the operands of the next SIM."""
    p, a = new(ctx)
    h = 2 * a.row
    x, y, xs = _operands(ctx, a, h)
    xs.append(a.load(a.spm(2), np.full(4 * h // 4, SENT, np.uint32)))
    xs.append(a.load(a.spm(0, h), rand_words(ctx.rng, h // 4)))
    i1 = a.execute("BIND", a.spm(2), a.spm(0), a.spm(0, h), h)          # same bank: raises
    a.set("RS2", a.spm(1))                                              # now legal
    p.delay_us(100)
    st1 = a.store(a.spm(2), 4 * h)
    i2 = a.execute("SIM", a.spm(2, h), a.spm(0), a.spm(1), h)           # the next instruction
    st2 = a.store(a.spm(2), 4 * h)
    i3 = a.execute("BIND", a.spm(2, 2 * h), a.spm(0), a.spm(1), 0)     # HVSIZE = 0: raises
    a.set("HVSIZE", h)                                                  # only HVSIZE written
    p.delay_us(100)
    st3 = a.store(a.spm(2), 4 * h)
    r = go(ctx, p, "exception_no_restart")
    if r is None:
        return
    w1, w2, w3 = r.words(st1.name), r.words(st2.name), r.words(st3.name)
    hw = h // 4
    sim_row = np.full(hw, SENT, np.uint32)
    sim_row[0] = ops.hamming(x, y)
    ok1 = bool(np.all(w1 == SENT))
    ok2 = bool(np.all(w2[:hw] == SENT)) and np.array_equal(w2[hw:2 * hw], sim_row) and \
        bool(np.all(w2[2 * hw:] == SENT))
    ok3 = bool(np.all(w3[2 * hw:3 * hw] == SENT))
    probs = a.check(r, [i1, i2, i3])
    ok = ok1 and ok2 and ok3 and not probs
    ctx.record("exception_no_restart", verdict(ok),
               "BIND raising READ_SAME_SCRATCHPAD, then RS2 made legal: destination untouched %s; "
               "next SIM writes only its word (the BIND did not run with the SIM's operands) %s; "
               "BIND with HVSIZE = 0, then HVSIZE written: nothing runs %s%s" % (
                   ok1, ok2, ok3, "; " + "; ".join(probs) if probs else ""),
               hypothesis="an instruction that raised is discarded (N5 fixed)")


def t_illegal_instruction(ctx: Context) -> None:
    p, a = new(ctx)
    h = a.row
    x, y, xs = _operands(ctx, a, h)
    first = a.execute("BIND", a.spm(2), a.spm(0), a.spm(1), h)
    vals = [0x00, 0x03, 0x81, 0x100, 0x80000000, 0xFFFFFFFF, 0x41]
    items = []
    for v in vals:
        ins = a.execute_regs(v, {})
        items.append((v, ins, p.rd(a.reg("INSTR")), p.rd(a.reg("PERF_BIND"))))
        p.wr(a.reg("STATUS"), STATUS_W1C)
    r = go(ctx, p, "illegal_instruction")
    if r is None:
        return
    bad = a.check(r, [first] + [i for _, i, _, _ in items])
    perf0 = r.val(first.perf)
    for v, ins, hi, hp in items:
        if r.val(hi) != ctx.cfg.op("BIND"):
            bad.append("0x%X: INSTR reads 0x%X" % (v, r.val(hi)))
        if r.val(hp) != perf0:
            bad.append("0x%X: PERF_BIND changed" % v)
    ctx.record("illegal_instruction", verdict(not bad),
               "%d values that are not an opcode (%s): ILLEGAL_INSTRUCTION, EXC_INFO opcode 0 "
               "operand INSTR, INSTR still reads the last accepted opcode, no cycle counted%s" % (
                   len(vals), ", ".join("0x%X" % v for v in vals),
                   ": " + "; ".join(bad[:6]) if bad else ""),
               hypothesis="a value of INSTR that is not one of the eight one-hot opcodes raises "
                          "ILLEGAL_INSTRUCTION in the register file")


def t_first_exception_kept(ctx: Context) -> None:
    p, a = new(ctx)
    h = a.row
    R = a.reg
    seq = []
    p.wr(R("STATUS"), STATUS_W1C)
    raw(a, "BIND", a.spm(2), a.spm(0), a.spm(0, h), h)                  # READ_SAME
    seq.append(("first: READ_SAME_SCRATCHPAD", 0x0103, status(p, a), p.rd(R("EXC_CODE")),
                p.rd(R("EXC_INFO"))))
    raw(a, "BIND", a.spm(2) + 4, a.spm(0), a.spm(1), h)                 # ILLEGAL_ADDRESS
    seq.append(("second while error = 1: kept", 0x0103, status(p, a), p.rd(R("EXC_CODE")),
                p.rd(R("EXC_INFO"))))
    p.wr(R("STATUS"), RM.STATUS_ERROR.mask())
    seq.append(("W1C error", 0, status(p, a), p.rd(R("EXC_CODE")), p.rd(R("EXC_INFO"))))
    raw(a, "BIND", a.spm(2) + 4, a.spm(0), a.spm(1), h)
    seq.append(("third: ILLEGAL_ADDRESS", 0x0101, status(p, a), p.rd(R("EXC_CODE")),
                p.rd(R("EXC_INFO"))))
    r = go(ctx, p, "first_exception_kept")
    if r is None:
        return
    bad = []
    for what, code, hs, hc, hi in seq:
        f = flags(r, hs)
        if r.val(hc) != code or f["error"] != bool(code):
            bad.append("%s: EXC %s, STATUS %s" % (what, exc_text(r.val(hc), r.val(hi)),
                                                  fstr(r.val(hs))))
    info1 = r.val(seq[0][4])
    ok_info = info1 == isa.exc_info(ctx.cfg.op("BIND"), isa.Exception_(
        RM.ExcCode.READ_SAME_SCRATCHPAD, RM.ExcOperand.RS2))
    ctx.record("first_exception_kept", verdict(not bad and ok_info),
               "EXC_CODE/EXC_INFO keep the first exception while error = 1, W1C of error clears "
               "them, the next exception is recorded: %s" % ("yes" if not bad and ok_info else
                                                             "; ".join(bad) or "EXC_INFO wrong"),
               hypothesis="first exception wins until software clears STATUS.error")


# -- soft reset --------------------------------------------------------------------------------
def t_soft_reset(ctx: Context) -> None:
    p, a = new(ctx)
    R = a.reg
    row, cb = a.row, a.cb
    res = {}
    # (a) MEMLD waiting for data
    p.wr(R("STATUS"), STATUS_W1C)
    a.set("WSIZE", 4 * row)
    a.set("RS1", a.spm(1))
    a.set("INSTR", ctx.cfg.op("MEMLD"))
    p.delay_us(50)
    res["memld_waiting"] = status(p, a)
    a.soft_reset()
    res["after_soft_reset"] = status(p, a)
    res["instr_after"] = p.rd(R("INSTR"))
    res["wsize_kept"] = p.rd(R("WSIZE"))
    d = rand_words(ctx.rng, 4 * row // 4)
    lx = a.load(a.spm(1), d)
    sx = a.store(a.spm(1), 4 * row)
    # (b) long BUNDLE aborted
    h = min(a.bank_bytes // cb, 32 * row)
    xs = [a.load(a.spm(0), rand_counters(ctx.rng, h * cb // 4, cb, "small")),
          a.load(a.spm(1), rand_words(ctx.rng, h // 4))]
    a.set("TEST", 0x7E57)
    p.wr(R("CONTROL"), 0x6)
    p.wr(R("STATUS"), STATUS_W1C)
    a.set("HVSIZE", h)
    hs = p.seq([(P.SEQ_WR, R("RD"), a.spm(2)), (P.SEQ_WR, R("RS1"), a.spm(0)),
                (P.SEQ_WR, R("RS2"), a.spm(1)), (P.SEQ_WR, R("INSTR"), ctx.cfg.op("BUNDLE")),
                (P.SEQ_RD, R("STATUS"), 0), (P.SEQ_WR, R("CONTROL"), 0x7),
                (P.SEQ_RD, R("STATUS"), 0), (P.SEQ_RD, R("CONTROL"), 0),
                (P.SEQ_RD, R("TEST"), 0), (P.SEQ_RD, R("RS1"), 0), (P.SEQ_RD, R("HVSIZE"), 0),
                (P.SEQ_RD, R("PERF_BUNDLE"), 0), (P.SEQ_RD, R("INSTR"), 0)])
    p.wr(R("CONTROL"), 0)
    after_b = a.execute("BIND", a.spm(3), a.spm(0), a.spm(1), row)
    # (c) MEMSTR blocked by the stream: S2MM not armed and the output FIFO full (with SIMD
    # 16 a bank fits in the FIFO: a first MEMSTR fills it)
    fifo = a.fifo_beats * row
    p.wr(R("STATUS"), STATUS_W1C)
    if fifo < a.bank_bytes:
        n = min(a.bank_bytes, fifo + 64 * row)
    else:
        a.set("RSIZE", fifo)
        a.set("RS1", a.spm(0))
        a.set("INSTR", ctx.cfg.op("MEMSTR"))
        p.poll(R("STATUS"), BUSY, 0, 2000)
        n = 64 * row                 # more than the few beats of the stream registers
    a.set("RSIZE", n)
    a.set("RS1", a.spm(0))
    a.set("INSTR", ctx.cfg.op("MEMSTR"))
    p.delay_us(100 + n // 100)
    res["memstr_blocked"] = status(p, a)
    a.soft_reset()
    res["memstr_after_soft_reset"] = status(p, a)
    a.stream_reset()                          # the output FIFO holds a partial packet
    d2 = rand_words(ctx.rng, 8 * row // 4)
    lx2 = a.load(a.spm(3, 0x100 * row % a.bank_bytes), d2)
    sx2 = a.store(a.spm(3, 0x100 * row % a.bank_bytes), 8 * row)
    r = go(ctx, p, "soft_reset")
    if r is None:
        return
    fa = flags(r, res["memld_waiting"])
    fb = flags(r, res["after_soft_reset"])
    ok_a = (fa["busy"] and not fb["busy"] and r.val(res["after_soft_reset"]) == 0 and
            r.val(res["instr_after"]) == 0 and r.val(res["wsize_kept"]) == 4 * row and
            lx.ok(r) and sx.ok(r) and np.array_equal(r.words(sx.name), d))
    s = [int(v) for v in r[hs]]
    fb1, fb2 = decode_status(s[0]), decode_status(s[1])
    ok_b = (fb1["busy"] and s[1] == 0 and s[2] == 0x6 and s[3] == 0x7E57 and
            s[4] == a.spm(0) and s[5] == h and s[7] == 0 and not a.check(r, [after_b]))
    fc1, fc2 = flags(r, res["memstr_blocked"]), flags(r, res["memstr_after_soft_reset"])
    ok_c = (fc1["busy"] and not fc2["busy"] and lx2.ok(r) and sx2.ok(r) and
            np.array_equal(r.words(sx2.name), d2))
    if not (lx2.ok(r) and sx2.ok(r)):
        xs_c = [lx2.describe(r), sx2.describe(r)]
    else:
        xs_c = []
    xbad = [x.describe(r) for x in xs if not x.ok(r)]
    ctx.record("soft_reset", verdict(ok_a and ok_b and ok_c and not xbad),
               "(a) MEMLD waiting for data: STATUS %s, after CONTROL.soft_reset %s, INSTR %d, "
               "operands kept, a load/store after it exact %s; (b) BUNDLE aborted: STATUS %s -> "
               "%s, CONTROL/TEST/operands kept %s, PERF_BUNDLE %d, INSTR %d, next BIND exact %s; "
               "(c) MEMSTR of %d B blocked by the stream: STATUS %s, after soft reset %s, after "
               "the stream reset a load/store exact %s%s" % (
                   fstr(r.val(res["memld_waiting"])), fstr(r.val(res["after_soft_reset"])),
                   r.val(res["instr_after"]), ok_a, fstr(s[0]), fstr(s[1]),
                   s[2:6] == [0x6, 0x7E57, a.spm(0), h], s[6], s[7], not a.check(r, [after_b]),
                   n, fstr(r.val(res["memstr_blocked"])),
                   fstr(r.val(res["memstr_after_soft_reset"])), ok_c,
                   "; " + "; ".join(xbad + xs_c) if xbad or xs_c else ""),
               hypothesis="CONTROL.soft_reset aborts the running instruction (a MEMLD or MEMSTR "
                          "in the middle of a packet included) and clears STATUS, INSTR, EXC_*, "
                          "SEARCH_*; operands, CONTROL, TEST, PERF_* stay; after a stream reset "
                          "the stream path is clean")


# -- performance counters ------------------------------------------------------------------
def t_perf_counters(ctx: Context) -> None:
    p, a = new(ctx)
    R = a.reg
    row, cb = a.row, a.cb
    names = ["PERF_BIND", "PERF_BUNDLE", "PERF_CLIP", "PERF_PERM", "PERF_SIM", "PERF_SEARCH"]
    h = 4 * row
    xs = [a.load(a.spm(0), rand_words(ctx.rng, 8 * h // 4)),
          a.load(a.spm(1), rand_words(ctx.rng, 8 * h // 4)),
          a.load(a.spm(2), np.zeros(h * cb // 4, np.uint32))]
    instrs = [a.execute("BIND", a.spm(3), a.spm(0), a.spm(1), h),
              a.execute("BUNDLE", a.spm(2), a.spm(2), a.spm(1), h),
              a.execute("CLIP", a.spm(3), a.spm(2), 1, h),
              a.execute("PERM", a.spm(3), a.spm(0), 3, h),
              a.execute("PERM", a.spm(3), a.spm(0), 3 + h // row, h),     # k >= R: +33
              a.execute("SIM", a.spm(3), a.spm(0), a.spm(1), h),
              a.execute("SEARCH", a.spm(3), a.spm(0), a.spm(1), h, classes=7),
              a.execute("BIND", a.spm(3), a.spm(0), a.spm(0, h), h)]        # raises: 1 cycle
    before = [p.rd(R(n)) for n in names]
    a.load(a.spm(3), rand_words(ctx.rng, h // 4))
    a.store(a.spm(3), h)
    after_tr = [p.rd(R(n)) for n in names]
    a.gpio_reset()
    a.soft_reset()
    after_rst = [p.rd(R(n)) for n in names]
    p.wr(R("CONTROL"), RM.CONTROL_PERF_CLEAR.mask())
    cleared = [p.rd(R(n)) for n in names]
    r = go(ctx, p, "perf_counters")
    if r is None:
        return
    bad = a.check(r, instrs)
    b = [r.val(x) for x in before]
    tr_ok = [r.val(x) for x in after_tr] == b
    rst_ok = [r.val(x) for x in after_rst] == b
    clr_ok = [r.val(x) for x in cleared] == [0] * 6
    # absolute values from 0 after the PL reset: sum of the formulas
    want = {n: 0 for n in names}
    for ins in instrs:
        want["PERF_" + ins.op] += ins.cycles
    abs_ok = b == [want[n] for n in names]
    ctx.record("perf_counters", verdict(not bad and tr_ok and rst_ok and clr_ok and abs_ok),
               "after a PL reset, 8 instructions (one raising): counters %s, formulas %s; "
               "MEMLD/MEMSTR add nothing %s; GPIO reset and soft reset keep them %s; perf_clear "
               "zeroes them %s%s" % (
                   dict(zip(names, b)), [want[n] for n in names], tr_ok, rst_ok, clr_ok,
                   "; " + "; ".join(bad) if bad else ""),
               hypothesis="PERF_<op> counts the busy cycles of the instructions of that type "
                          "(formulas of microarchitecture.md section 12, 1 for an exception)")


def t_search_registers(ctx: Context) -> None:
    p, a = new(ctx)
    R = a.reg
    h = 2 * a.row
    nc = 9
    cls = rand_words(ctx.rng, nc * h // 4).reshape(nc, h // 4)
    q = cls[5].copy()
    q[0] ^= 0xF
    xs = [a.load(a.spm(0), q), a.load(a.spm(1), cls.reshape(-1)),
          a.load(a.spm(2), np.full(a.row // 4, SENT, np.uint32))]
    s1 = a.execute("SEARCH", a.spm(2), a.spm(0), a.spm(1), h, classes=nc)
    h1 = (p.rd(R("SEARCH_DIST")), p.rd(R("SEARCH_IDX")))
    s2 = a.execute("SEARCH", a.spm(2, a.row), a.spm(0), a.spm(1), h, classes=0)   # raises
    h2 = (p.rd(R("SEARCH_DIST")), p.rd(R("SEARCH_IDX")))
    a.soft_reset()
    h3 = (p.rd(R("SEARCH_DIST")), p.rd(R("SEARCH_IDX")))
    st = a.store(a.spm(2), a.row)
    r = go(ctx, p, "search_registers")
    if r is None:
        return
    idx, dist = ops.search(q, cls)
    v1 = (r.val(h1[0]), r.val(h1[1]))
    v2 = (r.val(h2[0]), r.val(h2[1]))
    v3 = (r.val(h3[0]), r.val(h3[1]))
    word = int(r.words(st.name)[0])
    bad = a.check(r, [s1, s2])
    ok = v1 == (dist, idx) and v2 == v1 and v3 == (0, 0) and word == idx and not bad
    ctx.record("search_registers", verdict(ok),
               "SEARCH of %d classes: SEARCH_DIST/IDX %s (hdcref %s), word at RD %d; after a "
               "SEARCH raising ILLEGAL_OPERAND (HVCLASS = 0) %s; after a soft reset %s%s" % (
                   nc, v1, (dist, idx), word, v2, v3, "; " + "; ".join(bad) if bad else ""),
               hypothesis="SEARCH_DIST and SEARCH_IDX are written when a SEARCH ends with done, "
                          "unchanged by one that raises, cleared by a soft reset")


# -- interrupt ---------------------------------------------------------------------------------
def t_irq(ctx: Context) -> None:
    p, a = new(ctx)
    R = a.reg
    h = a.row
    x, y, xs = _operands(ctx, a, h)
    a.irq_setup()
    icfr = p.rd(0xF8F01000 + 0xC00 + 4 * (a.irq_id // 16))
    steps = []

    def look(what, line):
        steps.append((what, line, a.irq_pending(), status(p, a), p.rd(R("CONTROL"))))

    look("at rest, CONTROL = 0", False)
    a.execute("BIND", a.spm(2), a.spm(0), a.spm(1), h)
    look("done, enables off", False)
    p.wr(R("CONTROL"), RM.CONTROL_IRQ_EN_DONE.mask())
    look("done, irq_en_done set", True)
    p.wr(R("STATUS"), RM.STATUS_DONE.mask())
    look("W1C done", False)
    a.execute("BIND", a.spm(2), a.spm(0), a.spm(1), h)
    look("next done", True)
    p.wr(R("CONTROL"), 0)
    look("irq_en_done cleared", False)
    p.wr(R("CONTROL"), RM.CONTROL_IRQ_EN_ERROR.mask())
    look("done, only irq_en_error", False)
    a.execute("BIND", a.spm(2), a.spm(0), a.spm(0, h), h)          # raises
    look("error, irq_en_error", True)
    p.wr(R("STATUS"), RM.STATUS_ERROR.mask())
    look("W1C error", False)
    p.wr(R("CONTROL"), 0x6)
    a.execute("BIND", a.spm(2), a.spm(0), a.spm(1), h)
    look("done, both enables", True)
    a.execute("SIM", a.spm(2), a.spm(0), a.spm(0, h), h)           # raises
    look("error, both enables", True)
    p.wr(R("STATUS"), STATUS_W1C)
    look("all flags cleared", False)
    a.soft_reset()
    p.wr(R("CONTROL"), 0)
    a.irq_teardown()
    r = go(ctx, p, "irq")
    if r is None:
        return
    bad = []
    seen = []
    for what, line, hp, hs, hc in steps:
        pend = a.irq_is_pending(r, hp)
        seen.append(int(pend))
        if pend != line:
            bad.append("%s: pending %d (expected %d), STATUS %s, CONTROL 0x%X" % (
                what, pend, line, fstr(r.val(hs)), r.val(hc)))
    ctx.record("irq", verdict(not bad),
               "GIC SPI %d (IRQ_F2P[%d]) set-pending bit over %d steps: %s (expected %s); "
               "ICDICFR word 0x%08X%s" % (
                   a.irq_id, a.irq_id - 61, len(steps), "".join(map(str, seen)),
                   "".join(str(int(s[1])) for s in steps), r.val(icfr),
                   ": " + "; ".join(bad) if bad else ""),
               hypothesis="irq_o = (done and irq_en_done) or (error and irq_en_error), a level "
                          "on IRQ_F2P[2]; clearing the flag or the enable lowers it")


# -- streams -------------------------------------------------------------------------------------
def t_tlast_mismatch(ctx: Context) -> None:
    p, a = new(ctx)
    row = a.row
    xs = [a.load(a.spm(1), np.full(16 * row // 4, SENT, np.uint32))]
    out = {}

    def memld(addr, wsize, words, exp):
        idle = a._pre()
        a.set("WSIZE", wsize)
        a.set("RS1", addr)
        ins = a._issue("MEMLD", idle)
        ins.expect = exp
        if words is not None:
            src = a.tx_put(words)
            a.mm2s_start(src, 4 * words.size)
            dm = a.mm2s_wait()
        else:
            dm = None
        a._wait(ins, timeout_us=2000)
        return ins, dm

    tl = isa.Exception_(RM.ExcCode.TLAST_MISMATCH, RM.ExcOperand.WSIZE)
    short = rand_words(ctx.rng, 2 * row // 4)
    out["short"] = memld(a.spm(1), 4 * row, short, tl)
    long_ = rand_words(ctx.rng, 6 * row // 4)
    out["long"] = memld(a.spm(1, 8 * row), 4 * row, long_, tl)
    out["leftover"] = memld(a.spm(2), 2 * row, None, None)        # takes the 2 beats left
    st = a.store(a.spm(1), 16 * row)
    st2 = a.store(a.spm(2), 2 * row)
    out["long2"] = memld(a.spm(3), 4 * row, rand_words(ctx.rng, 6 * row // 4), tl)
    a.stream_reset()
    fresh = rand_words(ctx.rng, 4 * row // 4)
    lx = a.load(a.spm(3), fresh)
    st3 = a.store(a.spm(3), 4 * row)
    r = go(ctx, p, "tlast_mismatch")
    if r is None:
        return
    bad = a.check(r, [v[0] for v in out.values()])
    g = r.words(st.name).reshape(16, row // 4)
    exp = np.full((16, row // 4), SENT, np.uint32)
    exp[0:2] = short.reshape(2, -1)
    exp[8:12] = long_.reshape(6, -1)[:4]
    data_ok = np.array_equal(g, exp)
    left_ok = np.array_equal(r.words(st2.name), long_[4 * row // 4:])
    rec_ok = lx.ok(r) and st3.ok(r) and np.array_equal(r.words(st3.name), fresh)
    dmas = [v[1] for v in out.values() if v[1] is not None]
    dma_ok = all(d.ok(r) for d in dmas)
    ok = not bad and data_ok and left_ok and rec_ok and dma_ok
    ctx.record("tlast_mismatch", verdict(ok),
               "packet of 2 rows for WSIZE 4 rows and packet of 6 rows for WSIZE 4 rows: "
               "TLAST_MISMATCH(MEMLD, WSIZE), core idle %s; the beats received written, the rest "
               "untouched %s; the 2 beats left in the stream taken by the next MEMLD (documented) "
               "%s; after the stream reset (DMA, GPIO, DMA) a load is exact %s%s" % (
                   not bad, data_ok, left_ok, rec_ok, "; " + "; ".join(bad) if bad else ""),
               hypothesis="MEMLD stops at the first of TLAST and WSIZE and raises TLAST_MISMATCH "
                          "if they differ; extra beats stay in the stream until the stream path "
                          "is reset")


def t_whole_bank_transfers(ctx: Context) -> None:
    p, a = new(ctx)
    n = a.bank_bytes
    data = [rand_words(ctx.rng, n // 4) for _ in range(a.spm_num)]
    pairs = []
    for b in range(a.spm_num):
        src = a.tx_put(data[b])
        lx = a._load_from(a.spm(b), src, n, "safe", 0)
        pairs.append((lx, a.store(a.spm(b), n)))
    r = go(ctx, p, "whole_bank_transfers")
    if r is None:
        return
    good = sum(1 for (lx, sx), d in zip(pairs, data)
               if lx.ok(r) and sx.ok(r) and np.array_equal(r.words(sx.name), d))
    bad = [lx.describe(r) + " / " + sx.describe(r) for lx, sx in pairs
           if not (lx.ok(r) and sx.ok(r))]
    ctx.record("whole_bank_transfers", verdict(good == a.spm_num),
               "%d/%d banks: one MEMLD and one MEMSTR of %d B (the whole bank, WSIZE = RSIZE = "
               "2^ADDR_WIDTH) exact%s" % (good, a.spm_num, n, ": " + "; ".join(bad) if bad
                                          else ""),
               hypothesis="a footprint ending exactly at the end of the bank is legal (N4 fixed "
                          "for transfers)")


def t_gpio_reset(ctx: Context) -> None:
    """The GPIO bit of the v2 block design: core and both FIFOs; the register file stays."""
    p, a = new(ctx)
    R = a.reg
    row = a.row
    a.set("TEST", 0x600D)
    a.set("RS1", a.spm(2, row))
    p.wr(R("CONTROL"), 0x2)
    raw(a, "BIND", a.spm(2), a.spm(0), a.spm(0, row), row)          # error, EXC kept
    before = p.rdblk(ctx.cfg.accel["base"], 32)
    # stale beats in the PS->PL FIFO: an MM2S without a MEMLD
    stale = rand_words(ctx.rng, 4 * row // 4)
    a.mm2s_start(a.tx_put(stale), 4 * row)
    dm = a.mm2s_wait()
    a.gpio_reset()
    after = p.rdblk(ctx.cfg.accel["base"], 32)
    fresh = rand_words(ctx.rng, 4 * row // 4)
    lx = a.load(a.spm(3), fresh)
    sx = a.store(a.spm(3), 4 * row)
    p.wr(R("CONTROL"), 0)
    r = go(ctx, p, "gpio_reset")
    if r is None:
        return
    b = [int(v) for v in r[before]]
    c = [int(v) for v in r[after]]
    same = b == c
    data_ok = lx.ok(r) and sx.ok(r) and np.array_equal(r.words(sx.name), fresh)
    ctx.record("gpio_reset", verdict(same and data_ok and dm.ok(r)),
               "GPIO bit 0 pulse: the 32 registers unchanged (operands, STATUS error, EXC_*, "
               "CONTROL, TEST, PERF) %s%s; 4 stale beats in the PS->PL FIFO dropped, the next "
               "load exact %s" % (same, "" if same else " (changed: %s)" % [
                   "0x%02X" % (4 * i) for i in range(32) if b[i] != c[i]], data_ok),
               hypothesis="STREAM_RESET=gpio: GPIO bit 0 low resets the core (rst_ni) and both "
                          "AXI-Stream FIFOs; the register file is on the AXI reset")


def t_stream_reset_order(ctx: Context) -> None:
    """Stale PL->PS beats (a MEMSTR with no S2MM armed), then a reset of the stream path, then
    a clean MEMSTR: the S2MM must get exactly the new packet. The recovery of the driver
    (``stream_reset``: DMA, GPIO, DMA) must work; the order DMA then GPIO alone is measured
    (info): a running, idle S2MM takes the first waiting beats into its own buffer."""
    res = {}
    for variant in ("dma_then_gpio", "gpio_then_dma", "stream_reset"):
        for nstale in (4, 64):
            p, a = new(ctx)
            row = a.row
            old = rand_words(ctx.rng, nstale * row // 4)
            fresh = rand_words(ctx.rng, 8 * row // 4)
            xs = [a.load(a.spm(0), old), a.load(a.spm(1), fresh)]
            p.wr(a.reg("STATUS"), STATUS_W1C)
            a.set("RSIZE", nstale * row)
            a.set("RS1", a.spm(0))
            a.set("INSTR", ctx.cfg.op("MEMSTR"))
            p.delay_us(50)
            if variant == "dma_then_gpio":
                a.dma_reset()
                a.gpio_reset()
            elif variant == "gpio_then_dma":
                a.gpio_reset()
                a.dma_reset()
            else:
                a.stream_reset()
            x = a.store(a.spm(1), 8 * row)
            a.pl_reset()
            r = go(ctx, p, "stream_reset_order")
            if r is None:
                return
            ok = x.ok(r) and np.array_equal(r.words(x.name), fresh) and all(y.ok(r) for y in xs)
            res[(variant, nstale)] = ok
    ok = all(v for (k, _), v in res.items() if k == "stream_reset")
    text = "; ".join("%s after %d stale rows: %s" % (k, n, "clean" if v else "STALE BEATS")
                     for (k, n), v in sorted(res.items()))
    ctx.record("stream_reset_order", verdict(ok),
               "%s" % text,
               hypothesis="the recovery of the stream path (DMA reset, GPIO = core and both "
                          "FIFOs, DMA reset) leaves no stale beat; DMA then GPIO alone does not "
                          "always (the S2MM buffer keeps the first beats)",
               details={"%s/%d" % k: v for k, v in res.items()})


TESTS = (("identity", t_identity), ("reset_values", t_reset_values),
         ("rw_registers", t_rw_registers), ("bus_errors", t_bus_errors),
         ("status_flags", t_status_flags), ("ordering", t_ordering),
         ("reject_while_busy", t_reject_while_busy), ("exceptions", t_exceptions),
         ("exception_no_restart", t_no_restart), ("illegal_instruction", t_illegal_instruction),
         ("first_exception_kept", t_first_exception_kept), ("soft_reset", t_soft_reset),
         ("perf_counters", t_perf_counters), ("search_registers", t_search_registers),
         ("irq", t_irq), ("tlast_mismatch", t_tlast_mismatch),
         ("whole_bank_transfers", t_whole_bank_transfers), ("gpio_reset", t_gpio_reset),
         ("stream_reset_order", t_stream_reset_order))


def run(ctx: Context) -> None:
    ctx.tags = {}
    for name, fn in TESTS:
        ctx.guarded(name, fn)


_ = (busy_cycles,)
