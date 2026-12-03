-- SPDX-License-Identifier: Apache-2.0
-- Copyright (c) 2025-2026 Rocco Martino
--
-- AXI4-Lite slave and register file of the accelerator (32 registers of 32 bits, offsets
-- 0x00-0x7C).
--
-- Register map of v1 (unchanged in P3; P4 generates it from rtl/regmap.yaml):
--   0x00 HVSIZE   0x04 HVTYPE (unused)   0x08 RS1   0x0C RS2   0x10 RD
--   0x14 INSTR    writing it issues the opcode: instr_o is high for one cycle and instr_rep_o
--                 keeps the value until the next write; reading it returns that pulse
--   0x18 HVCLASS  0x1C HDC_REQ (unused)  0x20 RSIZE  0x24 WSIZE  0x28 INTERRUPT
--   0x2C SIMD (read only)   0x30 SPM_NUM (read only)
--   0x34-0x48 performance counters (read only): bundle, bind, sim, clip, perm, search
--   0x4C-0x78 scratch registers   0x7C TEST (scratch)
--
-- Port of hdl/Controllers/axi_regs.vhd with the same behaviour cycle by cycle, including the
-- defects that P4 fixes: ARREADY does not wait for RVALID to be taken (audit A.8), the
-- responses are always OKAY. Removed because it drove nothing: the "test register written"
-- detector. The synchronous reset clears every register.

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

entity hdc_axil_regs is
  generic (
    SIMD               : natural;
    SPM_NUM            : natural;
    C_S_AXI_DATA_WIDTH : integer := 32;
    C_S_AXI_ADDR_WIDTH : integer := 7
  );
  port (
    -- AXI4-Lite slave
    s_axi_aclk_i    : in  std_logic;
    s_axi_aresetn_i : in  std_logic;
    s_axi_awaddr_i  : in  std_logic_vector(C_S_AXI_ADDR_WIDTH-1 downto 0);
    s_axi_awvalid_i : in  std_logic;
    s_axi_awready_o : out std_logic;
    s_axi_wdata_i   : in  std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
    s_axi_wstrb_i   : in  std_logic_vector((C_S_AXI_DATA_WIDTH/8)-1 downto 0);
    s_axi_wvalid_i  : in  std_logic;
    s_axi_wready_o  : out std_logic;
    s_axi_bresp_o   : out std_logic_vector(1 downto 0);
    s_axi_bvalid_o  : out std_logic;
    s_axi_bready_i  : in  std_logic;
    s_axi_araddr_i  : in  std_logic_vector(C_S_AXI_ADDR_WIDTH-1 downto 0);
    s_axi_arvalid_i : in  std_logic;
    s_axi_arready_o : out std_logic;
    s_axi_rdata_o   : out std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
    s_axi_rresp_o   : out std_logic_vector(1 downto 0);
    s_axi_rvalid_o  : out std_logic;
    s_axi_rready_i  : in  std_logic;
    -- registers to the core (in P3 the core still reads them while it runs, as v1)
    hvsize_o        : out std_logic_vector(31 downto 0);
    rs1_o           : out std_logic_vector(31 downto 0);
    rs2_o           : out std_logic_vector(31 downto 0);
    rd_o            : out std_logic_vector(31 downto 0);
    instr_o         : out std_logic_vector(7 downto 0);     -- one-cycle pulse of the opcode
    instr_rep_o     : out std_logic_vector(7 downto 0);     -- opcode, held until the next write
    hvclass_o       : out std_logic_vector(31 downto 0);
    rsize_o         : out std_logic_vector(31 downto 0);
    wsize_o         : out std_logic_vector(31 downto 0);
    interrupt_o     : out std_logic_vector(31 downto 0);
    -- performance counters from the core
    perf_bundle_i   : in  std_logic_vector(31 downto 0);
    perf_bind_i     : in  std_logic_vector(31 downto 0);
    perf_sim_i      : in  std_logic_vector(31 downto 0);
    perf_clip_i     : in  std_logic_vector(31 downto 0);
    perf_perm_i     : in  std_logic_vector(31 downto 0);
    perf_search_i   : in  std_logic_vector(31 downto 0)
  );
end entity;

architecture rtl of hdc_axil_regs is

  constant ADDR_LSB          : integer := (C_S_AXI_DATA_WIDTH/32) + 1;
  constant OPT_MEM_ADDR_BITS : integer := 4;

  subtype word_t is std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
  type regs_t is array (0 to 31) of word_t;

  signal axi_awaddr  : std_logic_vector(C_S_AXI_ADDR_WIDTH-1 downto 0);
  signal axi_awready : std_logic;
  signal axi_wready  : std_logic;
  signal axi_bresp   : std_logic_vector(1 downto 0);
  signal axi_bvalid  : std_logic;
  signal axi_araddr  : std_logic_vector(C_S_AXI_ADDR_WIDTH-1 downto 0);
  signal axi_arready : std_logic;
  signal axi_rdata   : word_t;
  signal axi_rresp   : std_logic_vector(1 downto 0);
  signal axi_rvalid  : std_logic;
  signal aw_en       : std_logic;
  signal reg_wren    : std_logic;
  signal reg_rden    : std_logic;
  signal reg_out     : word_t;

  -- Writable registers, indexed by offset/4. Entries 11-18 (SIMD, SPM_NUM, performance
  -- counters) are not stored here, and entry 5 (INSTR) is the pulse register below.
  signal regs        : regs_t;
  signal instr_pulse : word_t;                                -- v1 r_AXI_HDC_INSTR
  signal instr_rep   : word_t;                                -- v1 r_AXI_HDC_INSTR_replicate
  type perf_t is array (13 to 18) of word_t;
  signal perf        : perf_t;                                -- performance counters 0x34-0x48

  function is_writable(i : natural) return boolean is
  begin
    return (i <= 10 and i /= 5) or i >= 19;
  end function;

begin

  s_axi_awready_o <= axi_awready;
  s_axi_wready_o  <= axi_wready;
  s_axi_bresp_o   <= axi_bresp;
  s_axi_bvalid_o  <= axi_bvalid;
  s_axi_arready_o <= axi_arready;
  s_axi_rdata_o   <= axi_rdata;
  s_axi_rresp_o   <= axi_rresp;
  s_axi_rvalid_o  <= axi_rvalid;

  -- Write address: accepted together with the data, one transaction at a time.
  aw_channel : process (s_axi_aclk_i)
  begin
    if rising_edge(s_axi_aclk_i) then
      if s_axi_aresetn_i = '0' then
        axi_awready <= '0';
        aw_en       <= '1';
        axi_awaddr  <= (others => '0');
      else
        if axi_awready = '0' and s_axi_awvalid_i = '1' and s_axi_wvalid_i = '1' and aw_en = '1' then
          axi_awready <= '1';
          aw_en       <= '0';
          axi_awaddr  <= s_axi_awaddr_i;
        elsif s_axi_bready_i = '1' and axi_bvalid = '1' then
          axi_awready <= '0';
          aw_en       <= '1';
        else
          axi_awready <= '0';
        end if;
      end if;
    end if;
  end process;

  w_channel : process (s_axi_aclk_i)
  begin
    if rising_edge(s_axi_aclk_i) then
      if s_axi_aresetn_i = '0' then
        axi_wready <= '0';
      else
        if axi_wready = '0' and s_axi_wvalid_i = '1' and s_axi_awvalid_i = '1' and aw_en = '1' then
          axi_wready <= '1';
        else
          axi_wready <= '0';
        end if;
      end if;
    end if;
  end process;

  reg_wren <= axi_wready and s_axi_wvalid_i and axi_awready and s_axi_awvalid_i;

  -- Register writes (byte strobes honoured). The INSTR pulse register is cleared in every
  -- cycle, also during reset; its copy keeps the opcode.
  write_regs : process (s_axi_aclk_i)
    variable idx : integer;
  begin
    if rising_edge(s_axi_aclk_i) then
      instr_pulse <= (others => '0');
      if s_axi_aresetn_i = '0' then
        for i in 0 to 31 loop
          if is_writable(i) then
            regs(i) <= (others => '0');
          end if;
        end loop;
        instr_rep <= (others => '0');
      elsif reg_wren = '1' then
        idx := to_integer(unsigned(axi_awaddr(ADDR_LSB + OPT_MEM_ADDR_BITS downto ADDR_LSB)));
        for b in 0 to C_S_AXI_DATA_WIDTH/8 - 1 loop
          if s_axi_wstrb_i(b) = '1' then
            if idx = 5 then
              instr_pulse(8*b+7 downto 8*b) <= s_axi_wdata_i(8*b+7 downto 8*b);
              instr_rep(8*b+7 downto 8*b)   <= s_axi_wdata_i(8*b+7 downto 8*b);
            elsif is_writable(idx) then
              regs(idx)(8*b+7 downto 8*b) <= s_axi_wdata_i(8*b+7 downto 8*b);
            end if;
          end if;
        end loop;
      end if;
    end if;
  end process;

  -- Write response.
  b_channel : process (s_axi_aclk_i)
  begin
    if rising_edge(s_axi_aclk_i) then
      if s_axi_aresetn_i = '0' then
        axi_bvalid <= '0';
        axi_bresp  <= "00";
      else
        if axi_awready = '1' and s_axi_awvalid_i = '1' and axi_wready = '1' and s_axi_wvalid_i = '1'
           and axi_bvalid = '0' then
          axi_bvalid <= '1';
          axi_bresp  <= "00";
        elsif s_axi_bready_i = '1' and axi_bvalid = '1' then
          axi_bvalid <= '0';
        end if;
      end if;
    end if;
  end process;

  -- Read address (ARREADY does not look at RVALID: audit A.8, kept in P3).
  ar_channel : process (s_axi_aclk_i)
  begin
    if rising_edge(s_axi_aclk_i) then
      if s_axi_aresetn_i = '0' then
        axi_arready <= '0';
        axi_araddr  <= (others => '1');
      else
        if axi_arready = '0' and s_axi_arvalid_i = '1' then
          axi_arready <= '1';
          axi_araddr  <= s_axi_araddr_i;
        else
          axi_arready <= '0';
        end if;
      end if;
    end if;
  end process;

  r_channel : process (s_axi_aclk_i)
  begin
    if rising_edge(s_axi_aclk_i) then
      if s_axi_aresetn_i = '0' then
        axi_rvalid <= '0';
        axi_rresp  <= "00";
      else
        if axi_arready = '1' and s_axi_arvalid_i = '1' and axi_rvalid = '0' then
          axi_rvalid <= '1';
          axi_rresp  <= "00";
        elsif axi_rvalid = '1' and s_axi_rready_i = '1' then
          axi_rvalid <= '0';
        end if;
      end if;
    end if;
  end process;

  -- Read multiplexer.
  read_mux : process (all)
    variable idx : integer;
  begin
    idx := to_integer(unsigned(axi_araddr(ADDR_LSB + OPT_MEM_ADDR_BITS downto ADDR_LSB)));
    case idx is
      when 5      => reg_out <= instr_pulse;
      when 11     => reg_out <= std_logic_vector(to_unsigned(SIMD, C_S_AXI_DATA_WIDTH));
      when 12     => reg_out <= std_logic_vector(to_unsigned(SPM_NUM, C_S_AXI_DATA_WIDTH));
      when 13 to 18 => reg_out <= perf(idx);
      when others => reg_out <= regs(idx);
    end case;
  end process;

  reg_rden <= axi_arready and s_axi_arvalid_i and (not axi_rvalid);

  r_data : process (s_axi_aclk_i)
  begin
    if rising_edge(s_axi_aclk_i) then
      if s_axi_aresetn_i = '0' then
        axi_rdata <= (others => '0');
      elsif reg_rden = '1' then
        axi_rdata <= reg_out;
      end if;
    end if;
  end process;

  -- Performance counters: copied into the register file every cycle.
  perf_copy : process (s_axi_aclk_i)
  begin
    if rising_edge(s_axi_aclk_i) then
      if s_axi_aresetn_i = '0' then
        for i in 13 to 18 loop
          perf(i) <= (others => '0');
        end loop;
      else
        perf(13) <= perf_bundle_i;
        perf(14) <= perf_bind_i;
        perf(15) <= perf_sim_i;
        perf(16) <= perf_clip_i;
        perf(17) <= perf_perm_i;
        perf(18) <= perf_search_i;
      end if;
    end if;
  end process;

  hvsize_o    <= regs(0);
  rs1_o       <= regs(2);
  rs2_o       <= regs(3);
  rd_o        <= regs(4);
  instr_o     <= instr_pulse(7 downto 0);
  instr_rep_o <= instr_rep(7 downto 0);
  hvclass_o   <= regs(6);
  rsize_o     <= regs(8);
  wsize_o     <= regs(9);
  interrupt_o <= regs(10);

end architecture;
