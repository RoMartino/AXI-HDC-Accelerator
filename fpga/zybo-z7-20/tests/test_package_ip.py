# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Checks on the IP packaged by ip/package_ip.tcl (RTL=hdl).

The packaging itself needs Vivado: run "make -C fpga/zybo-z7-20 ip" first
(the test is skipped when build/fpga/hdl-simd16-cb16-aw16/ip/component.xml does
not exist; set HDC_IP_DIR to another packaged copy of hdl/ with the V9 VLNV).
"""
import glob
import os
import unittest
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
IP_DIR = os.environ.get("HDC_IP_DIR", os.path.join(
    REPO, "build", "fpga", "hdl-simd16-cb16-aw16", "ip"))
COMPONENT = os.path.join(IP_DIR, "component.xml")
NS = {"spirit": "http://www.spiritconsortium.org/XMLSchema/SPIRIT/1685-2009",
      "xilinx": "http://www.xilinx.com"}


def text(node, path):
    found = node.find(path, NS)
    return None if found is None else found.text


@unittest.skipUnless(os.path.isfile(COMPONENT), "IP not packaged (make ip)")
class PackagedIpTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.root = ET.parse(COMPONENT).getroot()

    def test_vlnv_matches_v9(self):
        vlnv = ":".join(text(self.root, "spirit:" + k)
                        for k in ("vendor", "library", "name", "version"))
        self.assertEqual(vlnv, "user.org:user:HDC_HW_Accelerator_v1_0_wrapper:1.0")

    def file_entries(self, fileset):
        for fs in self.root.iterfind("spirit:fileSets/spirit:fileSet", NS):
            if text(fs, "spirit:name") == fileset:
                return [(text(f, "spirit:name"),
                         [t.text for t in f.iterfind("spirit:userFileType", NS)] +
                         [t.text for t in f.iterfind("spirit:fileType", NS)])
                        for f in fs.iterfind("spirit:file", NS)]
        self.fail("file set %s missing" % fileset)

    def test_synthesis_files_are_the_sources_not_copies(self):
        files = self.file_entries("xilinx_anylanguagesynthesis_view_fileset")
        paths = sorted(os.path.realpath(os.path.join(IP_DIR, name)) for name, _ in files)
        expected = sorted(os.path.realpath(p) for p in
                          glob.glob(os.path.join(REPO, "hdl", "**", "*.vhd"),
                                    recursive=True))
        self.assertEqual(paths, expected)

    def test_vhdl_2008_except_the_top_wrapper(self):
        for name, types in self.file_entries("xilinx_anylanguagesynthesis_view_fileset"):
            if name.endswith("HDC_HW_Accelerator_v1_0_wrapper.vhd"):
                self.assertIn("vhdlSource", types, name)
            else:
                self.assertIn("vhdlSource-2008", types, name)

    def test_no_testbench_in_any_file_set(self):
        for fs in self.root.iterfind("spirit:fileSets/spirit:fileSet", NS):
            for f in fs.iterfind("spirit:file", NS):
                name = text(f, "spirit:name")
                self.assertFalse(name.endswith((".sv", ".wcfg")), name)

    def test_bus_interfaces_as_in_v9(self):
        names = {text(b, "spirit:name"): b
                 for b in self.root.iterfind("spirit:busInterfaces/spirit:busInterface", NS)}
        # V9 (design_1.hwh) names the interfaces in upper case.
        self.assertEqual(sorted(names),
                         ["M_AXIS", "S00_AXI", "S_AXIS", "s00_axi_aclk", "s00_axi_aresetn"])
        assoc = None
        for p in names["s00_axi_aclk"].iterfind("spirit:parameters/spirit:parameter", NS):
            if text(p, "spirit:name") == "ASSOCIATED_BUSIF":
                assoc = text(p, "spirit:value")
        self.assertEqual(sorted(assoc.split(":")), ["M_AXIS", "S00_AXI", "S_AXIS"])

    def test_register_window_is_named_reg0(self):
        maps = list(self.root.iterfind("spirit:memoryMaps/spirit:memoryMap", NS))
        self.assertEqual([text(m, "spirit:name") for m in maps], ["S00_AXI"])
        self.assertEqual(text(maps[0], "spirit:addressBlock/spirit:name"), "reg0")
        slave = [b for b in self.root.iterfind("spirit:busInterfaces/spirit:busInterface", NS)
                 if text(b, "spirit:name") == "S00_AXI"][0]
        ref = slave.find("spirit:slave/spirit:memoryMapRef", NS)
        self.assertEqual(ref.get("{%s}memoryMapRef" % NS["spirit"]), "S00_AXI")

    def test_generics_exposed_with_safe_simd_values(self):
        params = {text(p, "spirit:name"): p
                  for p in self.root.iterfind("spirit:parameters/spirit:parameter", NS)}
        for name in ("SPM_NUM", "ADDR_WIDTH", "SIMD", "COUNTER_BITS",
                     "PERFORMANCE_COUNTER", "C_S00_AXI_DATA_WIDTH",
                     "C_S00_AXI_ADDR_WIDTH"):
            self.assertIn(name, params)
        simd = params["SIMD"].find("spirit:value", NS)
        choice = simd.get("{%s}choiceRef" % NS["spirit"])
        self.assertIsNotNone(choice, "SIMD must be restricted to a list")
        for c in self.root.iterfind("spirit:choices/spirit:choice", NS):
            if text(c, "spirit:name") == choice:
                values = sorted(int(e.text) for e in c.iterfind("spirit:enumeration", NS))
                self.assertEqual(values, [1, 2, 4, 8, 16, 32])


if __name__ == "__main__":
    unittest.main()
