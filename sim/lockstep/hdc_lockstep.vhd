-- SPDX-License-Identifier: Apache-2.0
-- Copyright (c) 2025-2026 Rocco Martino
--
-- Lockstep harness: the v1 accelerator (hdl/, compiled into library hdc_v1) and the
-- restructured one (rtl/, top hdc_accel_top) run side by side on the same inputs.
--
-- * The outputs of the harness are those of v1, so every v1 test drives it unchanged.
-- * At every rising edge of either clock the checker compares every output of the two tops
--   and, through VHDL-2008 external names, the write port of every scratchpad lane RAM
--   (enable, and address and data when enabled). Both memories start at zero, so equal write
--   ports mean equal scratchpad contents at all times.
-- * The first difference is reported with the signal name and the simulation time; with
--   STOP_ON_MISMATCH the simulation stops there (a red run for any cocotb test).
-- * halt_cycles_o counts the cycles in which the v1 core raised halt_hdc: the register fuzzer
--   uses it to show that the halt/recover logic was exercised.

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use ieee.math_real.all;

library hdc_v1;

entity hdc_lockstep is
  generic (
    SPM_NUM              : natural := 4;
    ADDR_WIDTH           : natural := 16;
    SIMD                 : natural := 1;
    COUNTER_BITS         : natural := 4;
    PERFORMANCE_COUNTER  : boolean := true;
    C_S00_AXI_DATA_WIDTH : integer := 32;
    C_S00_AXI_ADDR_WIDTH : integer := 7;
    STOP_ON_MISMATCH     : boolean := true;
    SELF_TEST            : boolean := false   -- flip bit 0 of every AXI write to rtl/ only
  );
  port (
    clk_i             : in  std_logic;
    rst_ni            : in  std_logic;
    load_store_busy_o : out std_logic;
    done_hdc_o        : out std_logic;
    busy_hdc_o        : out std_logic;
    s_axis_tdata      : in  std_logic_vector((SIMD*32)-1 downto 0);
    s_axis_tvalid     : in  std_logic;
    s_axis_tready     : out std_logic;
    s_axis_tlast      : in  std_logic;
    m_axis_tdata      : out std_logic_vector((SIMD*32)-1 downto 0);
    m_axis_tvalid     : out std_logic;
    m_axis_tready     : in  std_logic;
    m_axis_tlast      : out std_logic;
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
    s00_axi_rready    : in  std_logic;
    -- checker status
    mismatch_o        : out std_logic;
    halt_cycles_o     : out std_logic_vector(31 downto 0)
  );
end entity;

architecture sim of hdc_lockstep is

  constant ROW      : natural := SIMD*32;
  constant SIMD_B   : natural := integer(ceil(log2(real(SIMD))));
  constant RAM_AW   : natural := ADDR_WIDTH - (SIMD_B + 2);   -- row address bits of a lane RAM
  constant LANES    : natural := SIMD*SPM_NUM;

  -- outputs of the two tops (r = v1 reference, d = design under test)
  signal r_ls_busy, d_ls_busy, r_done, d_done, r_busy, d_busy : std_logic;
  signal r_s_tready, d_s_tready, r_m_tvalid, d_m_tvalid, r_m_tlast, d_m_tlast : std_logic;
  signal r_m_tdata, d_m_tdata : std_logic_vector(ROW-1 downto 0);
  signal r_awready, d_awready, r_wready, d_wready, r_bvalid, d_bvalid : std_logic;
  signal r_arready, d_arready, r_rvalid, d_rvalid : std_logic;
  signal r_bresp, d_bresp, r_rresp, d_rresp : std_logic_vector(1 downto 0);
  signal r_rdata, d_rdata : std_logic_vector(C_S00_AXI_DATA_WIDTH-1 downto 0);

  signal d_wdata_in  : std_logic_vector(C_S00_AXI_DATA_WIDTH-1 downto 0);
  signal mismatch_core, mismatch_axi : std_logic := '0';   -- one driver per checker process
  signal halt_cycles : unsigned(31 downto 0) := (others => '0');

  procedure check(constant what : in string; constant ok : in boolean;
                  signal flag : inout std_logic) is
  begin
    if not ok then
      flag <= '1';
      report "LOCKSTEP MISMATCH: " & what & " differs at " & time'image(now)
        severity error;
      assert not STOP_ON_MISMATCH report "lockstep: stopping at the first mismatch"
        severity failure;
    end if;
  end procedure;

begin

  -- Self-check of the checker: with SELF_TEST the two sides see different register values.
  d_wdata_in <= s00_axi_wdata(C_S00_AXI_DATA_WIDTH-1 downto 1) & not s00_axi_wdata(0)
                when SELF_TEST else s00_axi_wdata;

  u_ref : entity hdc_v1.HDC_HW_Accelerator_v1_0_wrapper
    generic map (
      SPM_NUM => SPM_NUM, ADDR_WIDTH => ADDR_WIDTH, SIMD => SIMD, COUNTER_BITS => COUNTER_BITS,
      PERFORMANCE_COUNTER => PERFORMANCE_COUNTER, C_S00_AXI_DATA_WIDTH => C_S00_AXI_DATA_WIDTH,
      C_S00_AXI_ADDR_WIDTH => C_S00_AXI_ADDR_WIDTH)
    port map (
      clk_i => clk_i, rst_ni => rst_ni, load_store_busy_o => r_ls_busy, done_hdc_o => r_done,
      busy_hdc_o => r_busy,
      s_axis_tdata => s_axis_tdata, s_axis_tvalid => s_axis_tvalid, s_axis_tready => r_s_tready,
      s_axis_tlast => s_axis_tlast,
      m_axis_tdata => r_m_tdata, m_axis_tvalid => r_m_tvalid, m_axis_tready => m_axis_tready,
      m_axis_tlast => r_m_tlast,
      s00_axi_aclk => s00_axi_aclk, s00_axi_aresetn => s00_axi_aresetn,
      s00_axi_awaddr => s00_axi_awaddr, s00_axi_awprot => s00_axi_awprot,
      s00_axi_awvalid => s00_axi_awvalid, s00_axi_awready => r_awready,
      s00_axi_wdata => s00_axi_wdata, s00_axi_wstrb => s00_axi_wstrb,
      s00_axi_wvalid => s00_axi_wvalid, s00_axi_wready => r_wready,
      s00_axi_bresp => r_bresp, s00_axi_bvalid => r_bvalid, s00_axi_bready => s00_axi_bready,
      s00_axi_araddr => s00_axi_araddr, s00_axi_arprot => s00_axi_arprot,
      s00_axi_arvalid => s00_axi_arvalid, s00_axi_arready => r_arready,
      s00_axi_rdata => r_rdata, s00_axi_rresp => r_rresp, s00_axi_rvalid => r_rvalid,
      s00_axi_rready => s00_axi_rready);

  u_dut : entity work.hdc_accel_top
    generic map (
      SPM_NUM => SPM_NUM, ADDR_WIDTH => ADDR_WIDTH, SIMD => SIMD, COUNTER_BITS => COUNTER_BITS,
      PERFORMANCE_COUNTER => PERFORMANCE_COUNTER, C_S00_AXI_DATA_WIDTH => C_S00_AXI_DATA_WIDTH,
      C_S00_AXI_ADDR_WIDTH => C_S00_AXI_ADDR_WIDTH)
    port map (
      clk_i => clk_i, rst_ni => rst_ni, load_store_busy_o => d_ls_busy, done_hdc_o => d_done,
      busy_hdc_o => d_busy,
      s_axis_tdata => s_axis_tdata, s_axis_tvalid => s_axis_tvalid, s_axis_tready => d_s_tready,
      s_axis_tlast => s_axis_tlast,
      m_axis_tdata => d_m_tdata, m_axis_tvalid => d_m_tvalid, m_axis_tready => m_axis_tready,
      m_axis_tlast => d_m_tlast,
      s00_axi_aclk => s00_axi_aclk, s00_axi_aresetn => s00_axi_aresetn,
      s00_axi_awaddr => s00_axi_awaddr, s00_axi_awprot => s00_axi_awprot,
      s00_axi_awvalid => s00_axi_awvalid, s00_axi_awready => d_awready,
      s00_axi_wdata => d_wdata_in, s00_axi_wstrb => s00_axi_wstrb,
      s00_axi_wvalid => s00_axi_wvalid, s00_axi_wready => d_wready,
      s00_axi_bresp => d_bresp, s00_axi_bvalid => d_bvalid, s00_axi_bready => s00_axi_bready,
      s00_axi_araddr => s00_axi_araddr, s00_axi_arprot => s00_axi_arprot,
      s00_axi_arvalid => s00_axi_arvalid, s00_axi_arready => d_arready,
      s00_axi_rdata => d_rdata, s00_axi_rresp => d_rresp, s00_axi_rvalid => d_rvalid,
      s00_axi_rready => s00_axi_rready);

  -- The harness behaves exactly like v1.
  load_store_busy_o <= r_ls_busy;
  done_hdc_o        <= r_done;
  busy_hdc_o        <= r_busy;
  s_axis_tready     <= r_s_tready;
  m_axis_tdata      <= r_m_tdata;
  m_axis_tvalid     <= r_m_tvalid;
  m_axis_tlast      <= r_m_tlast;
  s00_axi_awready   <= r_awready;
  s00_axi_wready    <= r_wready;
  s00_axi_bresp     <= r_bresp;
  s00_axi_bvalid    <= r_bvalid;
  s00_axi_arready   <= r_arready;
  s00_axi_rdata     <= r_rdata;
  s00_axi_rresp     <= r_rresp;
  s00_axi_rvalid    <= r_rvalid;
  mismatch_o        <= mismatch_core or mismatch_axi;
  halt_cycles_o     <= std_logic_vector(halt_cycles);

  -- Core clock domain: core status, stream ports and the lane RAM write ports.
  core_check : process (clk_i)
    -- v1: write ports at the inputs of Scratchpad_memory (one entry per lane RAM)
    alias r_we    is <<signal .hdc_lockstep.u_ref.hdc_inst.SPM_Interfance_inst.sc_we_int
                       : std_logic_vector>>;
    alias r_waddr is <<signal .hdc_lockstep.u_ref.hdc_inst.SPM_Interfance_inst.sc_addr_wr_int
                       : hdc_v1.HDC_PKG.array_2d>>;
    alias r_wdata is <<signal .hdc_lockstep.u_ref.hdc_inst.SPM_Interfance_inst.sc_data_wr_int
                       : hdc_v1.HDC_PKG.array_2d>>;
    alias r_halt  is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.halt_hdc
                       : std_logic>>;
    -- rtl/: the same write ports (path of this P3 step)
    alias d_we    is <<signal .hdc_lockstep.u_dut.u_legacy.SPM_Interfance_inst.sc_we_int
                       : std_logic_vector>>;
    alias d_waddr is <<signal .hdc_lockstep.u_dut.u_legacy.SPM_Interfance_inst.sc_addr_wr_int
                       : work.hdc_pkg.array_2d>>;
    alias d_wdata is <<signal .hdc_lockstep.u_dut.u_legacy.SPM_Interfance_inst.sc_data_wr_int
                       : work.hdc_pkg.array_2d>>;
  begin
    if rising_edge(clk_i) then
      check("busy_hdc_o", r_busy = d_busy, mismatch_core);
      check("done_hdc_o", r_done = d_done, mismatch_core);
      check("load_store_busy_o", r_ls_busy = d_ls_busy, mismatch_core);
      check("s_axis_tready", r_s_tready = d_s_tready, mismatch_core);
      check("m_axis_tvalid", r_m_tvalid = d_m_tvalid, mismatch_core);
      check("m_axis_tlast", r_m_tlast = d_m_tlast, mismatch_core);
      check("m_axis_tdata", r_m_tdata = d_m_tdata, mismatch_core);
      for l in 0 to LANES-1 loop
        check("RAM write enable of lane " & integer'image(l), r_we(l) = d_we(l), mismatch_core);
        if r_we(l) = '1' then
          check("RAM write address of lane " & integer'image(l),
                r_waddr(l) = d_waddr(l), mismatch_core);
          check("RAM write data of lane " & integer'image(l),
                r_wdata(l) = d_wdata(l), mismatch_core);
        end if;
      end loop;
      if r_halt = '1' then
        halt_cycles <= halt_cycles + 1;
      end if;
    end if;
  end process;

  -- AXI clock domain: the AXI4-Lite slave.
  axi_check : process (s00_axi_aclk)
  begin
    if rising_edge(s00_axi_aclk) then
      check("s00_axi_awready", r_awready = d_awready, mismatch_axi);
      check("s00_axi_wready", r_wready = d_wready, mismatch_axi);
      check("s00_axi_bvalid", r_bvalid = d_bvalid, mismatch_axi);
      check("s00_axi_bresp", r_bresp = d_bresp, mismatch_axi);
      check("s00_axi_arready", r_arready = d_arready, mismatch_axi);
      check("s00_axi_rvalid", r_rvalid = d_rvalid, mismatch_axi);
      check("s00_axi_rresp", r_rresp = d_rresp, mismatch_axi);
      check("s00_axi_rdata", r_rdata = d_rdata, mismatch_axi);
    end if;
  end process;

end architecture;
