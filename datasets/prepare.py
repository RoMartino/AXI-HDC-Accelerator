#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Download and prepare the example datasets (Iris, ISOLET, UCI HAR).

For every dataset the script

  1. downloads the official archive from the UCI Machine Learning Repository into a cache
     outside the repository (default ``~/.cache/axi-hdc-datasets/``) and verifies its SHA-256
     against ``checksums.sha256``;
  2. applies the standard split (ISOLET: isolet1+2+3+4 train / isolet5 test; UCI HAR: official
     train / test; Iris: fixed stratified 80/20 split, seed 42);
  3. estimates min-max normalisation parameters on the training split only and applies them to
     both splits (test values outside the training range are clipped and counted);
  4. maps the labels to 0-based integers and writes ``<out>/<name>/{train,test}.csv`` plus
     ``normalization.json``.

CSV format (read by ``hdc::Dataset``): the first line is ``# features=<n> classes=<k>``, then
one row per sample ``label,f0,f1,...``.

Only the Python standard library and numpy are used (Python >= 3.8).

Usage: ``python3 datasets/prepare.py [iris] [isolet] [ucihar] [--out DIR] [--cache DIR]``
"""

import argparse
import hashlib
import io
import json
import os
import sys
import urllib.request
import zipfile

import numpy as np

DEFAULT_BASE_URL = "https://archive.ics.uci.edu/static/public/"
DEFAULT_CACHE = os.path.join("~", ".cache", "axi-hdc-datasets")

# dataset name -> path of the official archive, relative to the base URL
SOURCES = {
    "iris": "53/iris.zip",
    "isolet": "54/isolet.zip",
    "ucihar": "240/human+activity+recognition+using+smartphones.zip",
}

# dataset name -> (features, classes, train rows, test rows), used as a sanity check
EXPECTED_SHAPES = {
    "iris": (4, 3, 120, 30),
    "isolet": (617, 26, 6238, 1559),
    "ucihar": (561, 6, 7352, 2947),
}

IRIS_SEED = 42
IRIS_TEST_FRACTION = 0.2
IRIS_LABELS = {"Iris-setosa": 0.0, "Iris-versicolor": 1.0, "Iris-virginica": 2.0}
SPLIT_DESCRIPTIONS = {
    "iris": "stratified 80/20 split of iris.data, numpy RandomState seed %d" % IRIS_SEED,
    "isolet": "official: isolet1+2+3+4 train, isolet5 test",
    "ucihar": "official: train / test directories (subject-disjoint)",
}


class DatasetError(Exception):
    """Raised for any problem with the downloaded or parsed data."""


# --------------------------------------------------------------------------- download


def read_checksums(path):
    """Parse a ``sha256sum``-style file into ``{file name: hex digest}``."""
    sums = {}
    with open(path) as f:
        for lineno, line in enumerate(f, 1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split(None, 1)
            if len(parts) != 2 or len(parts[0]) != 64:
                raise DatasetError("%s: line %d: expected '<sha256>  <file>'" % (path, lineno))
            try:
                int(parts[0], 16)
            except ValueError:
                raise DatasetError("%s: line %d: invalid SHA-256 digest" % (path, lineno))
            sums[parts[1].lstrip("*")] = parts[0].lower()
    return sums


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def fetch(name, base_url, cache_dir, checksums):
    """Return the path of the verified archive of ``name``, downloading it if needed."""
    fname = name + ".zip"
    if fname not in checksums:
        raise DatasetError("no SHA-256 recorded for %s in the checksum file" % fname)
    want = checksums[fname]
    os.makedirs(cache_dir, exist_ok=True)
    dest = os.path.join(cache_dir, fname)
    if os.path.exists(dest):
        if sha256_file(dest) == want:
            return dest
        os.remove(dest)  # corrupted or stale cache entry: fetch it again
    url = base_url.rstrip("/") + "/" + SOURCES[name]
    part = dest + ".part"
    h = hashlib.sha256()
    req = urllib.request.Request(url, headers={"User-Agent": "axi-hdc-prepare-datasets"})
    try:
        try:
            with urllib.request.urlopen(req, timeout=120) as resp, open(part, "wb") as out:
                for chunk in iter(lambda: resp.read(1 << 20), b""):
                    h.update(chunk)
                    out.write(chunk)
        except OSError as exc:
            raise DatasetError("download of %s failed: %s" % (url, exc))
        if h.hexdigest() != want:
            raise DatasetError("SHA-256 mismatch for %s: got %s, expected %s" % (url, h.hexdigest(), want))
        os.replace(part, dest)
    finally:
        if os.path.exists(part):
            os.remove(part)
    return dest


# --------------------------------------------------------------------------- .Z (compress(1))


def uncompress_z(data):
    """Decode a Unix ``compress`` (LZW, ``.Z``) stream; the UCI ISOLET files use this format."""
    if len(data) < 3 or data[0] != 0x1F or data[1] != 0x9D:
        raise DatasetError("not a compress(1) .Z stream (bad magic)")
    maxbits = data[2] & 0x1F
    block_mode = bool(data[2] & 0x80)
    if not 9 <= maxbits <= 16:
        raise DatasetError("unsupported .Z maximum code width %d" % maxbits)
    table = [bytes([i]) for i in range(256)]
    if block_mode:
        table.append(b"")  # code 256 is CLEAR
    limit = 1 << maxbits
    n_bits = 9
    out = []
    old = None
    pos = 3
    end = len(data)
    while pos < end:
        group = data[pos : pos + n_bits]  # codes are stored in groups of 8 (n_bits bytes)
        pos += n_bits
        value = int.from_bytes(group, "little")
        mask = (1 << n_bits) - 1
        regroup = False
        for i in range(len(group) * 8 // n_bits):
            code = (value >> (i * n_bits)) & mask
            if block_mode and code == 256:
                del table[257:]
                n_bits = 9
                old = None
                regroup = True
                break
            if old is None:
                if code > 255:
                    raise DatasetError("corrupted .Z stream (bad first code)")
                entry = table[code]
            else:
                if code < len(table):
                    entry = table[code]
                elif code == len(table):
                    entry = table[old] + table[old][:1]
                else:
                    raise DatasetError("corrupted .Z stream (code out of range)")
                if len(table) < limit:
                    table.append(table[old] + entry[:1])
            out.append(entry)
            old = code
            if len(table) > (1 << n_bits) - 1 and n_bits < maxbits:
                n_bits += 1
                regroup = True
                break
        if regroup:
            continue
    return b"".join(out)


# --------------------------------------------------------------------------- parsing


def _data_lines(text, source):
    """Return ``[(line number, stripped line)]``: CRLF accepted, trailing blank lines dropped."""
    lines = [(i, ln.strip()) for i, ln in enumerate(text.splitlines(), 1)]
    while lines and not lines[-1][1]:
        lines.pop()
    if not lines:
        raise DatasetError("%s: no data rows" % source)
    for lineno, ln in lines:
        if not ln:
            raise DatasetError("%s: line %d: empty line inside the data" % (source, lineno))
    return lines


def parse_delimited(text, n_fields, sep, source, label_map=None):
    """Parse numeric rows into a float64 array, rejecting anything malformed.

    ``sep`` is ``","`` or ``None`` (any whitespace); ``n_fields`` may be ``None`` to take it from
    the first row. With ``label_map`` the last field is a class name translated through the map.
    Errors cite the 1-based line number.
    """
    rows = []
    for lineno, ln in _data_lines(text, source):
        tokens = [t.strip() for t in ln.split(sep)] if sep else ln.split()
        if n_fields is None:
            n_fields = len(tokens)
        if len(tokens) != n_fields:
            raise DatasetError(
                "%s: line %d: expected %d fields, found %d" % (source, lineno, n_fields, len(tokens))
            )
        if label_map is not None:
            if tokens[-1] not in label_map:
                raise DatasetError("%s: line %d: unknown label %r" % (source, lineno, tokens[-1]))
            tokens[-1] = repr(label_map[tokens[-1]])
        try:
            row = np.array(tokens, dtype=np.float64)
        except ValueError:
            bad = next(t for t in tokens if not _is_number(t))
            raise DatasetError("%s: line %d: non-numeric field %r" % (source, lineno, bad))
        if not np.all(np.isfinite(row)):
            raise DatasetError("%s: line %d: NaN or infinite value" % (source, lineno))
        rows.append(row)
    return np.vstack(rows)


def _is_number(token):
    try:
        float(token)
    except ValueError:
        return False
    return True


def map_labels(values, first, n_classes, source):
    """Map integer-valued labels ``first .. first+n_classes-1`` to ``0 .. n_classes-1``."""
    values = np.asarray(values, dtype=np.float64)
    if np.any(values != np.floor(values)):
        raise DatasetError("%s: label is not an integer" % source)
    out = values.astype(np.int64) - first
    if out.size and (out.min() < 0 or out.max() >= n_classes):
        raise DatasetError(
            "%s: label outside the expected range %d..%d" % (source, first, first + n_classes - 1)
        )
    return out


# --------------------------------------------------------------------------- normalisation, split


def fit_minmax(train):
    """Per-feature minimum and maximum of the training data."""
    lo = train.min(axis=0)
    hi = train.max(axis=0)
    return {
        "min": [float(v) for v in lo],
        "max": [float(v) for v in hi],
        "constant_features": [int(i) for i in np.flatnonzero(hi == lo)],
    }


def apply_minmax(x, params, count_clipped=False):
    """Scale to [0, 1] with the stored parameters; constant features map to 0; values outside
    the training range are clipped (``count_clipped`` also returns how many)."""
    lo = np.array(params["min"], dtype=np.float64)
    span = np.array(params["max"], dtype=np.float64) - lo
    safe = np.where(span == 0.0, 1.0, span)
    scaled = np.where(span == 0.0, 0.0, (x - lo) / safe)
    clipped = int(np.count_nonzero((scaled < 0.0) | (scaled > 1.0)))
    scaled = np.clip(scaled, 0.0, 1.0)
    return (scaled, clipped) if count_clipped else scaled


def stratified_split(labels, test_fraction, seed):
    """Fixed stratified split: ``(train_idx, test_idx)``; rows shuffled with a seeded RandomState."""
    rs = np.random.RandomState(seed)
    train, test = [], []
    for c in np.unique(labels):
        idx = rs.permutation(np.flatnonzero(labels == c))
        n_test = int(round(test_fraction * len(idx)))
        test.extend(idx[:n_test])
        train.extend(idx[n_test:])
    return rs.permutation(np.array(train, dtype=np.int64)), rs.permutation(np.array(test, dtype=np.int64))


# --------------------------------------------------------------------------- dataset loaders


def _zip_member(zf, member, source):
    try:
        return zf.read(member)
    except KeyError:
        raise DatasetError("%s: member %r not found in the archive" % (source, member))


def _split_features_labels(arr, first_label, n_classes, source, label_first):
    if label_first:
        return arr[:, 1:], map_labels(arr[:, 0], first_label, n_classes, source)
    return arr[:, :-1], map_labels(arr[:, -1], first_label, n_classes, source)


def load_iris(archive):
    with zipfile.ZipFile(archive) as zf:
        text = _zip_member(zf, "iris.data", "iris.data").decode("ascii")
    arr = parse_delimited(text, 5, ",", "iris.data", label_map=IRIS_LABELS)
    x, y = _split_features_labels(arr, 0, 3, "iris.data", label_first=False)
    train_idx, test_idx = stratified_split(y, IRIS_TEST_FRACTION, IRIS_SEED)
    return x[train_idx], y[train_idx], x[test_idx], y[test_idx]


def load_isolet(archive):
    with zipfile.ZipFile(archive) as zf:
        parts = {}
        for key, member in (("train", "isolet1+2+3+4.data.Z"), ("test", "isolet5.data.Z")):
            text = uncompress_z(_zip_member(zf, member, member)).decode("ascii")
            parts[key] = parse_delimited(text, None, ",", member)
    if parts["train"].shape[1] != parts["test"].shape[1]:
        raise DatasetError("ISOLET train and test have a different number of columns")
    xtr, ytr = _split_features_labels(parts["train"], 1, 26, "isolet1+2+3+4.data", label_first=False)
    xte, yte = _split_features_labels(parts["test"], 1, 26, "isolet5.data", label_first=False)
    return xtr, ytr, xte, yte


def load_ucihar(archive):
    with zipfile.ZipFile(archive) as outer:
        inner = zipfile.ZipFile(io.BytesIO(_zip_member(outer, "UCI HAR Dataset.zip", "UCI HAR archive")))
    result = []
    for split in ("train", "test"):
        base = "UCI HAR Dataset/%s/" % split
        xname, yname = "X_%s.txt" % split, "y_%s.txt" % split
        x = parse_delimited(_zip_member(inner, base + xname, xname).decode("ascii"), None, None, xname)
        yraw = parse_delimited(_zip_member(inner, base + yname, yname).decode("ascii"), 1, None, yname)
        if len(x) != len(yraw):
            raise DatasetError("%s and %s have a different number of rows" % (xname, yname))
        result += [x, map_labels(yraw[:, 0], 1, 6, yname)]
    if result[0].shape[1] != result[2].shape[1]:
        raise DatasetError("UCI HAR train and test have a different number of features")
    return tuple(result)


LOADERS = {"iris": load_iris, "isolet": load_isolet, "ucihar": load_ucihar}
N_CLASSES = {"iris": 3, "isolet": 26, "ucihar": 6}


# --------------------------------------------------------------------------- output


def write_csv(path, x, y, n_classes):
    with open(path, "w", newline="\n") as f:
        f.write("# features=%d classes=%d\n" % (x.shape[1], n_classes))
        for label, row in zip(y, x):
            f.write("%d,%s\n" % (label, ",".join("%.9g" % v for v in row)))


def verify_csv(path, n_features, n_classes, n_rows):
    """Re-read an output file and check header, field counts, label and value ranges."""
    with open(path) as f:
        header = f.readline().rstrip("\n")
        if header != "# features=%d classes=%d" % (n_features, n_classes):
            raise DatasetError("%s: wrong header %r" % (path, header))
        count = 0
        for lineno, line in enumerate(f, 2):
            fields = line.rstrip("\n").split(",")
            if len(fields) != n_features + 1:
                raise DatasetError("%s: line %d: wrong field count" % (path, lineno))
            if not 0 <= int(fields[0]) < n_classes:
                raise DatasetError("%s: line %d: label out of range" % (path, lineno))
            if not all(0.0 <= float(v) <= 1.0 for v in fields[1:]):
                raise DatasetError("%s: line %d: feature outside [0, 1]" % (path, lineno))
            count += 1
    if count != n_rows:
        raise DatasetError("%s: expected %d rows, found %d" % (path, n_rows, count))


def prepare_dataset(name, archive, out_dir, archive_sha256, check_shape=True):
    xtr, ytr, xte, yte = LOADERS[name](archive)
    n_classes = N_CLASSES[name]
    shape = (xtr.shape[1], n_classes, len(xtr), len(xte))
    if check_shape and shape != EXPECTED_SHAPES[name]:
        raise DatasetError("%s: shape %s differs from the expected %s" % (name, shape, EXPECTED_SHAPES[name]))
    if set(np.unique(ytr).tolist()) != set(range(n_classes)):
        raise DatasetError("%s: not every class is present in the training split" % name)

    params = fit_minmax(xtr)
    xtr_n = apply_minmax(xtr, params)
    xte_n, clipped = apply_minmax(xte, params, count_clipped=True)

    dest = os.path.join(out_dir, name)
    os.makedirs(dest, exist_ok=True)
    write_csv(os.path.join(dest, "train.csv"), xtr_n, ytr, n_classes)
    write_csv(os.path.join(dest, "test.csv"), xte_n, yte, n_classes)
    verify_csv(os.path.join(dest, "train.csv"), shape[0], n_classes, len(xtr))
    verify_csv(os.path.join(dest, "test.csv"), shape[0], n_classes, len(xte))

    meta = {
        "dataset": name,
        "method": "minmax",
        "fit_on": "train",
        "features": shape[0],
        "classes": n_classes,
        "train_rows": len(xtr),
        "test_rows": len(xte),
        "split": SPLIT_DESCRIPTIONS[name],
        "clipped_test_values": clipped,
        "constant_features": params["constant_features"],
        "min": params["min"],
        "max": params["max"],
        "source_archive": SOURCES[name],
        "source_sha256": archive_sha256,
    }
    with open(os.path.join(dest, "normalization.json"), "w", newline="\n") as f:
        json.dump(meta, f, indent=2)
        f.write("\n")
    return meta


# --------------------------------------------------------------------------- command line


def main(argv=None):
    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("datasets", nargs="*", metavar="DATASET",
                    help="datasets to prepare: %s (default: all)" % ", ".join(sorted(SOURCES)))  # fmt: skip
    ap.add_argument("--out", default=here, help="output root (default: the datasets/ directory)")
    ap.add_argument("--cache", default=os.environ.get("AXI_HDC_DATASET_CACHE", DEFAULT_CACHE))
    ap.add_argument("--checksums", default=os.path.join(here, "checksums.sha256"))
    ap.add_argument("--base-url", default=DEFAULT_BASE_URL, help=argparse.SUPPRESS)
    ap.add_argument("--no-shape-check", action="store_true", help=argparse.SUPPRESS)
    args = ap.parse_args(argv)

    unknown = [n for n in args.datasets if n not in SOURCES]
    if unknown:
        ap.error("unknown dataset(s): %s (choose from %s)" % (", ".join(unknown), ", ".join(sorted(SOURCES))))
    names = args.datasets or sorted(SOURCES)
    checksums = read_checksums(args.checksums)
    cache = os.path.expanduser(args.cache)
    for name in names:
        archive = fetch(name, args.base_url, cache, checksums)
        meta = prepare_dataset(name, archive, args.out, checksums[name + ".zip"], not args.no_shape_check)
        print("%-7s features=%d classes=%d train=%d test=%d clipped_test_values=%d" % (
            name, meta["features"], meta["classes"], meta["train_rows"], meta["test_rows"],
            meta["clipped_test_values"]))  # fmt: skip
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except DatasetError as exc:
        print("error: %s" % exc, file=sys.stderr)
        sys.exit(2)
