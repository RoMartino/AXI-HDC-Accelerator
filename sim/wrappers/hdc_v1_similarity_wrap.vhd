-- SPDX-License-Identifier: Apache-2.0
-- Copyright (c) 2025-2026 Rocco Martino
--
-- Unit-test wrapper of the v1 similarity unit (hdl/FUs/similarity_unit.vhd): flat operand
-- ports instead of array_2d.

library ieee;
use ieee.std_logic_1164.all;
use work.HDC_PKG.all;

entity hdc_v1_similarity_wrap is
  generic (
    SIMD         : natural := 16;
    COUNTER_BITS : natural := 16;     -- unused
    ADDR_WIDTH   : natural := 16
  );
  port (
    clk_i, rst_ni               : in  std_logic;
    halt_hdc_lat                : in  std_logic;
    sim_en                      : in  std_logic;
    sim_stage_1_en              : in  std_logic;
    instr_lat_i                 : in  std_logic_vector(HDC_UNIT_INSTR_SET_SIZE-1 downto 0);
    amsize_read_lat_i           : in  std_logic_vector(31 downto 0);
    recover_state_wires         : in  std_logic;
    op0_i, op1_i                : in  std_logic_vector(SIMD*DATA_WIDTH-1 downto 0);
    result_o                    : out std_logic_vector(SIMILARITY_BITS-1 downto 0);
    distance_o                  : out std_logic_vector(SIMILARITY_BITS-1 downto 0)
  );
end entity;

architecture rtl of hdc_v1_similarity_wrap is
begin
  dut : entity work.HDCU_similarity_unit
    generic map (ADDR_WIDTH => ADDR_WIDTH, SIMD => SIMD)
    port map (
      clk_i => clk_i, rst_ni => rst_ni,
      halt_hdc_lat => halt_hdc_lat, sim_en => sim_en, sim_stage_1_en => sim_stage_1_en,
      AXI_HDC_INSTR_replicate_lat => instr_lat_i, AMSIZE_READ_lat => amsize_read_lat_i,
      recover_state_wires => recover_state_wires,
      hdcu_in_sim_operands(0) => op0_i,
      hdcu_in_sim_operands(1) => op1_i,
      hdcu_out_sim_results => result_o,
      hamming_distance_wire => distance_o
    );
end architecture;
