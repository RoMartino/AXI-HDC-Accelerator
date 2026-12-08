-- SPDX-License-Identifier: Apache-2.0
-- Copyright (c) 2025-2026 Rocco Martino
--
-- The scratchpad: SPM_NUM banks (hdc_spm_bank) and their port arbitration.
--
-- Each bank has one read port and one write port. The core has two read ports (port 0 for
-- RS1, port 1 for RS2) and one write port; the stream engines (hdc_stream_if) have one read
-- and one write port. The core has priority, but since P4.2.5 a transfer is an instruction and
-- never overlaps a compute instruction, so the two never meet (v1 dropped a stream beat that
-- met the core, audit A.4).
--
-- Read data reach the core two cycles after the address: one cycle in the RAM, one in the
-- read data register of this entity (zero when no bank was read for that port). For the
-- stream the RAM output is passed on directly.
--
-- Port of hdl/HDC_Scratchpad_Memory_Interface.vhd (lines 211-227, 378-480): same behaviour
-- cycle by cycle. Removed because they never had an effect: the local "halt" of v1 (its
-- condition, no write grant while some write enable is set, can never hold, since the grant
-- is the OR of the write enables) and the address offsets of the commented-out lane rotation
-- network (always zero).

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use ieee.math_real.all;

entity hdc_spm is
  generic (
    SPM_NUM    : positive;   -- banks
    SIMD       : positive;   -- lanes per row
    ADDR_WIDTH : positive    -- bytes per bank = 2**ADDR_WIDTH
  );
  port (
    clk_i         : in  std_logic;
    rst_ni        : in  std_logic;
    -- core side
    req_i         : in  std_logic_vector(SPM_NUM-1 downto 0);     -- read request per bank
    to_sc_i       : in  std_logic_vector(2*SPM_NUM-1 downto 0);   -- bank i on read port 0 (bit 2i) or 1 (bit 2i+1)
    raddr0_i      : in  std_logic_vector(ADDR_WIDTH-1 downto 0);  -- byte addresses inside a bank
    raddr1_i      : in  std_logic_vector(ADDR_WIDTH-1 downto 0);
    we_i          : in  std_logic_vector(SPM_NUM-1 downto 0);     -- write request per bank
    we_word_i     : in  std_logic_vector(SIMD-1 downto 0);        -- lane write mask
    waddr_i       : in  std_logic_vector(ADDR_WIDTH-1 downto 0);
    wdata_i       : in  std_logic_vector(32*SIMD-1 downto 0);
    rdata0_o      : out std_logic_vector(32*SIMD-1 downto 0);     -- read data register, port 0
    rdata1_o      : out std_logic_vector(32*SIMD-1 downto 0);     -- read data register, port 1
    rd_gnt_o      : out std_logic;                                -- some read request this cycle
    rdata0_read_o : out std_logic;                                -- rdata0_o holds a row read (simulation)
    rdata1_read_o : out std_logic;                                -- rdata1_o holds a row read (simulation)
    wr_gnt_o      : out std_logic;                                -- some write request this cycle
    -- stream side
    strm_rsel_i   : in  std_logic_vector(SPM_NUM-1 downto 0);     -- bank of the running MEMSTR
    strm_ren_i    : in  std_logic;                                -- MEMSTR reading this cycle
    strm_raddr_i  : in  std_logic_vector(ADDR_WIDTH-1 downto 0);
    strm_rhit_o   : out std_logic;                                -- the stream read of the previous cycle took place
    strm_rdata_o  : out std_logic_vector(32*SIMD-1 downto 0);     -- its data (RAM output)
    strm_wsel_i   : in  std_logic_vector(SPM_NUM-1 downto 0);     -- bank of the running MEMLD
    strm_wen_i    : in  std_logic;                                -- MEMLD writes a beat this cycle
    strm_waddr_i  : in  std_logic_vector(ADDR_WIDTH-1 downto 0);
    strm_wdata_i  : in  std_logic_vector(32*SIMD-1 downto 0)      -- registered by hdc_stream_if
  );
end entity;

architecture rtl of hdc_spm is

  constant ROW      : natural := 32*SIMD;
  constant SIMD_LOG : natural := integer(ceil(log2(real(SIMD))));
  constant ROW_AW   : natural := ADDR_WIDTH - SIMD_LOG - 2;   -- row address bits of a lane RAM
  constant ROW_LSB  : natural := SIMD_LOG + 2;                -- lowest row bit of a byte address

  -- RAM ports of all banks, flattened (bank b: lanes b*SIMD .. b*SIMD+SIMD-1). The write
  -- ports are also the probes of the lockstep harness (sim/lockstep/hdc_lockstep.vhd).
  signal ram_we    : std_logic_vector(SPM_NUM*SIMD-1 downto 0);
  signal ram_waddr : std_logic_vector(SPM_NUM*ROW_AW-1 downto 0);
  signal ram_wdata : std_logic_vector(SPM_NUM*ROW-1 downto 0);
  signal ram_raddr : std_logic_vector(SPM_NUM*ROW_AW-1 downto 0);
  signal ram_rdata : std_logic_vector(SPM_NUM*ROW-1 downto 0);

  -- who read each bank in the previous cycle (core port 0, core port 1, stream)
  signal prev0, prev1, prev_strm             : std_logic_vector(SPM_NUM-1 downto 0);
  signal prev0_nxt, prev1_nxt, prev_strm_nxt : std_logic_vector(SPM_NUM-1 downto 0);
  signal rdata0_nxt, rdata1_nxt              : std_logic_vector(ROW-1 downto 0);

  -- Each previous-reader bit selects one bank for every bit of a row (32*SIMD loads), next to
  -- RAMs spread over the die: synthesis replicates the registers, at most 32 loads per copy,
  -- so that each copy can sit near its lanes (P10: one copy with 128 loads had an 8.6 ns net
  -- to the read data register in a 100 MHz build at SIMD 8). A synthesis attribute only.
  attribute max_fanout : integer;
  attribute max_fanout of prev0, prev1, prev_strm : signal is 32;

begin

  gen_banks : for b in 0 to SPM_NUM-1 generate
    u_bank : entity work.hdc_spm_bank
      generic map (SIMD => SIMD, ROW_AW => ROW_AW)
      port map (
        clk_i   => clk_i,
        we_i    => ram_we((b+1)*SIMD-1 downto b*SIMD),
        waddr_i => ram_waddr((b+1)*ROW_AW-1 downto b*ROW_AW),
        wdata_i => ram_wdata((b+1)*ROW-1 downto b*ROW),
        raddr_i => ram_raddr((b+1)*ROW_AW-1 downto b*ROW_AW),
        rdata_o => ram_rdata((b+1)*ROW-1 downto b*ROW));
  end generate;

  rd_gnt_o <= or req_i;
  wr_gnt_o <= or we_i;

  -- Port arbitration (v1 SPM_Interface:386-476). Banks are visited in order and the last
  -- assignment wins, as in v1.
  arbitration : process (all)
    variable v_raddr  : std_logic_vector(SPM_NUM*ROW_AW-1 downto 0);
    variable v_waddr  : std_logic_vector(SPM_NUM*ROW_AW-1 downto 0);
    variable v_wdata  : std_logic_vector(SPM_NUM*ROW-1 downto 0);
    variable v_we     : std_logic_vector(SPM_NUM*SIMD-1 downto 0);
    variable v_p0, v_p1, v_ps : std_logic_vector(SPM_NUM-1 downto 0);
    variable v_rd0, v_rd1, v_srd : std_logic_vector(ROW-1 downto 0);
    variable v_hit : std_logic;
  begin
    v_raddr := (others => '0');
    v_waddr := (others => '0');
    v_wdata := (others => '0');
    v_we    := (others => '0');
    v_p0    := (others => '0');
    v_p1    := (others => '0');
    v_ps    := (others => '0');
    v_rd0   := (others => '0');
    v_rd1   := (others => '0');
    v_srd   := (others => '0');
    v_hit   := '0';

    for i in 0 to SPM_NUM-1 loop
      -- read address: core first, then the stream
      if req_i(i) = '1' then
        if to_sc_i(2*i) = '1' then
          v_p0(i) := '1';
          v_raddr((i+1)*ROW_AW-1 downto i*ROW_AW) := raddr0_i(ADDR_WIDTH-1 downto ROW_LSB);
        elsif to_sc_i(2*i+1) = '1' then
          v_p1(i) := '1';
          v_raddr((i+1)*ROW_AW-1 downto i*ROW_AW) := raddr1_i(ADDR_WIDTH-1 downto ROW_LSB);
        end if;
      elsif strm_rsel_i(i) = '1' and strm_ren_i = '1' then
        v_ps(i) := '1';
        v_raddr((i+1)*ROW_AW-1 downto i*ROW_AW) := strm_raddr_i(ADDR_WIDTH-1 downto ROW_LSB);
      end if;

      -- read data: to whoever read the bank in the previous cycle
      if prev0(i) = '1' then
        v_rd0 := ram_rdata((i+1)*ROW-1 downto i*ROW);
      elsif prev1(i) = '1' then
        v_rd1 := ram_rdata((i+1)*ROW-1 downto i*ROW);
      elsif prev_strm(i) = '1' and strm_rsel_i(i) = '1' then
        v_hit := '1';
        v_srd := ram_rdata((i+1)*ROW-1 downto i*ROW);
      end if;

      -- write port: core first, then the stream
      if we_i(i) = '1' then
        v_we((i+1)*SIMD-1 downto i*SIMD) := we_word_i;
        v_waddr((i+1)*ROW_AW-1 downto i*ROW_AW) := waddr_i(ADDR_WIDTH-1 downto ROW_LSB);
        v_wdata((i+1)*ROW-1 downto i*ROW) := wdata_i;
      elsif strm_wsel_i(i) = '1' and strm_wen_i = '1' then
        v_waddr((i+1)*ROW_AW-1 downto i*ROW_AW) := strm_waddr_i(ADDR_WIDTH-1 downto ROW_LSB);
        v_we((i+1)*SIMD-1 downto i*SIMD) := (others => '1');
        v_wdata((i+1)*ROW-1 downto i*ROW) := strm_wdata_i;
      end if;
    end loop;

    ram_raddr     <= v_raddr;
    ram_waddr     <= v_waddr;
    ram_wdata     <= v_wdata;
    ram_we        <= v_we;
    prev0_nxt     <= v_p0;
    prev1_nxt     <= v_p1;
    prev_strm_nxt <= v_ps;
    rdata0_nxt    <= v_rd0;
    rdata1_nxt    <= v_rd1;
    strm_rhit_o   <= v_hit;
    strm_rdata_o  <= v_srd;
  end process;

  -- Previous-reader registers (v1 SPM_Interface:173-227).
  regs : process (clk_i, rst_ni)
  begin
    if rst_ni = '0' then
      prev0     <= (others => '0');
      prev1     <= (others => '0');
      prev_strm <= (others => '0');
    elsif rising_edge(clk_i) then
      prev0     <= prev0_nxt;
      prev1     <= prev1_nxt;
      prev_strm <= prev_strm_nxt;
    end if;
  end process;

  -- The core read data registers: no reset and no enable (P10). Until P10 they sat in the
  -- process above without a reset value, so they kept their value while rst_ni was low and
  -- synthesis made the core reset their clock enable (2 x 32*SIMD flip-flops: the reset
  -- register -> CE, +0.29 ns in the 100 MHz build at SIMD 16). Now they load in every cycle;
  -- while rst_ni is low no bank was read in the previous cycle, so they load zeros. Nothing
  -- reads them then or before the next row read (the functional units take them only with
  -- the read strobe of a row, PERM writes them only with its strobe).
  read_data : process (clk_i)
  begin
    if rising_edge(clk_i) then
      rdata0_o <= rdata0_nxt;
      rdata1_o <= rdata1_nxt;
    end if;
  end process;

  -- Whether each read data register holds a row read from a bank (some previous reader set in
  -- the cycle it loaded), for the assertions of hdc_core; nothing else reads them, so synthesis
  -- removes them.
  read_flags : process (clk_i, rst_ni)
  begin
    if rst_ni = '0' then
      rdata0_read_o <= '0';
      rdata1_read_o <= '0';
    elsif rising_edge(clk_i) then
      rdata0_read_o <= or prev0;
      rdata1_read_o <= or prev1;
    end if;
  end process;

end architecture;
