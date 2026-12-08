# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Tests for build_index.py (build/INDEX.md) on a fake build directory."""
import hashlib
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(os.path.dirname(HERE), "build_index.py")


def write(path, text, mode="w"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, mode) as f:
        f.write(text)


class BuildIndexTest(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.fpga = os.path.join(self.tmp.name, "build", "fpga")
        self.d = os.path.join(self.fpga, "rtl-simd8-cb16-aw16")
        write(os.path.join(self.d, "config.txt"), "RTL=rtl\nSIMD=8\nCB=16\nAW=16\nPROFILE=v2\n")
        write(os.path.join(self.d, "provenance.txt"),
              "vivado=2022.1\ngit_commit=0123456789abcdef\ngit_dirty=no\n")
        write(os.path.join(self.d, "reports", "summary.tsv"),
              "LUT\t20000\nFF\t21000\nBRAM\t79.5\nDSP\t1\nWNS\t0.250\nWHS\t0.030\nWPWS\t4.250\n")
        write(os.path.join(self.d, "reports", "timing.ok"), "MET WNS=0.250 ns WHS=0.030 ns\n")
        write(os.path.join(self.d, "reports", "power.rpt"),
              "| Total On-Chip Power (W)  | 1.700        |\n"
              "|     HDC_HW_Accelerator_v_0 |     0.090 |\n")
        write(os.path.join(self.d, "hdc_zybo.bit"), b"BIT", "wb")
        write(os.path.join(self.d, "ps7_init.tcl"), "# ps7\n")
        with zipfile.ZipFile(os.path.join(self.d, "hdc_zybo.xsa"), "w") as z:
            z.writestr("hdc_zybo.bit", b"BIT")
            z.writestr("ps7_init.tcl", "# ps7\n")
        # a directory without an XSA is not a build
        os.makedirs(os.path.join(self.fpga, "probe"))

    def tearDown(self):
        self.tmp.cleanup()

    def run_tool(self):
        out = os.path.join(self.tmp.name, "build", "INDEX.md")
        proc = subprocess.run([sys.executable, TOOL, self.fpga, "-o", out,
                               "--repo", self.tmp.name], stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, universal_newlines=True)
        with open(out) as f:
            return proc.returncode, proc.stdout, f.read()

    def test_index_lists_the_build_with_hashes(self):
        code, out, index = self.run_tool()
        self.assertEqual(code, 0, out)
        self.assertIn("1 builds", out)
        self.assertIn("| `rtl-simd8-cb16-aw16` | `0123456` | met | 0.250 | 0.030 | 4.250 | "
                      "20000 | 21000 | 79.5 | 1 | 1.700 |", index)
        self.assertIn(hashlib.sha256(b"BIT").hexdigest(), index)
        self.assertIn("accelerator 0.090 W", index)
        self.assertIn('"xsa": "build/fpga/rtl-simd8-cb16-aw16/hdc_zybo.xsa"', index)
        self.assertNotIn("probe", index)

    def test_bitstream_other_than_the_one_in_the_xsa_is_a_problem(self):
        write(os.path.join(self.d, "hdc_zybo.bit"), b"OTHER", "wb")
        code, out, index = self.run_tool()
        self.assertEqual(code, 1, out)
        self.assertIn("hdc_zybo.bit differs", out)

    def test_marked_build_is_shown_as_not_met(self):
        write(os.path.join(self.d, "TIMING_NOT_MET.txt"), "ALLOWED ...\n")
        code, out, index = self.run_tool()
        self.assertIn("**not met** (allowed)", index)


if __name__ == "__main__":
    unittest.main()
