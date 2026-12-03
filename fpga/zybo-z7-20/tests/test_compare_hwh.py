# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Tests for compare_hwh.py (IP set, parameters, connectivity, address map and
utilization of a rebuilt design against the V9 export)."""
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
BOARD_DIR = os.path.dirname(HERE)
REPO = os.path.dirname(os.path.dirname(BOARD_DIR))
TOOL = os.path.join(BOARD_DIR, "compare_hwh.py")
V9_XSA = os.environ.get(
    "HDC_V9_XSA", os.path.join(REPO, "petalinux", "hw", "ZYNQ_HDC_HW_ACCL_V9.xsa"))


def run_tool(*args):
    proc = subprocess.run([sys.executable, TOOL] + list(args),
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          universal_newlines=True)
    return proc.returncode, proc.stdout


def doctor(src, dst, hwh=(), sysdef=()):
    """Copy an XSA applying text replacements to the .hwh and sysdef.xml."""
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(dst, "w") as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            reps = hwh if item.filename.endswith(".hwh") else \
                sysdef if item.filename == "sysdef.xml" else ()
            if reps:
                text = data.decode("utf-8")
                for old, new in reps:
                    assert old in text, old
                    text = text.replace(old, new, 1)
                data = text.encode("utf-8")
            zout.writestr(item, data)


sys.path.insert(0, BOARD_DIR)
import compare_hwh  # noqa: E402


class PortRuleTest(unittest.TestCase):
    """Connectivity is a set of edges "A.p -- B.q" ("A.p -- <unconnected>")."""

    def test_absent_port_equals_unconnected_port(self):
        # An IP revision may expose an extra, unconnected port (or the reference
        # may list one that the rebuild drops): electrically the same.
        self.assertEqual(compare_hwh.diff_ports({"a.x -- <unconnected>"}, set()), [])
        self.assertEqual(compare_hwh.diff_ports(set(), {"a.x -- <unconnected>"}), [])

    def test_absent_port_differs_from_connected_port(self):
        self.assertEqual(compare_hwh.diff_ports({"a.x -- b.y"}, set()),
                         [("a.x -- b.y", "connected", None)])

    def test_unconnected_versus_connected_is_reported(self):
        diffs = compare_hwh.diff_ports({"a.x -- <unconnected>"}, {"a.x -- b.y"})
        self.assertEqual(sorted(d[0] for d in diffs), ["a.x -- <unconnected>", "a.x -- b.y"])

    def test_edge_ignore_matches_either_endpoint_only(self):
        self.assertTrue(compare_hwh.edge_matches("a.x -- b.y", ["b.*"]))
        self.assertTrue(compare_hwh.edge_matches("a.x -- b.y", ["a.x"]))
        self.assertFalse(compare_hwh.edge_matches("a.x -- b.y", ["c.*", "a.y"]))


class ExpectedFileTest(unittest.TestCase):

    def test_parse(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "x.txt")
            with open(path, "w") as f:
                f.write("# comment\ncell a\nparam a.*\nport b.c  # trailing\n"
                        "bus d.E\naddr *reg0\npcw PCW_X\nutilization skip\n\n")
            exp = compare_hwh.read_expected([path])
        self.assertEqual(exp["cell"], ["a"])
        self.assertEqual(exp["param"], ["a.*"])
        self.assertEqual(exp["port"], ["b.c"])
        self.assertEqual(exp["bus"], ["d.E"])
        self.assertEqual(exp["addr"], ["*reg0"])
        self.assertEqual(exp["pcw"], ["PCW_X"])
        self.assertTrue(exp["skip_utilization"])

    def test_bad_line_is_an_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "x.txt")
            with open(path, "w") as f:
                f.write("prams a.*\n")
            with self.assertRaises(compare_hwh.InputError):
                compare_hwh.read_expected([path])


class RequiredEntriesTest(unittest.TestCase):
    """"= value" entries and "edge"/"cut" entries are assertions on the design,
    not just tolerated differences."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.bad = os.path.join(self.tmp.name, "doctored.xsa")
        self.exp = os.path.join(self.tmp.name, "e.txt")
        self.cfg = os.path.join(self.tmp.name, "config.txt")

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, expected, config="DMA_LEN_WIDTH=23\nSIMD=8\n"):
        with open(self.exp, "w") as f:
            f.write(expected)
        with open(self.cfg, "w") as f:
            f.write(config)

    def test_variables_come_from_the_configuration(self):
        self.write("param a.b = ${DMA_LEN_WIDTH}\nparam a.c = ${STREAM_BITS}\n"
                   "param a.d = ${STREAM_BYTES}\n")
        exp = compare_hwh.read_expected([self.exp], compare_hwh.read_config(self.cfg))
        self.assertEqual(exp["require"]["param"], [("a.b", "23"), ("a.c", "256"), ("a.d", "32")])
        self.assertEqual(exp["param"], [])

    def test_unknown_variable_is_an_error(self):
        self.write("param a.b = ${NOPE}\n")
        with self.assertRaises(compare_hwh.InputError):
            compare_hwh.read_expected([self.exp], compare_hwh.read_config(self.cfg))

    @unittest.skipUnless(os.path.isfile(V9_XSA), "V9 XSA not available")
    def test_required_value(self):
        doctor(V9_XSA, self.bad, hwh=[
            ('NAME="c_sg_length_width" VALUE="16"', 'NAME="c_sg_length_width" VALUE="23"')])
        self.write("param axi_dma_0.c_sg_length_width = ${DMA_LEN_WIDTH}\n")
        code, out = run_tool(V9_XSA, self.bad, "--expected", self.exp, "--config", self.cfg)
        self.assertEqual(code, 0, out)
        # another value, or the unchanged V9 value, does not satisfy the entry
        for dut, value in ((self.bad, "22"), (V9_XSA, "23")):
            self.write("param axi_dma_0.c_sg_length_width = %s\n" % value)
            code, out = run_tool(V9_XSA, dut, "--expected", self.exp)
            self.assertEqual(code, 1, out)
            self.assertIn("REQUIRED", out)

    @unittest.skipUnless(os.path.isfile(V9_XSA), "V9 XSA not available")
    def test_required_new_and_removed_connections(self):
        moved = ('<CONNECTION INSTANCE="axi_dma_0" PORT="s2mm_introut"/>',
                 '<CONNECTION INSTANCE="axi_gpio_0" PORT="gpio_io_o"/>')
        other_side = ('<CONNECTION INSTANCE="xlconcat_0" PORT="In1"/>',
                      '<CONNECTION INSTANCE="axi_gpio_0" PORT="gpio_io_o"/>')
        doctor(V9_XSA, self.bad, hwh=[moved, other_side])
        rules = ("edge xlconcat_0.In1 axi_gpio_0.gpio_io_o\n"
                 "cut axi_dma_0.s2mm_introut xlconcat_0.In1\n"
                 "port axi_dma_0.s2mm_introut\n")
        self.write(rules)
        code, out = run_tool(V9_XSA, self.bad, "--expected", self.exp)
        self.assertEqual(code, 0, out)
        # against an unmodified design both assertions fail
        code, out = run_tool(V9_XSA, V9_XSA, "--expected", self.exp)
        self.assertEqual(code, 1, out)
        self.assertIn("REQUIRED edge", out)
        self.assertIn("REQUIRED cut", out)

    @unittest.skipUnless(os.path.isfile(V9_XSA), "V9 XSA not available")
    def test_edge_entry_does_not_hide_other_connections_of_the_pin(self):
        doctor(V9_XSA, self.bad, hwh=[
            ('<CONNECTION INSTANCE="axi_dma_0" PORT="s2mm_introut"/>',
             '<CONNECTION INSTANCE="axi_gpio_0" PORT="gpio_io_o"/>')])
        self.write("edge xlconcat_0.In1 HDC_HW_Accelerator_v_0.*\n")
        code, out = run_tool(V9_XSA, self.bad, "--expected", self.exp)
        self.assertEqual(code, 1, out)
        self.assertIn("xlconcat_0.In1", out)


@unittest.skipUnless(os.path.isfile(V9_XSA), "V9 XSA not available")
class CompareHwhTest(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.bad = os.path.join(self.tmp.name, "doctored.xsa")

    def tearDown(self):
        self.tmp.cleanup()

    def test_v9_against_itself_is_equivalent(self):
        code, out = run_tool(V9_XSA, V9_XSA)
        self.assertEqual(code, 0, out)
        self.assertIn("EQUIVALENT", out)
        self.assertIn("LUT", out)

    def test_parameter_difference_is_reported(self):
        doctor(V9_XSA, self.bad, hwh=[
            ('NAME="c_sg_length_width" VALUE="16"', 'NAME="c_sg_length_width" VALUE="23"')])
        code, out = run_tool(V9_XSA, self.bad)
        self.assertEqual(code, 1, out)
        self.assertIn("axi_dma_0.c_sg_length_width", out)

    def test_ignored_parameter_is_not_a_failure(self):
        doctor(V9_XSA, self.bad, hwh=[
            ('NAME="c_sg_length_width" VALUE="16"', 'NAME="c_sg_length_width" VALUE="23"'),
            ('NAME="C_SG_LENGTH_WIDTH" VALUE="16"', 'NAME="C_SG_LENGTH_WIDTH" VALUE="23"')])
        code, out = run_tool(V9_XSA, self.bad, "--ignore-param", "axi_dma_0.c_sg_length_width",
                             "--ignore-param", "axi_dma_0.C_SG_LENGTH_WIDTH")
        self.assertEqual(code, 0, out)

    def test_address_difference_is_reported(self):
        doctor(V9_XSA, self.bad, hwh=[
            ('BASEVALUE="0x41200000"', 'BASEVALUE="0x41210000"')])
        code, out = run_tool(V9_XSA, self.bad)
        self.assertEqual(code, 1, out)
        self.assertIn("0x41210000", out)

    def test_ip_version_difference_is_reported(self):
        doctor(V9_XSA, self.bad, hwh=[
            ('VLNV="xilinx.com:ip:axi_gpio:2.0"', 'VLNV="xilinx.com:ip:axi_gpio:2.1"')])
        code, out = run_tool(V9_XSA, self.bad)
        self.assertEqual(code, 1, out)
        self.assertIn("axi_gpio_0", out)

    def test_connectivity_difference_is_reported(self):
        # Wire IRQ_F2P In1 to the GPIO output instead of the S2MM interrupt.
        doctor(V9_XSA, self.bad, hwh=[
            ('<CONNECTION INSTANCE="axi_dma_0" PORT="s2mm_introut"/>',
             '<CONNECTION INSTANCE="axi_gpio_0" PORT="gpio_io_o"/>')])
        code, out = run_tool(V9_XSA, self.bad)
        self.assertEqual(code, 1, out)
        self.assertIn("xlconcat_0.In1", out)

    def test_ignored_port_is_not_a_failure(self):
        doctor(V9_XSA, self.bad, hwh=[
            ('<CONNECTION INSTANCE="axi_dma_0" PORT="s2mm_introut"/>',
             '<CONNECTION INSTANCE="axi_gpio_0" PORT="gpio_io_o"/>')])
        code, out = run_tool(V9_XSA, self.bad, "--ignore-port", "xlconcat_0.In[0-9]")
        self.assertEqual(code, 0, out)
        self.assertIn("1 ignored", out)

    def test_expected_file_accepts_listed_differences_only(self):
        doctor(V9_XSA, self.bad, hwh=[
            ('NAME="c_sg_length_width" VALUE="16"', 'NAME="c_sg_length_width" VALUE="23"'),
            ('NAME="C_SG_LENGTH_WIDTH" VALUE="16"', 'NAME="C_SG_LENGTH_WIDTH" VALUE="23"'),
            ('<CONNECTION INSTANCE="axi_dma_0" PORT="s2mm_introut"/>',
             '<CONNECTION INSTANCE="axi_gpio_0" PORT="gpio_io_o"/>')])
        exp = os.path.join(self.tmp.name, "dma.txt")
        with open(exp, "w") as f:
            f.write("param axi_dma_0.c_sg_length_width\nparam axi_dma_0.C_SG_LENGTH_WIDTH\n"
                    "port HDC_HW_Accelerator_v_0.*\n")
        code, out = run_tool(V9_XSA, self.bad, "--expected", exp)
        self.assertEqual(code, 1, out)       # the interrupt edge is not expected
        self.assertIn("[parameters] OK", out)
        self.assertIn("axi_gpio_0.gpio_io_o -- xlconcat_0.In1", out)
        with open(exp, "a") as f:
            f.write("port xlconcat_0.In1\n")
        code, out = run_tool(V9_XSA, self.bad, "--expected", exp)
        self.assertEqual(code, 0, out)

    def test_expected_cell_and_utilization_skip(self):
        doctor(V9_XSA, self.bad, hwh=[
            ('VLNV="xilinx.com:ip:axi_gpio:2.0"', 'VLNV="xilinx.com:ip:axi_gpio:2.1"')],
            sysdef=[('LUT="29082"', 'LUT="40000"')])
        exp = os.path.join(self.tmp.name, "e.txt")
        with open(exp, "w") as f:
            f.write("cell axi_gpio_0\nutilization skip\n")
        code, out = run_tool(V9_XSA, self.bad, "--expected", exp)
        self.assertEqual(code, 0, out)
        self.assertIn("[utilization] skipped", out)

    def test_empty_resource_record_skips_utilization(self):
        doctor(V9_XSA, self.bad, sysdef=[
            ('<USEDRESOURCES LUT="29082" FF="26676" BRAM="111" DSP="0"/>', '<USEDRESOURCES/>')])
        code, out = run_tool(V9_XSA, self.bad)
        self.assertEqual(code, 0, out)
        self.assertIn("[utilization] skipped", out)

    def test_utilization_tolerance(self):
        doctor(V9_XSA, self.bad, sysdef=[('LUT="29082"', 'LUT="30245"')])   # +4.0 %
        code, out = run_tool(V9_XSA, self.bad)
        self.assertEqual(code, 0, out)
        doctor(V9_XSA, self.bad + "2", sysdef=[('LUT="29082"', 'LUT="31000"')])  # +6.6 %
        code, out = run_tool(V9_XSA, self.bad + "2")
        self.assertEqual(code, 1, out)
        self.assertIn("LUT", out)


if __name__ == "__main__":
    unittest.main()
