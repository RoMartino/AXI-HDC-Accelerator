# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Tests for check_warnings.py: no DRC error or critical warning, and no
critical warning in the flow logs besides the known ones."""
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(os.path.dirname(HERE), "check_warnings.py")

PSU1 = ("synth.log:12: CRITICAL WARNING: [PSU-1]  Parameter : "
        "PCW_UIPARAM_DDR_DQS_TO_CLK_DELAY_0 has negative value -0.050 .")
PSU2 = PSU1.replace("PSU-1", "PSU-2")
TIMING = "impl_1.log:80: CRITICAL WARNING: [Timing 38-282] The design failed to meet the timing"


class CheckWarningsTest(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tsv = os.path.join(self.tmp.name, "summary.tsv")
        self.cw = os.path.join(self.tmp.name, "critical_warnings.txt")
        self.write_summary(DRC_ERROR=0, DRC_CRITICAL_WARNING=0)

    def tearDown(self):
        self.tmp.cleanup()

    def write_summary(self, **values):
        with open(self.tsv, "w") as f:
            for k, v in values.items():
                f.write("%s\t%s\n" % (k, v))

    def write_cw(self, *lines):
        with open(self.cw, "w") as f:
            f.write("\n".join(lines))

    def run_tool(self, *extra):
        proc = subprocess.run([sys.executable, TOOL, self.tsv, self.cw] + list(extra),
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              universal_newlines=True)
        return proc.returncode, proc.stdout

    def test_only_known_warnings_pass(self):
        self.write_cw(PSU1, PSU2, PSU1)
        code, out = self.run_tool("--known", "PSU-1", "PSU-2")
        self.assertEqual(code, 0, out)
        self.assertIn("3 critical warnings, all known", out)
        self.assertIn("PSU-1 x2", out)

    def test_empty_list_passes(self):
        self.write_cw()
        code, out = self.run_tool()
        self.assertEqual(code, 0, out)
        self.assertIn("0 critical warnings", out)

    def test_unknown_warning_fails_and_is_printed(self):
        self.write_cw(PSU1, TIMING)
        code, out = self.run_tool("--known", "PSU-1")
        self.assertEqual(code, 1, out)
        self.assertIn("Timing 38-282", out)

    def test_warning_without_id_fails(self):
        self.write_cw("x.log:1: CRITICAL WARNING: something odd")
        code, out = self.run_tool("--known", "PSU-1")
        self.assertEqual(code, 1, out)

    def test_drc_critical_warning_or_error_fails(self):
        self.write_cw(PSU1)
        self.write_summary(DRC_ERROR=0, DRC_CRITICAL_WARNING=2)
        code, out = self.run_tool("--known", "PSU-1")
        self.assertEqual(code, 1, out)
        self.assertIn("DRC", out)
        self.write_summary(DRC_ERROR=1, DRC_CRITICAL_WARNING=0)
        self.assertEqual(self.run_tool("--known", "PSU-1")[0], 1)

    def test_missing_inputs_are_errors(self):
        self.write_cw(PSU1)
        self.write_summary(LUT=1)
        self.assertEqual(self.run_tool("--known", "PSU-1")[0], 2)
        os.remove(self.cw)
        self.write_summary(DRC_ERROR=0, DRC_CRITICAL_WARNING=0)
        self.assertEqual(self.run_tool()[0], 2)


if __name__ == "__main__":
    unittest.main()
