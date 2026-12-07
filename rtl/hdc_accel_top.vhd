-- SPDX-License-Identifier: Apache-2.0
-- Copyright (c) 2025-2026 Rocco Martino
--
-- Top level of the accelerator IP: AXI4-Lite slave (register file) and AXI4-Stream in/out.
--
-- The ports and generics are still those of the v1 wrapper (hdl/HDC_HW_Accelerator_v1_0_wrapper.vhd),
-- including its two clock inputs; renaming the ports and moving to one clock is P4.2.9. The
-- AXI protection inputs (awprot, arprot) are not used. done_hdc_o is the interrupt (STATUS.done
-- and STATUS.error with their enables in CONTROL); busy_hdc_o is the busy of the core from the issue cycle to
-- the last read (v1 timing), STATUS.busy also covers the last write of a PERM. A soft reset
-- (CONTROL.soft_reset) resets the core like rst_ni for one cycle.

library ieee;
use ieee.std_logic_1164.all;

use work.hdc_pkg.all;

entity hdc_accel_top is
  generic (
    SPM_NUM              : natural := 4;      -- scratchpad banks
    ADDR_WIDTH           : natural := 16;     -- bytes per bank = 2**ADDR_WIDTH
    SIMD                 : natural := 1;      -- 32-bit lanes per row
    COUNTER_BITS         : natural := 4;      -- bits per bundling counter
    PERFORMANCE_COUNTER  : boolean := true;
    C_S00_AXI_DATA_WIDTH : integer := 32;
    C_S00_AXI_ADDR_WIDTH : integer := 12      -- the slave decodes 12 bits (a 4 KiB segment)
  );
  port (
    -- core clock and reset (the GPIO reset of the V9 design)
    clk_i             : in  std_logic;
    rst_ni            : in  std_logic;
    load_store_busy_o : out std_logic;
    done_hdc_o        : out std_logic;
    busy_hdc_o        : out std_logic;
    -- AXI4-Stream in (MEMLD) and out (MEMSTR)
    s_axis_tdata      : in  std_logic_vector(SIMD*32-1 downto 0);
    s_axis_tvalid     : in  std_logic;
    s_axis_tready     : out std_logic;
    s_axis_tlast      : in  std_logic;
    m_axis_tdata      : out std_logic_vector(SIMD*32-1 downto 0);
    m_axis_tvalid     : out std_logic;
    m_axis_tready     : in  std_logic;
    m_axis_tlast      : out std_logic;
    -- AXI4-Lite slave
    s00_axi_aclk      : in  std_logic;
    s00_axi_aresetn   : in  std_logic;
    s00_axi_awaddr    : in  std_logic_vector(C_S00_AXI_ADDR_WIDTH-1 downto 0);
    s00_axi_awprot    : in  std_logic_vector(2 downto 0);
    s00_axi_awvalid   : in  std_logic;
    s00_axi_awready   : out std_logic;
    s00_axi_wdata     : in  std_logic_vector(C_S00_AXI_DATA_WIDTH-1 downto 0);
    s00_axi_wstrb     : in  std_logic_vector((C_S00_AXI_DATA_WIDTH/8)-1 downto 0);
    s00_axi_wvalid    : in  std_logic;
    s00_axi_wready    : out std_logic;
    s00_axi_bresp     : out std_logic_vector(1 downto 0);
    s00_axi_bvalid    : out std_logic;
    s00_axi_bready    : in  std_logic;
    s00_axi_araddr    : in  std_logic_vector(C_S00_AXI_ADDR_WIDTH-1 downto 0);
    s00_axi_arprot    : in  std_logic_vector(2 downto 0);
    s00_axi_arvalid   : in  std_logic;
    s00_axi_arready   : out std_logic;
    s00_axi_rdata     : out std_logic_vector(C_S00_AXI_DATA_WIDTH-1 downto 0);
    s00_axi_rresp     : out std_logic_vector(1 downto 0);
    s00_axi_rvalid    : out std_logic;
    s00_axi_rready    : in  std_logic
  );
end entity;

architecture rtl of hdc_accel_top is

  signal hvsize, rs1, rs2, rd, hvclass, rsize, wsize : std_logic_vector(31 downto 0);
  signal instr, instr_rep : std_logic_vector(7 downto 0);
  signal status_busy, running, done_set, exc_set : std_logic;
  signal exc_code : std_logic_vector(15 downto 0);
  signal exc_info : std_logic_vector(11 downto 0);
  signal search_set, overflow_set : std_logic;
  signal soft_reset, core_rst_n : std_logic;
  signal search_dist, search_idx : std_logic_vector(31 downto 0);
  signal perf_bundle, perf_bind, perf_sim, perf_clip, perf_perm, perf_search
    : std_logic_vector(31 downto 0);

begin

  -- Register file, in the AXI clock domain (two clocks until P4.2.9).
  u_regs : entity work.hdc_axil_regs
    generic map (
      SIMD                => SIMD,
      SPM_NUM             => SPM_NUM,
      COUNTER_BITS        => COUNTER_BITS,
      ADDR_WIDTH          => ADDR_WIDTH,
      PERFORMANCE_COUNTER => PERFORMANCE_COUNTER,
      C_S_AXI_DATA_WIDTH => C_S00_AXI_DATA_WIDTH,
      C_S_AXI_ADDR_WIDTH => C_S00_AXI_ADDR_WIDTH)
    port map (
      s_axi_aclk_i    => s00_axi_aclk,
      s_axi_aresetn_i => s00_axi_aresetn,
      s_axi_awaddr_i  => s00_axi_awaddr,
      s_axi_awvalid_i => s00_axi_awvalid,
      s_axi_awready_o => s00_axi_awready,
      s_axi_wdata_i   => s00_axi_wdata,
      s_axi_wstrb_i   => s00_axi_wstrb,
      s_axi_wvalid_i  => s00_axi_wvalid,
      s_axi_wready_o  => s00_axi_wready,
      s_axi_bresp_o   => s00_axi_bresp,
      s_axi_bvalid_o  => s00_axi_bvalid,
      s_axi_bready_i  => s00_axi_bready,
      s_axi_araddr_i  => s00_axi_araddr,
      s_axi_arvalid_i => s00_axi_arvalid,
      s_axi_arready_o => s00_axi_arready,
      s_axi_rdata_o   => s00_axi_rdata,
      s_axi_rresp_o   => s00_axi_rresp,
      s_axi_rvalid_o  => s00_axi_rvalid,
      s_axi_rready_i  => s00_axi_rready,
      hvsize_o        => hvsize,
      rs1_o           => rs1,
      rs2_o           => rs2,
      rd_o            => rd,
      instr_o         => instr,
      instr_rep_o     => instr_rep,
      hvclass_o       => hvclass,
      rsize_o         => rsize,
      wsize_o         => wsize,
      busy_i          => status_busy,
      running_i       => running,
      done_set_i      => done_set,
      exc_set_i       => exc_set,
      exc_code_i      => exc_code,
      exc_info_i      => exc_info,
      overflow_set_i  => overflow_set,
      search_set_i    => search_set,
      search_dist_i   => search_dist,
      search_idx_i    => search_idx,
      irq_o           => done_hdc_o,
      soft_reset_o    => soft_reset,
      perf_clear_o    => open,                         -- P4.2.9 (performance counters)
      perf_bundle_i   => perf_bundle,
      perf_bind_i     => perf_bind,
      perf_sim_i      => perf_sim,
      perf_clip_i     => perf_clip,
      perf_perm_i     => perf_perm,
      perf_search_i   => perf_search);

  -- The core is reset by rst_ni (the GPIO of the V9 design) and by a soft reset (one cycle).
  core_rst_n <= rst_ni and not soft_reset;

  -- Core, in the accelerator clock domain.
  u_core : entity work.hdc_core
    generic map (
      SPM_NUM             => SPM_NUM,
      ADDR_WIDTH          => ADDR_WIDTH,
      SIMD                => SIMD,
      COUNTER_BITS        => COUNTER_BITS,
      PERFORMANCE_COUNTER => PERFORMANCE_COUNTER)
    port map (
      clk_i             => clk_i,
      rst_ni            => core_rst_n,
      hvsize_i          => hvsize,
      rs1_i             => rs1,
      rs2_i             => rs2,
      rd_i              => rd,
      instr_i           => instr,
      instr_rep_i       => instr_rep,
      hvclass_i         => hvclass,
      rsize_i           => rsize,
      wsize_i           => wsize,
      perf_bundle_o     => perf_bundle,
      perf_bind_o       => perf_bind,
      perf_sim_o        => perf_sim,
      perf_clip_o       => perf_clip,
      perf_perm_o       => perf_perm,
      perf_search_o     => perf_search,
      busy_o            => busy_hdc_o,
      status_busy_o     => status_busy,
      running_o         => running,
      done_set_o        => done_set,
      exc_set_o         => exc_set,
      exc_code_o        => exc_code,
      exc_info_o        => exc_info,
      overflow_set_o    => overflow_set,
      search_set_o      => search_set,
      search_dist_o     => search_dist,
      search_idx_o      => search_idx,
      load_store_busy_o => load_store_busy_o,
      s_axis_tdata_i    => s_axis_tdata,
      s_axis_tvalid_i   => s_axis_tvalid,
      s_axis_tready_o   => s_axis_tready,
      s_axis_tlast_i    => s_axis_tlast,
      m_axis_tdata_o    => m_axis_tdata,
      m_axis_tvalid_o   => m_axis_tvalid,
      m_axis_tready_i   => m_axis_tready,
      m_axis_tlast_o    => m_axis_tlast);

end architecture;
