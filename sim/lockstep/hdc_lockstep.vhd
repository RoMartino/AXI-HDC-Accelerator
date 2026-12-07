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
-- * At every rising edge of the core clock it also compares the internal state of the two
--   designs, register by register, following the old-to-new map of docs/microarchitecture.md
--   section 4 (state, opcode, banks, pointers, byte counters, read strobes, functional-unit
--   registers, stream engines, the registers the core reads), and the read side of the
--   scratchpad: read address of every lane RAM and which port reads each bank.
-- * The first difference is reported with the signal name and the simulation time; with
--   STOP_ON_MISMATCH the simulation stops there (a red run for any cocotb test).
-- * cov_o holds coverage counters (see COV_* below) read by the register fuzzer, which fails
--   the batch if an item never happened; halt_cycles_o counts the cycles with the v1 halt.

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
    halt_cycles_o     : out std_logic_vector(31 downto 0);
    cov_o             : out std_logic_vector(32*31-1 downto 0)    -- 31 coverage counters
  );
end entity;

architecture sim of hdc_lockstep is

  constant ROW      : natural := SIMD*32;
  constant SIMD_B   : natural := integer(ceil(log2(real(SIMD))));
  constant RAM_AW   : natural := ADDR_WIDTH - (SIMD_B + 2);   -- row address bits of a lane RAM
  constant LANES    : natural := SIMD*SPM_NUM;
  constant HVSEARCH_POS : natural := 5;                       -- opcode bit of SEARCH

  -- outputs of the two tops (r = v1 reference, d = design under test)
  signal r_ls_busy, d_ls_busy, r_done, d_done, r_busy, d_busy : std_logic;
  signal r_s_tready, d_s_tready, r_m_tvalid, d_m_tvalid, r_m_tlast, d_m_tlast : std_logic;
  signal r_m_tdata, d_m_tdata : std_logic_vector(ROW-1 downto 0);
  signal r_awready, d_awready, r_wready, d_wready, r_bvalid, d_bvalid : std_logic;
  signal r_arready, d_arready, r_rvalid, d_rvalid : std_logic;
  signal r_bresp, d_bresp, r_rresp, d_rresp : std_logic_vector(1 downto 0);
  signal r_rdata, d_rdata : std_logic_vector(C_S00_AXI_DATA_WIDTH-1 downto 0);

  signal d_wdata_in  : std_logic_vector(C_S00_AXI_DATA_WIDTH-1 downto 0);
  signal mismatch_core, mismatch_axi, mismatch_state : std_logic := '0';   -- one driver per checker

  -- Coverage counters, by index (clock domain in brackets; sim/lockstep/test_lockstep_fuzz.py
  -- COV_NAMES has the same order):
  --   0-5   [core] instructions entering EXEC with a one-bit opcode (BIND, BUNDLE, CLIP, PERM,
  --         SIM, SEARCH)
  --   6     [core] instructions entering EXEC with a multi-bit opcode
  --   7-13  [core] the same, for instructions completing (EXEC to INIT)
  --   14    [core] SEARCH with at least two classes compared
  --   15    [core] class compares with a distance equal to the best one (ties)
  --   16    [core] opcode pulses refused by the issue checks
  --   17    [core] MEMLD beats with TLAST before the declared size
  --   18    [core] cycles in which the core and a stream engine use the same bank
  --   19    [core] accelerator resets during an instruction
  --   20    [AXI]  cycles with BVALID waiting for BREADY
  --   21    [AXI]  cycles with RVALID waiting for RREADY
  --   22    [AXI]  cycles with AWVALID and WVALID different
  --   23    [AXI]  writes with partial strobes
  --   24    [AXI]  read addresses accepted while RVALID is high (audit A.8)
  --   25    [core] cycles with the v1 halt
  --   26    [core] MEMLD started
  --   27    [core] MEMSTR started
  --   28    [core] cycles with recover while the v1 search compare is enabled (halt/recover
  --         during SEARCH: halt_hdc_lat = 0, as_en_reg_2 = 1, recover_state_wires = 1)
  --   29    [core] class compares enabled by recover alone (no new distance) that change the
  --         best class: the only cycles where the "or v1_replay_i" of hdc_fu_search matters
  --   30    [core] compares that change the best class and where as_en_reg and as_en_reg_2
  --         differ: the only cycles where hdc_fu_search would act differently on en_r
  constant NCOV : positive := cov_o'length / 32;
  type cov_t is array (0 to NCOV-1) of unsigned(31 downto 0);
  signal cov_core : cov_t := (others => (others => '0'));
  signal cov_axi  : cov_t := (others => (others => '0'));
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
  mismatch_o        <= mismatch_core or mismatch_axi or mismatch_state;
  halt_cycles_o     <= std_logic_vector(halt_cycles);
  gen_cov : for k in 0 to NCOV-1 generate
    cov_o(32*k+31 downto 32*k) <= std_logic_vector(cov_core(k) + cov_axi(k));
  end generate;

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
    -- rtl/: the same write ports (lanes of bank b share one address)
    alias d_we    is <<signal .hdc_lockstep.u_dut.u_core.u_spm.ram_we    : std_logic_vector>>;
    alias d_waddr is <<signal .hdc_lockstep.u_dut.u_core.u_spm.ram_waddr : std_logic_vector>>;
    alias d_wdata is <<signal .hdc_lockstep.u_dut.u_core.u_spm.ram_wdata : std_logic_vector>>;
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
                r_waddr(l) = d_waddr((l/SIMD+1)*RAM_AW-1 downto (l/SIMD)*RAM_AW), mismatch_core);
          check("RAM write data of lane " & integer'image(l),
                r_wdata(l) = d_wdata((l+1)*32-1 downto l*32), mismatch_core);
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

  -- Internal state, every core clock edge (registers and the combinational read side).
  state_check : process (clk_i)
    -- register file outputs read by the core
    alias r_hvsize  is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.AXI_HVSIZE : std_logic_vector>>;
    alias r_rs1     is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.AXI_RS1 : std_logic_vector>>;
    alias r_rs2     is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.AXI_RS2 : std_logic_vector>>;
    alias r_rd      is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.AXI_RD : std_logic_vector>>;
    alias r_instr   is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.AXI_HDC_INSTR : std_logic_vector>>;
    alias r_irep    is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.AXI_HDC_INSTR_replicate : std_logic_vector>>;
    alias r_hvclass is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.AXI_HVCLASS : std_logic_vector>>;
    alias r_rsize   is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.AXI_RSIZE : std_logic_vector>>;
    alias r_wsize   is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.AXI_WSIZE : std_logic_vector>>;
    alias r_intr    is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.AXI_INTERRUPT : std_logic_vector>>;
    alias d_hvsize  is <<signal .hdc_lockstep.u_dut.hvsize : std_logic_vector>>;
    alias d_rs1     is <<signal .hdc_lockstep.u_dut.rs1 : std_logic_vector>>;
    alias d_rs2     is <<signal .hdc_lockstep.u_dut.rs2 : std_logic_vector>>;
    alias d_rd      is <<signal .hdc_lockstep.u_dut.rd : std_logic_vector>>;
    alias d_instr   is <<signal .hdc_lockstep.u_dut.instr : std_logic_vector>>;
    alias d_irep    is <<signal .hdc_lockstep.u_dut.instr_rep : std_logic_vector>>;
    alias d_hvclass is <<signal .hdc_lockstep.u_dut.hvclass : std_logic_vector>>;
    alias d_rsize   is <<signal .hdc_lockstep.u_dut.rsize : std_logic_vector>>;
    alias d_wsize   is <<signal .hdc_lockstep.u_dut.wsize : std_logic_vector>>;
    alias d_intr    is <<signal .hdc_lockstep.u_dut.interrupt : std_logic_vector>>;
    -- issue
    alias r_state   is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.u_pipeline_ctrl.state_HDC_r : std_logic_vector>>;
    alias r_busyl   is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.u_pipeline_ctrl.busy_hdc_internal_lat_r : std_logic>>;
    alias r_opcode  is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.u_exec.AXI_HDC_INSTR_replicate_lat_r : std_logic_vector>>;
    alias r_en_bun  is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.u_pipeline_ctrl.bundle_en_r : std_logic>>;
    alias r_en_bin  is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.u_pipeline_ctrl.bind_en_r : std_logic>>;
    alias r_en_sim  is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.u_pipeline_ctrl.sim_en_r : std_logic>>;
    alias r_en_cli  is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.u_pipeline_ctrl.clip_en_r : std_logic>>;
    alias r_en_per  is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.u_pipeline_ctrl.perm_en_r : std_logic>>;
    alias r_en_sea  is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.u_pipeline_ctrl.as_en_r : std_logic>>;
    alias r_b_rs1   is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.rs1_to_sc : std_logic_vector>>;
    alias r_b_rs2   is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.rs2_to_sc : std_logic_vector>>;
    alias r_b_rd    is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.rd_to_sc : std_logic_vector>>;
    alias r_exc     is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.hdc_except_data_wire : std_logic_vector>>;
    alias d_state   is <<signal .hdc_lockstep.u_dut.u_core.u_issue.state : std_logic_vector>>;
    alias d_busyl   is <<signal .hdc_lockstep.u_dut.u_core.u_issue.busy_lat : std_logic>>;
    alias d_opcode  is <<signal .hdc_lockstep.u_dut.u_core.u_issue.opcode : std_logic_vector>>;
    alias d_en_bun  is <<signal .hdc_lockstep.u_dut.u_core.u_issue.bundle_en : std_logic>>;
    alias d_en_bin  is <<signal .hdc_lockstep.u_dut.u_core.u_issue.bind_en : std_logic>>;
    alias d_en_sim  is <<signal .hdc_lockstep.u_dut.u_core.u_issue.sim_en : std_logic>>;
    alias d_en_cli  is <<signal .hdc_lockstep.u_dut.u_core.u_issue.clip_en : std_logic>>;
    alias d_en_per  is <<signal .hdc_lockstep.u_dut.u_core.u_issue.perm_en : std_logic>>;
    alias d_en_sea  is <<signal .hdc_lockstep.u_dut.u_core.u_issue.search_en : std_logic>>;
    alias d_b_rs1   is <<signal .hdc_lockstep.u_dut.u_core.u_issue.rs1_bank : std_logic_vector>>;
    alias d_b_rs2   is <<signal .hdc_lockstep.u_dut.u_core.u_issue.rs2_bank : std_logic_vector>>;
    alias d_b_rd    is <<signal .hdc_lockstep.u_dut.u_core.u_issue.rd_bank : std_logic_vector>>;
    alias d_exc     is <<signal .hdc_lockstep.u_dut.u_core.exc_code : std_logic_vector>>;
    -- sequencer
    alias r_sc1     is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.u_exec.hdc_rs1_to_sc_r : std_logic_vector>>;
    alias r_sc2     is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.u_exec.hdc_rs2_to_sc_r : std_logic_vector>>;
    alias r_scd     is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.u_exec.hdc_rd_to_sc_r : std_logic_vector>>;
    alias r_p1      is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.u_exec.AXI_RS1_lat_r : std_logic_vector>>;
    alias r_p2      is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.u_exec.AXI_RS2_lat_r : std_logic_vector>>;
    alias r_pd      is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.u_exec.AXI_RD_lat_r : std_logic_vector>>;
    alias r_hr      is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.u_exec.HVSIZE_READ_r : std_logic_vector>>;
    alias r_hrl     is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.u_exec.HVSIZE_READ_lat_r : std_logic_vector>>;
    alias r_hw      is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.u_exec.HVSIZE_WRITE_r : std_logic_vector>>;
    alias r_am      is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.u_exec.AMSIZE_READ_r : std_logic_vector>>;
    alias r_aml     is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.u_exec.AMSIZE_READ_lat_r : std_logic_vector>>;
    alias r_head    is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.u_exec.head_ptr_encoded_hv_r : std_logic_vector>>;
    alias r_cidx    is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.u_exec.class_index_r : integer>>;
    alias r_rec     is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.u_exec.recover_state_r : std_logic>>;
    alias r_saved   is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.u_exec.hdc_sc_data_write_int_r : std_logic_vector>>;
    alias r_gntl    is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.u_pipeline_ctrl.hdc_data_gnt_i_lat_r : std_logic>>;
    alias r_s1bun   is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.u_pipeline_ctrl.bundle_stage_1_en_r : std_logic>>;
    alias r_s1bin   is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.u_pipeline_ctrl.bind_stage_1_en_r : std_logic>>;
    alias r_s1sim   is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.u_pipeline_ctrl.sim_stage_1_en_r : std_logic>>;
    alias r_s1as    is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.u_pipeline_ctrl.as_stage_1_en_r : std_logic>>;
    alias r_s1cli   is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.u_pipeline_ctrl.clip_stage_1_en_r : std_logic>>;
    alias r_s1per   is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.u_pipeline_ctrl.perm_stage_1_en_r : std_logic>>;
    alias r_s2per   is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.u_pipeline_ctrl.perm_stage_2_en_r : std_logic>>;
    alias r_haltl   is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.u_pipeline_ctrl.halt_hdc_lat_r : std_logic>>;
    alias d_sc1     is <<signal .hdc_lockstep.u_dut.u_core.u_sequencer.rs1_sc : std_logic_vector>>;
    alias d_sc2     is <<signal .hdc_lockstep.u_dut.u_core.u_sequencer.rs2_sc : std_logic_vector>>;
    alias d_scd     is <<signal .hdc_lockstep.u_dut.u_core.u_sequencer.rd_sc : std_logic_vector>>;
    alias d_p1      is <<signal .hdc_lockstep.u_dut.u_core.u_sequencer.AXI_RS1_lat : std_logic_vector>>;
    alias d_p2      is <<signal .hdc_lockstep.u_dut.u_core.u_sequencer.AXI_RS2_lat : std_logic_vector>>;
    alias d_pd      is <<signal .hdc_lockstep.u_dut.u_core.u_sequencer.AXI_RD_lat : std_logic_vector>>;
    alias d_hr      is <<signal .hdc_lockstep.u_dut.u_core.u_sequencer.HVSIZE_READ : std_logic_vector>>;
    alias d_hrl     is <<signal .hdc_lockstep.u_dut.u_core.u_sequencer.HVSIZE_READ_lat : std_logic_vector>>;
    alias d_hw      is <<signal .hdc_lockstep.u_dut.u_core.u_sequencer.HVSIZE_WRITE : std_logic_vector>>;
    alias d_am      is <<signal .hdc_lockstep.u_dut.u_core.u_sequencer.AMSIZE_READ : std_logic_vector>>;
    alias d_aml     is <<signal .hdc_lockstep.u_dut.u_core.u_sequencer.AMSIZE_READ_lat : std_logic_vector>>;
    alias d_head    is <<signal .hdc_lockstep.u_dut.u_core.u_sequencer.head_ptr : std_logic_vector>>;
    alias d_cidx    is <<signal .hdc_lockstep.u_dut.u_core.u_sequencer.class_index : integer>>;
    alias d_rec     is <<signal .hdc_lockstep.u_dut.u_core.u_sequencer.recover_state : std_logic>>;
    alias d_saved   is <<signal .hdc_lockstep.u_dut.u_core.u_sequencer.saved_wdata : std_logic_vector>>;
    alias d_gnt     is <<signal .hdc_lockstep.u_dut.u_core.u_sequencer.gnt_dly : std_logic_vector>>;
    alias d_s1bun   is <<signal .hdc_lockstep.u_dut.u_core.u_sequencer.bundle_s1 : std_logic>>;
    alias d_s1bin   is <<signal .hdc_lockstep.u_dut.u_core.u_sequencer.bind_s1 : std_logic>>;
    alias d_s1sim   is <<signal .hdc_lockstep.u_dut.u_core.u_sequencer.sim_s1 : std_logic>>;
    alias d_s1cli   is <<signal .hdc_lockstep.u_dut.u_core.u_sequencer.clip_s1 : std_logic>>;
    alias d_s1per   is <<signal .hdc_lockstep.u_dut.u_core.u_sequencer.perm_s1 : std_logic>>;
    alias d_s2per   is <<signal .hdc_lockstep.u_dut.u_core.u_sequencer.perm_s2 : std_logic>>;
    alias d_haltl   is <<signal .hdc_lockstep.u_dut.u_core.u_sequencer.halt_lat : std_logic>>;
    -- functional units
    alias r_cnt     is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.u_bundling_unit.counters_flat : std_logic_vector>>;
    alias r_phase   is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.u_bundling_unit.bundle_processed_bytes_r : integer>>;
    alias r_offs    is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.u_bundling_unit.bundle_offset : hdc_v1.HDC_PKG.array_2d_int>>;
    alias r_bunres  is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.hdcu_out_bundle_results : std_logic_vector>>;
    alias r_binres  is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.hdcu_out_bind_results : std_logic_vector>>;
    alias r_clicnt  is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.u_clipping_unit.cnt_r : unsigned>>;
    alias r_cliout  is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.u_clipping_unit.out_r : std_logic_vector>>;
    alias r_lanes   is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.u_similarity_unit.sim_measure : std_logic_vector>>;
    alias r_ltot    is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.u_similarity_unit.sim_temp_reg : std_logic_vector>>;
    alias r_dist    is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.hdcu_out_sim_results : std_logic_vector>>;
    alias r_bestd   is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.u_search_unit.temp_best_class_sim_r : integer>>;
    alias r_besti   is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.u_search_unit.temp_best_class_index_r : integer>>;
    alias r_wbbun   is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.bundle_stage_2_en : std_logic>>;
    alias r_wbbin   is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.bind_stage_2_en : std_logic>>;
    alias r_wbcli   is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.clip_stage_2_en : std_logic>>;
    alias r_wbsim   is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.sim_stage_2_en_reg_2 : std_logic>>;
    alias r_wbsea   is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.as_stage_3_en_reg_3 : std_logic>>;
    alias r_step    is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.as_stage_3_en_reg : std_logic>>;
    alias d_cnt     is <<signal .hdc_lockstep.u_dut.u_core.u_fu_bundle.counters_reg : std_logic_vector>>;
    alias d_phase   is <<signal .hdc_lockstep.u_dut.u_core.u_fu_bundle.phase : integer>>;
    alias d_offs    is <<signal .hdc_lockstep.u_dut.u_core.u_fu_bundle.offset : work.hdc_pkg.array_2d_int>>;
    alias d_bunres  is <<signal .hdc_lockstep.u_dut.u_core.bundle_res : std_logic_vector>>;
    alias d_binres  is <<signal .hdc_lockstep.u_dut.u_core.bind_res : std_logic_vector>>;
    alias d_clicnt  is <<signal .hdc_lockstep.u_dut.u_core.u_fu_clip.cnt_r : unsigned>>;
    alias d_cliout  is <<signal .hdc_lockstep.u_dut.u_core.u_fu_clip.out_r : std_logic_vector>>;
    alias d_lanes   is <<signal .hdc_lockstep.u_dut.u_core.u_fu_sim.lanes : std_logic_vector>>;
    alias d_ltot    is <<signal .hdc_lockstep.u_dut.u_core.u_fu_sim.lanes_total : std_logic_vector>>;
    alias d_dist    is <<signal .hdc_lockstep.u_dut.u_core.u_fu_sim.distance_r : std_logic_vector>>;
    alias d_bestd   is <<signal .hdc_lockstep.u_dut.u_core.u_fu_search.best_dist : integer>>;
    alias d_besti   is <<signal .hdc_lockstep.u_dut.u_core.u_fu_search.best_index : integer>>;
    alias d_wbbun   is <<signal .hdc_lockstep.u_dut.u_core.bundle_wr : std_logic>>;
    alias d_wbbin   is <<signal .hdc_lockstep.u_dut.u_core.bind_wr : std_logic>>;
    alias d_wbcli   is <<signal .hdc_lockstep.u_dut.u_core.clip_wr : std_logic>>;
    alias d_wbsim   is <<signal .hdc_lockstep.u_dut.u_core.sim_wr : std_logic>>;
    alias d_wbsea   is <<signal .hdc_lockstep.u_dut.u_core.search_wr : std_logic>>;
    alias d_step    is <<signal .hdc_lockstep.u_dut.u_core.search_step : std_logic>>;
    -- stream engines and scratchpad read side
    alias r_rding   is <<signal .hdc_lockstep.u_ref.hdc_inst.SPM_Interfance_inst.DMA_reading : std_logic>>;
    alias r_wring   is <<signal .hdc_lockstep.u_ref.hdc_inst.SPM_Interfance_inst.DMA_writing : std_logic>>;
    alias r_raddr   is <<signal .hdc_lockstep.u_ref.hdc_inst.SPM_Interfance_inst.DMA_addr_r_int : std_logic_vector>>;
    alias r_rsz     is <<signal .hdc_lockstep.u_ref.hdc_inst.SPM_Interfance_inst.DMA_size_r_int : std_logic_vector>>;
    alias r_rsel    is <<signal .hdc_lockstep.u_ref.hdc_inst.SPM_Interfance_inst.DMA_SPM_sel_r_int : std_logic_vector>>;
    alias r_rcnt    is <<signal .hdc_lockstep.u_ref.hdc_inst.SPM_Interfance_inst.DMA_r_counter : integer>>;
    alias r_dval    is <<signal .hdc_lockstep.u_ref.hdc_inst.SPM_Interfance_inst.DMA_data_valid : std_logic>>;
    alias r_waddr2  is <<signal .hdc_lockstep.u_ref.hdc_inst.SPM_Interfance_inst.DMA_addr_w_int : std_logic_vector>>;
    alias r_wsz     is <<signal .hdc_lockstep.u_ref.hdc_inst.SPM_Interfance_inst.DMA_size_w_int : std_logic_vector>>;
    alias r_wsel    is <<signal .hdc_lockstep.u_ref.hdc_inst.SPM_Interfance_inst.DMA_SPM_sel_w_int : std_logic_vector>>;
    alias r_wcnt    is <<signal .hdc_lockstep.u_ref.hdc_inst.SPM_Interfance_inst.DMA_w_counter : integer>>;
    alias r_pv1     is <<signal .hdc_lockstep.u_ref.hdc_inst.SPM_Interfance_inst.hdcu_read_prev_1 : std_logic_vector>>;
    alias r_pv2     is <<signal .hdc_lockstep.u_ref.hdc_inst.SPM_Interfance_inst.hdcu_read_prev_2 : std_logic_vector>>;
    alias r_pvd     is <<signal .hdc_lockstep.u_ref.hdc_inst.SPM_Interfance_inst.DMA_read_prev : std_logic_vector>>;
    alias r_rd1     is <<signal .hdc_lockstep.u_ref.hdc_inst.SPM_Interfance_inst.hdcu_read_prev_1_int : std_logic_vector>>;
    alias r_rd2     is <<signal .hdc_lockstep.u_ref.hdc_inst.SPM_Interfance_inst.hdcu_read_prev_2_int : std_logic_vector>>;
    alias r_rdd     is <<signal .hdc_lockstep.u_ref.hdc_inst.SPM_Interfance_inst.DMA_read_prev_int : std_logic_vector>>;
    alias r_ramra   is <<signal .hdc_lockstep.u_ref.hdc_inst.SPM_Interfance_inst.sc_addr_rd_int : hdc_v1.HDC_PKG.array_2d>>;
    alias r_rdreg   is <<signal .hdc_lockstep.u_ref.hdc_inst.hdc_sc_data_read : hdc_v1.HDC_PKG.array_2d>>;
    alias d_rding   is <<signal .hdc_lockstep.u_dut.u_core.u_stream.reading : std_logic>>;
    alias d_wring   is <<signal .hdc_lockstep.u_dut.u_core.u_stream.writing : std_logic>>;
    alias d_raddr   is <<signal .hdc_lockstep.u_dut.u_core.u_stream.r_addr : std_logic_vector>>;
    alias d_rsz     is <<signal .hdc_lockstep.u_dut.u_core.u_stream.r_size : std_logic_vector>>;
    alias d_rsel    is <<signal .hdc_lockstep.u_dut.u_core.u_stream.r_sel : std_logic_vector>>;
    alias d_rcnt    is <<signal .hdc_lockstep.u_dut.u_core.u_stream.r_count : integer>>;
    alias d_dval    is <<signal .hdc_lockstep.u_dut.u_core.u_stream.data_valid : std_logic>>;
    alias d_waddr2  is <<signal .hdc_lockstep.u_dut.u_core.u_stream.w_addr : std_logic_vector>>;
    alias d_wsz     is <<signal .hdc_lockstep.u_dut.u_core.u_stream.w_size : std_logic_vector>>;
    alias d_wsel    is <<signal .hdc_lockstep.u_dut.u_core.u_stream.w_sel : std_logic_vector>>;
    alias d_wcnt    is <<signal .hdc_lockstep.u_dut.u_core.u_stream.w_count : integer>>;
    alias d_pv1     is <<signal .hdc_lockstep.u_dut.u_core.u_spm.prev0 : std_logic_vector>>;
    alias d_pv2     is <<signal .hdc_lockstep.u_dut.u_core.u_spm.prev1 : std_logic_vector>>;
    alias d_pvd     is <<signal .hdc_lockstep.u_dut.u_core.u_spm.prev_strm : std_logic_vector>>;
    alias d_rd1     is <<signal .hdc_lockstep.u_dut.u_core.u_spm.prev0_nxt : std_logic_vector>>;
    alias d_rd2     is <<signal .hdc_lockstep.u_dut.u_core.u_spm.prev1_nxt : std_logic_vector>>;
    alias d_rdd     is <<signal .hdc_lockstep.u_dut.u_core.u_spm.prev_strm_nxt : std_logic_vector>>;
    alias d_ramra   is <<signal .hdc_lockstep.u_dut.u_core.u_spm.ram_raddr : std_logic_vector>>;
    alias d_rdreg0  is <<signal .hdc_lockstep.u_dut.u_core.rdata0 : std_logic_vector>>;
    alias d_rdreg1  is <<signal .hdc_lockstep.u_dut.u_core.rdata1 : std_logic_vector>>;
    procedure eq(constant what : in string; constant ok : in boolean) is
    begin
      check("state: " & what, ok, mismatch_state);
    end procedure;
  begin
    if rising_edge(clk_i) then
      -- registers the core reads
      eq("HVSIZE", r_hvsize = d_hvsize);   eq("RS1", r_rs1 = d_rs1);   eq("RS2", r_rs2 = d_rs2);
      eq("RD", r_rd = d_rd);               eq("INSTR pulse", r_instr = d_instr);
      eq("INSTR held", r_irep = d_irep);   eq("HVCLASS", r_hvclass = d_hvclass);
      eq("RSIZE", r_rsize = d_rsize);      eq("WSIZE", r_wsize = d_wsize);
      eq("INTERRUPT", r_intr = d_intr);
      -- issue
      eq("state", r_state = d_state);      eq("busy_lat", r_busyl = d_busyl);
      eq("opcode", r_opcode(7 downto 0) = d_opcode);
      eq("bundle_en", r_en_bun = d_en_bun); eq("bind_en", r_en_bin = d_en_bin);
      eq("sim_en", r_en_sim = d_en_sim);    eq("clip_en", r_en_cli = d_en_cli);
      eq("perm_en", r_en_per = d_en_per);   eq("search_en", r_en_sea = d_en_sea);
      eq("RS1 bank", r_b_rs1 = d_b_rs1);    eq("RS2 bank", r_b_rs2 = d_b_rs2);
      eq("RD bank", r_b_rd = d_b_rd);       eq("exception code", r_exc = d_exc);
      -- sequencer
      eq("RS1 bank latched", r_sc1 = d_sc1); eq("RS2 bank latched", r_sc2 = d_sc2);
      eq("RD bank latched", r_scd = d_scd);
      eq("RS1 pointer", r_p1 = d_p1);       eq("RS2 pointer", r_p2 = d_p2);
      eq("RD pointer", r_pd = d_pd);
      eq("HVSIZE_READ", r_hr = d_hr);       eq("HVSIZE_READ_lat", r_hrl = d_hrl);
      eq("HVSIZE_WRITE", r_hw = d_hw);      eq("AMSIZE_READ", r_am = d_am);
      eq("AMSIZE_READ_lat", r_aml = d_aml); eq("SEARCH head pointer", r_head = d_head);
      eq("class index", r_cidx = d_cidx);   eq("recover state", r_rec = d_rec);
      eq("saved write data", r_saved = d_saved);
      eq("grant delay", r_gntl = d_gnt(d_gnt'low));
      eq("bundle read strobe", r_s1bun = d_s1bun); eq("bind read strobe", r_s1bin = d_s1bin);
      eq("sim read strobe", r_s1sim = d_s1sim);    eq("search read strobe", r_s1as = d_s1sim);
      eq("clip read strobe", r_s1cli = d_s1cli);   eq("perm read strobe", r_s1per = d_s1per);
      eq("perm stage 2", r_s2per = d_s2per);       eq("halt latch", r_haltl = d_haltl);
      -- functional units
      eq("bundle counters", r_cnt = d_cnt);        eq("bundle phase", r_phase = d_phase);
      for i in 0 to SIMD-1 loop
        eq("bundle offset " & integer'image(i), r_offs(i) = d_offs(i));
      end loop;
      eq("bundle result", r_bunres = d_bunres);    eq("bind result", r_binres = d_binres);
      eq("clip step counter", r_clicnt = d_clicnt); eq("clip output", r_cliout = d_cliout);
      eq("sim lane sums", r_lanes = d_lanes);      eq("sim lane totals", r_ltot = d_ltot);
      eq("sim distance", r_dist = d_dist);
      eq("search best distance", r_bestd = d_bestd); eq("search best index", r_besti = d_besti);
      eq("bundle write strobe", r_wbbun = d_wbbun); eq("bind write strobe", r_wbbin = d_wbbin);
      eq("clip write strobe", r_wbcli = d_wbcli);   eq("sim write strobe", r_wbsim = d_wbsim);
      eq("search write strobe", r_wbsea = d_wbsea); eq("search class step", r_step = d_step);
      -- stream engines
      eq("MEMSTR active", r_rding = d_rding);       eq("MEMLD active", r_wring = d_wring);
      eq("MEMSTR address", r_raddr = d_raddr);      eq("MEMSTR size", r_rsz = d_rsz);
      eq("MEMSTR bank", r_rsel = d_rsel);           eq("MEMSTR count", r_rcnt = d_rcnt);
      eq("MEMSTR data valid", r_dval = d_dval);
      eq("MEMLD address", r_waddr2 = d_waddr2);     eq("MEMLD size", r_wsz = d_wsz);
      eq("MEMLD bank", r_wsel = d_wsel);            eq("MEMLD count", r_wcnt = d_wcnt);
      -- scratchpad read side: who reads each bank (now and in the previous cycle), the read
      -- address of every lane RAM and the core read data register
      eq("bank read by port 0", r_rd1 = d_rd1);     eq("bank read by port 1", r_rd2 = d_rd2);
      eq("bank read by stream", r_rdd = d_rdd);
      eq("bank read by port 0, previous", r_pv1 = d_pv1);
      eq("bank read by port 1, previous", r_pv2 = d_pv2);
      eq("bank read by stream, previous", r_pvd = d_pvd);
      for l in 0 to LANES-1 loop
        eq("RAM read address of lane " & integer'image(l),
           r_ramra(l) = d_ramra((l/SIMD+1)*RAM_AW-1 downto (l/SIMD)*RAM_AW));
      end loop;
      eq("read data register 0", r_rdreg(0) = d_rdreg0);
      eq("read data register 1", r_rdreg(1) = d_rdreg1);
    end if;
  end process;

  -- Coverage, core clock domain (see COV_* above).
  coverage_core : process (clk_i, rst_ni)
    alias v_state  is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.u_pipeline_ctrl.state_HDC_r : std_logic_vector>>;
    alias v_next   is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.nextstate_HDC : std_logic_vector>>;
    alias v_opcode is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.u_exec.AXI_HDC_INSTR_replicate_lat_r : std_logic_vector>>;
    alias v_instr  is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.AXI_HDC_INSTR : std_logic_vector>>;
    alias v_halt   is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.halt_hdc : std_logic>>;
    alias v_ase1   is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.as_en_reg : std_logic>>;
    alias v_ase2   is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.as_en_reg_2 : std_logic>>;
    alias v_as13   is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.as_stage_1_en_reg_3 : std_logic>>;
    alias v_rec    is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.recover_state_wires : std_logic>>;
    alias v_hlat   is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.halt_hdc_lat : std_logic>>;
    alias v_aml3   is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.AMSIZE_READ_lat_reg_3 : std_logic_vector>>;
    alias v_hamr   is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.hamming_distance_wire_reg : std_logic_vector>>;
    alias v_bestd  is <<signal .hdc_lockstep.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.u_search_unit.temp_best_class_sim_r : integer>>;
    alias v_we     is <<signal .hdc_lockstep.u_ref.hdc_inst.hdc_sci_we : std_logic_vector>>;
    alias v_req    is <<signal .hdc_lockstep.u_ref.hdc_inst.hdc_sci_req : std_logic_vector>>;
    alias v_rding  is <<signal .hdc_lockstep.u_ref.hdc_inst.SPM_Interfance_inst.DMA_reading : std_logic>>;
    alias v_wring  is <<signal .hdc_lockstep.u_ref.hdc_inst.SPM_Interfance_inst.DMA_writing : std_logic>>;
    alias v_rsel   is <<signal .hdc_lockstep.u_ref.hdc_inst.SPM_Interfance_inst.DMA_SPM_sel_r_int : std_logic_vector>>;
    alias v_wsel   is <<signal .hdc_lockstep.u_ref.hdc_inst.SPM_Interfance_inst.DMA_SPM_sel_w_int : std_logic_vector>>;
    alias v_wcnt   is <<signal .hdc_lockstep.u_ref.hdc_inst.SPM_Interfance_inst.DMA_w_counter : integer>>;
    alias v_wsz    is <<signal .hdc_lockstep.u_ref.hdc_inst.SPM_Interfance_inst.DMA_size_w_int : std_logic_vector>>;
    variable prev_state : std_logic_vector(1 downto 0) := "00";
    variable compares   : natural := 0;
    variable busy_seen  : std_logic := '0';
    variable ones       : natural;
    variable op         : integer;
    procedure bump(k : natural) is
    begin
      cov_core(k) <= cov_core(k) + 1;
    end procedure;
  begin
    if rst_ni'event and rst_ni = '0' and busy_seen = '1' then
      bump(19);                                         -- reset in the middle of an instruction
    end if;
    if rising_edge(clk_i) and rst_ni = '1' then
      busy_seen := r_busy;
      -- opcode class of the latched opcode: k for a one-bit opcode k (0-5), 6 for multi-bit
      ones := 0;
      op := -1;
      for k in 0 to 7 loop
        if v_opcode(k) = '1' then
          ones := ones + 1;
          op := k;
        end if;
      end loop;
      if ones > 1 then
        op := 6;                                        -- multi-bit
      elsif op > 5 then
        op := -1;                                       -- MEMLD, MEMSTR: not counted here
      end if;
      if prev_state = "00" and v_state = "10" then
        compares := 0;
        if op >= 0 and op <= 6 then
          bump(op);
        end if;
      end if;
      if prev_state = "10" and v_state = "00" then
        if op >= 0 and op <= 6 then
          bump(7 + op);
        end if;
        if op = HVSEARCH_POS and compares >= 2 then
          bump(14);
        end if;
      end if;
      prev_state := v_state;
      -- a SEARCH class compare of the v1 search unit, and ties
      if v_hlat = '0' and v_ase2 = '1' and (v_as13 = '1' or v_rec = '1') and unsigned(v_aml3) = 0 then
        compares := compares + 1;
        if v_bestd = to_integer(unsigned(v_hamr)) then
          bump(15);
        end if;
      end if;
      -- halt/recover during SEARCH, and the two compare conditions that only recover or the
      -- second enable register decide
      if v_hlat = '0' and v_ase2 = '1' and v_rec = '1' then
        bump(28);
        if v_as13 = '0' and unsigned(v_aml3) = 0 and v_bestd > to_integer(unsigned(v_hamr)) then
          bump(29);
        end if;
      end if;
      if v_hlat = '0' and v_ase1 /= v_ase2 and (v_as13 = '1' or v_rec = '1') and
         unsigned(v_aml3) = 0 and v_bestd > to_integer(unsigned(v_hamr)) then
        bump(30);
      end if;
      -- opcode pulse refused by the checks
      if v_state = "00" and unsigned(v_instr) /= 0 and v_next = "00" then
        bump(16);
      end if;
      -- MEMLD beat with TLAST before the declared size
      if s_axis_tvalid = '1' and r_s_tready = '1' and s_axis_tlast = '1' and
         v_wcnt + 4*SIMD < to_integer(unsigned(v_wsz)) then
        bump(17);
      end if;
      -- core and stream engine on the same bank
      if (v_we and v_wsel) /= (v_we'range => '0') and v_wring = '1' then
        bump(18);
      elsif (v_req and v_rsel) /= (v_req'range => '0') and v_rding = '1' then
        bump(18);
      end if;
      if v_halt = '1' then
        bump(25);
      end if;
      if unsigned(v_instr) /= 0 and v_instr(6) = '1' then
        bump(26);
      end if;
      if unsigned(v_instr) /= 0 and v_instr(7) = '1' then
        bump(27);
      end if;
    end if;
  end process;

  -- Coverage, AXI clock domain.
  coverage_axi : process (s00_axi_aclk)
  begin
    if rising_edge(s00_axi_aclk) and s00_axi_aresetn = '1' then
      if r_bvalid = '1' and s00_axi_bready = '0' then
        cov_axi(20) <= cov_axi(20) + 1;
      end if;
      if r_rvalid = '1' and s00_axi_rready = '0' then
        cov_axi(21) <= cov_axi(21) + 1;
      end if;
      if s00_axi_awvalid /= s00_axi_wvalid then
        cov_axi(22) <= cov_axi(22) + 1;
      end if;
      if s00_axi_wvalid = '1' and s00_axi_wstrb /= (s00_axi_wstrb'range => '1') then
        cov_axi(23) <= cov_axi(23) + 1;
      end if;
      if s00_axi_arvalid = '1' and r_arready = '1' and r_rvalid = '1' then
        cov_axi(24) <= cov_axi(24) + 1;
      end if;
    end if;
  end process;

end architecture;
