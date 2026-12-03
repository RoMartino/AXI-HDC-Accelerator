-- SPDX-License-Identifier: Apache-2.0
-- Copyright (c) 2025-2026 Rocco Martino
--
-- Unit-test wrapper of the v1 clipping unit (hdl/FUs/clipping_unit.vhd): the integer counter
-- of processed counter rows becomes a 32-bit vector.

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use work.HDC_PKG.all;

entity hdc_v1_clipping_wrap is
  generic (
    SIMD         : natural := 16;
    COUNTER_BITS : natural := 16;
    ADDR_WIDTH   : natural := 16
  );
  port (
    clk_i, rst_ni          : in  std_logic;
    halt_hdc_lat           : in  std_logic;
    clip_en                : in  std_logic;
    clip_stage_1_en        : in  std_logic;
    recover_state_wires    : in  std_logic;
    counters_i             : in  std_logic_vector(SIMD*DATA_WIDTH-1 downto 0);
    n_i                    : in  std_logic_vector(DATA_WIDTH-1 downto 0);
    result_o               : out std_logic_vector(SIMD*DATA_WIDTH-1 downto 0);
    processed_o            : out std_logic_vector(31 downto 0)
  );
end entity;

architecture rtl of hdc_v1_clipping_wrap is
  signal processed : integer;
begin
  dut : entity work.HDCU_clipping_unit
    generic map (ADDR_WIDTH => ADDR_WIDTH, SIMD => SIMD, COUNTER_BITS => COUNTER_BITS,
                 COUNTERS_NUMBER => DATA_WIDTH / COUNTER_BITS)
    port map (
      clk_i => clk_i, rst_ni => rst_ni,
      halt_hdc_lat => halt_hdc_lat, clip_en => clip_en,
      clip_stage_1_en => clip_stage_1_en, recover_state_wires => recover_state_wires,
      hdcu_in_clip_operand_0 => counters_i,
      hdcu_in_clip_operand_1 => n_i,
      hdcu_out_clip_results => result_o,
      clip_processed_bytes => processed
    );
  -- The integer output port of the unit starts at integer'left in the first delta cycles.
  processed_o <= std_logic_vector(to_unsigned(processed, 32)) when processed >= 0 else (others => 'X');
end architecture;
