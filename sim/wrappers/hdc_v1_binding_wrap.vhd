-- SPDX-License-Identifier: Apache-2.0
-- Copyright (c) 2025-2026 Rocco Martino
--
-- Unit-test wrapper of the v1 binding unit (hdl/FUs/binding_unit.vhd). GHDL 4.1 VPI cannot
-- index ports of type array_2d, so the two operands are flat vectors here.

library ieee;
use ieee.std_logic_1164.all;
use work.HDC_PKG.all;

entity hdc_v1_binding_wrap is
  generic (
    SIMD         : natural := 16;
    COUNTER_BITS : natural := 16;     -- unused, accepted so that every wrapper takes the same generics
    ADDR_WIDTH   : natural := 16
  );
  port (
    clk_i, rst_ni         : in  std_logic;
    halt_hdc_lat          : in  std_logic;
    bind_en               : in  std_logic;
    bind_stage_1_en       : in  std_logic;
    recover_state_wires   : in  std_logic;
    op0_i, op1_i          : in  std_logic_vector(SIMD*DATA_WIDTH-1 downto 0);
    result_o              : out std_logic_vector(SIMD*DATA_WIDTH-1 downto 0)
  );
end entity;

architecture rtl of hdc_v1_binding_wrap is
begin
  dut : entity work.HDCU_binding_unit
    generic map (ADDR_WIDTH => ADDR_WIDTH, SIMD => SIMD)
    port map (
      clk_i => clk_i, rst_ni => rst_ni,
      halt_hdc_lat => halt_hdc_lat, bind_en => bind_en,
      bind_stage_1_en => bind_stage_1_en, recover_state_wires => recover_state_wires,
      hdcu_in_bind_operands(0) => op0_i,
      hdcu_in_bind_operands(1) => op1_i,
      hdcu_out_bind_results => result_o
    );
end architecture;
