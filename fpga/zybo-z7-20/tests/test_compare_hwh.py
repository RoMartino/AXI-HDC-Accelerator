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

    def test_absent_port_equals_unconnected_port(self):
        # An IP revision may expose an extra, unconnected port (or the reference
        # may list one that the rebuild drops): electrically the same.
        self.assertEqual(compare_hwh.diff_ports({"a.x": "<unconnected>"}, {}), [])
        self.assertEqual(compare_hwh.diff_ports({}, {"a.x": "<unconnected>"}), [])

    def test_absent_port_differs_from_connected_port(self):
        self.assertEqual(compare_hwh.diff_ports({"a.x": "b.y"}, {}),
                         [("a.x", "b.y", None)])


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
