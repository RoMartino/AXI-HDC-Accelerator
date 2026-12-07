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
-- Pipeline: S1 input register (the v1 "Marco P" retiming register), S2 lane sums, S3 total
-- distance (result_o). Every row carries tags through the same three stages: its strobe, the
-- end of its SEARCH class, "last row of the instruction" and the class index. The tags at S3
-- describe the distance in result_o: the SIM write strobe (valid_o) and everything
-- hdc_fu_search needs come from them, so a stage added here moves the strobes with the data.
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
    scalar_i       : in  std_logic_vector(31 downto 0);           -- SEARCH class index of the row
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
    v1_hvsize_i    : in  std_logic_vector(31 downto 0);           -- live HVSIZE register
    -- tags of the distance in result_o (stage S3), for hdc_fu_search
    dist_valid_o   : out std_logic;                               -- a row reached the distance
    dist_end_o     : out std_logic;                               -- it closed a SEARCH class
    dist_last_o    : out std_logic;                               -- v1: rows of the instruction all read
    dist_index_o   : out std_logic_vector(31 downto 0);           -- its class index
    v1_last_s2_o   : out std_logic                                -- the "last" tag one stage earlier
  );
end entity;

architecture rtl of hdc_fu_sim is

  constant ROW      : natural := 32*SIMD;
  constant ROW_BYTE : natural := 4*SIMD;

  signal op0, op1         : std_logic_vector(ROW-1 downto 0);       -- gated operands
  -- S1: input register (v1 "Marco P"; like v1 these registers have no initial value)
  signal op0_r, op1_r     : std_logic_vector(ROW-1 downto 0);
  signal en_r, valid_r    : std_logic;
  signal class_end_r      : std_logic;
  signal last_r           : std_logic;
  signal index_r          : std_logic_vector(31 downto 0);
  -- tags at S2 (lane sums) and S3 (distance)
  signal valid_s2, end_s2, last_s2 : std_logic;
  signal index_s2         : std_logic_vector(31 downto 0);
  signal valid_s3, end_s3, last_s3 : std_logic;
  signal index_s3         : std_logic_vector(31 downto 0);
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

  -- S1 input register and the tag pipeline. Reset values: no row, and "class end" (v1 resets
  -- its delayed AMSIZE copies to 0, which reads as the end of a class).
  retime : process (clk_i, rst_ni)
  begin
    if rst_ni = '0' then
      op0_r       <= (others => '0');
      op1_r       <= (others => '0');
      en_r        <= '0';
      valid_r     <= '0';
      class_end_r <= '1';
      last_r      <= '0';
      index_r     <= (others => '0');
      valid_s2    <= '0';
      end_s2      <= '1';
      last_s2     <= '0';
      index_s2    <= (others => '0');
      valid_s3    <= '0';
      end_s3      <= '1';
      last_s3     <= '0';
      index_s3    <= (others => '0');
    elsif rising_edge(clk_i) then
      op0_r       <= op0;
      op1_r       <= op1;
      en_r        <= en_i;
      valid_r     <= valid_i;
      class_end_r <= v1_class_end_i;
      last_r      <= v1_rd_done_i;
      index_r     <= scalar_i;
      valid_s2    <= valid_r;
      end_s2      <= class_end_r;
      last_s2     <= last_r;
      index_s2    <= index_r;
      valid_s3    <= valid_s2;
      end_s3      <= end_s2;
      last_s3     <= last_s2;
      index_s3    <= index_s2;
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

  -- SIM writes its distance when the last row of the instruction has reached it.
  valid_o <= valid_s3 and last_s3;
  done_o  <= valid_s3 and last_s3;

  dist_valid_o <= valid_s3;
  dist_end_o   <= end_s3;
  dist_last_o  <= last_s3;
  dist_index_o <= index_s3;
  v1_last_s2_o <= last_s2;

end architecture;
