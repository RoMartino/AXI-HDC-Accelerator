# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Tests for bootbin.py and make_bootbin.sh on the V9 boot image.

Inputs: $HDC_V9_BOOTBIN (default petalinux/boot/BOOT.BIN) and the bitstream
inside $HDC_V9_XSA (default petalinux/hw/ZYNQ_HDC_HW_ACCL_V9.xsa).  The
make_bootbin.sh tests need bootgen (Vivado 2022.1; $VIVADO_SETTINGS).
"""
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
RELEASE = os.path.dirname(HERE)
REPO = os.path.dirname(os.path.dirname(RELEASE))
SCRIPT = os.path.join(RELEASE, "make_bootbin.sh")
V9_BOOTBIN = os.environ.get("HDC_V9_BOOTBIN", os.path.join(REPO, "petalinux", "boot", "BOOT.BIN"))
V9_XSA = os.environ.get(
    "HDC_V9_XSA", os.path.join(REPO, "petalinux", "hw", "ZYNQ_HDC_HW_ACCL_V9.xsa"))
VIVADO_SETTINGS = os.environ.get(
    "VIVADO_SETTINGS", os.path.expanduser("~/Programmi/Xilinx/Vivado/2022.1/settings64.sh"))
HAVE_INPUTS = os.path.isfile(V9_BOOTBIN) and os.path.isfile(V9_XSA)
HAVE_BOOTGEN = bool(shutil.which("bootgen")) or os.path.isfile(VIVADO_SETTINGS)

sys.path.insert(0, RELEASE)
import bootbin  # noqa: E402


def extract_v9_bit(dest_dir):
    with zipfile.ZipFile(V9_XSA) as z:
        name = [n for n in z.namelist() if n.endswith(".bit")][0]
        path = os.path.join(dest_dir, "v9.bit")
        with open(path, "wb") as f:
            f.write(z.read(name))
    return path


@unittest.skipUnless(HAVE_INPUTS, "V9 boot image not available")
class ParseTest(unittest.TestCase):

    def test_v9_partitions(self):
        parts = bootbin.read(V9_BOOTBIN)
        self.assertEqual([p.name for p in parts],
                         ["zynq_fsbl.elf", "system.bit", "u-boot.elf", "system.dtb"])
        fsbl, bit, uboot, dtb = parts
        self.assertTrue(fsbl.is_bootloader)
        self.assertEqual((fsbl.load, fsbl.exec_addr), (0, 0))
        self.assertEqual(bootbin.destination(bit), bootbin.DEST_PL)
        self.assertEqual((uboot.load, uboot.exec_addr), (0x04000000, 0x04000000))
        self.assertEqual(dtb.load, 0x00100000)
        self.assertEqual(dtb.data[:4], bootbin.FDT_MAGIC)

    def test_rejects_other_files(self):
        with self.assertRaises(bootbin.BootImageError):
            bootbin.parse(bytes(4096))

    def test_split_writes_elf_wrappers_and_trimmed_dtb(self):
        parts = bootbin.read(V9_BOOTBIN)
        with tempfile.TemporaryDirectory() as tmp:
            bootbin.split(V9_BOOTBIN, tmp)
            with open(os.path.join(tmp, "u-boot.elf"), "rb") as f:
                elf = f.read()
            self.assertEqual(elf[:4], b"\x7fELF")
            self.assertEqual(struct.unpack_from("<I", elf, 24)[0], 0x04000000)  # e_entry
            self.assertEqual(elf[0x1000:], parts[2].data)
            with open(os.path.join(tmp, "system.dtb"), "rb") as f:
                dtb = f.read()
            self.assertEqual(len(dtb), struct.unpack_from(">I", parts[3].data, 4)[0])
            self.assertTrue(parts[3].data.startswith(dtb))
            with open(os.path.join(tmp, "system.bit.bin"), "rb") as f:
                self.assertEqual(f.read(), parts[1].data)
            with open(os.path.join(tmp, "boot.bif")) as f:
                bif = f.read().split()
            self.assertIn("[bootloader]", bif)
            self.assertIn("system.bit", bif)
            self.assertIn("[load=0x100000]", bif)

    def test_compare_detects_changed_data(self):
        parts = bootbin.read(V9_BOOTBIN)
        changed = list(parts)
        changed[2] = parts[2]._replace(data=parts[2].data[:-1] + b"\x01")
        self.assertEqual(bootbin.compare(parts, parts), [])
        diffs = bootbin.compare(parts, changed)
        self.assertEqual(len(diffs), 1)
        self.assertIn("u-boot.elf", diffs[0])


@unittest.skipUnless(HAVE_INPUTS and HAVE_BOOTGEN, "V9 inputs or bootgen not available")
class MakeBootbinTest(unittest.TestCase):

    def run_script(self, bit, out):
        env = dict(os.environ, VIVADO_SETTINGS=VIVADO_SETTINGS)
        proc = subprocess.run(["bash", SCRIPT, "--ref", V9_BOOTBIN, "--bit", bit, "--out", out],
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              universal_newlines=True, env=env)
        return proc.returncode, proc.stdout

    def test_round_trip_with_the_v9_bitstream(self):
        with tempfile.TemporaryDirectory() as tmp:
            bit = extract_v9_bit(tmp)
            out = os.path.join(tmp, "out")
            code, log = self.run_script(bit, out)
            self.assertEqual(code, 0, log)
            ref, new = bootbin.read(V9_BOOTBIN), bootbin.read(os.path.join(out, "BOOT.BIN"))
            self.assertEqual(bootbin.compare(ref, new), [])
            with open(V9_BOOTBIN, "rb") as a, open(os.path.join(out, "BOOT.BIN"), "rb") as b:
                self.assertEqual(a.read(), b.read(), "BOOT.BIN not byte-identical")
            with open(os.path.join(out, "v9.bit.bin"), "rb") as f:
                self.assertEqual(f.read(), ref[1].data)

    def test_new_bitstream_replaces_only_the_pl_partition(self):
        with tempfile.TemporaryDirectory() as tmp:
            bit = extract_v9_bit(tmp)
            with open(bit, "r+b") as f:       # flip one configuration byte
                f.seek(2000000)
                byte = f.read(1)
                f.seek(2000000)
                f.write(bytes([byte[0] ^ 0xFF]))
            out = os.path.join(tmp, "out")
            code, log = self.run_script(bit, out)
            self.assertEqual(code, 0, log)
            ref, new = bootbin.read(V9_BOOTBIN), bootbin.read(os.path.join(out, "BOOT.BIN"))
            diffs = bootbin.compare(ref, new)
            self.assertEqual(len(diffs), 1, diffs)
            self.assertIn("system.bit", diffs[0])
            with open(os.path.join(out, "v9.bit.bin"), "rb") as f:
                self.assertEqual(bootbin.compare(ref, new, f.read()), [])

    def test_missing_bitstream_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, log = self.run_script(os.path.join(tmp, "none.bit"), os.path.join(tmp, "o"))
            self.assertNotEqual(code, 0, log)


if __name__ == "__main__":
    unittest.main()
