# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Tests for check_timing.py, the timing gate in front of bitstream and boot files."""
import os
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(os.path.dirname(HERE), "check_timing.py")


def summary(path, **values):
    with open(path, "w") as f:
        for k, v in values.items():
            f.write("%s\t%s\n" % (k, v))


def run(*args):
    proc = subprocess.run([sys.executable, TOOL] + list(args), stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, universal_newlines=True)
    return proc.returncode, proc.stdout


class CheckTimingTest(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tsv = os.path.join(self.tmp.name, "summary.tsv")
        self.stamp = os.path.join(self.tmp.name, "timing.ok")

    def tearDown(self):
        self.tmp.cleanup()

    def test_met_timing_passes_and_writes_the_stamp(self):
        summary(self.tsv, LUT=1, WNS="0.066", WHS="0.023")
        code, out = run(self.tsv, "--stamp", self.stamp)
        self.assertEqual(code, 0, out)
        self.assertIn("MET", out)
        with open(self.stamp) as f:
            self.assertIn("MET", f.read())

    def test_negative_setup_slack_fails_and_removes_the_stamp(self):
        with open(self.stamp, "w") as f:
            f.write("old\n")
        summary(self.tsv, WNS="-0.120", WHS="0.023")
        code, out = run(self.tsv, "--stamp", self.stamp)
        self.assertEqual(code, 1, out)
        self.assertIn("FAILED", out)
        self.assertFalse(os.path.exists(self.stamp))

    def test_negative_hold_slack_fails(self):
        summary(self.tsv, WNS="0.100", WHS="-0.001")
        code, out = run(self.tsv)
        self.assertEqual(code, 1, out)

    def test_negative_pulse_width_slack_fails(self):
        summary(self.tsv, WNS="0.100", WHS="0.020", WPWS="-0.010")
        code, out = run(self.tsv, "--stamp", self.stamp)
        self.assertEqual(code, 1, out)
        self.assertIn("WPWS=-0.010", out)
        self.assertFalse(os.path.exists(self.stamp))

    def test_pulse_width_slack_is_checked_and_recorded_when_present(self):
        summary(self.tsv, WNS="0.100", WHS="0.020", WPWS="4.250")
        code, out = run(self.tsv, "--stamp", self.stamp)
        self.assertEqual(code, 0, out)
        with open(self.stamp) as f:
            self.assertIn("WPWS=4.250", f.read())
        # summaries written before WPWS was recorded still pass on WNS/WHS
        summary(self.tsv, WNS="0.100", WHS="0.020")
        self.assertEqual(run(self.tsv)[0], 0)
        summary(self.tsv, WNS="0.100", WHS="0.020", WPWS="n/a")
        self.assertEqual(run(self.tsv)[0], 2)

    def test_override_lets_a_failing_design_through(self):
        summary(self.tsv, WNS="-0.120", WHS="0.023")
        code, out = run(self.tsv, "--stamp", self.stamp, "--allow-failure")
        self.assertEqual(code, 0, out)
        self.assertIn("ALLOWED", out)
        with open(self.stamp) as f:
            self.assertIn("ALLOWED", f.read())

    def test_missing_or_malformed_slack_is_an_error(self):
        summary(self.tsv, LUT=1, WHS="0.023")
        code, out = run(self.tsv, "--stamp", self.stamp, "--allow-failure")
        self.assertEqual(code, 2, out)
        self.assertIn("WNS", out)
        summary(self.tsv, WNS="n/a", WHS="0.023")
        code, out = run(self.tsv)
        self.assertEqual(code, 2, out)
        code, out = run(os.path.join(self.tmp.name, "none.tsv"))
        self.assertEqual(code, 2, out)

    def test_stamp_is_rewritten_only_when_its_content_changes(self):
        summary(self.tsv, WNS="0.066", WHS="0.023")
        run(self.tsv, "--stamp", self.stamp)
        os.utime(self.stamp, (1000000000, 1000000000))
        run(self.tsv, "--stamp", self.stamp)
        self.assertEqual(os.path.getmtime(self.stamp), 1000000000)
        summary(self.tsv, WNS="0.070", WHS="0.023")
        run(self.tsv, "--stamp", self.stamp)
        self.assertGreater(os.path.getmtime(self.stamp), time.time() - 60)


if __name__ == "__main__":
    unittest.main()
