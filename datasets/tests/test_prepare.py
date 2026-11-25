# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Offline tests for datasets/prepare.py (fake archives built on the fly)."""

import hashlib
import io
import json
import os
import random
import sys
import zipfile

import numpy as np
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import prepare  # noqa: E402


# --------------------------------------------------------------------------- helpers


def lzw_compress(data, maxbits=12):
    """Minimal `compress(1)` (.Z, block mode) encoder, used to test the decoder."""
    out = bytearray()
    group = []  # codes of the current group, flushed 8 at a time or on width change
    state = {"n_bits": 9}

    def flush():
        nb = state["n_bits"]
        if group:
            value = 0
            for i, c in enumerate(group):
                value |= c << (i * nb)
            out.extend(value.to_bytes(nb, "little"))
            del group[:]

    def emit(code):
        # like compress(1): the width grows lazily, before the code that needs it
        if free - 1 > (1 << state["n_bits"]) - 1 and state["n_bits"] < maxbits:
            flush()
            state["n_bits"] += 1
        group.append(code)
        if len(group) == 8:
            flush()

    table = {bytes([i]): i for i in range(256)}
    free = 257
    w = b""
    for byte in data:
        wc = w + bytes([byte])
        if wc in table:
            w = wc
            continue
        emit(table[w])
        if free < (1 << maxbits):
            table[wc] = free
            free += 1
        else:
            emit(256)  # CLEAR
            flush()
            state["n_bits"] = 9
            table = {bytes([i]): i for i in range(256)}
            free = 257
        w = bytes([byte])
    if w:
        emit(table[w])
    flush_partial = group[:]
    if flush_partial:
        nb = state["n_bits"]
        value = 0
        for i, c in enumerate(flush_partial):
            value |= c << (i * nb)
        nbytes = (len(flush_partial) * nb + 7) // 8
        out.extend(value.to_bytes(nbytes, "little"))
    return b"\x1f\x9d" + bytes([0x80 | maxbits]) + bytes(out)


def make_rows(rng, n_rows, n_feat, labels, fmt="{:.4f}", sep=","):
    rows = []
    for i in range(n_rows):
        feats = [rng.uniform(-1.0, 1.0) for _ in range(n_feat)]
        rows.append((labels[i % len(labels)], feats))
    return rows


def zip_bytes(members):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in members.items():
            z.writestr(name, data)
    return buf.getvalue()


@pytest.fixture()
def fake_site(tmp_path):
    """Builds fake UCI archives under tmp/site and returns (base_url, checksums_path)."""
    rng = random.Random(7)
    site = tmp_path / "site"
    (site / "53").mkdir(parents=True)
    (site / "54").mkdir()
    (site / "240").mkdir()

    # Iris: 3 classes x 10 rows, CRLF line endings and trailing blank line
    names = ["Iris-setosa", "Iris-versicolor", "Iris-virginica"]
    lines = []
    for i in range(30):
        f = ["%.1f" % rng.uniform(0.1, 8.0) for _ in range(4)]
        lines.append(",".join(f + [names[i % 3]]))
    iris = ("\r\n".join(lines) + "\r\n\r\n").encode()
    (site / "53" / "iris.zip").write_bytes(zip_bytes({"iris.data": iris, "iris.names": b"x"}))

    # ISOLET: 26 classes, 5 features, labels written as "k." with ", " separators
    def isolet_text(n_rows):
        out = []
        for i in range(n_rows):
            f = ", ".join("%.4f" % rng.uniform(-1.0, 1.0) for _ in range(5))
            out.append("%s, %d." % (f, i % 26 + 1))
        return ("\n".join(out) + "\n").encode()

    (site / "54" / "isolet.zip").write_bytes(
        zip_bytes(
            {
                "isolet1+2+3+4.data.Z": lzw_compress(isolet_text(260) * 3),
                "isolet5.data.Z": lzw_compress(isolet_text(52)),
            }
        )
    )

    # UCI HAR: nested zip, whitespace separated, scientific notation, 6 classes, 4 features
    def har(n_rows):
        x = []
        y = []
        for i in range(n_rows):
            x.append("  " + "  ".join("%.7e" % rng.uniform(-1.0, 1.0) for _ in range(4)))
            y.append("%d" % (i % 6 + 1))
        return "\n".join(x) + "\n", " " + "\n ".join(y) + "\n"

    xtr, ytr = har(60)
    xte, yte = har(18)
    inner = zip_bytes(
        {
            "UCI HAR Dataset/train/X_train.txt": xtr,
            "UCI HAR Dataset/train/y_train.txt": ytr,
            "UCI HAR Dataset/test/X_test.txt": xte,
            "UCI HAR Dataset/test/y_test.txt": yte,
            "__MACOSX/UCI HAR Dataset/test/._X_test.txt": "junk",
        }
    )
    (site / "240" / "human+activity+recognition+using+smartphones.zip").write_bytes(
        zip_bytes({"UCI HAR Dataset.zip": inner, "UCI HAR Dataset.names": "n"})
    )

    sums = []
    for name, rel in prepare.SOURCES.items():
        data = (site / rel).read_bytes()
        sums.append("%s  %s.zip\n" % (hashlib.sha256(data).hexdigest(), name))
    checks = tmp_path / "checksums.sha256"
    checks.write_text("".join(sums))
    return "file://%s/" % site, checks


def run(tmp_path, base, checks, *extra):
    args = [
        "--base-url", base,
        "--cache", str(tmp_path / "cache"),
        "--out", str(tmp_path / "out"),
        "--checksums", str(checks),
        "--no-shape-check",
    ] + list(extra)  # fmt: skip
    return prepare.main(args)


def read_dataset_csv(path):
    with open(path) as f:
        header = f.readline().rstrip("\n")
        rows = [line.rstrip("\n").split(",") for line in f]
    return header, rows


# --------------------------------------------------------------------------- unit tests


def test_uncompress_z_roundtrip_with_width_growth_and_clear():
    rnd = random.Random(1)
    data = bytes(rnd.choice(b"0123456789., -") for _ in range(60000))
    blob = lzw_compress(data, maxbits=12)
    assert prepare.uncompress_z(blob) == data


def test_uncompress_z_rejects_bad_magic():
    with pytest.raises(prepare.DatasetError, match="compress"):
        prepare.uncompress_z(b"PK\x03\x04junk")


def test_minmax_fit_uses_training_only_and_clips_test():
    train = np.array([[0.0, 5.0], [10.0, 5.0]])
    test = np.array([[20.0, 5.0], [-4.0, 5.0]])
    params = prepare.fit_minmax(train)
    assert params["min"] == [0.0, 5.0] and params["max"] == [10.0, 5.0]
    tr = prepare.apply_minmax(train, params)
    te, clipped = prepare.apply_minmax(test, params, count_clipped=True)
    assert tr.min() >= 0.0 and tr.max() <= 1.0
    assert te[0, 0] == 1.0 and te[1, 0] == 0.0
    assert clipped == 2
    # constant feature (max == min) maps to 0, never NaN
    assert np.all(tr[:, 1] == 0.0) and np.all(te[:, 1] == 0.0)
    assert params["constant_features"] == [1]


def test_iris_split_is_deterministic_and_stratified():
    labels = np.array([0, 1, 2] * 50)
    a = prepare.stratified_split(labels, test_fraction=0.2, seed=42)
    b = prepare.stratified_split(labels, test_fraction=0.2, seed=42)
    assert all(np.array_equal(x, y) for x, y in zip(a, b))
    train_idx, test_idx = a
    assert len(train_idx) == 120 and len(test_idx) == 30
    assert sorted(np.bincount(labels[test_idx]).tolist()) == [10, 10, 10]
    assert set(train_idx).isdisjoint(test_idx)


def test_parse_rejects_short_row_citing_line():
    text = "1,2,3,4\n1,2\n1,2,3,4\n"
    with pytest.raises(prepare.DatasetError, match=r"line 2"):
        prepare.parse_delimited(text, n_fields=4, sep=",", source="x")


def test_parse_rejects_non_numeric_and_nan():
    with pytest.raises(prepare.DatasetError, match=r"line 1"):
        prepare.parse_delimited("1,abc,3\n", n_fields=3, sep=",", source="x")
    with pytest.raises(prepare.DatasetError, match=r"line 2"):
        prepare.parse_delimited("1,2,3\n1,nan,3\n", n_fields=3, sep=",", source="x")


def test_parse_accepts_crlf_and_trailing_blank_lines_but_not_inner_blank():
    ok = prepare.parse_delimited("1,2\r\n3,4\r\n\r\n\r\n", n_fields=2, sep=",", source="x")
    assert ok.shape == (2, 2)
    with pytest.raises(prepare.DatasetError, match=r"line 2.*empty"):
        prepare.parse_delimited("1,2\n\n3,4\n", n_fields=2, sep=",", source="x")


def test_map_labels_zero_based_and_rejects_unknown():
    out = prepare.map_labels(np.array([1.0, 26.0, 3.0]), first=1, n_classes=26, source="x")
    assert out.tolist() == [0, 25, 2]
    with pytest.raises(prepare.DatasetError, match="label"):
        prepare.map_labels(np.array([1.0, 27.0]), first=1, n_classes=26, source="x")
    with pytest.raises(prepare.DatasetError, match="label"):
        prepare.map_labels(np.array([1.5]), first=1, n_classes=26, source="x")
    with pytest.raises(prepare.DatasetError, match="label"):
        prepare.map_labels(np.array([0.0]), first=1, n_classes=26, source="x")


def test_fetch_rejects_checksum_mismatch_and_drops_cached_file(tmp_path):
    src = tmp_path / "site" / "53"
    src.mkdir(parents=True)
    (src / "iris.zip").write_bytes(b"not the real archive")
    checks = tmp_path / "c.sha256"
    checks.write_text("%s  iris.zip\n" % ("0" * 64))
    cache = tmp_path / "cache"
    with pytest.raises(prepare.DatasetError, match="SHA-256"):
        prepare.fetch(
            "iris", "file://%s/" % (tmp_path / "site"), str(cache), prepare.read_checksums(str(checks))
        )
    assert not (cache / "iris.zip").exists()


def test_read_checksums_rejects_malformed_line(tmp_path):
    p = tmp_path / "c"
    p.write_text("deadbeef iris.zip\n")
    with pytest.raises(prepare.DatasetError, match="line 1"):
        prepare.read_checksums(str(p))


# --------------------------------------------------------------------------- end to end


def test_end_to_end_all_datasets(tmp_path, fake_site):
    base, checks = fake_site
    assert run(tmp_path, base, checks) == 0
    out = tmp_path / "out"

    expected = {"iris": (4, 3, 24, 6), "isolet": (5, 26, 780, 52), "ucihar": (4, 6, 60, 18)}
    for name, (nf, nc, ntr, nte) in expected.items():
        for split, count in (("train", ntr), ("test", nte)):
            header, rows = read_dataset_csv(out / name / (split + ".csv"))
            assert header == "# features=%d classes=%d" % (nf, nc)
            assert len(rows) == count
            labels = set()
            for r in rows:
                assert len(r) == nf + 1
                labels.add(int(r[0]))
                vals = [float(v) for v in r[1:]]
                assert all(0.0 <= v <= 1.0 for v in vals)
            assert min(labels) == 0 and max(labels) <= nc - 1
            if split == "train":
                assert labels == set(range(nc))  # every class present, 0-based
        norm = json.loads((out / name / "normalization.json").read_text())
        assert len(norm["min"]) == nf and len(norm["max"]) == nf
        assert norm["fit_on"] == "train" and norm["method"] == "minmax"
        assert norm["train_rows"] == ntr and norm["test_rows"] == nte


def test_end_to_end_is_reproducible_and_uses_cache(tmp_path, fake_site):
    base, checks = fake_site
    assert run(tmp_path, base, checks, "iris", "ucihar") == 0
    first = (tmp_path / "out" / "iris" / "train.csv").read_bytes()
    # second run: the site is gone, the verified cache is enough
    assert run(tmp_path, "file:///nonexistent/", checks, "iris", "ucihar") == 0
    assert (tmp_path / "out" / "iris" / "train.csv").read_bytes() == first
    assert not (tmp_path / "out" / "isolet").exists()


def test_dirty_isolet_row_is_rejected_with_line_number(tmp_path, fake_site):
    base, checks = fake_site
    site = base[len("file://") :]
    z = zipfile.ZipFile(site + "54/isolet.zip")
    bad = b"0.1, 0.2, 0.3, 0.4, 0.5, 1.\n0.1, 0.2, 7.\n"  # short second row
    data = zip_bytes({"isolet1+2+3+4.data.Z": lzw_compress(bad), "isolet5.data.Z": z.read("isolet5.data.Z")})
    with open(site + "54/isolet.zip", "wb") as f:
        f.write(data)
    checks.write_text(
        "".join(
            "%s  %s.zip\n" % (hashlib.sha256(open(site + rel, "rb").read()).hexdigest(), name)
            for name, rel in prepare.SOURCES.items()
        )
    )
    with pytest.raises(prepare.DatasetError, match=r"line 2"):
        run(tmp_path, base, checks, "isolet")
