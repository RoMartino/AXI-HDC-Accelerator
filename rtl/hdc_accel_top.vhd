-- SPDX-License-Identifier: Apache-2.0
-- Copyright (c) 2025-2026 Rocco Martino
--
-- Top level of the accelerator IP: AXI4-Lite slave (register file) and AXI4-Stream in/out.
--
-- P3 keeps the ports and generics of the v1 wrapper (hdl/HDC_HW_Accelerator_v1_0_wrapper.vhd),
-- including its two clock inputs, so that the design is a drop-in replacement for the v1 IP
-- and the v1 test bench drives it unchanged. Renaming the ports and moving to one clock is
-- P4 work (design section 6).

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
    C_S00_AXI_ADDR_WIDTH : integer := 7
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
begin

  -- Step 0 of the P3 integration plan: the v1 hierarchy, copied verbatim in rtl/legacy/.
  u_legacy : entity work.HDC_HW_Accelerator
    generic map (
      SPM_NUM              => SPM_NUM,
      ADDR_WIDTH           => ADDR_WIDTH,
      SIMD                 => SIMD,
      COUNTER_BITS         => COUNTER_BITS,
      PERFORMANCE_COUNTER  => PERFORMANCE_COUNTER,
      C_S00_AXI_DATA_WIDTH => C_S00_AXI_DATA_WIDTH,
      C_S00_AXI_ADDR_WIDTH => C_S00_AXI_ADDR_WIDTH
    )
    port map (
      axis_clk          => clk_i,
      rst_ni            => rst_ni,
      load_store_busy_o => load_store_busy_o,
      done_hdc_o        => done_hdc_o,
      busy_hdc_o        => busy_hdc_o,
      s_axis_tdata      => s_axis_tdata,
      s_axis_tvalid     => s_axis_tvalid,
      s_axis_tready     => s_axis_tready,
      s_axis_tlast      => s_axis_tlast,
      m_axis_tdata      => m_axis_tdata,
      m_axis_tvalid     => m_axis_tvalid,
      m_axis_tready     => m_axis_tready,
      m_axis_tlast      => m_axis_tlast,
      s00_axi_aclk      => s00_axi_aclk,
      s00_axi_aresetn   => s00_axi_aresetn,
      s00_axi_awaddr    => s00_axi_awaddr,
      s00_axi_awprot    => s00_axi_awprot,
      s00_axi_awvalid   => s00_axi_awvalid,
      s00_axi_awready   => s00_axi_awready,
      s00_axi_wdata     => s00_axi_wdata,
      s00_axi_wstrb     => s00_axi_wstrb,
      s00_axi_wvalid    => s00_axi_wvalid,
      s00_axi_wready    => s00_axi_wready,
      s00_axi_bresp     => s00_axi_bresp,
      s00_axi_bvalid    => s00_axi_bvalid,
      s00_axi_bready    => s00_axi_bready,
      s00_axi_araddr    => s00_axi_araddr,
      s00_axi_arprot    => s00_axi_arprot,
      s00_axi_arvalid   => s00_axi_arvalid,
      s00_axi_arready   => s00_axi_arready,
      s00_axi_rdata     => s00_axi_rdata,
      s00_axi_rresp     => s00_axi_rresp,
      s00_axi_rvalid    => s00_axi_rvalid,
      s00_axi_rready    => s00_axi_rready
    );

end architecture;
