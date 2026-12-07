-- SPDX-License-Identifier: Apache-2.0
-- Copyright (c) 2025-2026 Rocco Martino
--
-- SEARCH functional unit: keeps the smallest class distance seen so far and its class index.
--
-- It does not read the scratchpad. Its inputs are the outputs of hdc_fu_sim, which the core
-- chains into it, so the popcount is not duplicated: the distance (a_i, word 0) and the tags
-- that travel with it through the SIM pipeline (valid_i: a row reached the distance; last_i:
-- that row closed a class; scalar_i: its class index; v1_rd_done_i: the rows of the
-- instruction have all been read). At the end of every class the distance is compared with
-- the best one (strict "<": on a tie the first class wins). The result is the best index, in
-- word 0 of result_o. Because the strobes come with the distance, a pipeline stage added to
-- hdc_fu_sim does not misalign SEARCH.
--
-- Same behaviour as v1 cycle by cycle, including audit A.2: the best distance (starting at
-- 8192) and index are cleared only by the reset, never by a new SEARCH. Two alignments of v1
-- stay here: the unit's own enable is used two cycles late, and the write strobe comes two
-- cycles after the last distance, in a form that keeps the v1 two-cycle pulse (the second
-- pulse is harmless: the sequencer has nothing left to write).
-- Port of v1: hdl/FUs/search_unit.vhd, the search stages of Controllers/pipeline_ctrl.vhd:195-201
-- and the search part of the retiming registers of HDC_HW_Accelerator_v1_0_S00_AXI.vhd:1002-1056.

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

use work.hdc_pkg.all;

entity hdc_fu_search is
  generic (
    SIMD         : positive;
    COUNTER_BITS : positive := 4      -- unused (uniform interface)
  );
  port (
    clk_i           : in  std_logic;
    rst_ni          : in  std_logic;
    start_i         : in  std_logic;                               -- unused in P3 (A.2)
    en_i            : in  std_logic;                               -- v1 as_en
    sel_i           : in  std_logic;                               -- unused (no scratchpad operand)
    valid_i         : in  std_logic;                               -- SIM: a row reached the distance
    last_i          : in  std_logic;                               -- SIM: that row closed a class
    scalar_i        : in  std_logic_vector(31 downto 0);           -- SIM: its class index
    a_i             : in  std_logic_vector(32*SIMD-1 downto 0);    -- word 0: distance (hdc_fu_sim)
    b_i             : in  std_logic_vector(32*SIMD-1 downto 0);    -- unused
    result_o        : out std_logic_vector(32*SIMD-1 downto 0);    -- word 0: best class index
    valid_o         : out std_logic;                               -- write the index now
    done_o          : out std_logic;
    v1_stall_i      : in  std_logic;
    v1_replay_i     : in  std_logic;
    v1_rd_done_i    : in  std_logic;                               -- SIM: "last" tag with the distance
    v1_last_s2_i    : in  std_logic;                               -- SIM: the same tag one stage earlier
    v1_class_step_o : out std_logic                                -- v1 as_stage_3_en_reg (sequencer)
  );
end entity;

architecture rtl of hdc_fu_search is

  -- own enable, two cycles late (v1 as_en_reg_2; no initial value, as in v1)
  signal en_r, en_r2  : std_logic;
  -- write strobe: one cycle after a distance, then gated by the "last" tag
  signal wb_a, wb_b   : std_logic;
  -- best class so far
  signal best_dist  : integer := 8192;
  signal best_index : integer := 0;

begin

  strobes : process (clk_i, rst_ni)
  begin
    if rst_ni = '0' then
      en_r  <= '0';
      en_r2 <= '0';
      wb_a  <= '0';
      wb_b  <= '0';
    elsif rising_edge(clk_i) then
      en_r  <= en_i;
      en_r2 <= en_r;
      wb_a  <= valid_i;
      wb_b  <= wb_a and v1_rd_done_i;
    end if;
  end process;

  compare : process (clk_i, rst_ni)
  begin
    if rst_ni = '0' then
      best_dist  <= 8192;
      best_index <= 0;
    elsif rising_edge(clk_i) then
      if v1_stall_i = '0' and en_r2 = '1' and (valid_i = '1' or v1_replay_i = '1') then
        if last_i = '1' then
          if best_dist > to_integer(unsigned(a_i(SIMILARITY_BITS-1 downto 0))) then
            best_dist  <= to_integer(unsigned(a_i(SIMILARITY_BITS-1 downto 0)));
            best_index <= to_integer(unsigned(scalar_i));
          end if;
        end if;
      end if;
    end if;
  end process;

  result : process (all)
  begin
    result_o <= (others => '0');
    result_o(31 downto 0) <= std_logic_vector(to_unsigned(best_index, 32));
  end process;

  valid_o         <= wb_b;
  done_o          <= wb_b;
  v1_class_step_o <= valid_i and v1_last_s2_i;

end architecture;
