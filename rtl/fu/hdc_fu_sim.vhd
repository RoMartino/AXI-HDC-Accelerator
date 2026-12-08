-- SPDX-License-Identifier: Apache-2.0
-- Copyright (c) 2025-2026 Rocco Martino
--
-- SIM functional unit: Hamming distance of two hypervectors, accumulated row by row.
--
-- Each lane keeps its own running sum of popcount(rs1 XOR rs2); the result is the sum of the
-- lanes, in word 0 of result_o (the other words are zero). SEARCH uses this unit too: it reads
-- one class after the other, and the sums restart after the last row of each class;
-- hdc_fu_search takes the distance from result_o.
--
-- Every row comes with its tags (from the sequencer, aligned with the row): last_i (the row
-- closes a group: the vector of a SIM, a class of a SEARCH), final_i (the last row of the
-- instruction) and scalar_i (the class index). The tags travel with the row through the three
-- stages, S1 input register, S2 lane sums, S3 total distance (result_o), so at S3 they describe
-- the distance in result_o: the SIM write strobe (valid_o) and everything hdc_fu_search needs
-- come from them, and a stage added here moves the strobes with the data.
--
-- The sums restart after a row tagged last and at the start of every instruction (start_i);
-- a pause between rows keeps them (v1 cleared them on any pause, suspected AS3, P4.2.2).
--
-- Origin: v1 hdl/FUs/similarity_unit.vhd, the SIM/SEARCH operands of Controllers/mappings.vhd
-- and the "Marco P" retiming registers of HDC_HW_Accelerator_v1_0_S00_AXI.vhd:1002-1056. The
-- lane sum is still a linear chain of 32-bit adders (timing work is option C).

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

use work.hdc_pkg.all;

entity hdc_fu_sim is
  generic (
    SIMD         : positive;
    COUNTER_BITS : positive := 4;     -- unused (uniform interface)
    -- width of the lane sums and of the distance (P10): the core passes ADDR_WIDTH + 4, enough
    -- for any vector or class of a bank (at most 8 x 2**ADDR_WIDTH differing bits); the
    -- distance is zero-extended to SIMILARITY_BITS on result_o
    DIST_BITS    : positive := SIMILARITY_BITS
  );
  port (
    clk_i          : in  std_logic;
    rst_ni         : in  std_logic;
    start_i        : in  std_logic;                               -- issue pulse: sums to zero
    en_i           : in  std_logic;                               -- armed (SIM or SEARCH)
    sel_i          : in  std_logic;                               -- operand gate (SIM or SEARCH)
    valid_i        : in  std_logic;                               -- a_i/b_i carry a row
    last_i         : in  std_logic;                               -- the row closes a vector/class
    final_i        : in  std_logic;                               -- the last row of the instruction
    scalar_i       : in  std_logic_vector(31 downto 0);           -- SEARCH class index of the row
    a_i            : in  std_logic_vector(32*SIMD-1 downto 0);    -- rs1 row
    b_i            : in  std_logic_vector(32*SIMD-1 downto 0);    -- rs2 row
    result_o       : out std_logic_vector(32*SIMD-1 downto 0);    -- distance in word 0
    valid_o        : out std_logic;                               -- SIM: write the distance now
    done_o         : out std_logic;
    -- tags of the distance in result_o (stage S3), for hdc_fu_search
    dist_valid_o   : out std_logic;                               -- a row reached the distance
    dist_end_o     : out std_logic;                               -- it closed a group
    dist_final_o   : out std_logic;                               -- it was the last row
    dist_index_o   : out std_logic_vector(31 downto 0)            -- its class index
  );
end entity;

architecture rtl of hdc_fu_sim is

  constant ROW : natural := 32*SIMD;
  constant DW  : natural := DIST_BITS;                             -- <= SIMILARITY_BITS

  signal op0, op1         : std_logic_vector(ROW-1 downto 0);       -- gated operands
  -- S1: input register (v1 "Marco P"; like v1 these registers have no initial value)
  signal op0_r, op1_r     : std_logic_vector(ROW-1 downto 0);
  signal en_r, valid_r    : std_logic;
  signal end_r, final_r   : std_logic;
  signal index_r          : std_logic_vector(31 downto 0);
  -- tags at S2 (lane sums) and S3 (distance)
  signal valid_s2, end_s2, final_s2 : std_logic;
  signal index_s2         : std_logic_vector(31 downto 0);
  signal valid_s3, end_s3, final_s3 : std_logic;
  signal index_s3         : std_logic_vector(31 downto 0);
  -- datapath
  signal lanes            : std_logic_vector(DW*SIMD-1 downto 0) := (others => '0');
  signal lanes_next       : std_logic_vector(DW*SIMD-1 downto 0) := (others => '0');
  signal lanes_total      : std_logic_vector(DW*SIMD-1 downto 0);
  signal distance         : std_logic_vector(DW-1 downto 0) := (others => '0');
  signal distance_r       : std_logic_vector(DW-1 downto 0);
  signal active           : boolean;

  -- Sum of the lane totals: a balanced adder tree (SIMD is a power of two), pairs of lanes
  -- first, DW bits wide (no sum reaches 2**DW, see check_widths).
  type lane_sums_t is array (0 to SIMD-1) of unsigned(DW-1 downto 0);
  function lane_sum(x : std_logic_vector) return std_logic_vector is
    variable v : lane_sums_t;
  begin
    for i in 0 to SIMD-1 loop
      v(i) := unsigned(x(DW*(i+1)-1 downto DW*i));
    end loop;
    -- level l adds the SIMD / 2**l partial sums in pairs (constant loop bounds for synthesis)
    for l in 1 to log2(SIMD) loop
      for i in 0 to SIMD/2 - 1 loop
        if i < SIMD / 2**l then
          v(i) := v(2*i) + v(2*i+1);
        end if;
      end loop;
    end loop;
    return std_logic_vector(v(0));
  end function;

begin

  -- Operand gating: idle units see zeros.
  op0 <= a_i when sel_i = '1' else (others => '0');
  op1 <= b_i when sel_i = '1' else (others => '0');

  -- S1 input register and the tag pipeline.
  retime : process (clk_i, rst_ni)
  begin
    if rst_ni = '0' then
      op0_r    <= (others => '0');
      op1_r    <= (others => '0');
      en_r     <= '0';
      valid_r  <= '0';
      end_r    <= '0';
      final_r  <= '0';
      index_r  <= (others => '0');
      valid_s2 <= '0';
      end_s2   <= '0';
      final_s2 <= '0';
      index_s2 <= (others => '0');
      valid_s3 <= '0';
      end_s3   <= '0';
      final_s3 <= '0';
      index_s3 <= (others => '0');
    elsif rising_edge(clk_i) then
      op0_r    <= op0;
      op1_r    <= op1;
      en_r     <= en_i;
      valid_r  <= valid_i;
      end_r    <= last_i;
      final_r  <= final_i;
      index_r  <= scalar_i;
      valid_s2 <= valid_r;
      end_s2   <= end_r;
      final_s2 <= final_r;
      index_s2 <= index_r;
      valid_s3 <= valid_s2;
      end_s3   <= end_s2;
      final_s3 <= final_s2;
      index_s3 <= index_s2;
    end if;
  end process;

  active <= (en_r = '1') and (valid_r = '1');

  accumulate : process (all)
    variable x   : std_logic_vector(31 downto 0);
    variable pop : unsigned(DW-1 downto 0);
    variable tmp : std_logic_vector(DW*SIMD-1 downto 0);
  begin
    for i in 0 to SIMD-1 loop
      x   := op0_r(32*i+31 downto 32*i) xor op1_r(32*i+31 downto 32*i);
      pop := to_unsigned(popcount(x), DW);
      tmp(DW*(i+1)-1 downto DW*i) := std_logic_vector(unsigned(lanes(DW*(i+1)-1 downto DW*i)) + pop);
    end loop;
    lanes_next <= tmp;
    distance   <= lane_sum(lanes_total);
  end process;

  -- S2: the lane sums of the group so far (lanes_total includes the row of S1); after the last
  -- row of a group the running sums restart from zero.
  sums : process (clk_i, rst_ni)
  begin
    if rst_ni = '0' then
      distance_r  <= (others => '0');
      lanes       <= (others => '0');
      lanes_total <= (others => '0');
    elsif rising_edge(clk_i) then
      if start_i = '1' then
        lanes <= (others => '0');
      elsif active then
        lanes_total <= lanes_next;
        if end_r = '1' then
          lanes <= (others => '0');
        else
          lanes <= lanes_next;
        end if;
      end if;
      distance_r <= distance;
    end if;
  end process;

  -- No lane sum and no distance wraps at DW bits (simulation): then the DW-bit sums are the
  -- 32-bit sums of v1, zero-extended.
  check_widths : process (clk_i)
    variable total : unsigned(DW+6 downto 0);
  begin
    if rising_edge(clk_i) then
      if rst_ni = '1' and active and DW < SIMILARITY_BITS then
        total := (others => '0');
        for i in 0 to SIMD-1 loop
          assert unsigned(lanes_next(DW*(i+1)-1 downto DW*i)) >= unsigned(lanes(DW*(i+1)-1 downto DW*i))
            report "hdc_fu_sim: a lane sum wraps at DIST_BITS" severity failure;
          total := total + unsigned(lanes_next(DW*(i+1)-1 downto DW*i));
        end loop;
        assert total(total'high downto DW) = 0
          report "hdc_fu_sim: the distance wraps at DIST_BITS" severity failure;
      end if;
    end if;
  end process;

  result : process (all)
  begin
    result_o <= (others => '0');
    result_o(DW-1 downto 0) <= distance_r;
  end process;

  -- SIM writes its distance when the last row of the instruction has reached it.
  valid_o <= valid_s3 and final_s3;
  done_o  <= valid_s3 and final_s3;

  dist_valid_o <= valid_s3;
  dist_end_o   <= end_s3;
  dist_final_o <= final_s3;
  dist_index_o <= index_s3;

end architecture;
