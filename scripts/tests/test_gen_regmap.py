# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Tests of the generator scripts/gen_regmap.py, on the fixture data/mini_regmap.yaml.

Run with ``python3 -m pytest scripts/tests`` (or ``python3 -m unittest discover scripts/tests``).

* ``--check`` passes on fresh outputs and fails, naming the file, when an output is edited by hand,
  is missing or is stale after a change of the YAML; a second run writes nothing.
* The output for the fixture equals the golden files in ``golden/mini_regmap``. After an intended
  change of the generator, rewrite them with ``HDC_UPDATE_GOLDEN=1``.
* Every validation rule rejects a broken map with a message that says where.

The accelerator's own map (rtl/regmap.yaml) and the generated files of the repository are tested
in test_regmap.py.
"""

import copy
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
SCRIPT = os.path.join(SCRIPTS, "gen_regmap.py")
FIXTURE = os.path.join(HERE, "data", "mini_regmap.yaml")
GOLDEN = os.path.join(HERE, "golden", "mini_regmap")

sys.path.insert(0, SCRIPTS)
import gen_regmap as gen  # noqa: E402


def fixture_data():
    return gen.load_yaml(FIXTURE)


def run(cmd):
    return subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)


# ------------------------------------------------------------------------------------------------
# --check and golden files
# ------------------------------------------------------------------------------------------------


class CheckModeTest(unittest.TestCase):
    """--check in a temporary root that holds the fixture as rtl/regmap.yaml."""

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="gen_regmap_")
        self.addCleanup(shutil.rmtree, self.root)
        os.makedirs(os.path.join(self.root, "rtl"))
        shutil.copy(FIXTURE, os.path.join(self.root, "rtl", "regmap.yaml"))
        result = self.gen()
        self.assertEqual(result.returncode, 0, result.stdout)

    def gen(self, *args):
        return run([sys.executable, SCRIPT, "--root", self.root] + list(args))

    def path(self, relpath):
        return os.path.join(self.root, relpath)

    def test_check_passes_right_after_generation(self):
        result = self.gen("--check")
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_check_fails_when_any_output_is_edited_by_hand(self):
        for _, relpath in gen.OUTPUTS:
            with self.subTest(relpath=relpath):
                with open(self.path(relpath), encoding="utf-8") as stream:
                    original = stream.read()
                edited = original.replace("0x1C", "0x1D", 1)
                self.assertNotEqual(edited, original)
                with open(self.path(relpath), "w", encoding="utf-8") as stream:
                    stream.write(edited)
                result = self.gen("--check")
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertIn("out of date: " + relpath, result.stdout)
                self.assertIn("run `python3 scripts/gen_regmap.py`", result.stdout)
                for _, other in gen.OUTPUTS:
                    if other != relpath:
                        self.assertNotIn(other, result.stdout)
                with open(self.path(relpath), "w", encoding="utf-8") as stream:
                    stream.write(original)
        self.assertEqual(self.gen("--check").returncode, 0)

    def test_check_fails_when_a_trailing_newline_is_lost(self):
        relpath = "python/hdcref/regmap.py"
        with open(self.path(relpath), encoding="utf-8") as stream:
            content = stream.read()
        with open(self.path(relpath), "w", encoding="utf-8") as stream:
            stream.write(content.rstrip("\n"))
        self.assertEqual(self.gen("--check").returncode, 1)

    def test_check_fails_when_an_output_is_missing(self):
        os.remove(self.path("docs/register-map.md"))
        result = self.gen("--check")
        self.assertEqual(result.returncode, 1)
        self.assertIn("missing: docs/register-map.md", result.stdout)

    def test_check_fails_when_the_yaml_changes(self):
        yaml_path = self.path("rtl/regmap.yaml")
        with open(yaml_path, encoding="utf-8") as stream:
            text = stream.read()
        with open(yaml_path, "w", encoding="utf-8") as stream:
            stream.write(text.replace("doc: Scratch.", "doc: Scratch register."))
        result = self.gen("--check")
        self.assertEqual(result.returncode, 1)
        self.assertIn("out of date: docs/register-map.md", result.stdout)

    def test_check_does_not_write(self):
        os.remove(self.path("rtl/hdc_regmap_pkg.vhd"))
        self.gen("--check")
        self.assertFalse(os.path.exists(self.path("rtl/hdc_regmap_pkg.vhd")))

    def test_second_generation_writes_nothing(self):
        stamps = {p: os.stat(self.path(p)).st_mtime_ns for _, p in gen.OUTPUTS}
        result = self.gen()
        self.assertEqual(result.returncode, 0)
        self.assertIn("up to date", result.stdout)
        self.assertEqual(stamps, {p: os.stat(self.path(p)).st_mtime_ns for _, p in gen.OUTPUTS})

    def test_invalid_yaml_exits_with_2_and_names_the_place(self):
        yaml_path = self.path("rtl/regmap.yaml")
        with open(yaml_path, encoding="utf-8") as stream:
            text = stream.read()
        with open(yaml_path, "w", encoding="utf-8") as stream:
            stream.write(text.replace("offset: 0x14", "offset: 0x15"))
        result = self.gen("--check")
        self.assertEqual(result.returncode, 2)
        self.assertIn("registers[STATE]: offset 0x15 is not a multiple of 4", result.stdout)

    def test_unparsable_yaml_exits_with_2(self):
        with open(self.path("rtl/regmap.yaml"), "w", encoding="utf-8") as stream:
            stream.write("schema: [1\n")
        self.assertEqual(self.gen().returncode, 2)


class GoldenTest(unittest.TestCase):
    """The output for the fixture is pinned: a change of the generator shows up as a diff."""

    def test_fixture_outputs_equal_the_golden_files(self):
        regmap = gen.parse(fixture_data(), "scripts/tests/data/mini_regmap.yaml")
        outputs = gen.generate(regmap)
        update = os.environ.get("HDC_UPDATE_GOLDEN") == "1"
        for relpath, content in outputs.items():
            golden = os.path.join(GOLDEN, os.path.basename(relpath))
            if update:
                os.makedirs(GOLDEN, exist_ok=True)
                with open(golden, "w", encoding="utf-8", newline="\n") as stream:
                    stream.write(content)
            with self.subTest(golden=golden), open(golden, encoding="utf-8", newline="") as stream:
                self.assertEqual(
                    content,
                    stream.read(),
                    "rerun with HDC_UPDATE_GOLDEN=1 if the change is intended",
                )

    def test_bit_diagram_of_a_register_with_gaps(self):
        regmap = gen.parse(fixture_data(), "mini.yaml")
        self.assertEqual(
            gen.bit_diagram(regmap.register("STATE")),
            [
                "   31    30    28   27 24   23    16   15 8   7      3   2     1      0",
                "+------+----------+-------+----------+------+----------+----+------+------+",
                "| fast | reserved | lanes | reserved | code | reserved | go | fail | busy |",
                "+------+----------+-------+----------+------+----------+----+------+------+",
            ],
        )


# ------------------------------------------------------------------------------------------------
# Validation
# ------------------------------------------------------------------------------------------------


class ValidationTest(unittest.TestCase):
    """Each rule on a copy of the fixture with one defect."""

    def setUp(self):
        self.data = fixture_data()

    def reg(self, name):
        return next(r for r in self.data["registers"] if r["name"] == name)

    def field(self, reg, name):
        return next(f for f in self.reg(reg)["fields"] if f["name"] == name)

    def enum(self, name):
        return next(e for e in self.data["enums"] if e["name"] == name)

    def assert_invalid(self, message):
        with self.assertRaises(gen.RegmapError) as caught:
            gen.parse(self.data, "map.yaml")
        self.assertIn(message, str(caught.exception))
        self.assertTrue(str(caught.exception).startswith("map.yaml: "), str(caught.exception))

    def test_fixture_is_valid(self):
        regmap = gen.parse(self.data, "map.yaml")
        self.assertEqual(regmap.version, (1, 2, 3))
        self.assertEqual(len(regmap.words()), 8)

    def test_offset_must_be_aligned(self):
        self.reg("CMD")["offset"] = 0x09
        self.assert_invalid("registers[CMD]: offset 0x09 is not a multiple of 4")

    def test_offset_must_be_inside_the_map(self):
        self.reg("SCRATCH")["offset"] = 0x20
        self.assert_invalid("registers[SCRATCH]: offset 0x20 is outside the map (0x00..0x1C)")

    def test_offsets_must_not_overlap(self):
        self.reg("CMD")["offset"] = 0x04
        self.assert_invalid("ADDR and CMD have the same offset 0x04")

    def test_register_names_are_unique(self):
        self.reg("CMD")["name"] = "ADDR"
        self.assert_invalid("register 'ADDR' is defined twice")

    def test_v2_registers_must_be_in_the_free_window(self):
        self.reg("SCRATCH")["since"] = "v2"
        self.assert_invalid("registers[SCRATCH]: a register added in v2 must be in the free window")

    def test_fields_must_not_overlap(self):
        self.field("STATE", "code")["bits"] = [15, 2]
        self.assert_invalid("registers[STATE]: fields code and go overlap")

    def test_field_must_fit_the_word(self):
        self.field("SIZE", "bytes")["bits"] = [32, 0]
        self.assert_invalid("registers[SIZE].fields[bytes].bits[0]: 32 is out of range")

    def test_msb_must_not_be_below_lsb(self):
        self.field("SIZE", "bytes")["bits"] = [0, 15]
        self.assert_invalid("msb 0 is below lsb 15")

    def test_reset_must_fit_the_field(self):
        self.field("SIZE", "bytes")["reset"] = 0x10000
        self.assert_invalid("registers[SIZE].fields[bytes].reset: 65536 is out of range")

    def test_w1c_flag_resets_to_zero(self):
        self.field("STATE", "fail")["reset"] = 1
        self.assert_invalid("a w1c flag resets to 0")

    def test_w1c_and_w1p_fields_are_one_bit(self):
        self.field("STATE", "fail")["bits"] = [7, 6]
        self.assert_invalid("a w1c field must be one bit wide")

    def test_w1p_field_has_no_reset(self):
        self.field("STATE", "go")["reset"] = 0
        self.assert_invalid("a w1p field has no reset")

    def test_rw_field_needs_soft_reset(self):
        del self.field("SIZE", "bytes")["soft_reset"]
        self.assert_invalid("a rw field needs soft_reset")

    def test_soft_reset_value_is_checked(self):
        self.field("SIZE", "bytes")["soft_reset"] = "zero"
        self.assert_invalid("expected keep or clear")

    def test_ro_field_needs_exactly_one_source(self):
        self.field("STATE", "lanes")["value"] = 1
        self.assert_invalid("a ro field needs exactly one of value, generic or reset")

    def test_unknown_access_type(self):
        self.field("SIZE", "bytes")["access"] = "wo"
        self.assert_invalid("unknown access 'wo'")

    def test_unknown_key_is_an_error(self):
        self.field("SIZE", "bytes")["rest"] = 0
        self.assert_invalid("registers[SIZE].fields[bytes]: unknown key(s) rest")

    def test_missing_key_is_an_error(self):
        del self.reg("CMD")["doc"]
        self.assert_invalid("missing key(s) doc")

    def test_integer_must_not_be_a_boolean(self):
        self.reg("CMD")["offset"] = True
        self.assert_invalid("expected an integer, found a boolean (true)")

    def test_reserved_register_has_no_fields(self):
        self.reg("OLDREG")["fields"] = copy.deepcopy(self.reg("SIZE")["fields"])
        self.assert_invalid("a reserved register has no fields")

    def test_register_needs_fields(self):
        del self.reg("SIZE")["fields"]
        self.assert_invalid("registers[SIZE]: a register needs at least one field")

    def test_unknown_generic(self):
        self.field("STATE", "lanes")["generic"] = "WAYS"
        self.assert_invalid("unknown generic 'WAYS'")

    def test_generic_must_fit_its_field(self):
        self.data["generics"][0]["max"] = 16
        self.assert_invalid("4 bits cannot hold LANES up to 16")

    def test_boolean_generic_needs_one_bit(self):
        self.field("STATE", "fast")["bits"] = [31, 30]
        self.assert_invalid("the boolean generic FAST needs a one-bit field")

    def test_unknown_enumeration(self):
        self.field("CMD", "op")["enum"] = "ops"
        self.assert_invalid("unknown enumeration 'ops'")

    def test_enumeration_must_fit_its_field(self):
        self.field("CMD", "op")["bits"] = [2, 0]
        self.assert_invalid("the 4-bit enumeration op does not fit 3 bits")

    def test_enumeration_value_must_fit_its_width(self):
        self.enum("op")["values"][1]["value"] = 0x10
        self.assert_invalid("enums[op].values[COPY].value: 16 is out of range")

    def test_enumeration_values_are_unique(self):
        self.enum("err")["values"][3]["value"] = 0x10
        self.assert_invalid("BAD_OP and BAD_SIZE have the same value 0x10")

    def test_onehot_values_are_single_bits(self):
        self.enum("op")["values"][1]["value"] = 0x3
        self.assert_invalid("0x03 is not a single bit (onehot enumeration)")

    def test_register_index_values_match_the_offsets(self):
        self.enum("which")["values"][1]["value"] = 2
        self.assert_invalid("register_index: value 2 but ADDR is word 1")

    def test_priority_names_are_known_and_active(self):
        self.enum("err")["priority"] = ["BAD_OP", "OLD"]
        self.assert_invalid("priority: OLD is retired")
        self.enum("err")["priority"] = ["BAD_OP", "WORSE"]
        self.assert_invalid("priority: 'WORSE' is not a value of err")

    def test_uses_and_operands_name_registers(self):
        self.enum("op")["values"][0]["uses"] = {"SIZE": "size", "OLDREG": "src_hv"}
        self.assert_invalid("values[ADD].uses: 'OLDREG' is not a register")
        self.enum("op")["values"][0]["operands"] = ["SIZE", "OLDREG"]
        del self.enum("op")["values"][0]["uses"]
        self.assert_invalid("values[ADD].operands: 'OLDREG' is not a register")

    def test_uses_is_a_mapping_with_known_roles(self):
        self.enum("op")["values"][0]["uses"] = ["SIZE", "ADDR"]
        self.assert_invalid("values[ADD].uses: expected a mapping register: role")
        self.enum("op")["values"][0]["uses"] = {"SIZE": "size", "ADDR": "pointer"}
        self.assert_invalid("values[ADD].uses.ADDR: unknown role 'pointer'")

    def test_version_must_match_the_version_register(self):
        self.data["version"] = "1.2.4"
        self.assert_invalid("VERSION fields major/minor/patch (1, 2, 3) do not match 1.2.4")

    def test_version_format(self):
        self.data["version"] = 1.2
        self.assert_invalid('version: expected "major.minor.patch"')

    def test_names_follow_the_case_rules(self):
        self.reg("CMD")["name"] = "Cmd"
        self.assert_invalid("'Cmd' is not a valid register name")

    def test_register_names_that_are_keywords_are_rejected(self):
        self.reg("CMD")["name"] = "SIGNAL"
        self.assert_invalid("'SIGNAL' is a reserved word in VHDL, C++ or Python")

    def test_schema_version_is_checked(self):
        self.data["schema"] = 2
        self.assert_invalid("unsupported schema 2")

    def test_map_must_fit_the_decoded_window(self):
        self.data["bus"]["decode_bits"] = 4
        self.assert_invalid("bus.map_bytes: 32 is out of range (must be in 4..16)")

    def test_repeated_yaml_key_is_rejected(self):
        handle, path = tempfile.mkstemp(suffix=".yaml")
        os.close(handle)
        self.addCleanup(os.remove, path)
        with open(path, "w", encoding="utf-8") as stream:
            stream.write("schema: 1\nschema: 1\n")
        with self.assertRaises(gen.RegmapError) as caught:
            gen.load_yaml(path)
        self.assertIn("repeated key 'schema'", str(caught.exception))

    def test_generated_identifier_collision_is_detected(self):
        self.reg("SCRATCH")["name"] = "MAP_BYTES"
        regmap = gen.parse(self.data, "map.yaml")
        with self.assertRaises(gen.RegmapError) as caught:
            gen.generate(regmap)
        self.assertIn("MAP_BYTES is defined twice", str(caught.exception))


class CliTest(unittest.TestCase):
    def test_main_reports_errors_on_stderr(self):
        root = tempfile.mkdtemp(prefix="gen_regmap_cli_")
        self.addCleanup(shutil.rmtree, root)
        stderr = io.StringIO()
        saved = sys.stderr
        sys.stderr = stderr
        try:
            status = gen.main(["--root", root, "--check"])
        finally:
            sys.stderr = saved
        self.assertEqual(status, 2)
        self.assertIn("rtl/regmap.yaml", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
