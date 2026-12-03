-- SPDX-License-Identifier: Apache-2.0
-- Copyright (c) 2025-2026 Rocco Martino
--
-- SEARCH functional unit: keeps the smallest class distance seen so far and its class index.
--
-- It does not read the scratchpad: its operand a_i (word 0) is the distance computed by
-- hdc_fu_sim, which the core feeds in, so the popcount is not duplicated. At the end of
-- every class the distance is compared with the best one (strict "<": on a tie the first
-- class wins) and the class index (scalar_i) is kept with it. The result is the best index,
-- in word 0 of result_o.
--
-- The control strobes are delayed here to line up with the similarity unit: the v1 retiming
-- registers ("Marco P") of the search path move into this entity.
--
-- Same behaviour as v1 cycle by cycle, including audit A.2: the best distance (starting at
-- 8192) and index are cleared only by the reset, never by a new SEARCH.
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
    valid_i         : in  std_logic;                               -- v1 as_stage_1_en
    last_i          : in  std_logic;                               -- unused in P3
    scalar_i        : in  std_logic_vector(31 downto 0);           -- class index of the row
    a_i             : in  std_logic_vector(32*SIMD-1 downto 0);    -- word 0: distance (hdc_fu_sim)
    b_i             : in  std_logic_vector(32*SIMD-1 downto 0);    -- unused
    result_o        : out std_logic_vector(32*SIMD-1 downto 0);    -- word 0: best class index
    valid_o         : out std_logic;                               -- write the index now
    done_o          : out std_logic;
    v1_stall_i      : in  std_logic;
    v1_replay_i     : in  std_logic;
    v1_rd_done_i    : in  std_logic;                               -- v1 HVSIZE_READ_lat = 0
    v1_class_end_i  : in  std_logic;                               -- v1 AMSIZE_READ_lat = 0
    v1_class_step_o : out std_logic                                -- v1 as_stage_3_en_reg (sequencer)
  );
end entity;

architecture rtl of hdc_fu_search is

  -- search stages of the v1 pipeline controller (initial value '0')
  signal stage2, stage3 : std_logic := '0';
  -- v1 retiming registers (no initial value, except the class indexes)
  signal en_r, en_r2                       : std_logic;
  signal valid_r, valid_r2, valid_r3       : std_logic;
  signal stage3_r, stage3_r2, stage3_r3    : std_logic;
  signal class_end_r, class_end_r2, class_end_r3 : std_logic;
  signal index_r, index_r2, index_r3       : integer := 0;
  -- best class so far
  signal best_dist  : integer := 8192;
  signal best_index : integer := 0;

begin

  stages : process (clk_i, rst_ni)
  begin
    if rst_ni = '0' then
      stage2 <= '0';
      stage3 <= '0';
    elsif rising_edge(clk_i) then
      stage2 <= valid_i;
      if v1_rd_done_i = '1' then
        stage3 <= stage2;
      else
        stage3 <= '0';
      end if;
    end if;
  end process;

  retime : process (clk_i, rst_ni)
  begin
    if rst_ni = '0' then
      en_r         <= '0';
      en_r2        <= '0';
      valid_r      <= '0';
      valid_r2     <= '0';
      valid_r3     <= '0';
      stage3_r     <= '0';
      stage3_r2    <= '0';
      stage3_r3    <= '0';
      class_end_r  <= '1';                 -- v1 resets the AMSIZE copies to 0, i.e. "class end"
      class_end_r2 <= '1';
      class_end_r3 <= '1';
      index_r      <= 0;
      index_r2     <= 0;
      index_r3     <= 0;
    elsif rising_edge(clk_i) then
      en_r         <= en_i;
      en_r2        <= en_r;
      valid_r      <= valid_i;
      valid_r2     <= valid_r;
      valid_r3     <= valid_r2;
      stage3_r     <= stage3;
      stage3_r2    <= stage3_r;
      stage3_r3    <= stage3_r2;
      class_end_r  <= v1_class_end_i;
      class_end_r2 <= class_end_r;
      class_end_r3 <= class_end_r2;
      index_r      <= to_integer(unsigned(scalar_i));
      index_r2     <= index_r;
      index_r3     <= index_r2;
    end if;
  end process;

  compare : process (clk_i, rst_ni)
  begin
    if rst_ni = '0' then
      best_dist  <= 8192;
      best_index <= 0;
    elsif rising_edge(clk_i) then
      if v1_stall_i = '0' and en_r2 = '1' and (valid_r3 = '1' or v1_replay_i = '1') then
        if class_end_r3 = '1' then
          if best_dist > to_integer(unsigned(a_i(SIMILARITY_BITS-1 downto 0))) then
            best_dist  <= to_integer(unsigned(a_i(SIMILARITY_BITS-1 downto 0)));
            best_index <= index_r3;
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

  valid_o         <= stage3_r3;
  done_o          <= stage3_r3;
  v1_class_step_o <= stage3_r;

end architecture;
