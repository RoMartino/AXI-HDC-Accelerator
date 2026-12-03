# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Tests of the hdcvec golden-vector format and exporter (plan item P1.5)."""

import re
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from hdcref import ops, vectors
from hdcref.vectors import Case, Config, VectorFile

REPO_ROOT = Path(__file__).resolve().parents[2]
TRACKED_DIR = REPO_ROOT / "tests" / "vectors"
SIZE_LIMIT = 5_000_000   # bytes; "< 5 MB" read in decimal units, the stricter reading

EXAMPLE = """\
hdcvec 1
# a comment line
config d=64 simd=1 cb=16 layout=v2 seed=12345

case 7 op=permute k=1
in hv 00000001 DEADbeef
out rd deadbeef 00000001
end
case sim-0 op=sim
in a 00000000 00000000
in b ffffffff 0000000f
out distance int 36
end
"""


def sample_file():
    config = Config(d=64, simd=1, cb=16, layout="v2", seed=1)
    cases = [
        Case("a", "bind", {}, {"a": np.array([1, 2], dtype=np.uint32),
                               "b": np.array([3, 0xFFFFFFFF], dtype=np.uint32)},
             {"rd": np.array([2, 0xFFFFFFFD], dtype=np.uint32)}),
        Case("b", "search", {"classes": 1}, {"query": np.array([0, 0], dtype=np.uint32),
                                             "classes": np.array([5, 6], dtype=np.uint32)},
             {"index": 0, "distance": 4}),
    ]
    return VectorFile(config, cases)


# --- format ------------------------------------------------------------------------------------


def test_parse_the_documented_example():
    vf = vectors.loads(EXAMPLE)
    assert vf.config == Config(d=64, simd=1, cb=16, layout="v2", seed=12345)
    first, second = vf.cases
    assert (first.id, first.op, first.params) == ("7", "permute", {"k": 1})
    assert first.inputs["hv"].dtype == np.uint32
    assert first.inputs["hv"].tolist() == [1, 0xDEADBEEF]
    assert first.outputs["rd"].tolist() == [0xDEADBEEF, 1]
    assert second.outputs["distance"] == 36
    assert isinstance(second.outputs["distance"], int)


def test_dumps_loads_roundtrip():
    vf = sample_file()
    text = vectors.dumps(vf)
    assert text.startswith("hdcvec 1\nconfig d=64 simd=1 cb=16 layout=v2 seed=1\n")
    assert "out distance int 4\n" in text
    assert "in b 00000003 ffffffff\n" in text
    assert vectors.loads(text) == vf


def test_write_read_roundtrip(tmp_path):
    vf = sample_file()
    path = tmp_path / "bind_d64_s1_cb16_v2.hdcvec"
    vectors.write(path, vf)
    assert vectors.read(path) == vf
    assert path.read_bytes().count(b"\r") == 0


def test_trailing_whitespace_and_crlf_are_tolerated():
    assert vectors.loads(EXAMPLE.replace("\n", " \r\n")) == vectors.loads(EXAMPLE)


@pytest.mark.parametrize("text,where", [
    ("config d=64 simd=1 cb=16 layout=v2 seed=1\n", "line 1"),
    ("hdcvec 2\nconfig d=64 simd=1 cb=16 layout=v2 seed=1\n", "line 1"),
    ("hdcvec 1\nconfig d=64 simd=1 cb=16 layout=v2\n", "line 2"),
    ("hdcvec 1\nconfig d=64 simd=1 cb=16 layout=v2 seed=1 extra=3\n", "line 2"),
    ("hdcvec 1\nconfig d=64 simd=1 cb=16 layout=v2 seed=1\nin a 00000000\n", "line 3"),
    ("hdcvec 1\nconfig d=64 simd=1 cb=16 layout=v2 seed=1\ncase 0 op=nope\nend\n", "line 3"),
    ("hdcvec 1\nconfig d=64 simd=1 cb=16 layout=v2 seed=1\ncase 0 op=bind q=1\nend\n",
     "line 3"),
    ("hdcvec 1\nconfig d=64 simd=1 cb=16 layout=v2 seed=1\ncase 0 op=bind\n"
     "in a 0000000\nend\n", "line 4"),
    ("hdcvec 1\nconfig d=64 simd=1 cb=16 layout=v2 seed=1\ncase 0 op=bind\n"
     "in a 00000000\nin a 00000000\nend\n", "line 5"),
    ("hdcvec 1\nconfig d=64 simd=1 cb=16 layout=v2 seed=1\ncase 0 op=sim\n"
     "out distance int x\nend\n", "line 4"),
    ("hdcvec 1\nconfig d=64 simd=1 cb=16 layout=v2 seed=1\ncase 0 op=bind\nin a 00000000\n",
     "end of file"),
    ("hdcvec 1\nconfig d=64 simd=1 cb=16 layout=v2 seed=1\ncase 0 op=bind\nend\n"
     "case 0 op=bind\nend\n", "line 5"),
    ("hdcvec 1\nconfig d=64 simd=1 cb=16 layout=v2 seed=1\ncase 0 op=bind\ncase 1 op=bind\n",
     "line 4"),
])
def test_parser_rejects_malformed_input_with_the_line(text, where):
    with pytest.raises(ValueError, match=where):
        vectors.loads(text)


# --- file names and index ----------------------------------------------------------------------


def test_file_name_roundtrip():
    name = vectors.file_name("bundle", 1024, 16, 8, "v1")
    assert name == "bundle_d1024_s16_cb8_v1.hdcvec"
    assert vectors.parse_file_name(name) == ("bundle", 1024, 16, 8, "v1")
    with pytest.raises(ValueError):
        vectors.parse_file_name("bundle_d1024_cb8_v1.hdcvec")


def test_index_lists_available_vector_files(tmp_path):
    for name in ("sim_d256_s16_cb16_v2.hdcvec", "bundle_d256_s16_cb4_v1.hdcvec"):
        (tmp_path / name).write_text("hdcvec 1\n")
    (tmp_path / "README.md").write_text("not a vector file\n")
    assert vectors.index(tmp_path) == [("bundle", 256, 16, 4, "v1"), ("sim", 256, 16, 16, "v2")]


def test_generation_matrix_follows_the_axis_ruling():
    matrix = set(vectors.matrix())
    for d in (256, 1024):
        for op in ("bind", "sim", "search", "encode", "train", "predict"):
            assert {m for m in matrix if m[0] == op and m[1] == d} == {(op, d, 16, 16, "v2")}
        for op in ("bundle", "clip"):
            assert {m for m in matrix if m[0] == op and m[1] == d} == {
                (op, d, 16, cb, layout) for cb in (4, 8, 16) for layout in ("v1", "v2")}
    # PERM only where d is a whole number of rows: d = 256 has rows for SIMD 4 and 8 only;
    # d = 4096 gives R >= 3 at SIMD 16 and 32, where d = 1024 has R = 2 and 1.
    assert {m for m in matrix if m[0] == "permute"} == {
        ("permute", 256, 4, 16, "v2"), ("permute", 256, 8, 16, "v2"),
        ("permute", 1024, 4, 16, "v2"), ("permute", 1024, 8, 16, "v2"),
        ("permute", 1024, 16, 16, "v2"), ("permute", 1024, 32, 16, "v2"),
        ("permute", 4096, 16, 16, "v2"), ("permute", 4096, 32, 16, "v2")}
    # D > 8192 for the distance operations.
    for op in ("sim", "search"):
        assert (op, 16384, 16, 16, "v2") in matrix


# --- generator ---------------------------------------------------------------------------------


@pytest.mark.parametrize("key", [
    ("bind", 256, 16, 16, "v2"), ("bundle", 256, 16, 4, "v1"), ("bundle", 256, 16, 16, "v2"),
    ("clip", 256, 16, 8, "v1"), ("clip", 256, 16, 4, "v2"), ("permute", 256, 8, 16, "v2"),
    ("sim", 256, 16, 16, "v2"), ("search", 256, 16, 16, "v2"), ("encode", 256, 16, 16, "v2"),
    ("train", 256, 16, 16, "v2"), ("predict", 256, 16, 16, "v2"),
    ("rng", 1024, 16, 16, "v2"), ("next_below", 1024, 16, 16, "v2"),
    ("quantize", 1024, 16, 16, "v2"), ("base_vectors", 256, 16, 16, "v2"),
    ("level_vectors", 256, 16, 16, "v2"),
])
def test_generated_cases_verify_against_the_model(key):
    vf = vectors.generate(*key, cases=6)
    assert vf.config == Config(d=key[1], simd=key[2], cb=key[3], layout=key[4],
                               seed=vectors.DEFAULT_SEED)
    assert all(case.op == key[0] for case in vf.cases)
    assert sum(1 for case in vf.cases if not case.id.startswith("edge-")) == 6
    vectors.verify(vf)


def test_generator_is_deterministic():
    a = vectors.generate("clip", 256, 16, 8, "v2", cases=4)
    b = vectors.generate("clip", 256, 16, 8, "v2", cases=4)
    c = vectors.generate("clip", 256, 16, 8, "v2", cases=4, seed=7)
    assert a == b
    assert a != c


def test_verify_detects_a_wrong_output():
    vf = vectors.generate("bind", 256, 16, 16, "v2", cases=2)
    vf.cases[0].outputs["rd"][0] ^= np.uint32(1)
    with pytest.raises(AssertionError, match=vf.cases[0].id):
        vectors.verify(vf)


def test_bundle_edge_cases_cover_the_wrap():
    vf = vectors.generate("bundle", 256, 16, 4, "v2", cases=1)
    cases = {case.id: case for case in vf.cases}
    wrap = cases["edge-wrap-all"]
    assert wrap.outputs["overflow"] == 1
    assert not wrap.outputs["rd"].any()
    assert cases["edge-full-zero-hv"].outputs["overflow"] == 0


def test_clip_edge_cases_cover_the_tie():
    vf = vectors.generate("clip", 256, 16, 16, "v2", cases=1)
    tie = next(case for case in vf.cases if case.id == "edge-tie-even-n")
    n = tie.params["n"]
    assert n % 2 == 0
    values = ops.counters_to_list(tie.inputs["acc"], 256, 16)
    bits = ops.hv_to_bits(tie.outputs["rd"])
    assert np.any(values == n // 2)
    assert not np.any(bits[values == n // 2])


def test_v1_clip_file_contains_pi_of_bundle():
    vf = vectors.generate("clip", 256, 16, 16, "v1", cases=1)
    case = next(case for case in vf.cases if case.id == "edge-bundle-once")
    assert case.params["n"] == 1
    # The input is bundle(0, x, "v1"): recover x from the per-dimension counts.
    x = ops.bits_to_hv(ops.counters_to_list(case.inputs["acc"], 256, 16, "v1").astype(np.uint8))
    np.testing.assert_array_equal(case.outputs["rd"], ops.pi_v1(x, 16))
    assert not np.array_equal(case.outputs["rd"], x)


def test_permute_edge_cases():
    vf = vectors.generate("permute", 1024, 16, 16, "v2", cases=1)
    cases = {case.id: case for case in vf.cases}
    for case_id in ("edge-k-zero", "edge-k-r", "edge-k-max"):
        assert case_id in cases
    identity = cases["edge-k-r"]
    assert identity.params["k"] == 2
    np.testing.assert_array_equal(identity.outputs["rd"], identity.inputs["hv"])


def test_generate_rejects_negative_case_count():
    with pytest.raises(ValueError):
        vectors.generate("bind", 256, 16, 16, "v2", cases=-1)


def test_module_runs_without_runpy_warning(tmp_path):
    # hdcref/__init__.py must not import hdcref.vectors, or "python -m hdcref.vectors" warns.
    cmd = [sys.executable, "-W", "error", "-m", "hdcref.vectors", "export", "--out",
           str(tmp_path), "--cases", "0", "--bulk-count", "0"]
    out = subprocess.run(cmd, env={"PYTHONPATH": str(REPO_ROOT / "python")},
                         capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    assert "Warning" not in out.stderr


def test_cli_export_and_check(tmp_path):
    env_path = str(REPO_ROOT / "python")
    cmd = [sys.executable, "-m", "hdcref.vectors", "export", "--out", str(tmp_path),
           "--cases", "2", "--bulk-count", "2"]
    subprocess.run(cmd, check=True, env={"PYTHONPATH": env_path})
    assert vectors.index(tmp_path) == sorted(vectors.matrix())
    check = subprocess.run(cmd + ["--check"], env={"PYTHONPATH": env_path})
    assert check.returncode == 0
    victim = tmp_path / vectors.file_name("bind", 256, 16, 16, "v2")
    victim.write_text(victim.read_text().replace("end\n", "", 1))
    check = subprocess.run(cmd + ["--check"], env={"PYTHONPATH": env_path},
                           capture_output=True)
    assert check.returncode == 1
    assert b"bind_d256_s16_cb16_v2.hdcvec" in check.stderr


# --- the tracked files -------------------------------------------------------------------------


def test_tracked_vectors_are_complete_and_small():
    assert vectors.index(TRACKED_DIR) == sorted(vectors.matrix())
    total = sum(p.stat().st_size for p in TRACKED_DIR.glob("*.hdcvec"))
    assert total < SIZE_LIMIT


@pytest.mark.parametrize("key", sorted(vectors.matrix()))
def test_tracked_vectors_verify(key):
    vf = vectors.read(TRACKED_DIR / vectors.file_name(*key))
    assert vf.config.d == key[1] and vf.config.simd == key[2]
    assert vf.config.cb == key[3] and vf.config.layout == key[4]
    random_cases = sum(1 for case in vf.cases if case.id.startswith("r"))
    assert random_cases == vectors.default_cases(key[0], key[1])
    if key[0] in vectors.GENERATOR_CASES:
        assert random_cases >= 10
    else:   # brief 1.5: at least 50 per operation; the d = 16384 files are deliberately small
        assert random_cases >= (50 if key[1] in vectors.DIMENSIONS or key[0] == "permute" else 3)
    assert any(case.id.startswith("edge-") for case in vf.cases)
    vectors.verify(vf)


def test_tracked_vectors_carry_the_license_header():
    for path in TRACKED_DIR.glob("*.hdcvec"):
        head = path.read_text(encoding="ascii").split("\n", 5)[:5]
        assert head[0] == "hdcvec 1"
        assert head[1].startswith("config ")
        assert head[2] == "# SPDX-License-Identifier: Apache-2.0"
        assert head[3] == "# Copyright (c) 2025-2026 Rocco Martino"


# --- fix round 1: format module, validation and error reporting -------------------------------


def test_format_lives_in_its_own_module():
    from hdcref import hdcvec

    for name in ("read", "loads", "dumps", "write", "index", "file_name", "parse_file_name",
                 "Case", "Config", "VectorFile", "check_schema", "SCHEMA", "OPS"):
        assert getattr(vectors, name) is getattr(hdcvec, name)
    # The format module depends only on numpy and the standard library.
    assert not {"ops", "encoder", "classifier", "rng"} & set(vars(hdcvec))


def test_schema_covers_every_op_and_is_documented():
    from hdcref import hdcvec

    assert set(hdcvec.SCHEMA) == set(hdcvec.OPS)
    for op in hdcvec.OPS:
        assert re.search(rf"^ +{op} ", hdcvec.__doc__, re.MULTILINE), op


def test_parser_rejects_seed_beyond_64_bits():
    text = "hdcvec 1\nconfig d=64 simd=1 cb=16 layout=v2 seed=18446744073709551616\n"
    with pytest.raises(ValueError, match="line 2"):
        vectors.loads(text)
    vectors.loads(text.replace("18446744073709551616", "18446744073709551615"))


def test_index_skips_stray_file_names_with_a_warning(tmp_path):
    (tmp_path / "sim_d256_s16_cb16_v2.hdcvec").write_text("hdcvec 1\n")
    (tmp_path / "notes.hdcvec").write_text("stray\n")
    with pytest.warns(UserWarning, match="notes.hdcvec"):
        assert vectors.index(tmp_path) == [("sim", 256, 16, 16, "v2")]


def test_check_flags_stray_files(tmp_path):
    env = {"PYTHONPATH": str(REPO_ROOT / "python")}
    cmd = [sys.executable, "-m", "hdcref.vectors", "export", "--out", str(tmp_path), "--cases", "0",
           "--bulk-count", "0"]
    subprocess.run(cmd, check=True, env=env, capture_output=True)
    (tmp_path / "notes.hdcvec").write_text("stray\n")
    out = subprocess.run(cmd + ["--check"], env=env, capture_output=True, text=True)
    assert out.returncode == 1
    assert "unexpected: notes.hdcvec" in out.stderr


def _one_case(**changes):
    case = Case("c0", "sim", {}, {"a": np.zeros(2, dtype=np.uint32),
                                  "b": np.ones(2, dtype=np.uint32)}, {"distance": 2})
    for key, value in changes.items():
        setattr(case, key, value)
    return VectorFile(Config(d=64, simd=1, cb=16, layout="v2", seed=1), [case])


@pytest.mark.parametrize("changes,error", [
    ({"id": "bad id"}, ValueError), ({"id": "a=b"}, ValueError), ({"op": "nope"}, ValueError),
    ({"params": {"q": 1}}, ValueError), ({"params": {"k": -1}}, ValueError),
    ({"inputs": {"1a": np.zeros(2, dtype=np.uint32)}}, ValueError),
    ({"inputs": {"a": np.zeros(0, dtype=np.uint32)}}, ValueError),
    ({"inputs": {"a": np.zeros(2, dtype=np.int64)}}, TypeError),
    ({"outputs": {"distance": -2}}, ValueError), ({"outputs": {"distance": 2.5}}, TypeError),
])
def test_dumps_enforces_the_grammar(changes, error):
    with pytest.raises(error):
        vectors.dumps(_one_case(**changes))


def test_dumps_rejects_invalid_config():
    vf = _one_case()
    vf.config = Config(d=64, simd=1, cb=16, layout="v2", seed=2**64)
    with pytest.raises(ValueError):
        vectors.dumps(vf)


def test_verify_cites_the_case_for_a_missing_parameter():
    vf = vectors.generate("clip", 256, 16, 8, "v2", cases=1)
    del vf.cases[0].params["n"]
    with pytest.raises(AssertionError, match=f"case {vf.cases[0].id} .*parameter"):
        vectors.verify(vf)


def test_verify_cites_the_case_for_a_missing_input():
    vf = vectors.generate("bind", 256, 16, 16, "v2", cases=1)
    del vf.cases[0].inputs["b"]
    with pytest.raises(AssertionError, match=f"case {vf.cases[0].id} .*input"):
        vectors.verify(vf)


def test_verify_cites_the_case_for_inconsistent_sizes():
    vf = vectors.generate("search", 256, 16, 16, "v2", cases=1)
    vf.cases[0].params["classes"] += 1
    with pytest.raises(AssertionError, match=f"case {vf.cases[0].id}"):
        vectors.verify(vf)


def test_generate_rejects_a_non_integer_case_count():
    with pytest.raises(TypeError):
        vectors.generate("bind", 256, 16, 16, "v2", cases="3")


# --- fix round 1: PERM direction and D > 8192 -------------------------------------------------


def _rows_of(key):
    return key[1] // (32 * key[2])


def _distinguishes_direction(case, simd):
    hv, k = case.inputs["hv"], case.params["k"]
    rows = hv.size // simd
    other = np.roll(hv.reshape(rows, simd), -(k % rows), axis=0).reshape(-1)
    return not np.array_equal(case.outputs["rd"], other)


def test_permute_vectors_detect_the_rotation_direction():
    # With R <= 2 a rotation by +k and by -k coincide, so those files cannot catch a reversed
    # direction; every file with R >= 3 must, and every SIMD >= 16 needs such a file.
    keys = [key for key in vectors.index(TRACKED_DIR) if key[0] == "permute"]
    for key in keys:
        if _rows_of(key) >= 3:
            vf = vectors.read(TRACKED_DIR / vectors.file_name(*key))
            hits = sum(_distinguishes_direction(case, key[2]) for case in vf.cases
                       if not vectors.is_bulk(case))
            assert hits >= 10, key
    for simd in (16, 32):
        assert any(key[2] == simd and _rows_of(key) >= 3 for key in keys), simd


@pytest.mark.parametrize("d,simd", [(256, 8), (1024, 16), (1024, 4), (4096, 32)])
def test_permute_edge_cases_have_distinct_operands(d, simd):
    vf = vectors.generate("permute", d, simd, 16, "v2", cases=0, bulk_count=0)
    ks = [case.params["k"] for case in vf.cases]
    assert len(ks) == len(set(ks))
    rows = d // (32 * simd)
    by_id = {case.id: case.params["k"] for case in vf.cases}
    assert by_id["edge-k-r"] == rows and by_id["edge-k-zero"] == 0
    if rows >= 3:
        assert by_id["edge-k-one"] == 1 and by_id["edge-k-r-minus-1"] == rows - 1


@pytest.mark.parametrize("op", ["sim", "search"])
def test_large_d_vectors_exceed_8192(op):
    vf = vectors.read(TRACKED_DIR / vectors.file_name(op, 16384, 16, 16, "v2"))
    cases = [case for case in vf.cases if not vectors.is_bulk(case)]
    assert any(case.outputs["distance"] > 8192 for case in cases)
    if op == "search":
        # The first class is not the answer and the minimum is above the old 8192 start value.
        assert any(case.outputs["index"] > 0 and case.outputs["distance"] > 8192
                   for case in cases)


# --- item 1.7: generator, quantiser and encoder-setup vectors --------------------------------


def test_matrix_has_the_generator_files():
    matrix = set(vectors.matrix())
    for op in ("rng", "next_below", "quantize"):
        assert {m for m in matrix if m[0] == op} == {(op, 1024, 16, 16, "v2")}
    for op in ("base_vectors", "level_vectors"):
        assert {m for m in matrix if m[0] == op} == {(op, d, 16, 16, "v2") for d in (256, 1024)}


def test_seed_and_float_encodings():
    from hdcref import hdcvec

    assert hdcvec.encode_seed(0x0123456789ABCDEF).tolist() == [0x89ABCDEF, 0x01234567]
    assert hdcvec.decode_seed(np.array([0xFFFFFFFF, 0xFFFFFFFF], dtype=np.uint32)) == 2**64 - 1
    words = hdcvec.encode_f64(np.array([1.0, -2.5]))
    assert words.tolist() == [0x00000000, 0x3FF00000, 0x00000000, 0xC0040000]
    np.testing.assert_array_equal(hdcvec.decode_f64(words), [1.0, -2.5])
    with pytest.raises(ValueError):
        hdcvec.encode_seed(2**64)


def _tracked(op, d=1024):
    return vectors.read(TRACKED_DIR / vectors.file_name(op, d, 16, 16, "v2"))


def test_rng_vectors_hold_1000_outputs_for_three_seeds():
    from hdcref import hdcvec

    long_cases = {hdcvec.decode_seed(c.inputs["seed"]): c for c in _tracked("rng").cases
                  if c.params["n"] == 1000}
    assert {0, 12345, 2**64 - 1} <= set(long_cases)
    # First outputs of the independent C build of the reference code (see test_rng.py).
    assert long_cases[0].outputs["outputs"][:3].tolist() == [3737715805, 2584255861, 2876756834]
    assert long_cases[12345].outputs["state"].tolist() == [2849051040, 571572824, 4145281261,
                                                           879680741]


def test_next_below_vectors_exercise_rejection():
    from hdcref import hdcvec
    from hdcref.rng import Xoshiro128ss

    rejected = 0
    for case in _tracked("next_below").cases:
        plain = Xoshiro128ss(hdcvec.decode_seed(case.inputs["seed"]))
        for _ in range(case.params["n"]):
            plain.next_u32()
        rejected += plain.state != tuple(case.outputs["state"].tolist())
    assert rejected >= 5


def test_quantize_vectors_cover_saturation_and_boundaries():
    from hdcref import hdcvec

    cases = {c.id: c for c in _tracked("quantize").cases}
    sat = cases["edge-saturation"]
    levels = int(sat.inputs["levels"][0])
    assert {0, levels - 1} <= set(sat.outputs["q"].tolist())
    bounds = cases["edge-boundaries"]
    x = hdcvec.decode_f64(bounds.inputs["x"])
    lo = hdcvec.decode_f64(bounds.inputs["lo"])
    assert x.min() == lo.min()


def test_level_vector_files_put_first_and_last_level_d_over_2_apart():
    from hdcref import ops

    for d in (256, 1024):
        for case in _tracked("level_vectors", d).cases:
            lv = case.outputs["lv"].reshape(case.params["n"], d // 32)
            if case.params["n"] > 1:
                assert ops.hamming(lv[0], lv[-1]) == d // 2


def test_train_vectors_give_a_zero_prototype_to_an_empty_class():
    case = next(c for c in _tracked("train").cases if c.id == "edge-empty-class")
    assert case.outputs["counts"].tolist() == [2, 0, 3]
    prototypes = case.outputs["prototypes"].reshape(3, -1)
    assert not prototypes[1].any()


# --- item 1.8: seeded bulk cases ---------------------------------------------------------------

BULK_TEXT = """\
hdcvec 1
config d=1024 simd=16 cb=16 layout=v2 seed=12345
case bulk-d1024 op=bind bulk=1 seed=18446744073709551615 count=10000 d=1024
out crc32 int 123
end
"""


def test_bulk_case_grammar_and_schema():
    vf = vectors.loads(BULK_TEXT)
    case = vf.cases[0]
    assert case.params == {"bulk": 1, "seed": 2**64 - 1, "count": 10000, "d": 1024}
    assert vectors.is_bulk(case)
    vectors.check_schema(case)
    assert vectors.loads(vectors.dumps(vf)) == vf
    with pytest.raises(ValueError):
        vectors.loads(BULK_TEXT.replace("18446744073709551615", "18446744073709551616"))
    bad = Case("b", "train", {"bulk": 1, "seed": 1, "count": 1, "d": 256}, {}, {"crc32": 0})
    with pytest.raises(ValueError, match="bulk"):
        vectors.check_schema(bad)


def test_streams_match_the_scalar_generator():
    from hdcref.rng import Xoshiro128ss

    seeds = [5, 6, 7, 2**64 - 1]
    streams = vectors.Streams(np.array(seeds, dtype=np.uint64))
    scalar = [Xoshiro128ss(s) for s in seeds]
    for _ in range(20):
        np.testing.assert_array_equal(streams.next_u32(), [g.next_u32() for g in scalar])
    for bound in (1, 3, 1000, 2**31 + 1, 2**32 - 1, 2**32):
        for _ in range(10):
            np.testing.assert_array_equal(streams.next_below(bound),
                                          [g.next_below(bound) for g in scalar])
    bounds = np.array([2, 2**31 + 1, 7, 2**32], dtype=np.int64)
    np.testing.assert_array_equal(streams.next_below(bounds),
                                  [g.next_below(int(b)) for g, b in zip(scalar, bounds)])
    hvs = streams.random_hv(256)
    for row, g in zip(hvs, scalar):
        np.testing.assert_array_equal(row, g.random_hv(256))


def _toggle(hv, positions):
    out = ops.hv_to_bits(hv)
    for p in positions:
        out[p] ^= 1
    return ops.bits_to_hv(out)


def scalar_bulk_inputs(op, config, d, seed, j):
    """Literal restatement of the documented input order (vectors module docstring)."""
    from hdcref.rng import Xoshiro128ss

    g = Xoshiro128ss((seed + j) % 2**64)
    cb, simd = config.cb, config.simd
    if op == "bind":
        return {}, {"a": g.random_hv(d), "b": g.random_hv(d)}
    if op == "sim":
        a = g.random_hv(d)
        m = g.next_below(4)
        r = g.random_hv(d)
        t = g.next_below(17)
        p = [g.next_below(d) for _ in range(16)]
        b = [a.copy(), ~a, _toggle(a, p[:t]), r][m]
        return {}, {"a": a, "b": b}
    if op == "bundle":
        m = g.next_below(4)
        w = g.random_hv(d * cb)
        z = g.random_hv(d)
        hv = g.random_hv(d)
        full = ops.counters_from_list(np.full(d, 2**cb - 1, dtype=np.int64), cb)
        near = ops.counters_from_list(2**cb - 1 - ops.hv_to_bits(z).astype(np.int64), cb)
        acc = [w, full, ops.zero_counters(d, cb), near][m]
        return {}, {"acc": acc, "hv": hv}
    if op == "clip":
        n = g.next_below(2**cb)
        m = g.next_below(3)
        w = g.random_hv(d * cb)
        z = g.random_hv(d)
        values = ops.counters_to_list(w, d, cb)
        acc = [w, ops.counters_from_list(values % (n + 1), cb),
               ops.counters_from_list((n >> 1) + ops.hv_to_bits(z).astype(np.int64), cb)][m]
        return {"n": n}, {"acc": acc}
    if op == "permute":
        rows = d // (32 * simd)
        m = g.next_below(3)
        k0, k1, k2 = g.next_below(rows), g.next_below(3 * rows), g.next_u32()
        hv = g.random_hv(d)
        return {"k": [k0, rows + k1, k2][m]}, {"hv": hv}
    if op == "search":
        c = 1 + g.next_below(8)
        cls = [g.random_hv(d) for _ in range(8)]
        m, i, jj, t = g.next_below(3), g.next_below(c), g.next_below(c), g.next_below(17)
        p = [g.next_below(d) for _ in range(16)]
        r = g.random_hv(d)
        if m == 2:
            cls[jj] = cls[i].copy()
        query = r if m == 0 else _toggle(cls[i], p[:t])
        return {"classes": c}, {"query": query, "classes": np.concatenate(cls[:c])}
    if op == "encode":
        f = 1 + g.next_below(8)
        levels = 1 + g.next_below(8)
        bv = [g.random_hv(d) for _ in range(8)]
        lv = [g.random_hv(d) for _ in range(8)]
        q = [g.next_below(levels) for _ in range(8)]
        return {"n": f}, {"q": np.array(q[:f], dtype=np.uint32), "bv": np.concatenate(bv[:f]),
                          "lv": np.concatenate(lv[:levels])}
    raise AssertionError(op)


@pytest.mark.parametrize("op,simd,cb", [("bind", 16, 16), ("sim", 16, 16), ("bundle", 16, 4),
                                        ("bundle", 16, 16), ("clip", 16, 8), ("clip", 16, 16),
                                        ("permute", 4, 16), ("search", 16, 16),
                                        ("encode", 16, 16)])
def test_bulk_inputs_follow_the_documented_order(op, simd, cb):
    config = Config(d=256, simd=simd, cb=cb, layout="v2", seed=1)
    for j in (0, 1, 2, 7, 30):
        params, inputs = vectors.bulk_inputs(op, config, 256, 99, j)
        want_params, want_inputs = scalar_bulk_inputs(op, config, 256, 99, j)
        assert params == want_params
        assert list(inputs) == list(want_inputs)
        for name in inputs:
            np.testing.assert_array_equal(inputs[name], want_inputs[name])


def test_bulk_crc_is_crc32_of_the_little_endian_outputs():
    import zlib

    config = Config(d=256, simd=16, cb=16, layout="v2", seed=1)
    data = b""
    for j in range(3):
        params, inputs = vectors.bulk_inputs("search", config, 256, 5, j)
        out = vectors.expected_outputs("search", config, params, inputs)
        data += int(out["index"]).to_bytes(4, "little") + int(out["distance"]).to_bytes(4, "little")
    assert vectors.bulk_crc("search", config, 256, 5, 3) == zlib.crc32(data)
    params, inputs = vectors.bulk_inputs("bundle", config, 256, 5, 0)
    out = vectors.expected_outputs("bundle", config, params, inputs)
    data = out["rd"].astype("<u4").tobytes() + int(out["overflow"]).to_bytes(4, "little")
    assert vectors.bulk_crc("bundle", config, 256, 5, 1) == zlib.crc32(data)


def test_tracked_bulk_sets():
    found = {}
    for key in vectors.index(TRACKED_DIR):
        vf = vectors.read(TRACKED_DIR / vectors.file_name(*key))
        for case in vf.cases:
            if vectors.is_bulk(case):
                assert key[4] == "v2"
                found.setdefault(key[0], set()).add((case.params["d"], case.params["count"]))
    assert set(found) == {"bind", "bundle", "clip", "permute", "sim", "search", "encode"}
    for op, sets in found.items():
        assert any(count >= 10_000 for _, count in sets), op
        assert any(d == 16384 for d, _ in sets), op


def test_permute_bulk_sets_include_k_at_least_r():
    config = Config(d=1024, simd=16, cb=16, layout="v2", seed=1)
    ks = [vectors.bulk_inputs("permute", config, 1024, 3, j)[0]["k"] for j in range(60)]
    assert any(k >= 2 for k in ks) and any(k < 2 for k in ks) and any(k >= 2**20 for k in ks)


def test_verify_detects_a_wrong_bulk_crc():
    vf = vectors.loads(BULK_TEXT.replace("count=10000", "count=3"))
    with pytest.raises(AssertionError, match="bulk-d1024"):
        vectors.verify(vf)


def test_crc_is_the_standard_crc32():
    import zlib

    assert zlib.crc32(b"123456789") == 0xCBF43926   # check value quoted in hdcref.hdcvec
