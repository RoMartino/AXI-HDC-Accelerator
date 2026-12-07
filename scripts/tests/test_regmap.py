# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Tests of the accelerator register map rtl/regmap.yaml and of its generated files.

Run with ``python3 -m pytest scripts/tests`` (or ``python3 -m unittest discover scripts/tests``).

* The four generated files of the repository are up to date (what ``--check`` verifies in CI).
* The map keeps the v1 offsets, exception codes and opcodes (cross-checked against the v1 RTL in
  ``hdl/`` while it exists) and defines the v2 contract registers (contract K4).
* The generated VHDL compiles with ``-Wall -Werror`` and its constants are right (GHDL >= 1.0
  with the VHDL-2008 libraries: ``$GHDL`` or ``ghdl`` on the PATH); the C++ header compiles with
  the warning set of ``sw/`` and ``-Werror`` (``$CXX`` or ``g++``; also ``$HDC_CROSS_CXX`` or
  ``arm-linux-gnueabihf-g++``), is clang-format and clang-tidy clean; the Python module equals
  the YAML and is ruff clean. A missing tool skips its test.
"""

import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
REPO = os.path.dirname(SCRIPTS)
SCRIPT = os.path.join(SCRIPTS, "gen_regmap.py")
REGMAP_YAML = os.path.join(REPO, "rtl", "regmap.yaml")
HDL = os.path.join(REPO, "hdl")
PACKAGE_IP = os.path.join(REPO, "ip", "package_ip.tcl")
SW_WARNINGS = [
    "-Wall",
    "-Wextra",
    "-Wpedantic",
    "-Wshadow",
    "-Wconversion",
    "-Wsign-conversion",
    "-Wold-style-cast",
    "-Wnon-virtual-dtor",
    "-Woverloaded-virtual",
    "-Wcast-align",
]

sys.path.insert(0, SCRIPTS)
import gen_regmap as gen  # noqa: E402


def repo_map():
    return gen.parse(gen.load_yaml(REGMAP_YAML), "rtl/regmap.yaml")


def run(cmd, cwd=None):
    return subprocess.run(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)


def tool(env_name, default):
    """Return the path of a tool from $env_name or the PATH, or None."""
    return shutil.which(os.environ.get(env_name, default))


# ------------------------------------------------------------------------------------------------
# Generated files of the repository and --check
# ------------------------------------------------------------------------------------------------


class RepositoryOutputsTest(unittest.TestCase):
    def test_check_passes_on_the_repository(self):
        result = run([sys.executable, SCRIPT, "--check"])
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("up to date", result.stdout)

    def test_committed_files_equal_the_generator_output(self):
        for relpath, content in gen.generate(repo_map()).items():
            with open(os.path.join(REPO, relpath), encoding="utf-8", newline="") as stream:
                self.assertEqual(stream.read(), content, relpath)

    def test_output_paths_are_those_of_contract_k4(self):
        self.assertEqual(
            [path for _, path in gen.OUTPUTS],
            [
                "rtl/hdc_regmap_pkg.vhd",
                "sw/include/hdc/regmap.hpp",
                "python/hdcref/regmap.py",
                "docs/register-map.md",
            ],
        )

    def test_every_output_has_the_licence_header_and_the_generated_marker(self):
        for relpath, content in gen.generate(repo_map()).items():
            head = "\n".join(content.splitlines()[:5])
            self.assertIn("SPDX-License-Identifier: Apache-2.0", head, relpath)
            self.assertIn("Copyright (c) 2025-2026 Rocco Martino", head, relpath)
            self.assertIn("GENERATED FILE - DO NOT EDIT", head, relpath)
            self.assertIn("rtl/regmap.yaml", head, relpath)

    def test_generation_is_deterministic(self):
        self.assertEqual(gen.generate(repo_map()), gen.generate(repo_map()))


# ------------------------------------------------------------------------------------------------
# The accelerator map (contract K4)
# ------------------------------------------------------------------------------------------------

# v1 register file, from the read multiplexer of hdl/Controllers/axi_regs.vhd (word index -> name
# of its internal register) and the v1 driver lib/inc/config.hpp; v2 name in the second column.
V1_MAP = {
    0x00: ("r_AXI_HVSIZE", "HVSIZE"),
    0x04: ("r_AXI_HVTYPE", "HVTYPE"),
    0x08: ("r_AXI_RS1", "RS1"),
    0x0C: ("r_AXI_RS2", "RS2"),
    0x10: ("r_AXI_RD", "RD"),
    0x14: ("r_AXI_HDC_INSTR", "INSTR"),
    0x18: ("r_AXI_HVCLASS", "HVCLASS"),
    0x1C: ("r_AXI_HDC_REQ", "HDC_REQ"),
    0x20: ("r_AXI_RSIZE", "RSIZE"),
    0x24: ("r_AXI_WSIZE", "WSIZE"),
    0x28: ("r_AXI_INTERRUPT", "INTERRUPT"),
    0x2C: ("r_AXI_SIMD_VALUE", "SIMD"),
    0x30: ("r_AXI_SPM_NUM_VALUE", "SPM_NUM"),
    0x34: ("r_slv_reg13", "PERF_BUNDLE"),
    0x38: ("r_slv_reg14", "PERF_BIND"),
    0x3C: ("r_slv_reg15", "PERF_SIM"),
    0x40: ("r_slv_reg16", "PERF_CLIP"),
    0x44: ("r_slv_reg17", "PERF_PERM"),
    0x48: ("r_slv_reg18", "PERF_SEARCH"),
    0x7C: ("r_AXI_TEST", "TEST"),
}


# Exception codes of v1 (constants *_EXCEPT_CODE of hdl/Packages/HDC_PKG.vhd, names as written
# there, typo included).
V1_EXC_CODES = {
    "ILLEGAL_INSN": 0x002,
    "LOAD_ERROR": 0x005,
    "STORE_ERROR": 0x007,
    "ECALL": 0x00B,
    "LOAD_MISALIGNED": 0x004,
    "STORE_MISALIGNED": 0x006,
    "ILLEGAL_VECTOR_SIZE": 0x100,
    "ILLEGAL_ADDRESS": 0x101,
    "SCRATCHPAD_OVERFLOW": 0x102,
    "READ_SAME_SCARTCHPAD": 0x103,
    "WRITE_SAME_SCARTCHPAD": 0x104,
    "SPM_A_OVERFLOW_RS1": 0x110,
    "SPM_A_OVERFLOW_RS2": 0x111,
    "SPM_A_OVERFLOW_RD": 0x112,
    "SPM_B_OVERFLOW_RS1": 0x120,
    "SPM_B_OVERFLOW_RS2": 0x121,
    "SPM_B_OVERFLOW_RD": 0x122,
    "SPM_C_OVERFLOW_RS1": 0x130,
    "SPM_C_OVERFLOW_RS2": 0x131,
    "SPM_C_OVERFLOW_RD": 0x132,
    "SPM_D_OVERFLOW_RS1": 0x140,
    "SPM_D_OVERFLOW_RS2": 0x141,
    "SPM_D_OVERFLOW_RD": 0x142,
}


def _read_hdl(relpath):
    with open(os.path.join(HDL, relpath), encoding="utf-8", errors="replace") as stream:
        return stream.read()


class AcceleratorMapTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.map = repo_map()
        cls.by_name = {r.name: r for r in cls.map.registers}

    def fields(self, name):
        return {f.name: f for f in self.by_name[name].fields}

    def test_v1_offsets_are_unchanged(self):
        for offset, (_, name) in V1_MAP.items():
            self.assertEqual(self.by_name[name].offset, offset, name)
            self.assertEqual(self.by_name[name].since, "v1", name)

    @unittest.skipUnless(os.path.isdir(HDL), "hdl/ (v1 RTL) is not in the tree any more")
    def test_v1_table_matches_the_v1_rtl(self):
        text = _read_hdl("Controllers/axi_regs.vhd")
        pattern = r'when b"([01]{5})" => reg_data_out <= (\w+);'
        mux = {int(bits, 2) * 4: reg for bits, reg in re.findall(pattern, text)}
        for offset, (v1_reg, _) in V1_MAP.items():
            self.assertEqual(mux[offset], v1_reg, hex(offset))
        perf = re.findall(r"(r_slv_reg1[3-8]) <= perf_(\w+)_count_i;", text)
        self.assertEqual(
            [(reg, kind) for reg, kind in perf],
            [
                ("r_slv_reg13", "bundle"),
                ("r_slv_reg14", "bind"),
                ("r_slv_reg15", "sim"),
                ("r_slv_reg16", "clip"),
                ("r_slv_reg17", "perm"),
                ("r_slv_reg18", "as"),
            ],
        )
        for offset in range(0x4C, 0x7C, 4):  # scratch registers in v1: free for v2
            self.assertRegex(mux[offset], r"^r_slv_reg(19|2\d|30)$")

    @unittest.skipUnless(os.path.isdir(HDL), "hdl/ (v1 RTL) is not in the tree any more")
    def test_hvtype_and_hdc_req_drive_nothing_in_v1(self):
        hdl_text = ""
        for dirpath, _, files in os.walk(HDL):
            for name in files:
                if name.endswith(".vhd") and name != "axi_regs.vhd":
                    with open(
                        os.path.join(dirpath, name), encoding="utf-8", errors="replace"
                    ) as stream:
                        hdl_text += stream.read()
        code = re.sub(r"--[^\n]*", "", hdl_text)
        # Only declarations, port maps and the port of exception_ctrl: never on the right of an
        # assignment or in a condition.
        for signal in ("AXI_HVTYPE", "AXI_HDC_REQ"):
            uses = [line.strip() for line in code.splitlines() if signal in line]
            for line in uses:
                self.assertRegex(line, rf"^(signal\s+{signal}\b|{signal}\s*(=>|:\s*in\b))", line)
        self.assertTrue(self.by_name["HVTYPE"].reserved)
        self.assertTrue(self.by_name["HDC_REQ"].reserved)
        self.assertTrue(self.by_name["INTERRUPT"].reserved)

    def test_new_registers_are_in_the_free_window_aligned_and_distinct(self):
        offsets = [r.offset for r in self.map.registers]
        self.assertEqual(len(offsets), len(set(offsets)))
        for register in self.map.registers:
            self.assertEqual(register.offset % 4, 0)
            if register.since == "v2":
                self.assertTrue(0x4C <= register.offset <= 0x78, register.name)
        added = {r.name: r.offset for r in self.map.registers if r.since == "v2"}
        self.assertEqual(
            added,
            {
                "ID": 0x4C,
                "VERSION": 0x50,
                "CONFIG": 0x54,
                "STATUS": 0x58,
                "CONTROL": 0x5C,
                "EXC_CODE": 0x60,
                "SEARCH_DIST": 0x64,
                "SEARCH_IDX": 0x68,
                "EXC_INFO": 0x6C,
            },
        )
        self.assertEqual(len(self.map.words()), 32)
        self.assertEqual(self.map.decode_bits, 12)  # the 4 KiB segment of the Zybo design

    def test_status_fields(self):
        status = self.fields("STATUS")
        expected = {
            "busy": (0, "ro"),
            "done": (1, "w1c"),
            "error": (2, "w1c"),
            "overflow": (3, "w1c"),
            "rejected": (4, "w1c"),
        }
        self.assertEqual({n: (f.lsb, f.access) for n, f in status.items()}, expected)
        for field in status.values():
            self.assertEqual((field.width, field.reset, field.soft_reset), (1, 0, "clear"))

    def test_control_fields_and_irq_enables_aligned_with_the_flags(self):
        control = self.fields("CONTROL")
        self.assertEqual(
            {n: (f.lsb, f.access) for n, f in control.items()},
            {
                "soft_reset": (0, "w1p"),
                "irq_en_done": (1, "rw"),
                "irq_en_error": (2, "rw"),
                "perf_clear": (3, "w1p"),
            },
        )
        status = self.fields("STATUS")
        self.assertEqual(control["irq_en_done"].lsb, status["done"].lsb)
        self.assertEqual(control["irq_en_error"].lsb, status["error"].lsb)

    def test_identity_and_version(self):
        magic = self.fields("ID")["magic"].value
        self.assertEqual(magic, 0x48444341)
        self.assertEqual(magic.to_bytes(4, "big"), b"HDCA")
        self.assertEqual(self.map.version, (2, 0, 0))
        self.assertEqual(self.by_name["VERSION"].reset, 0x00020000)

    def test_config_holds_every_supported_generic_value(self):
        config = self.fields("CONFIG")
        self.assertEqual(
            {n: (f.lsb, f.width, f.generic) for n, f in config.items()},
            {
                "simd": (0, 8, "SIMD"),
                "spm_num": (8, 8, "SPM_NUM"),
                "counter_bits": (16, 8, "COUNTER_BITS"),
                "addr_width": (24, 6, "ADDR_WIDTH"),
                "perf_counters": (31, 1, "PERF_COUNTERS"),
            },
        )
        for generic in self.map.generics:
            if generic.max is not None:
                for field in self.map.fields_using_generic(generic.name):
                    self.assertLess(generic.max, 1 << field.width, (generic.name, field.name))

    def test_every_v1_exception_code_is_kept_with_its_value(self):
        codes = {v.value: v for v in self.map.enum("exc_code").values}
        for name, value in V1_EXC_CODES.items():
            self.assertIn(value, codes, name)
            entry = codes[value]
            self.assertIn(name, (entry.name, entry.v1_name))

    @unittest.skipUnless(os.path.isdir(HDL), "hdl/ (v1 RTL) is not in the tree any more")
    def test_v1_exception_table_matches_the_v1_rtl(self):
        text = _read_hdl("Packages/HDC_PKG.vhd")
        pattern = (
            r"constant (\w+)_EXCEPT_CODE\s*:\s*std_logic_vector\(31 downto 0\)\s*:=\s*"
            r'x"([0-9A-Fa-f]+)"'
        )
        v1 = {name: int(value, 16) for name, value in re.findall(pattern, text)}
        self.assertEqual(v1, V1_EXC_CODES)

    def test_exception_priority_is_the_documented_list(self):
        # Written by hand on purpose: hdcref/isa.py, the RTL and the C++ checker follow this order.
        self.assertEqual(
            list(self.map.enum("exc_code").priority),
            [
                "ILLEGAL_INSTRUCTION",
                "ILLEGAL_VECTOR_SIZE",
                "ILLEGAL_ADDRESS",
                "SCRATCHPAD_OVERFLOW",
                "ILLEGAL_OPERAND",
                "READ_SAME_SCRATCHPAD",
                "WRITE_SAME_SCRATCHPAD",
            ],
        )

    def test_exception_operands_written_by_hand(self):
        operands = {v.name: v.operands for v in self.map.enum("exc_code").values if v.operands}
        self.assertEqual(
            operands,
            {
                "ILLEGAL_INSTRUCTION": ("INSTR",),
                "ILLEGAL_VECTOR_SIZE": ("HVSIZE", "WSIZE", "RSIZE"),
                "ILLEGAL_ADDRESS": ("RS1", "RS2", "RD"),
                "SCRATCHPAD_OVERFLOW": ("RS1", "RS2", "RD"),
                "READ_SAME_SCRATCHPAD": ("RS2",),
                "WRITE_SAME_SCRATCHPAD": ("RD",),
                "ILLEGAL_OPERAND": ("RS2", "HVCLASS"),
                "TLAST_MISMATCH": ("WSIZE",),
            },
        )
        self.assertEqual(
            {v.name: v.value for v in self.map.enum("exc_operand").values},
            {
                "HVSIZE": 0,
                "RS1": 2,
                "RS2": 3,
                "RD": 4,
                "INSTR": 5,
                "HVCLASS": 6,
                "RSIZE": 8,
                "WSIZE": 9,
            },
        )

    def test_exc_info_fields_written_by_hand(self):
        info = self.fields("EXC_INFO")
        self.assertEqual(
            {n: (f.lsb, f.width, f.access, f.enum, f.reset, f.soft_reset) for n, f in info.items()},
            {
                "opcode": (0, 8, "ro", "opcode", 0, "clear"),
                "operand": (8, 4, "ro", "exc_operand", 0, "clear"),
            },
        )
        code = self.fields("EXC_CODE")["code"]
        self.assertEqual(
            (code.lsb, code.width, code.enum, code.soft_reset), (0, 16, "exc_code", "clear")
        )

    def test_opcode_uses_written_by_hand(self):
        uses = {v.name: dict(v.uses) for v in self.map.enum("opcode").values}
        self.assertEqual(
            uses,
            {
                "BIND": {"HVSIZE": "size", "RS1": "src_hv", "RS2": "src_hv", "RD": "dst_hv"},
                "BUNDLE": {
                    "HVSIZE": "size",
                    "RS1": "src_counters",
                    "RS2": "src_hv",
                    "RD": "dst_counters",
                },
                "CLIP": {"HVSIZE": "size", "RS1": "src_counters", "RS2": "scalar", "RD": "dst_hv"},
                "PERM": {"HVSIZE": "size", "RS1": "src_hv", "RS2": "scalar", "RD": "dst_hv"},
                "SIM": {"HVSIZE": "size", "RS1": "src_hv", "RS2": "src_hv", "RD": "dst_word"},
                "SEARCH": {
                    "HVSIZE": "size",
                    "HVCLASS": "count",
                    "RS1": "src_hv",
                    "RS2": "src_classes",
                    "RD": "dst_word",
                },
                "MEMLD": {"WSIZE": "size", "RS1": "dst_buffer"},
                "MEMSTR": {"RSIZE": "size", "RS1": "src_buffer"},
            },
        )

    @unittest.skipUnless(os.path.isfile(PACKAGE_IP), "ip/package_ip.tcl not found")
    def test_generic_max_values_match_the_ip_packaging(self):
        with open(PACKAGE_IP, encoding="utf-8") as stream:
            text = stream.read()
        allowed = {}
        for name, values in re.findall(r"restrict_list \$core (\w+) \{([0-9 ]+)\}", text):
            allowed[name] = max(int(v) for v in values.split())
        ranged = re.search(r"foreach param \{([A-Z_ ]+)\}.*?range_maximum (\d+)", text, re.S)
        for name in ranged.group(1).split():
            allowed[name] = int(ranged.group(2))
        generics = {g.name: g.max for g in self.map.generics if g.max is not None}
        self.assertEqual(generics, allowed)

    def test_v2_exception_codes(self):
        enum = self.map.enum("exc_code")
        active = {v.name: v.value for v in enum.values if not v.retired}
        self.assertEqual(
            active,
            {
                "NONE": 0x000,
                "ILLEGAL_INSTRUCTION": 0x002,
                "ILLEGAL_VECTOR_SIZE": 0x100,
                "ILLEGAL_ADDRESS": 0x101,
                "SCRATCHPAD_OVERFLOW": 0x102,
                "READ_SAME_SCRATCHPAD": 0x103,
                "WRITE_SAME_SCRATCHPAD": 0x104,
                "ILLEGAL_OPERAND": 0x105,
                "TLAST_MISMATCH": 0x106,
            },
        )
        # every issue-time check has a priority; TLAST_MISMATCH happens at the end of a MEMLD
        self.assertEqual(set(enum.priority), set(active) - {"NONE", "TLAST_MISMATCH"})
        operands = {v.name for v in self.map.enum("exc_operand").values}
        for value in enum.values:
            if not value.retired and value.name != "NONE":
                self.assertTrue(value.operands, value.name)
                self.assertLessEqual(set(value.operands), operands, value.name)
        self.assertEqual(self.fields("EXC_CODE")["code"].enum, "exc_code")
        self.assertEqual(self.fields("EXC_INFO")["operand"].enum, "exc_operand")

    def test_opcodes_are_the_v1_one_hot_values(self):
        opcodes = {v.name: v.value for v in self.map.enum("opcode").values}
        self.assertEqual(
            opcodes,
            {
                "BIND": 0x01,
                "BUNDLE": 0x02,
                "CLIP": 0x04,
                "PERM": 0x08,
                "SIM": 0x10,
                "SEARCH": 0x20,
                "MEMLD": 0x40,
                "MEMSTR": 0x80,
            },
        )
        if os.path.isdir(HDL):
            text = _read_hdl("Packages/HDC_PKG.vhd")
            for value in self.map.enum("opcode").values:
                bit = re.search(rf"{value.v1_name}_bit_position\s*:\s*natural\s*:=\s*(\d+)", text)
                self.assertEqual(1 << int(bit.group(1)), value.value, value.name)

    def test_soft_reset_keeps_configuration_and_clears_state(self):
        keep = {
            "HVSIZE",
            "RS1",
            "RS2",
            "RD",
            "HVCLASS",
            "RSIZE",
            "WSIZE",
            "TEST",
            "PERF_BUNDLE",
            "PERF_BIND",
            "PERF_SIM",
            "PERF_CLIP",
            "PERF_PERM",
            "PERF_SEARCH",
        }
        clear = {"INSTR", "STATUS", "EXC_CODE", "EXC_INFO", "SEARCH_DIST", "SEARCH_IDX"}
        for register in self.map.active:
            for field in register.fields:
                if register.name in keep:
                    self.assertEqual(field.soft_reset, "keep", register.name)
                elif register.name in clear:
                    self.assertEqual(field.soft_reset, "clear", register.name)
        self.assertEqual(self.fields("CONTROL")["irq_en_done"].soft_reset, "keep")

    def test_writable_words(self):
        writable = {r.name for r in self.map.words() if r.writable}
        self.assertEqual(
            writable,
            {
                "HVSIZE",
                "RS1",
                "RS2",
                "RD",
                "INSTR",
                "HVCLASS",
                "RSIZE",
                "WSIZE",
                "STATUS",
                "CONTROL",
                "TEST",
            },
        )


# ------------------------------------------------------------------------------------------------
# The generated files compile and lint
# ------------------------------------------------------------------------------------------------


def _ghdl():
    path = tool("GHDL", "ghdl")
    if not path:
        return None
    version = run([path, "--version"]).stdout
    match = re.search(r"GHDL (\d+)\.", version)
    return path if match and int(match.group(1)) >= 1 else None


class VhdlTest(unittest.TestCase):
    @unittest.skipUnless(_ghdl(), "GHDL >= 1.0 not found (set $GHDL or put it on the PATH)")
    def test_package_compiles_and_constants_are_right(self):
        regmap = repo_map()
        work = tempfile.mkdtemp(prefix="ghdl_regmap_")
        self.addCleanup(shutil.rmtree, work)
        checks = []

        def eq(name, value):
            checks.append(f'    assert {name} = {value} report "{name}" severity failure;')

        def slv(name, value, width):
            eq(name, f"std_logic_vector(to_unsigned({value}, {width}))")

        for register in regmap.active:
            eq(f"REG_{register.name}_OFFSET", register.offset)
            eq(f"REG_{register.name}_INDEX", register.offset // 4)
            slv(f"REG_{register.name}_RESET", register.reset, 32)
            slv(f"REG_{register.name}_W1C_MASK", register.access_mask("w1c"), 32)
            for field in register.fields:
                base = f"{register.name}_{field.name.upper()}"
                eq(base + "_LSB", field.lsb)
                eq(base + "_MSB", field.msb)
        for enum in regmap.enums:
            for value in enum.values:
                if not value.retired:
                    slv(f"{enum.name.upper()}_{value.name}", value.value, enum.width)
        eq("pack_config(16, 4, 16, 16, true)", 'x"90100410"')
        eq("pack_config(4, 15, 8, 20, false)", 'x"14080F04"')
        eq("pack_simd(32)", 'x"00000020"')
        tb = os.path.join(work, "tb_regmap.vhd")
        with open(tb, "w", encoding="utf-8") as stream:
            stream.write(
                "\n".join(
                    [
                        "library ieee;",
                        "use ieee.std_logic_1164.all;",
                        "use ieee.numeric_std.all;",
                        "use work.hdc_regmap_pkg.all;",
                        "entity tb_regmap is",
                        "end entity;",
                        "architecture sim of tb_regmap is",
                        "begin",
                        "  process",
                        "  begin",
                    ]
                    + checks
                    + [
                        '    report "hdc_regmap_pkg OK";',
                        "    wait;",
                        "  end process;",
                        "end architecture;",
                        "",
                    ]
                )
            )
        ghdl = _ghdl()
        common = ["--std=08", "--workdir=" + work]
        for source in (os.path.join(REPO, "rtl", "hdc_regmap_pkg.vhd"), tb):
            result = run([ghdl, "-a", "-Wall", "-Werror"] + common + [source])
            self.assertEqual(result.returncode, 0, result.stdout)
        result = run([ghdl, "--elab-run"] + common + ["tb_regmap"], cwd=work)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("hdc_regmap_pkg OK", result.stdout)
        self.assertGreater(len(checks), 200)


class CppTest(unittest.TestCase):
    def write_test_program(self, directory):
        regmap = repo_map()
        lines = [
            "#include <cstdio>",
            "#include <cstring>",
            "",
            '#include "hdc/regmap.hpp"',
            "",
            "namespace rm = hdc::regmap;",
            "",
        ]
        for register in regmap.active:
            ns = f"rm::reg::{register.name.lower()}"
            lines.append(f"static_assert({ns}::kOffset == 0x{register.offset:X}u);")
            lines.append(f"static_assert({ns}::kReset == 0x{register.reset:X}u);")
            for field in register.fields:
                ident = f"{ns}::k{gen._camel(field.name)}"
                lines.append(
                    f"static_assert({ident}.lsb == {field.lsb}u && "
                    f"{ident}.width == {field.width}u);"
                )
                lines.append(f"static_assert({ident}.mask() == 0x{field.mask:X}u);")
        for enum in regmap.enums:
            for value in enum.values:
                lines.append(
                    f"static_assert(rm::{enum.name}::k{gen._camel(value.name)} == "
                    f"0x{value.value:X}u);"
                )
        lines += [
            "static_assert(rm::reg::id::kMagicValue == 0x48444341u);",
            "static_assert(rm::reg::config::pack({16, 4, 16, 16, true}) == 0x90100410u);",
            "static_assert(rm::reg::status::kDone.put(1u) == 0x2u);",
            "static_assert(rm::reg::status::kDone.get(0x1Fu) == 1u);",
            "static_assert(rm::reg::config::kAddrWidth.fits(63u));",
            "static_assert(!rm::reg::config::kAddrWidth.fits(64u));",
            "static_assert(rm::kRegisters.size() == rm::kNumWords);",
            "static_assert(rm::info(rm::reg::status::kOffset).w1c_mask == 0x1Eu);",
            "static_assert(rm::info(rm::reg::control::kOffset).w1p_mask == 0x9u);",
            "static_assert(rm::info(0x04u).reserved);",
            "",
            "int main() {",
            "  int errors = 0;",
            "  for (std::size_t i = 0; i < rm::kRegisters.size(); ++i) {",
            "    if (rm::kRegisters[i].offset != 4u * i) { ++errors; }",
            "  }",
            "  const char* name = rm::name_of(rm::exc_code::kEntries, 0x106u);",
            '  if (name == nullptr || std::strcmp(name, "TLAST_MISMATCH") != 0) {',
            "    ++errors;",
            "  }",
            "  if (rm::name_of(rm::exc_code::kEntries, 0x1F0u) != nullptr) { ++errors; }",
            "  if (rm::kRegisters[22].w1c_mask != 0x1Eu) { ++errors; }",
            '  std::printf("%s\\n", errors == 0 ? "regmap.hpp OK" : "regmap.hpp FAILED");',
            "  return errors;",
            "}",
            "",
        ]
        path = os.path.join(directory, "test_regmap.cpp")
        with open(path, "w", encoding="utf-8") as stream:
            stream.write("\n".join(lines))
        return path

    def compile_and_run(self, compiler, run_it):
        work = tempfile.mkdtemp(prefix="cpp_regmap_")
        self.addCleanup(shutil.rmtree, work)
        source = self.write_test_program(work)
        exe = os.path.join(work, "test_regmap")
        result = run(
            [compiler, "-std=c++17", "-Werror"]
            + SW_WARNINGS
            + ["-I", os.path.join(REPO, "sw", "include"), source, "-o", exe]
        )
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(result.stdout, "")  # no warning either
        if run_it:
            result = run([exe])
            self.assertEqual(result.returncode, 0, result.stdout)
            self.assertIn("regmap.hpp OK", result.stdout)

    @unittest.skipUnless(tool("CXX", "g++"), "no host C++ compiler")
    def test_header_compiles_with_the_sw_warning_set_and_values_are_right(self):
        self.compile_and_run(tool("CXX", "g++"), run_it=True)

    @unittest.skipUnless(
        tool("HDC_CROSS_CXX", "arm-linux-gnueabihf-g++"),
        "no arm-linux-gnueabihf-g++ (set $HDC_CROSS_CXX)",
    )
    def test_header_compiles_with_the_board_cross_compiler(self):
        self.compile_and_run(tool("HDC_CROSS_CXX", "arm-linux-gnueabihf-g++"), run_it=False)

    @unittest.skipUnless(tool("CLANG_FORMAT", "clang-format"), "clang-format not found")
    def test_header_is_clang_format_clean(self):
        header = os.path.join(REPO, "sw", "include", "hdc", "regmap.hpp")
        result = run(
            [
                tool("CLANG_FORMAT", "clang-format"),
                "--dry-run",
                "--Werror",
                "--style=file:" + os.path.join(REPO, "sw", ".clang-format"),
                header,
            ]
        )
        self.assertEqual(result.returncode, 0, result.stdout)

    @unittest.skipUnless(tool("CLANG_TIDY", "clang-tidy"), "clang-tidy not found")
    def test_header_is_clang_tidy_clean(self):
        work = tempfile.mkdtemp(prefix="tidy_regmap_")
        self.addCleanup(shutil.rmtree, work)
        source = os.path.join(work, "use_regmap.cpp")
        with open(source, "w", encoding="utf-8") as stream:
            stream.write(
                '#include "hdc/regmap.hpp"\n'
                "unsigned f(unsigned v) { return hdc::regmap::reg::status::kDone.get(v); }\n"
            )
        result = run(
            [
                tool("CLANG_TIDY", "clang-tidy"),
                "--quiet",
                "--config-file=" + os.path.join(REPO, "sw", ".clang-tidy"),
                "--header-filter=.*regmap\\.hpp",
                source,
                "--",
                "-std=c++17",
                "-I",
                os.path.join(REPO, "sw", "include"),
            ]
        )
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertNotIn("warning:", result.stdout)


class PythonModuleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = os.path.join(REPO, "python", "hdcref", "regmap.py")
        spec = importlib.util.spec_from_file_location("generated_regmap", path)
        cls.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.module)

    def test_values_equal_the_yaml(self):
        regmap = repo_map()
        mod = self.module
        self.assertEqual(mod.HW_VERSION, (2, 0, 0))
        self.assertEqual(len(mod.REGISTERS), 32)
        for register in regmap.words():
            info = mod.BY_OFFSET[register.offset]
            self.assertEqual(
                (info.name, info.reserved, info.reset),
                (register.name, register.reserved, register.reset),
            )
            if not register.reserved:
                self.assertEqual(getattr(mod, register.name), register.offset)
                for field in register.fields:
                    obj = getattr(mod, f"{register.name}_{field.name.upper()}")
                    self.assertEqual(
                        (obj.lsb, obj.width, obj.access), (field.lsb, field.width, field.access)
                    )
        self.assertEqual(mod.ExcCode.TLAST_MISMATCH, 0x106)
        self.assertEqual(mod.pack_config(16, 4, 16, 16, True), 0x90100410)

    @unittest.skipUnless(tool("RUFF", "ruff"), "ruff not found")
    def test_module_is_ruff_clean(self):
        result = run([tool("RUFF", "ruff"), "check", "python/hdcref/regmap.py"], cwd=REPO)
        self.assertEqual(result.returncode, 0, result.stdout)


if __name__ == "__main__":
    unittest.main()
