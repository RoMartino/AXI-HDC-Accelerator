# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Checks on the IP packaged by ip/package_ip.tcl from rtl/.

The packaging itself needs Vivado: run "make -C fpga/zybo-z7-20 ip" first (the tests are skipped
when build/fpga/rtl-simd16-cb16-aw16/ip/component.xml does not exist; set HDC_RTL_IP_DIR to another
packaged copy of rtl/ with the v2 VLNV). The checks of the v1 IP (hdl/) left with hdl/ in v2.0.0.
"""
import glob
import os
import unittest
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
RTL_IP_DIR = os.environ.get("HDC_RTL_IP_DIR", os.path.join(
    REPO, "build", "fpga", "rtl-simd16-cb16-aw16", "ip"))
RTL_COMPONENT = os.path.join(RTL_IP_DIR, "component.xml")
NS = {"spirit": "http://www.spiritconsortium.org/XMLSchema/SPIRIT/1685-2009",
      "xilinx": "http://www.xilinx.com"}


def text(node, path):
    found = node.find(path, NS)
    return None if found is None else found.text


@unittest.skipUnless(os.path.isfile(RTL_COMPONENT), "v2 IP not packaged (make ip)")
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
