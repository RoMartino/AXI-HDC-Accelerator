-- SPDX-License-Identifier: Apache-2.0
-- Copyright (c) 2025-2026 Rocco Martino
--
-- SEARCH functional unit: keeps the smallest class distance seen so far and its class index.
--
-- It does not read the scratchpad. Its inputs are the outputs of hdc_fu_sim, which the core
-- chains into it, so the popcount is not duplicated: the distance (a_i, word 0) and the tags
-- that travel with it through the SIM pipeline (valid_i: a row reached the distance; last_i:
-- that row closed a class; final_i: it was the last row of the instruction; scalar_i: its class
-- index). At the end of every class the distance is compared with the best one (strict "<": on
-- a tie the first class wins). One cycle after the compare of the last class valid_o asks the
-- sequencer to write the best index (word 0 of result_o) at RD; dist_o and index_o are the
-- distance and index of SEARCH_DIST and SEARCH_IDX.
--
-- Every instruction starts from a best distance of all ones and index 0 (start_i, P4.2.2): v1
-- started from 8192 (wrong for D > 8192) and kept the best of the previous SEARCH until a
-- reset (audit A.2). Because the strobes come with the distance, a pipeline stage added to
-- hdc_fu_sim does not misalign SEARCH.
--
-- Origin: v1 hdl/FUs/search_unit.vhd and the search stages of Controllers/pipeline_ctrl.vhd.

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
    clk_i       : in  std_logic;
    rst_ni      : in  std_logic;
    start_i     : in  std_logic;                               -- issue pulse: best = all ones
    en_i        : in  std_logic;                               -- armed for a SEARCH
    sel_i       : in  std_logic;                               -- unused (no scratchpad operand)
    valid_i     : in  std_logic;                               -- SIM: a row reached the distance
    last_i      : in  std_logic;                               -- SIM: that row closed a class
    final_i     : in  std_logic;                               -- SIM: it was the last row
    scalar_i    : in  std_logic_vector(31 downto 0);           -- SIM: its class index
    a_i         : in  std_logic_vector(32*SIMD-1 downto 0);    -- word 0: distance (hdc_fu_sim)
    b_i         : in  std_logic_vector(32*SIMD-1 downto 0);    -- unused
    result_o    : out std_logic_vector(32*SIMD-1 downto 0);    -- word 0: best class index
    valid_o     : out std_logic;                               -- write the index now
    done_o      : out std_logic;
    dist_o      : out std_logic_vector(31 downto 0);           -- best distance (SEARCH_DIST)
    index_o     : out std_logic_vector(31 downto 0);           -- best index (SEARCH_IDX)
    v1_stall_i  : in  std_logic;
    v1_replay_i : in  std_logic
  );
end entity;

architecture rtl of hdc_fu_search is

  signal best_dist  : unsigned(SIMILARITY_BITS-1 downto 0) := (others => '1');
  signal best_index : unsigned(31 downto 0) := (others => '0');
  signal wr         : std_logic := '0';

begin

  compare : process (clk_i, rst_ni)
  begin
    if rst_ni = '0' then
      best_dist  <= (others => '1');
      best_index <= (others => '0');
      wr         <= '0';
    elsif rising_edge(clk_i) then
      wr <= '0';
      if start_i = '1' then
        best_dist  <= (others => '1');
        best_index <= (others => '0');
      elsif v1_stall_i = '0' and en_i = '1' and (valid_i = '1' or v1_replay_i = '1') then
        if last_i = '1' and unsigned(a_i(SIMILARITY_BITS-1 downto 0)) < best_dist then
          best_dist  <= unsigned(a_i(SIMILARITY_BITS-1 downto 0));
          best_index <= unsigned(scalar_i);
        end if;
        if final_i = '1' then
          wr <= '1';                                           -- the last class is compared
        end if;
      end if;
    end if;
  end process;

  result : process (all)
  begin
    result_o <= (others => '0');
    result_o(31 downto 0) <= std_logic_vector(best_index);
  end process;

  valid_o <= wr;
  done_o  <= wr;
  dist_o  <= std_logic_vector(resize(best_dist, 32));
  index_o <= std_logic_vector(best_index);

end architecture;
