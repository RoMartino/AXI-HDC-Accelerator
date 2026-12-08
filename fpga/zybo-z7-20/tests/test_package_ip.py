# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Checks on the IP packaged by ip/package_ip.tcl (RTL=hdl and RTL=rtl).

The packaging itself needs Vivado: run "make -C fpga/zybo-z7-20 ip" and
"make -C fpga/zybo-z7-20 ip RTL=rtl" first (each test class is skipped when
build/fpga/hdl-simd16-cb16-aw16/ip/component.xml, respectively
build/fpga/rtl-simd16-cb16-aw16/ip/component.xml, does not exist; set
HDC_IP_DIR / HDC_RTL_IP_DIR to another packaged copy of hdl/ with the V9 VLNV,
respectively of rtl/ with the v2 VLNV).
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
RTL_IP_DIR = os.environ.get("HDC_RTL_IP_DIR", os.path.join(
    REPO, "build", "fpga", "rtl-simd16-cb16-aw16", "ip"))
RTL_COMPONENT = os.path.join(RTL_IP_DIR, "component.xml")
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


@unittest.skipUnless(os.path.isfile(RTL_COMPONENT), "v2 IP not packaged (make ip RTL=rtl)")
class PackagedV2IpTest(unittest.TestCase):
    """The v2 top rtl/hdc_accel_top.vhd: one clock, irq_o as a level interrupt."""

    @classmethod
    def setUpClass(cls):
        cls.root = ET.parse(RTL_COMPONENT).getroot()

    def files(self):
        for fs in self.root.iterfind("spirit:fileSets/spirit:fileSet", NS):
            if text(fs, "spirit:name") == "xilinx_anylanguagesynthesis_view_fileset":
                return [(text(f, "spirit:name"),
                         [t.text for t in f.iterfind("spirit:userFileType", NS)] +
                         [t.text for t in f.iterfind("spirit:fileType", NS)])
                        for f in fs.iterfind("spirit:file", NS)]
        self.fail("synthesis file set missing")

    def test_vlnv_is_the_v2_one(self):
        vlnv = ":".join(text(self.root, "spirit:" + k)
                        for k in ("vendor", "library", "name", "version"))
        self.assertEqual(vlnv, "RoMartino:hdc:hdc_accel:2.0")

    def test_files_are_the_rtl_tree_with_a_vhdl93_top(self):
        files = self.files()
        paths = sorted(os.path.realpath(os.path.join(RTL_IP_DIR, n)) for n, _ in files)
        expected = sorted(os.path.realpath(p) for p in
                          glob.glob(os.path.join(REPO, "rtl", "**", "*.vhd"), recursive=True))
        self.assertEqual(paths, expected)
        for name, types in files:
            # The packager does not fully support a VHDL-2008 top (IP_Flow 19-5655).
            if name.endswith("/hdc_accel_top.vhd"):
                self.assertIn("vhdlSource", types, name)
                self.assertNotIn("vhdlSource-2008", types, name)
            else:
                self.assertIn("vhdlSource-2008", types, name)

    def test_one_clock_and_the_v2_ports(self):
        ports = [text(p, "spirit:name")
                 for p in self.root.iterfind("spirit:model/spirit:ports/spirit:port", NS)]
        self.assertNotIn("clk_i", ports)
        for name in ("s00_axi_aclk", "s00_axi_aresetn", "rst_ni", "irq_o", "busy_o",
                     "load_store_busy_o"):
            self.assertIn(name, ports)

    def test_irq_o_is_a_level_high_interrupt(self):
        buses = {text(b, "spirit:name"): b
                 for b in self.root.iterfind("spirit:busInterfaces/spirit:busInterface", NS)}
        self.assertEqual(sorted(buses), ["M_AXIS", "S00_AXI", "S_AXIS", "irq_o",
                                         "s00_axi_aclk", "s00_axi_aresetn"])
        irq = buses["irq_o"]
        self.assertEqual(irq.find("spirit:busType", NS).get("{%s}name" % NS["spirit"]),
                         "interrupt")
        params = {text(p, "spirit:name"): text(p, "spirit:value")
                  for p in irq.iterfind("spirit:parameters/spirit:parameter", NS)}
        self.assertEqual(params.get("SENSITIVITY"), "LEVEL_HIGH")
        physical = [text(m, "spirit:physicalPort/spirit:name")
                    for m in irq.iterfind("spirit:portMaps/spirit:portMap", NS)]
        self.assertEqual(physical, ["irq_o"])

    def test_counter_bits_restricted_to_the_checked_values(self):
        params = {text(p, "spirit:name"): p
                  for p in self.root.iterfind("spirit:parameters/spirit:parameter", NS)}
        choice = params["COUNTER_BITS"].find("spirit:value", NS).get(
            "{%s}choiceRef" % NS["spirit"])
        for c in self.root.iterfind("spirit:choices/spirit:choice", NS):
            if text(c, "spirit:name") == choice:
                values = sorted(int(e.text) for e in c.iterfind("spirit:enumeration", NS))
                self.assertEqual(values, [4, 8, 16])
                return
        self.fail("COUNTER_BITS is not restricted to a list")


if __name__ == "__main__":
    unittest.main()
