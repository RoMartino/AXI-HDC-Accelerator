# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Tests of the Makefile flow that need no Vivado: the timing gate in front of
the bitstream and boot files, and the expected-difference files of the
profiles."""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
BOARD_DIR = os.path.dirname(HERE)
EXPECTED = os.path.join(BOARD_DIR, "expected")
MAKE = shutil.which("make")

sys.path.insert(0, BOARD_DIR)
from expected_diffs import read_expected  # noqa: E402


def profile(name):
    with open(os.path.join(BOARD_DIR, "configs", name + ".tcl")) as f:
        body = re.search(r"set hdc_profile \[dict create(.*?)\n\]", f.read(), re.S).group(1)
    words = body.replace("\\", " ").split()
    return dict(zip(words[0::2], words[1::2]))


@unittest.skipUnless(MAKE, "make not available")
class TimingGateTest(unittest.TestCase):
    """The implementation and report steps are declared old (make -o), so only
    the gate and what depends on it run; Vivado is made unavailable."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = os.path.join(self.tmp.name, "fpga", "t")
        os.makedirs(os.path.join(self.out, "reports"))
        self.done = os.path.join(self.out, ".impl.done")
        self.summary = os.path.join(self.out, "reports", "summary.tsv")
        open(self.done, "w").close()

    def tearDown(self):
        self.tmp.cleanup()

    def make(self, target, wns, *extra):
        with open(self.summary, "w") as f:
            f.write("WNS\t%s\nWHS\t0.020\n" % wns)
        cmd = [MAKE, "-C", BOARD_DIR, target, "BUILD=" + self.tmp.name, "CONFIG=t",
               "VIVADO_SETTINGS=/nonexistent", "-o", self.done, "-o", self.summary] + list(extra)
        env = dict(os.environ, PATH="/usr/bin:/bin")
        env.pop("MAKEFLAGS", None)
        env.pop("MFLAGS", None)
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              universal_newlines=True, env=env)
        return proc.returncode, proc.stdout

    def test_failing_timing_blocks_bitstream_xsa_and_boot_files(self):
        for target in ("bitstream", "xsa", "boot", "bitbin"):
            code, out = self.make(target, "-0.120")
            self.assertNotEqual(code, 0, out)
            self.assertIn("check-timing: FAILED", out)
            self.assertNotIn("STEP=bitstream", out)
            self.assertNotIn("make_bootbin.sh --ref", out)

    def test_failing_timing_blocks_boot_files_of_an_existing_bitstream(self):
        open(os.path.join(self.out, "hdc_zybo.bit"), "w").close()
        bit = os.path.join(self.out, "hdc_zybo.bit")
        code, out = self.make("boot", "-0.001", "-o", bit)
        self.assertNotEqual(code, 0, out)
        self.assertIn("check-timing: FAILED", out)
        self.assertNotIn("make_bootbin.sh --ref", out)

    def test_met_timing_reaches_the_bitstream_step(self):
        code, out = self.make("bitstream", "0.050")
        self.assertIn("check-timing: MET", out)
        self.assertIn("STEP=bitstream", out)
        self.assertNotEqual(code, 0, out)        # no Vivado in this test

    def test_override(self):
        code, out = self.make("bitstream", "-0.120", "ALLOW_TIMING_FAILURE=1")
        self.assertIn("check-timing: ALLOWED", out)
        self.assertIn("STEP=bitstream", out)


class ExpectedFilesTest(unittest.TestCase):

    CONFIG = {"SIMD": "16", "STREAM_BITS": "512", "STREAM_BYTES": "64", "PERF": "true",
              "DMA_LEN_WIDTH": "23", "ACCEL_IRQ": "irq_o",
              "IP_VLNV": "RoMartino:hdc:hdc_accel:2.0"}

    def test_profiles_define_the_same_keys(self):
        self.assertEqual(sorted(profile("v2")), sorted(profile("v9")))

    def test_every_v2_difference_has_an_expected_file(self):
        v9, v2 = profile("v9"), profile("v2")
        keys = [k for k in v9 if v9[k] != v2[k]] + ["SIMD"]
        for key in keys:
            self.assertTrue(os.path.isfile(os.path.join(EXPECTED, key.lower() + ".txt")), key)

    def test_all_files_parse(self):
        files = [os.path.join(EXPECTED, f) for f in sorted(os.listdir(EXPECTED))]
        read_expected(files, self.CONFIG)

    def test_no_wildcard_over_a_whole_cell_outside_new_cells(self):
        # A glob such as "param axi_dma_0.*" would hide any DMA change.
        for name in os.listdir(EXPECTED):
            exp = read_expected([os.path.join(EXPECTED, name)], self.CONFIG)
            for section in ("cell", "param", "port", "bus", "addr", "pcw"):
                for glob in exp[section]:
                    self.assertNotIn("*", glob, "%s: %s %s" % (name, section, glob))


if __name__ == "__main__":
    unittest.main()
