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


# Stand-in for vivado: records the step, creates the outputs of the bitstream
# and xsa steps (an XSA is a zip file with ps7_init.tcl at the top level).
FAKE_VIVADO = """#!/bin/sh
for a in "$@"; do
  case "$a" in STEP=*) step="${a#STEP=}";; OUT=*) out="${a#OUT=}";; esac
done
echo "$step" >> %(log)s
case "$step" in
  bitstream) echo bit > "$out/hdc_zybo.bit";;
  xsa) %(python)s -c 'import sys, zipfile; z = zipfile.ZipFile(sys.argv[1], "w"); \\
z.writestr("ps7_init.tcl", "# ps7_init of the fake XSA\\n"); z.close()' "$out/hdc_zybo.xsa";;
esac
"""


@unittest.skipUnless(MAKE, "make not available")
class TimingGateTest(unittest.TestCase):
    """The implementation and report steps are declared old (make -o), so only
    the gate and what depends on it run; Vivado is unavailable, or replaced by
    a stand-in (FAKE_VIVADO)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = os.path.join(self.tmp.name, "fpga", "t")
        os.makedirs(os.path.join(self.out, "reports"))
        self.done = os.path.join(self.out, ".impl.done")
        self.summary = os.path.join(self.out, "reports", "summary.tsv")
        open(self.done, "w").close()

    def tearDown(self):
        self.tmp.cleanup()

    def make(self, target, wns, *extra, **kw):
        with open(self.summary, "w") as f:
            f.write("WNS\t%s\nWHS\t0.020\n" % wns)
        olds = kw.get("olds", (self.done, self.summary))
        cmd = [MAKE, "-C", BOARD_DIR, target, "BUILD=" + self.tmp.name, "CONFIG=t",
               "VIVADO_SETTINGS=/nonexistent"] + [a for o in olds for a in ("-o", o)] + list(extra)
        path = "/usr/bin:/bin"
        if kw.get("path"):
            path = kw["path"] + ":" + path
        env = dict(os.environ, PATH=path)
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

    # ---- with a stand-in for vivado on PATH (records the steps, writes the
    # bitstream and XSA of the bitstream and xsa steps) ----

    def fake_vivado(self):
        bindir = os.path.join(self.tmp.name, "bin")
        os.makedirs(bindir)
        self.vivado_log = os.path.join(self.tmp.name, "vivado.log")
        script = os.path.join(bindir, "vivado")
        with open(script, "w") as f:
            f.write(FAKE_VIVADO % {"log": self.vivado_log, "python": sys.executable})
        os.chmod(script, 0o755)
        return bindir

    def steps(self):
        if not os.path.exists(self.vivado_log):
            return []
        with open(self.vivado_log) as f:
            return [line.split()[0] for line in f]

    def products(self):
        names = ("hdc_zybo.bit", "hdc_zybo.xsa", "ps7_init.tcl", "TIMING_NOT_MET.txt",
                 os.path.join("boot", "BOOT.BIN"))
        return [n for n in names if os.path.exists(os.path.join(self.out, n))]

    def make_stale_products(self):
        os.makedirs(os.path.join(self.out, "boot"))
        for n in ("hdc_zybo.bit", "hdc_zybo.xsa", "ps7_init.tcl", "boot/BOOT.BIN"):
            open(os.path.join(self.out, n), "w").close()

    def test_failing_gate_removes_the_products_of_an_earlier_build(self):
        self.make_stale_products()
        bit = os.path.join(self.out, "hdc_zybo.bit")
        code, out = self.make("boot", "-0.500", "-o", bit)
        self.assertNotEqual(code, 0, out)
        self.assertIn("removed the bitstream", out)
        self.assertEqual(self.products(), [])

    def test_implementation_step_removes_the_products_first(self):
        self.make_stale_products()
        os.remove(self.done)
        synth = os.path.join(self.out, ".synth.done")
        open(synth, "w").close()
        code, out = self.make("impl", "0.100", path=self.fake_vivado(),
                              olds=(synth, self.summary))
        self.assertEqual(code, 0, out)
        self.assertEqual(self.steps(), ["impl"])
        self.assertEqual(self.products(), [])

    def test_allowed_failure_marks_the_products_and_a_met_gate_unmarks_them(self):
        bindir = self.fake_vivado()
        code, out = self.make("xsa", "-0.120", "ALLOW_TIMING_FAILURE=1", path=bindir)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.steps(), ["bitstream", "xsa"])
        self.assertEqual(sorted(self.products()), ["TIMING_NOT_MET.txt", "hdc_zybo.bit",
                                                   "hdc_zybo.xsa", "ps7_init.tcl"])
        with open(os.path.join(self.out, "TIMING_NOT_MET.txt")) as f:
            self.assertIn("ALLOWED", f.read())
        with open(os.path.join(self.out, "ps7_init.tcl")) as f:
            self.assertEqual(f.read(), "# ps7_init of the fake XSA\n")
        code, out = self.make("xsa", "0.100", path=bindir)
        self.assertEqual(code, 0, out)
        self.assertNotIn("TIMING_NOT_MET.txt", self.products())

    def test_early_failure_when_a_key_has_no_expected_file(self):
        project = os.path.join(self.out, ".project.done")
        open(project, "w").close()
        with open(os.path.join(self.out, "v9_deltas.txt"), "w") as f:
            f.write("SIMD\nNO_SUCH_KEY\n")
        code, out = self.make("synth", "0.100", "-o", project, path=self.fake_vivado())
        self.assertNotEqual(code, 0, out)
        self.assertIn("no expected-differences file", out)
        self.assertIn("no_such_key.txt", out)
        self.assertEqual(self.steps(), [])

    def test_all_builds_boot_files_last_unless_timing_failure_is_allowed(self):
        def order(*extra):
            code, out = self.make("all", "0.100", "-n", *extra)
            self.assertEqual(code, 0, out)
            lines = out.splitlines()
            boot = [i for i, l in enumerate(lines) if "make_bootbin.sh" in l]
            strict = [i for i, l in enumerate(lines)
                      if "check_timing.py" in l and "--stamp" not in l]
            self.assertEqual((len(boot), len(strict)), (1, 1), out)
            return boot[0], strict[0]
        boot, strict = order()
        self.assertLess(strict, boot)
        boot, strict = order("ALLOW_TIMING_FAILURE=1")
        self.assertLess(boot, strict)


class ExpectedFilesTest(unittest.TestCase):

    CONFIG = {"SIMD": "16", "STREAM_BITS": "512", "STREAM_BYTES": "64", "PERF": "true",
              "DMA_LEN_WIDTH": "23", "ACCEL_IRQ": "irq_o",
              "IP_VLNV": "RoMartino:hdc:hdc_accel:2.0", "FCLK0_MHZ": "100"}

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
