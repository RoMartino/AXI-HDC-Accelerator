# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Tests for check_ps7.py (PS7 comparison against the deployed V9 hardware).

Run with:  python3 -m pytest fpga/zybo-z7-20/tests
The V9 export is taken from $HDC_V9_XSA or petalinux/hw/ZYNQ_HDC_HW_ACCL_V9.xsa.
"""
import io
import os
import re
import subprocess
import sys
import tempfile
import unittest
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
BOARD_DIR = os.path.dirname(HERE)
REPO = os.path.dirname(os.path.dirname(BOARD_DIR))
TOOL = os.path.join(BOARD_DIR, "check_ps7.py")
PS7_TCL = os.path.join(BOARD_DIR, "ps7_v9.tcl")
V9_XSA = os.environ.get(
    "HDC_V9_XSA", os.path.join(REPO, "petalinux", "hw", "ZYNQ_HDC_HW_ACCL_V9.xsa"))

sys.path.insert(0, BOARD_DIR)
import check_ps7  # noqa: E402


def run_tool(*args):
    proc = subprocess.run([sys.executable, TOOL] + list(args),
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          universal_newlines=True)
    return proc.returncode, proc.stdout


def doctor_xsa(src, dst, replacements):
    """Copy an XSA, applying (old, new) text replacements to its .hwh files."""
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(dst, "w") as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename.endswith(".hwh"):
                text = data.decode("utf-8")
                for old, new in replacements:
                    assert old in text, old
                    text = text.replace(old, new, 1)
                data = text.encode("utf-8")
            zout.writestr(item, data)


@unittest.skipUnless(os.path.isfile(V9_XSA), "V9 XSA not available")
class CompareTest(unittest.TestCase):

    def test_v9_against_itself_has_no_difference(self):
        code, out = run_tool("compare", V9_XSA, V9_XSA)
        self.assertEqual(code, 0, out)
        self.assertIn("0 differences", out)
        self.assertRegex(out, r"876 PCW_\* parameters compared")

    def test_doctored_copy_reports_the_difference(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = os.path.join(tmp, "doctored.xsa")
            doctor_xsa(V9_XSA, bad, [
                ('NAME="PCW_FPGA0_PERIPHERAL_FREQMHZ" VALUE="95"',
                 'NAME="PCW_FPGA0_PERIPHERAL_FREQMHZ" VALUE="100"')])
            code, out = run_tool("compare", V9_XSA, bad)
        self.assertEqual(code, 1, out)
        self.assertIn("PCW_FPGA0_PERIPHERAL_FREQMHZ", out)
        self.assertIn("95", out)
        self.assertIn("100", out)
        self.assertIn("1 differences", out)

    def test_ignore_suppresses_an_expected_difference(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = os.path.join(tmp, "doctored.xsa")
            doctor_xsa(V9_XSA, bad, [
                ('NAME="PCW_NUM_F2P_INTR_INPUTS" VALUE="2"',
                 'NAME="PCW_NUM_F2P_INTR_INPUTS" VALUE="3"')])
            code, out = run_tool("compare", V9_XSA, bad,
                                 "--ignore", "PCW_NUM_F2P_INTR_INPUTS")
        self.assertEqual(code, 0, out)
        self.assertIn("ignored", out)

    def test_missing_parameter_is_a_difference(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = os.path.join(tmp, "doctored.xsa")
            doctor_xsa(V9_XSA, bad, [
                ('NAME="PCW_UART1_BAUD_RATE"', 'NAME="XPCW_UART1_BAUD_RATE"')])
            code, out = run_tool("compare", V9_XSA, bad)
        self.assertEqual(code, 1, out)
        self.assertIn("PCW_UART1_BAUD_RATE", out)
        self.assertIn("<missing>", out)

    def test_accepts_a_plain_hwh_file(self):
        with zipfile.ZipFile(V9_XSA) as z:
            data = z.read("design_1.hwh")
        with tempfile.TemporaryDirectory() as tmp:
            hwh = os.path.join(tmp, "design_1.hwh")
            with open(hwh, "wb") as f:
                f.write(data)
            code, out = run_tool("compare", hwh, V9_XSA)
        self.assertEqual(code, 0, out)

    def test_ps7_init_files_are_compared(self):
        code, out = run_tool("compare", V9_XSA, V9_XSA)
        self.assertIn("ps7_init: 5 files identical", out)
        with tempfile.TemporaryDirectory() as tmp:
            bad = os.path.join(tmp, "doctored.xsa")
            with zipfile.ZipFile(V9_XSA) as zin, zipfile.ZipFile(bad, "w") as zout:
                for item in zin.infolist():
                    data = zin.read(item.filename)
                    if item.filename == "ps7_init.tcl":
                        data = data.replace(b"mask_write", b"mask_writE", 1)
                    zout.writestr(item, data)
            code, out = run_tool("compare", V9_XSA, bad)
        self.assertEqual(code, 1, out)
        self.assertIn("ps7_init.tcl differs", out)

    def doctor_ps7_init(self, dst, replacements):
        """V9 XSA with (old, new) byte replacements in every ps7_init file."""
        with zipfile.ZipFile(V9_XSA) as zin, zipfile.ZipFile(dst, "w") as zout:
            for item in zin.infolist():
                data = zin.read(item.filename)
                if item.filename.startswith("ps7_init"):
                    for old, new in replacements:
                        data = data.replace(old, new)
                zout.writestr(item, data)

    def test_ps7init_entries_tolerate_only_their_lines(self):
        # FCLK0 = IO PLL / 5 / 2 (a 100 MHz build): the FPGA0_CLK_CTRL writes,
        # their comments and the FPGA0_FREQ define change.
        fclk = [(b"0x00100B00", b"0x00200500"), (b"DIVISOR0 = 0xb", b"DIVISOR0 = 0x5"),
                (b"FPGA0_FREQ  90909088", b"FPGA0_FREQ  100000000")]
        with tempfile.TemporaryDirectory() as tmp:
            exp = os.path.join(tmp, "fclk0.txt")
            with open(exp, "w") as f:
                f.write("ps7init 0XF8000170\nps7init FPGA0_FREQ\n")
            dut = os.path.join(tmp, "fclk0.xsa")
            self.doctor_ps7_init(dut, fclk)
            code, out = run_tool("compare", V9_XSA, dut)
            self.assertEqual(code, 1, out)                       # no entries: differences
            code, out = run_tool("compare", V9_XSA, dut, "--expected", exp)
            self.assertEqual(code, 0, out)
            self.assertIn("ignored ps7_init.tcl: 3 code lines differ", out)
            self.assertIn("design:    mask_write 0XF8000170 0x03F03F30 0x00200500", out)
            self.assertIn("ignored ps7_init.h: 1 code lines differ", out)
            # a DDR timing that changes too (what PCW_OVERRIDE_BASIC_CLOCK does) is not
            # tolerated: only the lines with the listed texts may differ
            ddr = os.path.join(tmp, "ddr.xsa")
            self.doctor_ps7_init(ddr, fclk + [(b"0x00001082", b"0x00001081")])
            code, out = run_tool("compare", V9_XSA, ddr, "--expected", exp)
            self.assertEqual(code, 1, out)
            self.assertIn("ps7_init.tcl differs", out)
            # a changed comment alone is not a difference once ps7init entries exist
            com = os.path.join(tmp, "comment.xsa")
            self.doctor_ps7_init(com, [(b"DIVISOR0 = 0xb", b"DIVISOR0 = 0x5")])
            code, out = run_tool("compare", V9_XSA, com, "--expected", exp)
            self.assertEqual(code, 0, out)
            self.assertIn("ignored ps7_init.c: 0 code lines differ", out)

    def strip_ps7_init(self, src, dst):
        with zipfile.ZipFile(src) as zin, zipfile.ZipFile(dst, "w") as zout:
            for item in zin.infolist():
                if not item.filename.startswith("ps7_init"):
                    zout.writestr(item, zin.read(item.filename))

    def test_ps7_init_absent_in_both_is_reported_as_absent(self):
        with tempfile.TemporaryDirectory() as tmp:
            bare = os.path.join(tmp, "bare.xsa")
            self.strip_ps7_init(V9_XSA, bare)
            code, out = run_tool("compare", bare, bare)
            self.assertEqual(code, 0, out)
            self.assertIn("absent", out)
            self.assertNotIn("identical", out)
            code, out = run_tool("compare", V9_XSA, bare)
            self.assertEqual(code, 1, out)
            self.assertIn("ps7_init.c differs", out)

    def test_expected_file_pcw_entries(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = os.path.join(tmp, "doctored.xsa")
            doctor_xsa(V9_XSA, bad, [
                ('NAME="PCW_NUM_F2P_INTR_INPUTS" VALUE="2"',
                 'NAME="PCW_NUM_F2P_INTR_INPUTS" VALUE="3"')])
            exp = os.path.join(tmp, "irq.txt")
            with open(exp, "w") as f:
                f.write("# accelerator interrupt\npcw PCW_NUM_F2P_INTR_INPUTS\nparam x.y\n")
            code, out = run_tool("compare", V9_XSA, bad, "--expected", exp)
            self.assertEqual(code, 0, out)
            self.assertIn("1 ignored", out)
            with open(exp, "w") as f:
                f.write("pcw PCW_UART1_BAUD_RATE\n")
            code, out = run_tool("compare", V9_XSA, bad, "--expected", exp)
            self.assertEqual(code, 1, out)

    def test_expected_pcw_value_is_required(self):
        with tempfile.TemporaryDirectory() as tmp:
            exp = os.path.join(tmp, "irq.txt")
            with open(exp, "w") as f:
                f.write("pcw PCW_NUM_F2P_INTR_INPUTS = 3\n")
            code, out = run_tool("compare", V9_XSA, V9_XSA, "--expected", exp)
            self.assertEqual(code, 1, out)       # still 2: the interrupt is missing
            self.assertIn("REQUIRED", out)
            bad = os.path.join(tmp, "doctored.xsa")
            doctor_xsa(V9_XSA, bad, [
                ('NAME="PCW_NUM_F2P_INTR_INPUTS" VALUE="2"',
                 'NAME="PCW_NUM_F2P_INTR_INPUTS" VALUE="3"')])
            code, out = run_tool("compare", V9_XSA, bad, "--expected", exp)
            self.assertEqual(code, 0, out)

    def test_unreadable_input_is_a_usage_error(self):
        code, out = run_tool("compare", V9_XSA, "/nonexistent.xsa")
        self.assertEqual(code, 2, out)


@unittest.skipUnless(os.path.isfile(V9_XSA), "V9 XSA not available")
class ExtractTest(unittest.TestCase):

    def test_extract_keeps_only_settable_non_default_values(self):
        params = check_ps7.ps7_params(V9_XSA)
        defaults = dict(params)
        # Pretend that two parameters have a different default: only they,
        # minus the read-only one, must be emitted.
        defaults["PCW_UART1_BAUD_RATE"] = "9600"
        defaults["PCW_NUM_F2P_INTR_INPUTS"] = "1"
        text = check_ps7.render_tcl(params, defaults, "test.hwh")
        keys = re.findall(r"CONFIG\.(PCW_\w+) \{", text)
        self.assertEqual(keys, ["PCW_UART1_BAUD_RATE"])
        self.assertIn("CONFIG.PCW_UART1_BAUD_RATE {%s}"
                      % params["PCW_UART1_BAUD_RATE"], text)
        self.assertIn("SPDX-License-Identifier: Apache-2.0", text)

    def test_checked_in_tcl_matches_v9_hwh(self):
        params = check_ps7.ps7_params(V9_XSA)
        with open(PS7_TCL) as f:
            text = f.read()
        pairs = re.findall(r"CONFIG\.(PCW_\w+) \{([^}]*)\}", text)
        self.assertGreater(len(pairs), 300)
        for key, value in pairs:
            self.assertIn(key, params)
            self.assertEqual(value, params[key], key)
            self.assertNotIn(key, check_ps7.READ_ONLY)
        # The clock request that yields FCLK0 = 90.909 MHz must be there.
        self.assertIn(("PCW_FPGA0_PERIPHERAL_FREQMHZ", "95"), pairs)
        self.assertEqual(params["PCW_ACT_FPGA0_PERIPHERAL_FREQMHZ"], "90.909088")


if __name__ == "__main__":
    unittest.main()
