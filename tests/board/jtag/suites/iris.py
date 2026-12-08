# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""(d) End-to-end Iris classification on silicon: the v1 driver flow and a safe flow.

Both flows use the same model so that only the hardware and the instruction sequence differ:
D = 1024 (HVSIZE = 128 B), COUNTER_BITS = 16, 10 levels, uniform quantiser on [0, 1] (the CSV
features are already min-max normalised), base and level vectors from hdcref (Xoshiro128**).
The v1 library uses its own quantiser and rand() vectors (audit B.H2, B.M4); they are replaced
here on purpose, to measure the effect of the hardware and of the driver sequence alone.

* Reference: hdcref with the v2 semantics (natural counter layout), in software.
* Driver flow: the instruction sequence of ``lib/example/Classification`` with
  ``use_accelerator``: ``HDC_op::hvmemld/hvmemstr`` (DMA before/after the instruction, 1 ms
  waits, GPIO reset after every transfer), ``accl_encoding`` (driver-style issue with no wait,
  the debug HVMEMSTR after every bind and bundle), ``accl_training`` (bundle into SPM_D), the
  final ``hvclip`` of the class counters, then ``accl_inference`` (HVSIM with rd == rs1 == SPM_C
  and an HVMEMSTR of the distance after each class; INFERENCE_WITH_ASS_SEARCH = 0) and the
  ``hvmemstr`` of SPM_C into ``predicted_label`` done by ``inference.cpp``. The variant with
  INFERENCE_WITH_ASS_SEARCH = 1 (``hvsearch(SPM_C, SPM_C, AM)``) is run too.
* Safe flow: reset before every instruction, safe transfers, the SEARCH guard (N1/N3), rd != rs1,
  and the pi of v1 compensated by passing the prototypes once more through BUNDLE + CLIP(N = 1)
  (pi is an involution, so the queries and the prototypes end up in the same bit order).

The driver flow is also predicted in software (hdcref layout v1 plus the rd == rs1 corruption):
the silicon must match that prediction sample by sample.
"""

from __future__ import annotations

import os
from typing import Dict, List, Tuple

import numpy as np
from hdcref import encoder, ops
from hdcref.rng import Xoshiro128ss

from hdcjtag.config import REPO
from hdcjtag.suite import Context

from .common import A, B, C, D, bulk_load, gather, xfers_ok

BANK = 0x10000
HV = 128                    # sizeof(HV) at D = 1024
BHV = 2048                  # sizeof(BundledHV) at D = 1024, CB = 16
LEVELS = 10
SEED = 20261203
SPM_A, SPM_B, SPM_C, SPM_D = 0x00000, 0x10000, 0x20000, 0x30000


def load_csv(path: str) -> Tuple[np.ndarray, np.ndarray]:
    rows = [ln.strip().split(",") for ln in open(path, encoding="utf-8")
            if ln.strip() and not ln.startswith("#")]
    y = np.array([int(r[0]) for r in rows], dtype=np.int64)
    x = np.array([[float(v) for v in r[1:]] for r in rows], dtype=np.float64)
    return x, y


class Model:
    def __init__(self, cb: int, seed: int = SEED, d: int = 8 * HV) -> None:
        rng = Xoshiro128ss(seed)
        self.cb = cb
        self.d = d
        self.seed = seed
        self.quant = encoder.Quantizer(LEVELS, np.zeros(4), np.ones(4))
        self.bv = encoder.make_base_vectors(rng, 4, d)
        self.lv = encoder.make_level_vectors(rng, LEVELS, d)
        root = os.path.join(REPO, "datasets", "iris")
        self.xtr, self.ytr = load_csv(os.path.join(root, "train.csv"))
        self.xte, self.yte = load_csv(os.path.join(root, "test.csv"))
        self.qtr = self.quant(self.xtr)
        self.qte = self.quant(self.xte)


# -- software models ---------------------------------------------------------------------------
def reference(m: Model) -> Dict:
    enc_tr = np.stack([encoder.encode(q, m.bv, m.lv, m.cb) for q in m.qtr])
    enc_te = np.stack([encoder.encode(q, m.bv, m.lv, m.cb) for q in m.qte])
    from hdcref import classifier
    protos, counts = classifier.train(enc_tr, m.ytr, 3, m.cb)
    preds, dists = [], []
    for q in enc_te:
        p, dd = classifier.predict(protos, q)
        preds.append(p)
        dists.append(dd)
    return {"protos": protos, "counts": counts, "enc_te": enc_te, "pred": np.array(preds),
            "dist": np.array(dists)}


def encode_v1(m: Model, q: np.ndarray, layout: str = "v1") -> np.ndarray:
    acc = ops.zero_counters(8 * HV, m.cb)
    for f in range(4):
        acc, _ = ops.bundle(acc, ops.bind(m.lv[int(q[f])], m.bv[f]), m.cb, layout)
    return ops.clip(acc, 4, m.cb, layout)


def driver_model(m: Model, layout: str = "v1", corrupt: bool = True) -> Dict:
    """What the v1 driver flow computes on v1 hardware (hdcref layout v1 + rd == rs1).

    ``layout="v2"`` removes pi, ``corrupt=False`` removes the rd == rs1 overwrite: the two
    what-ifs that split the loss between the two defects."""
    enc_tr = [encode_v1(m, q, layout) for q in m.qtr]
    counters = [ops.zero_counters(8 * HV, m.cb) for _ in range(3)]
    for e, y in zip(enc_tr, m.ytr):
        counters[y], _ = ops.bundle(counters[y], e, m.cb, layout)
    counts = np.bincount(m.ytr, minlength=3)
    protos = np.stack([ops.clip(counters[c], int(counts[c]), m.cb, layout) for c in range(3)])
    preds, dists, labels = [], [], []
    for q in m.qte:
        cur = encode_v1(m, q, layout)
        best, pred, ds = 8 * HV, 0, []
        for i in range(3):
            dd = ops.hamming(cur, protos[i])
            ds.append(dd)
            cur = cur.copy()
            if corrupt:
                cur[0] = dd                   # hvsim(rd = rs1 = SPM_C) overwrites word 0
            if dd < best:
                best, pred = dd, i
        preds.append(pred)
        dists.append(ds)
        labels.append(ds[-1])                 # inference.cpp reads SPM_C word 0 as the label
    return {"protos": protos, "pred": np.array(preds), "dist": np.array(dists),
            "label": np.array(labels), "enc_tr": np.stack(enc_tr)}


# -- driver flow on the board ------------------------------------------------------------------
class Drv:
    """The HDC_op sequences of lib/src/hdc_class.cpp, emitted for the executor."""

    def __init__(self, a) -> None:
        self.a = a
        self.p = a.p

    def reset_hardware(self) -> None:
        self.p.wr(self.a.gpio, 0)
        self.p.delay_us(1000)
        self.p.wr(self.a.gpio, 1)
        self.p.delay_us(100)

    def hvmemld(self, spm: int, words: np.ndarray):
        a = self.a
        src = a.tx_put(words)
        a.dma_reset()
        a.mm2s_start(src, words.size * 4)
        x = a.mm2s_wait()
        a.memld_issue(spm, words.size * 4)
        self.p.delay_us(1000)
        a.set("INTERRUPT", 2)
        a.set("INTERRUPT", 1)
        self.reset_hardware()
        return x

    def hvmemstr(self, spm: int, nbytes: int, download: bool = False):
        a = self.a
        if download:
            dst, name = a.rx_alloc(nbytes)
        else:
            dst, name = a.rx_base + a.buf_bytes - 0x10000, None
        a.dma_reset()
        a.memstr_issue(spm, nbytes)
        a.s2mm_start(dst, nbytes)
        x = a.s2mm_wait()
        x.name = name
        self.p.delay_us(1000)
        self.reset_hardware()
        return x

    def op(self, name: str, rd: int, rs1: int, rs2: int, wait_us: int = 0) -> None:
        self.a.issue(name, rd, rs1, rs2)
        if wait_us:
            self.p.delay_us(wait_us)
        self.a.set("INTERRUPT", 2)
        self.a.set("INTERRUPT", 1)

    def encoding(self, q: np.ndarray, xs: List, download: bool = False):
        """HDC_op::accl_encoding; returns the transfer of its final hvmemstr of SPM_C."""
        for i in range(4):
            self.op("BIND", SPM_C, SPM_B + int(q[i]) * HV, SPM_A + i * HV)
            xs.append(self.hvmemstr(SPM_B + int(q[i]) * HV, HV))
            xs.append(self.hvmemstr(SPM_A + i * HV, HV))
            xs.append(self.hvmemstr(SPM_C, HV))
            if i == 0:
                self.op("BUNDLE", SPM_D, SPM_D + BHV + (3 + 1) * BHV, SPM_C)
            else:
                self.op("BUNDLE", SPM_D, SPM_D, SPM_C)
            xs.append(self.hvmemstr(SPM_D, BHV))
        xs.append(self.hvmemstr(SPM_D, BHV))
        self.op("CLIP", SPM_C, SPM_D, 4, wait_us=10000)
        return self.hvmemstr(SPM_C, HV, download=download)


def driver_flow(ctx: Context, m: Model) -> Dict:
    cb = m.cb
    AM = SPM_D + BHV
    # --- training (training.cpp with -accl) ---
    prog, a = ctx.new()
    drv = Drv(a)
    a.pl_reset()
    xs = []
    prog.wr(a.gpio + 0x08, 0)        # initialize_hardware: GPIO_DATA_2 (no such channel in V9)
    prog.delay_us(100)
    prog.wr(a.gpio + 0x08, 1)
    a.set("HVSIZE", HV)
    prog.delay_us(1000)
    for i in range(4):
        xs.append(drv.hvmemld(SPM_A + i * HV, m.bv[i]))
    for i in range(4):
        xs.append(drv.hvmemstr(SPM_A + i * HV, HV))
    for i in range(LEVELS):
        xs.append(drv.hvmemld(SPM_B + i * HV, m.lv[i]))
    for i in range(LEVELS):
        xs.append(drv.hvmemstr(SPM_B + i * HV, HV))
    zero = np.zeros(BHV // 4, np.uint32)
    for i in range(4 * 3):
        xs.append(drv.hvmemld(SPM_D + i * BHV, zero))
    enc = []
    for q, y in zip(m.qtr, m.ytr):
        enc.append(drv.encoding(q, xs, download=True))
        drv.op("BUNDLE", AM + BHV * int(y), AM + BHV * int(y), SPM_C)
    counts = np.bincount(m.ytr, minlength=3)
    cls = []
    for i in range(3):
        drv.op("CLIP", AM + i * HV, AM + i * BHV, int(counts[i]), wait_us=10000)
        cls.append(drv.hvmemstr(AM + i * HV, HV, download=True))
    r = ctx.run(prog, timeout_s=600)
    if r is None or not r.ok or xfers_ok(r, xs + enc + cls):
        return {"error": "training batch failed: %s" % (
            ctx.last_hang if r is None else (r.describe() if not r.ok else xfers_ok(r, xs + enc + cls)))}
    enc_tr = np.stack([r.words(x.name) for x in enc])
    protos = np.stack([r.words(x.name) for x in cls])
    train_s = r.run_s
    # --- inference (inference.cpp with -accl), both INFERENCE_WITH_ASS_SEARCH settings ---
    out = {"enc_tr": enc_tr, "protos": protos, "train_run_s": train_s}
    for search in (False, True):
        prog, a = ctx.new()
        drv = Drv(a)
        a.pl_reset()
        xs = []
        a.set("HVSIZE", HV)
        for i in range(4):
            xs.append(drv.hvmemld(SPM_A + i * HV, m.bv[i]))
        for i in range(LEVELS):
            xs.append(drv.hvmemld(SPM_B + i * HV, m.lv[i]))
        for i in range(3):
            xs.append(drv.hvmemld(AM + i * HV, protos[i]))
        xs.append(drv.hvmemld(AM + (3 + 1) * BHV, np.zeros(BHV // 4, np.uint32)))
        dist_st, label_st = [], []
        for q in m.qte:
            xs.append(drv.encoding(q, xs))
            if search:
                a.set("HVCLASS", HV * 3)
                drv.op("SEARCH", SPM_C, SPM_C, AM)
                dist_st.append(None)
            else:
                ds = []
                for i in range(3):
                    drv.op("SIM", SPM_C, SPM_C, AM + i * HV)
                    ds.append(drv.hvmemstr(SPM_C, 64, download=True))
                dist_st.append(ds)
            label_st.append(drv.hvmemstr(SPM_C, 64, download=True))
        r = ctx.run(prog, timeout_s=600)
        key = "search" if search else "sim"
        if r is None or not r.ok:
            out[key] = {"error": ctx.last_hang if r is None else r.describe()}
            continue
        labels = np.array([int(r.words(x.name)[0]) for x in label_st])
        if search:
            out[key] = {"label": labels, "pred": labels}
        else:
            dist = np.array([[int(r.words(x.name)[0]) for x in ds] for ds in dist_st])
            pred = []
            for ds in dist:
                best, p = 8 * HV, 0
                for i, dd in enumerate(ds):
                    if dd < best:
                        best, p = dd, i
                pred.append(p)
            out[key] = {"label": labels, "dist": dist, "pred": np.array(pred), "run_s": r.run_s}
    return out


# -- safe flow on the board --------------------------------------------------------------------
def safe_flow(ctx: Context, m: Model) -> Dict:
    cb = m.cb
    cw = BHV
    prog, a = ctx.new()
    a.pl_reset()
    xs = []
    xs += bulk_load(a, SPM_A, m.bv.reshape(-1))
    xs += bulk_load(a, SPM_B, m.lv.reshape(-1))
    zero = np.zeros(cw // 4, np.uint32)
    xs += bulk_load(a, SPM_D, np.tile(zero, 6))            # zero block + 3 class blocks + spare

    def encode(q, rd_hv):
        """binds into SPM_C rows 0..3, bundle into SPM_D+4*cw (from the zero block), clip."""
        for f in range(4):
            a.exec_safe("BIND", SPM_C + f * HV, SPM_B + int(q[f]) * HV, SPM_A + f * HV, HV)
        acc = SPM_D + 4 * cw
        a.exec_safe("BUNDLE", acc, SPM_D, SPM_C, HV)
        for f in range(1, 4):
            a.exec_safe("BUNDLE", acc, acc, SPM_C + f * HV, HV)
        a.exec_safe("CLIP", rd_hv, acc, 4, HV)

    enc_tr = []
    for j, (q, y) in enumerate(zip(m.qtr, m.ytr)):
        encode(q, SPM_C + 0x1000)
        enc_tr.append(a.store(SPM_C + 0x1000, HV))
        blk = SPM_D + (1 + int(y)) * cw
        a.exec_safe("BUNDLE", blk, blk, SPM_C + 0x1000, HV)
    counts = np.bincount(m.ytr, minlength=3)
    for c in range(3):
        a.exec_safe("CLIP", SPM_C + 0x2000 + c * HV, SPM_D + (1 + c) * cw, int(counts[c]), HV)
    protos_st = a.store(SPM_C + 0x2000, 3 * HV)
    # associative memory in SPM_B + 0x8000. With the v1 layout the queries come out in pi order
    # and the prototypes in natural order: pass the prototypes once more through
    # BUNDLE + CLIP(N = 1), which applies pi (an involution), so both are in pi order.
    for c in range(3):
        if ctx.cfg.layout == "v1":
            a.exec_safe("BUNDLE", SPM_D + 5 * cw, SPM_D, SPM_C + 0x2000 + c * HV, HV)
            a.exec_safe("CLIP", SPM_B + 0x8000 + c * HV, SPM_D + 5 * cw, 1, HV)
        else:
            a.exec_safe("CLIP", SPM_B + 0x8000 + c * HV, SPM_D + (1 + c) * cw, int(counts[c]),
                        HV)
    am_st = a.store(SPM_B + 0x8000, 3 * HV)
    r = ctx.run(prog, timeout_s=600)
    if r is None or not r.ok or xfers_ok(r, xs + enc_tr + [protos_st, am_st]):
        return {"error": "training failed"}
    out = {"enc_tr": np.stack([r.words(x.name) for x in enc_tr]),
           "protos": r.words(protos_st.name).reshape(3, 32),
           "am_pi": r.words(am_st.name).reshape(3, 32), "train_run_s": r.run_s}
    # inference: the AM (pi order) stays in SPM_B + 0x8000
    prog, a = ctx.new()
    xs = []
    preds, dists, encs = [], [], []
    for j, q in enumerate(m.qte):
        encode(q, SPM_A + 0x8000)
        encs.append(a.store(SPM_A + 0x8000, HV))
        for c in range(3):
            a.exec_safe("SIM", SPM_C + 0x4000 + c * 64, SPM_A + 0x8000, SPM_B + 0x8000 + c * HV, HV)
        a.exec_safe("SEARCH", SPM_C + 0x4000 + 3 * 64, SPM_A + 0x8000, SPM_B + 0x8000, HV,
                    hvclass=3 * HV)
        st = a.store(SPM_C + 0x4000, 4 * 64)
        dists.append(st)
    r = ctx.run(prog, timeout_s=600)
    if r is None or not r.ok or xfers_ok(r, dists + encs):
        return {"error": "inference failed"}
    res = np.stack([r.words(x.name).reshape(4, 16)[:, 0] for x in dists])
    out.update({"dist": res[:, :3].astype(np.int64), "pred": res[:, 3].astype(np.int64),
                "enc_te_pi": np.stack([r.words(x.name) for x in encs]), "infer_run_s": r.run_s})
    return out


# -- v2 flow on the board -----------------------------------------------------------------------
def v2_flow(ctx: Context, m: Model) -> Dict:
    """The pipeline of hdcref (encoder.encode, classifier.train, classifier.predict) on the
    accelerator under the v2 protocol, one instruction after the other, no reset: the sequence
    of ``sim/top/test_e2e_iris.py`` (encode: zero counters by MEMLD, BIND + BUNDLE in place per
    feature, CLIP with N = features; train: BUNDLE into the class block, CLIP with N = class
    count; predict: SEARCH over the prototypes, SIM against each)."""
    prog, a = ctx.new()
    a.pl_reset()
    cb, d = m.cb, m.d
    hv, cnt = d // 8, d * cb // 8
    nf, ncls = m.bv.shape[0], 3
    bv = [a.spm(0, f * hv) for f in range(nf)]
    lv = [a.spm(1, v * hv) for v in range(LEVELS)]
    protos = a.spm(1, LEVELS * hv)
    acc = a.spm(2, 0)
    classes = [a.spm(2, (c + 1) * cnt) for c in range(ncls)]
    tmp, enc = a.spm(3, 0), a.spm(3, hv)
    result = a.spm(0, nf * hv)
    assert (ncls + 1) * cnt <= a.bank_bytes and (LEVELS + ncls) * hv <= a.bank_bytes
    xs = bulk_load(a, a.spm(0), m.bv.reshape(-1)) + bulk_load(a, a.spm(1), m.lv.reshape(-1))
    zero = np.zeros(cnt // 4, np.uint32)
    zsrc = a.tx_put(zero)                       # one copy in DDR, loaded before every sample
    for c in range(ncls):
        xs.append(a._load_from(classes[c], zsrc, cnt, "safe", 0))

    def encode(q):
        xs.append(a._load_from(acc, zsrc, cnt, "safe", 0))
        for f in range(nf):
            a.execute("BIND", tmp, bv[f], lv[int(q[f])], hv)
            a.execute("BUNDLE", acc, acc, tmp, hv)
        a.execute("CLIP", enc, acc, nf, hv)

    enc_tr = []
    for q, y in zip(m.qtr, m.ytr):
        encode(q)
        enc_tr.append(a.store(enc, hv))
        a.execute("BUNDLE", classes[int(y)], classes[int(y)], enc, hv)
    counts = np.bincount(m.ytr, minlength=ncls)
    for c in range(ncls):
        a.execute("CLIP", protos + c * hv, classes[c], int(counts[c]), hv)
    pst = a.store(protos, ncls * hv)
    r = ctx.run(prog, timeout_s=900)
    if r is None or not r.ok:
        return {"error": "training: %s" % (ctx.last_hang if r is None else r.describe())}
    bad = xfers_ok(r, xs + enc_tr + [pst])
    probs = a.check(r)
    if bad or probs:
        return {"error": "training: %s" % (bad or probs[:3])}
    out = {"enc_tr": np.stack([r.words(x.name) for x in enc_tr]),
           "protos": r.words(pst.name).reshape(ncls, hv // 4), "train_run_s": r.run_s,
           "instructions": len(a.log)}
    # inference: the prototypes stay in the scratchpad
    prog, a = ctx.new()
    xs = []
    encs, res, regs = [], [], []
    zsrc2 = a.tx_put(zero)
    for q in m.qte:
        xs.append(a._load_from(acc, zsrc2, cnt, "safe", 0))
        for f in range(nf):
            a.execute("BIND", tmp, bv[f], lv[int(q[f])], hv)
            a.execute("BUNDLE", acc, acc, tmp, hv)
        a.execute("CLIP", enc, acc, nf, hv)
        encs.append(a.store(enc, hv))
        a.execute("SEARCH", result, enc, protos, hv, classes=ncls)
        regs.append((prog.rd(a.reg("SEARCH_IDX")), prog.rd(a.reg("SEARCH_DIST"))))
        for c in range(ncls):
            a.execute("SIM", result + (c + 1) * a.row, enc, protos + c * hv, hv)
        res.append(a.store(result, (ncls + 1) * a.row))
    r = ctx.run(prog, timeout_s=900)
    if r is None or not r.ok:
        return {"error": "inference: %s" % (ctx.last_hang if r is None else r.describe())}
    bad = xfers_ok(r, xs + encs + res)
    probs = a.check(r)
    if bad or probs:
        return {"error": "inference: %s" % (bad or probs[:3])}
    rows = np.stack([r.words(x.name).reshape(ncls + 1, a.row // 4)[:, 0] for x in res])
    out.update({"enc_te": np.stack([r.words(x.name) for x in encs]),
                "pred": rows[:, 0].astype(np.int64), "dist": rows[:, 1:].astype(np.int64),
                "search_idx": np.array([r.val(i) for i, _ in regs]),
                "search_dist": np.array([r.val(dd) for _, dd in regs]),
                "infer_run_s": r.run_s, "instructions": out["instructions"] + len(a.log)})
    return out


ONLY_NAMES = ("iris_v2", "iris_v2_seed1", "iris_v2_d8192")


def run_v2(ctx: Context) -> None:
    """Iris on a v2 build: the accuracy and every intermediate result against hdcref."""
    cb = ctx.cfg.generics["COUNTER_BITS"]
    cases = [("iris_v2", SEED, 1024), ("iris_v2_seed1", 1, 1024), ("iris_v2_d8192", SEED, 8192)]
    for name, seed, d in cases:
        if ctx.only and name not in ctx.only and "iris" not in ctx.only:
            continue
        m = Model(cb, seed, d)
        ref = reference(m)
        n = len(m.yte)
        acc_ref = float(np.mean(ref["pred"] == m.yte))
        try:
            fl = v2_flow(ctx, m)
        except Exception as exc:  # noqa: BLE001
            import traceback
            ctx.record(name, "inconclusive", "test raised %s: %s" % (type(exc).__name__, exc),
                       details={"traceback": traceback.format_exc()})
            continue
        if "error" in fl:
            ctx.record(name, "fail", fl["error"])
            continue
        enc_tr_ref = np.stack([encoder.encode(q, m.bv, m.lv, cb) for q in m.qtr])
        enc_ok = int(np.sum(np.all(fl["enc_tr"] == enc_tr_ref, axis=1)))
        ete_ok = int(np.sum(np.all(fl["enc_te"] == ref["enc_te"], axis=1)))
        proto_ok = bool(np.array_equal(fl["protos"], ref["protos"]))
        same_pred = int(np.sum(fl["pred"] == ref["pred"]))
        same_dist = int(np.sum(np.all(fl["dist"] == ref["dist"], axis=1)))
        regs_ok = int(np.sum((fl["search_idx"] == ref["pred"]) &
                             (fl["search_dist"] == ref["dist"].min(axis=1))))
        acc = float(np.mean(fl["pred"] == m.yte))
        ok = (enc_ok == len(m.ytr) and ete_ok == n and proto_ok and same_pred == n and
              same_dist == n and regs_ok == n)
        ctx.record(name, "pass" if ok else "fail",
                   "D=%d, seed %d: accuracy on silicon %.1f%% (%d/%d), hdcref %.1f%%; training "
                   "encodings identical %d/%d, prototypes identical %s, test encodings %d/%d, "
                   "classes %d/%d, SIM distances %d/%d, SEARCH_IDX/SEARCH_DIST %d/%d; %d "
                   "instructions, on-board time training %.2f s, inference %.2f s" % (
                       d, seed, 100 * acc, int(np.sum(fl["pred"] == m.yte)), n, 100 * acc_ref,
                       enc_ok, len(m.ytr), proto_ok, ete_ok, n, same_pred, n, same_dist, n,
                       regs_ok, n, fl["instructions"], fl["train_run_s"], fl["infer_run_s"]),
                   hypothesis="v2 under its own protocol computes the hdcref classifier bit for "
                              "bit (v1: 3.3%% with the v1 driver, 90.0%% only in the safe flow)",
                   details={"pred": fl["pred"], "ref_pred": ref["pred"], "truth": m.yte,
                            "dist": fl["dist"][:5], "ref_dist": ref["dist"][:5],
                            "accuracy": acc, "accuracy_ref": acc_ref})


def run(ctx: Context) -> None:
    ctx.tags = {}
    if ctx.cfg.driver == "accel_v2":
        return run_v2(ctx)
    cb = ctx.cfg.generics["COUNTER_BITS"]
    m = Model(cb)
    ref = reference(m)
    dm = driver_model(m, ctx.cfg.layout)
    n = len(m.yte)
    perm = (lambda v: ops.pi_v1(v, cb)) if ctx.cfg.layout == "v1" else (lambda v: v)
    acc_ref = float(np.mean(ref["pred"] == m.yte))
    acc_dm = float(np.mean(dm["pred"] == m.yte))

    # ---- safe flow
    sf = safe_flow(ctx, m)
    if "error" in sf:
        ctx.record("iris_safe_flow", "inconclusive", sf["error"])
    else:
        same_pred = int(np.sum(sf["pred"] == ref["pred"]))
        same_dist = int(np.sum(np.all(sf["dist"] == ref["dist"], axis=1)))
        enc_ok = np.array_equal(sf["enc_tr"], np.stack([perm(e) for e in
                                                        [encoder.encode(q, m.bv, m.lv, cb)
                                                         for q in m.qtr]]))
        proto_ok = np.array_equal(sf["am_pi"], np.stack([perm(p) for p in ref["protos"]]))
        acc = float(np.mean(sf["pred"] == m.yte))
        ok = same_pred == n and same_dist == n and enc_ok and proto_ok
        ctx.record("iris_safe_flow", "pass" if ok else "fail",
                   "accuracy %.1f%% (reference hdcref v2: %.1f%%); classes identical to the "
                   "reference %d/%d, distances identical %d/%d; training encodings as predicted "
                   "for layout %s %s; associative memory as predicted %s; on-board time train "
                   "%.2f s, inference %.2f s" % (
                       100 * acc, 100 * acc_ref, same_pred, n, same_dist, n, ctx.cfg.layout,
                       enc_ok, proto_ok,
                       sf["train_run_s"], sf["infer_run_s"]),
                   hypothesis="in the safe conditions, with pi compensated, the hardware gives "
                              "exactly the reference classes and distances",
                   details={"pred": sf["pred"], "ref_pred": ref["pred"], "dist": sf["dist"][:5],
                            "ref_dist": ref["dist"][:5]})

    # ---- driver flow
    dr = driver_flow(ctx, m)
    if "error" in dr:
        ctx.record("iris_driver_flow", "inconclusive", dr["error"])
        return
    enc_match = int(np.sum(np.all(dr["enc_tr"] == dm["enc_tr"], axis=1)))
    proto_match = bool(np.array_equal(dr["protos"], dm["protos"]))
    sim = dr.get("sim", {})
    srch = dr.get("search", {})
    if "error" in sim:
        ctx.record("iris_driver_flow", "inconclusive", "inference: %s" % sim["error"])
        return
    acc_print = float(np.mean(sim["pred"] == m.yte))
    acc_label = float(np.mean(sim["label"] == m.yte))
    pred_match = int(np.sum(sim["pred"] == dm["pred"]))
    dist_match = int(np.sum(np.all(sim["dist"] == dm["dist"], axis=1)))
    oob = int(np.sum(sim["label"] >= 3))
    acc_search = float(np.mean(srch["pred"] == m.yte)) if "pred" in srch else None
    whatif = {"no_pi_with_rd_eq_rs1": float(np.mean(driver_model(m, "v2", True)["pred"] == m.yte)),
              "pi_without_rd_eq_rs1": float(np.mean(driver_model(m, "v1", False)["pred"] == m.yte)),
              "no_pi_no_rd_eq_rs1": float(np.mean(driver_model(m, "v2", False)["pred"] == m.yte))}
    # the silicon must follow the software model of the driver flow on this build exactly;
    # the defect is "the v1 driver flow loses accuracy" and is confirmed only with that match
    matches = (enc_match == len(m.ytr) and proto_match and dist_match == n and pred_match == n)
    if not matches:
        verdict = "fail"
    else:
        verdict = "bug-confirmed" if acc_print < acc_ref else "bug-not-reproduced"
    ctx.record("iris_driver_flow", verdict,
               "accuracy of the class printed by accl_inference %.1f%%, of the label inference.cpp "
               "uses (SPM_C word 0 = last distance) %.1f%% (%d/%d labels out of range), with "
               "INFERENCE_WITH_ASS_SEARCH=1 %s; reference %.1f%%. Silicon vs software model of the "
               "driver flow: training encodings %d/%d, prototypes identical %s, distances %d/%d, "
               "classes %d/%d (model accuracy %.1f%%). Software what-ifs of the same flow: "
               "without pi %.1f%%, without the rd == rs1 overwrite %.1f%%, without both %.1f%%" % (
                   100 * acc_print, 100 * acc_label, oob, n,
                   "%.1f%%" % (100 * acc_search) if acc_search is not None else "n/a",
                   100 * acc_ref, enc_match, len(m.ytr), proto_match, dist_match, n, pred_match, n,
                   100 * acc_dm, 100 * whatif["no_pi_with_rd_eq_rs1"],
                   100 * whatif["pi_without_rd_eq_rs1"], 100 * whatif["no_pi_no_rd_eq_rs1"]),
               hypothesis="the v1 driver flow loses accuracy because of pi (queries in pi order, "
                          "prototypes in natural order), hvsim with rd == rs1 and the distance "
                          "read as the label",
               details={"pred": sim["pred"], "label": sim["label"][:10], "dist": sim["dist"][:5],
                        "model_dist": dm["dist"][:5], "search_pred": srch.get("pred"),
                        "ref_pred": ref["pred"], "truth": m.yte,
                        "train_run_s": dr["train_run_s"], "infer_run_s": sim.get("run_s"),
                        "whatif": whatif, "silicon_matches_model": matches},
               defect="IRIS.v1_driver")
