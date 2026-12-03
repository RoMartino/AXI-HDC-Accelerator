-- SPDX-License-Identifier: Apache-2.0
-- Copyright (c) 2025-2026 Rocco Martino
--
-- SIM functional unit: Hamming distance of two hypervectors, accumulated row by row.
--
-- Each lane keeps its own running sum of popcount(rs1 XOR rs2); the result is the sum of the
-- lanes, in word 0 of result_o (the other words are zero). SEARCH uses this unit too: it
-- reads one class after the other, and the lane sums restart after the last row of each
-- class; hdc_fu_search takes the distance from result_o.
--
-- Uniform FU interface (docs/microarchitecture.md section 5). Latency 3 after the last row:
-- one input register (the v1 "Marco P" retiming register), the accumulation, the lane sum
-- and its register.
--
-- Port of v1: hdl/FUs/similarity_unit.vhd, the SIM/SEARCH operands of
-- Controllers/mappings.vhd:194-204, the SIM stage 2 of Controllers/pipeline_ctrl.vhd:175-181
-- and the SIM part of the retiming registers of HDC_HW_Accelerator_v1_0_S00_AXI.vhd:1002-1056.
-- Same behaviour cycle by cycle, including two v1 defects: a pause between rows clears the
-- lane sums (suspected AS3), and the lane sum is a linear chain of 32-bit adders.

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

use work.hdc_pkg.all;

entity hdc_fu_sim is
  generic (
    SIMD         : positive;
    COUNTER_BITS : positive := 4      -- unused (uniform interface)
  );
  port (
    clk_i          : in  std_logic;
    rst_ni         : in  std_logic;
    start_i        : in  std_logic;                               -- unused in P3
    en_i           : in  std_logic;                               -- v1 sim_en
    sel_i          : in  std_logic;                               -- operand gate (SIM or SEARCH)
    valid_i        : in  std_logic;                               -- v1 sim_stage_1_en
    last_i         : in  std_logic;                               -- unused in P3
    scalar_i       : in  std_logic_vector(31 downto 0);           -- unused
    a_i            : in  std_logic_vector(32*SIMD-1 downto 0);    -- rs1 row
    b_i            : in  std_logic_vector(32*SIMD-1 downto 0);    -- rs2 row
    result_o       : out std_logic_vector(32*SIMD-1 downto 0);    -- distance in word 0
    valid_o        : out std_logic;                               -- SIM: write the distance now
    done_o         : out std_logic;
    v1_stall_i     : in  std_logic;
    v1_replay_i    : in  std_logic;
    v1_rd_done_i   : in  std_logic;                               -- v1 HVSIZE_READ_lat = 0
    v1_class_end_i : in  std_logic;                               -- v1 AMSIZE_READ_lat = 0
    v1_search_i    : in  std_logic;                               -- latched opcode is SEARCH
    v1_hvsize_i    : in  std_logic_vector(31 downto 0)            -- live HVSIZE register
  );
end entity;

architecture rtl of hdc_fu_sim is

  constant ROW      : natural := 32*SIMD;
  constant ROW_BYTE : natural := 4*SIMD;

  signal op0, op1         : std_logic_vector(ROW-1 downto 0);       -- gated operands
  -- input retiming registers (v1 "Marco P"; like v1 they have no initial value)
  signal op0_r, op1_r     : std_logic_vector(ROW-1 downto 0);
  signal en_r, valid_r    : std_logic;
  signal class_end_r      : std_logic;
  -- write-back strobes (stage2 comes from the v1 pipeline controller, initial value '0')
  signal stage2           : std_logic := '0';
  signal stage2_r, stage2_r2 : std_logic;
  -- datapath
  signal lanes            : std_logic_vector(SIMILARITY_BITS*SIMD-1 downto 0) := (others => '0');
  signal lanes_next       : std_logic_vector(SIMILARITY_BITS*SIMD-1 downto 0) := (others => '0');
  signal lanes_total      : std_logic_vector(SIMILARITY_BITS*SIMD-1 downto 0);  -- v1 sim_temp_reg
  signal distance         : std_logic_vector(SIMILARITY_BITS-1 downto 0) := (others => '0');
  signal distance_r       : std_logic_vector(SIMILARITY_BITS-1 downto 0);
  signal active           : boolean;

  -- Sum of the lane totals (v1: a linear chain of adders).
  function lane_sum(x : std_logic_vector) return std_logic_vector is
    variable acc : unsigned(SIMILARITY_BITS-1 downto 0) := (others => '0');
  begin
    for i in 0 to SIMD-1 loop
      acc := acc + unsigned(x(SIMILARITY_BITS*(i+1)-1 downto SIMILARITY_BITS*i));
    end loop;
    return std_logic_vector(acc);
  end function;

begin

  -- Operand gating; SEARCH with classes shorter than a row masks the unused tail of the row
  -- (v1 mappings.vhd:197-200).
  operands : process (all)
  begin
    op0 <= (others => '0');
    op1 <= (others => '0');
    if sel_i = '1' then
      op0 <= a_i;
      if v1_search_i = '1' and to_integer(unsigned(v1_hvsize_i)) < ROW_BYTE then
        op1(to_integer(unsigned(v1_hvsize_i))*8 - 1 downto 0) <=
          b_i(to_integer(unsigned(v1_hvsize_i))*8 - 1 downto 0);
        op1(ROW-1 downto to_integer(unsigned(v1_hvsize_i))*8) <= (others => '0');
      else
        op1 <= b_i;
      end if;
    end if;
  end process;

  retime : process (clk_i, rst_ni)
  begin
    if rst_ni = '0' then
      op0_r       <= (others => '0');
      op1_r       <= (others => '0');
      en_r        <= '0';
      valid_r     <= '0';
      class_end_r <= '1';                    -- v1 resets the AMSIZE copy to 0, i.e. "class end"
      stage2      <= '0';
      stage2_r    <= '0';
      stage2_r2   <= '0';
    elsif rising_edge(clk_i) then
      op0_r       <= op0;
      op1_r       <= op1;
      en_r        <= en_i;
      valid_r     <= valid_i;
      class_end_r <= v1_class_end_i;
      if v1_rd_done_i = '1' then             -- the row in this cycle is the last one
        stage2 <= valid_i;
      else
        stage2 <= '0';
      end if;
      stage2_r    <= stage2;
      stage2_r2   <= stage2_r;
    end if;
  end process;

  active <= (v1_stall_i = '0') and (en_r = '1') and (valid_r = '1' or v1_replay_i = '1');

  accumulate : process (all)
    variable x   : std_logic_vector(31 downto 0);
    variable pop : unsigned(SIMILARITY_BITS-1 downto 0);
    variable tmp : std_logic_vector(SIMILARITY_BITS*SIMD-1 downto 0);
  begin
    lanes_next <= (others => '0');
    if active then
      for i in 0 to SIMD-1 loop
        x   := op0_r(32*i+31 downto 32*i) xor op1_r(32*i+31 downto 32*i);
        pop := to_unsigned(popcount(x), SIMILARITY_BITS);
        tmp(SIMILARITY_BITS*(i+1)-1 downto SIMILARITY_BITS*i) :=
          std_logic_vector(unsigned(lanes(SIMILARITY_BITS*(i+1)-1 downto SIMILARITY_BITS*i)) + pop);
      end loop;
      lanes_next <= tmp;
    end if;
    distance <= lane_sum(lanes_total);
  end process;

  sums : process (clk_i, rst_ni)
  begin
    if rst_ni = '0' then
      distance_r  <= (others => '0');
      lanes       <= (others => '0');
      lanes_total <= (others => '0');
    elsif rising_edge(clk_i) then
      if active then
        lanes       <= lanes_next;
        lanes_total <= lanes_next;
        if v1_search_i = '1' and class_end_r = '1' then
          lanes <= (others => '0');        -- SEARCH: next class starts from zero
        end if;
      else
        lanes <= (others => '0');          -- any pause clears the sums (AS3)
      end if;
      distance_r <= distance;
    end if;
  end process;

  result : process (all)
  begin
    result_o <= (others => '0');
    result_o(SIMILARITY_BITS-1 downto 0) <= distance_r;
  end process;

  valid_o <= stage2_r2;
  done_o  <= stage2_r2;

end architecture;
