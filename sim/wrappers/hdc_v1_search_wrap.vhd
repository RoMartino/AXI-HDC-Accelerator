-- SPDX-License-Identifier: Apache-2.0
-- Copyright (c) 2025-2026 Rocco Martino
--
-- Unit-test wrapper of the v1 search unit (hdl/FUs/search_unit.vhd): the integer class index
-- ports become 32-bit vectors.

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use work.HDC_PKG.all;

entity hdc_v1_search_wrap is
  generic (
    SIMD         : natural := 16;
    COUNTER_BITS : natural := 16;     -- unused
    ADDR_WIDTH   : natural := 16
  );
  port (
    clk_i, rst_ni               : in  std_logic;
    halt_hdc_lat                : in  std_logic;
    as_en                       : in  std_logic;
    as_stage_1_en               : in  std_logic;
    recover_state_wires         : in  std_logic;
    amsize_read_lat_i           : in  std_logic_vector(31 downto 0);
    distance_i                  : in  std_logic_vector(SIMILARITY_BITS-1 downto 0);
    class_index_i               : in  std_logic_vector(31 downto 0);
    best_index_o                : out std_logic_vector(31 downto 0)
  );
end entity;

architecture rtl of hdc_v1_search_wrap is
  signal best        : integer;
  signal class_index : integer := 0;
begin
  class_index <= to_integer(unsigned(class_index_i));
  dut : entity work.HDCU_search_unit
    generic map (ADDR_WIDTH => ADDR_WIDTH, SIMD => SIMD)
    port map (
      clk_i => clk_i, rst_ni => rst_ni,
      halt_hdc_lat => halt_hdc_lat, as_en => as_en, as_stage_1_en => as_stage_1_en,
      recover_state_wires => recover_state_wires,
      AMSIZE_READ_lat => amsize_read_lat_i,
      hamming_distance_wire => distance_i,
      class_index => class_index,
      temp_best_class_index => best
    );
  -- The integer output port of the unit starts at integer'left in the first delta cycles.
  best_index_o <= std_logic_vector(to_unsigned(best, 32)) when best >= 0 else (others => 'X');
end architecture;
