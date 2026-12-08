-- SPDX-License-Identifier: Apache-2.0
-- Copyright (c) 2025-2026 Rocco Martino
--
-- Design under test of the trace replay (hdc_replay_tb.vhd): the post-synthesis functional
-- netlist of hdc_accel_top (write_vhdl -mode funcsim, sim/xsim/synth_netlist.tcl), whose generics
-- are fixed by the synthesis. The generics here only size the ports and must match it.
-- hdc_replay_dut_rtl.vhd has the same entity for rtl/; compile one of the two.

library ieee;
use ieee.std_logic_1164.all;

entity hdc_replay_dut is
  generic (
    SIMD                : natural;
    COUNTER_BITS        : natural;
    ADDR_WIDTH          : natural;
    SPM_NUM             : natural;
    PERFORMANCE_COUNTER : boolean
  );
  port (
    s00_axi_aclk      : in  std_logic;
    s00_axi_aresetn   : in  std_logic;
    rst_ni            : in  std_logic;
    irq_o             : out std_logic;
    busy_o            : out std_logic;
    load_store_busy_o : out std_logic;
    s_axis_tdata      : in  std_logic_vector(SIMD*32-1 downto 0);
    s_axis_tvalid     : in  std_logic;
    s_axis_tready     : out std_logic;
    s_axis_tlast      : in  std_logic;
    m_axis_tdata      : out std_logic_vector(SIMD*32-1 downto 0);
    m_axis_tvalid     : out std_logic;
    m_axis_tready     : in  std_logic;
    m_axis_tlast      : out std_logic;
    s00_axi_awaddr    : in  std_logic_vector(11 downto 0);
    s00_axi_awprot    : in  std_logic_vector(2 downto 0);
    s00_axi_awvalid   : in  std_logic;
    s00_axi_awready   : out std_logic;
    s00_axi_wdata     : in  std_logic_vector(31 downto 0);
    s00_axi_wstrb     : in  std_logic_vector(3 downto 0);
    s00_axi_wvalid    : in  std_logic;
    s00_axi_wready    : out std_logic;
    s00_axi_bresp     : out std_logic_vector(1 downto 0);
    s00_axi_bvalid    : out std_logic;
    s00_axi_bready    : in  std_logic;
    s00_axi_araddr    : in  std_logic_vector(11 downto 0);
    s00_axi_arprot    : in  std_logic_vector(2 downto 0);
    s00_axi_arvalid   : in  std_logic;
    s00_axi_arready   : out std_logic;
    s00_axi_rdata     : out std_logic_vector(31 downto 0);
    s00_axi_rresp     : out std_logic_vector(1 downto 0);
    s00_axi_rvalid    : out std_logic;
    s00_axi_rready    : in  std_logic
  );
end entity;

architecture netlist of hdc_replay_dut is
begin
  u : entity work.hdc_accel_top
    port map (
      s00_axi_aclk => s00_axi_aclk, s00_axi_aresetn => s00_axi_aresetn, rst_ni => rst_ni,
      irq_o => irq_o, busy_o => busy_o, load_store_busy_o => load_store_busy_o,
      s_axis_tdata => s_axis_tdata, s_axis_tvalid => s_axis_tvalid,
      s_axis_tready => s_axis_tready, s_axis_tlast => s_axis_tlast,
      m_axis_tdata => m_axis_tdata, m_axis_tvalid => m_axis_tvalid,
      m_axis_tready => m_axis_tready, m_axis_tlast => m_axis_tlast,
      s00_axi_awaddr => s00_axi_awaddr, s00_axi_awprot => s00_axi_awprot,
      s00_axi_awvalid => s00_axi_awvalid, s00_axi_awready => s00_axi_awready,
      s00_axi_wdata => s00_axi_wdata, s00_axi_wstrb => s00_axi_wstrb,
      s00_axi_wvalid => s00_axi_wvalid, s00_axi_wready => s00_axi_wready,
      s00_axi_bresp => s00_axi_bresp, s00_axi_bvalid => s00_axi_bvalid,
      s00_axi_bready => s00_axi_bready, s00_axi_araddr => s00_axi_araddr,
      s00_axi_arprot => s00_axi_arprot, s00_axi_arvalid => s00_axi_arvalid,
      s00_axi_arready => s00_axi_arready, s00_axi_rdata => s00_axi_rdata,
      s00_axi_rresp => s00_axi_rresp, s00_axi_rvalid => s00_axi_rvalid,
      s00_axi_rready => s00_axi_rready);
end architecture;
