-- SPDX-License-Identifier: Apache-2.0
-- Copyright (c) 2025-2026 Rocco Martino
--
-- Top level of the accelerator IP: AXI4-Lite slave (register file, rtl/regmap.yaml) and
-- AXI4-Stream in (MEMLD) and out (MEMSTR).
--
-- One clock, s00_axi_aclk, for everything (v1 had a second clock input, clk_i, with no
-- synchronisation between the two: audit A.9). Two active-low resets, each asserted
-- asynchronously and released two cycles after its input rises (synchroniser):
--
--   s00_axi_aresetn  resets everything: register file, core, stream engines;
--   rst_ni           resets the core and the stream engines only (the GPIO of the Zybo design;
--                    the register file and the performance counters keep their contents).
--
-- CONTROL.soft_reset resets the core for one cycle, like rst_ni. irq_o is the interrupt
-- (STATUS.done and STATUS.error with their enables in CONTROL); busy_o is STATUS.busy;
-- load_store_busy_o is high while a MEMLD or MEMSTR moves data. awprot and arprot are not used.
--
-- The generics are checked at elaboration (severity failure): SIMD a power of two from 1 to 32;
-- COUNTER_BITS 4, 8, 16 or 32; SPM_NUM from 2 to 32; a bank (2**ADDR_WIDTH bytes) holds at
-- least the COUNTER_BITS rows of counters of one hypervector row, and the bank number and the
-- address in the bank fit in 32 bits; 2*ADDR_WIDTH - log2(4*SIMD) <= 37 (the 40-bit sums of the
-- operand checks: AW <= 19 at SIMD 1, AW <= 21 at SIMD 16); 32-bit AXI4-Lite data and at least
-- REGMAP_DECODE_BITS address bits.

library ieee;
use ieee.std_logic_1164.all;

use work.hdc_pkg.all;
use work.hdc_regmap_pkg.all;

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
    -- clock and resets
    s00_axi_aclk      : in  std_logic;
    s00_axi_aresetn   : in  std_logic;
    rst_ni            : in  std_logic;
    -- status outputs
    irq_o             : out std_logic;
    busy_o            : out std_logic;
    load_store_busy_o : out std_logic;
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
  signal search_set, overflow_set, soft_reset : std_logic;
  signal search_dist, search_idx : std_logic_vector(31 downto 0);

  -- resets
  signal core_rst_async_n : std_logic;
  signal axi_sync, core_sync : std_logic_vector(1 downto 0) := (others => '0');
  signal axi_rst_n, core_rst_n : std_logic := '0';
  signal core_in_reset         : std_logic;

  function is_power_of_two(x : natural) return boolean is
  begin
    return x >= 1 and 2**log2(x) = x;
  end function;

begin

  assert is_power_of_two(SIMD) and SIMD <= 32
    report "hdc_accel_top: SIMD must be a power of two from 1 to 32" severity failure;
  assert COUNTER_BITS = 4 or COUNTER_BITS = 8 or COUNTER_BITS = 16 or COUNTER_BITS = 32
    report "hdc_accel_top: COUNTER_BITS must be 4, 8, 16 or 32" severity failure;
  assert SPM_NUM >= 2 and SPM_NUM <= 32
    report "hdc_accel_top: SPM_NUM must be from 2 to 32" severity failure;
  assert ADDR_WIDTH >= log2(4*SIMD) + log2(COUNTER_BITS) and ADDR_WIDTH + log2(SPM_NUM) <= 32
    report "hdc_accel_top: ADDR_WIDTH must be at least log2(4*SIMD*COUNTER_BITS) and " &
           "ADDR_WIDTH + log2(SPM_NUM) at most 32" severity failure;
  -- the operand checks of hdc_issue add a bank offset (ADDR_WIDTH bits) and the SEARCH
  -- footprint HVCLASS * HVSIZE (below 2**(2*ADDR_WIDTH - log2(4*SIMD) + 2)) in 40 bits
  assert 2*ADDR_WIDTH - log2(4*SIMD) <= 37
    report "hdc_accel_top: 2*ADDR_WIDTH - log2(4*SIMD) must be at most 37 (the SEARCH " &
           "footprint of the operand checks must fit 40 bits)" severity failure;
  assert C_S00_AXI_DATA_WIDTH = REGMAP_DATA_BITS and C_S00_AXI_ADDR_WIDTH >= REGMAP_DECODE_BITS
    report "hdc_accel_top: the AXI4-Lite slave has 32-bit data and at least " &
           "REGMAP_DECODE_BITS address bits" severity failure;

  ---------------------------------------------------------------------------------------------
  -- Reset synchronisers: asserted at once, released two cycles after the input rises. The core
  -- reset also follows a soft reset (one cycle, the cycle after the CONTROL write).
  ---------------------------------------------------------------------------------------------
  axi_reset_sync : process (s00_axi_aclk, s00_axi_aresetn)
  begin
    if s00_axi_aresetn = '0' then
      axi_sync <= (others => '0');
    elsif rising_edge(s00_axi_aclk) then
      axi_sync <= axi_sync(0) & '1';
    end if;
  end process;
  axi_rst_n <= axi_sync(1);

  core_rst_async_n <= s00_axi_aresetn and rst_ni;

  core_reset_sync : process (s00_axi_aclk, core_rst_async_n)
  begin
    if core_rst_async_n = '0' then
      core_sync  <= (others => '0');
      core_rst_n <= '0';
    elsif rising_edge(s00_axi_aclk) then
      core_sync  <= core_sync(0) & '1';
      core_rst_n <= core_sync(1) and not soft_reset;
    end if;
  end process;

  -- An INSTR written while the core is in reset would be lost: the register file rejects it.
  core_in_reset <= not core_rst_n;

  -- Register file. Elaborated only with a legal AXI4-Lite width: with another one it would stop
  -- the elaboration on a vector length before the assertion above could say why.
  gen_regs : if C_S00_AXI_DATA_WIDTH = REGMAP_DATA_BITS and
                C_S00_AXI_ADDR_WIDTH >= REGMAP_DECODE_BITS generate
    u_regs : entity work.hdc_axil_regs
      generic map (
        SIMD                => SIMD,
        SPM_NUM             => SPM_NUM,
        COUNTER_BITS        => COUNTER_BITS,
        ADDR_WIDTH          => ADDR_WIDTH,
        PERFORMANCE_COUNTER => PERFORMANCE_COUNTER,
        C_S_AXI_DATA_WIDTH  => C_S00_AXI_DATA_WIDTH,
        C_S_AXI_ADDR_WIDTH  => C_S00_AXI_ADDR_WIDTH)
      port map (
        s_axi_aclk_i    => s00_axi_aclk,
        s_axi_aresetn_i => axi_rst_n,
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
        core_reset_i    => core_in_reset,
        done_set_i      => done_set,
        exc_set_i       => exc_set,
        exc_code_i      => exc_code,
        exc_info_i      => exc_info,
        overflow_set_i  => overflow_set,
        search_set_i    => search_set,
        search_dist_i   => search_dist,
        search_idx_i    => search_idx,
        irq_o           => irq_o,
        soft_reset_o    => soft_reset);
  end generate;

  -- Core.
  u_core : entity work.hdc_core
    generic map (
      SPM_NUM      => SPM_NUM,
      ADDR_WIDTH   => ADDR_WIDTH,
      SIMD         => SIMD,
      COUNTER_BITS => COUNTER_BITS)
    port map (
      clk_i             => s00_axi_aclk,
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

  busy_o <= status_busy;

end architecture;
