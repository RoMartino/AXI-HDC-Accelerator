-- SPDX-License-Identifier: Apache-2.0
-- Copyright (c) 2025-2026 Rocco Martino
--
-- BIND functional unit: result row = rs1 row XOR rs2 row.
--
-- Uniform FU interface (docs/microarchitecture.md section 5). Latency 1: a row presented with
-- valid_i is in result_o, with valid_o high, in the next cycle.
--
-- Port of v1: hdl/FUs/binding_unit.vhd, the BIND operands of Controllers/mappings.vhd:188-191
-- and the BIND stage 2 of Controllers/pipeline_ctrl.vhd:173. Same behaviour cycle by cycle.

library ieee;
use ieee.std_logic_1164.all;

entity hdc_fu_bind is
  generic (
    SIMD         : positive;
    COUNTER_BITS : positive := 4      -- unused (uniform interface)
  );
  port (
    clk_i       : in  std_logic;
    rst_ni      : in  std_logic;
    start_i     : in  std_logic;                               -- unused (no per-instruction state)
    en_i        : in  std_logic;                               -- armed for this instruction
    sel_i       : in  std_logic;                               -- operand gate
    valid_i     : in  std_logic;                               -- a_i/b_i carry a row
    last_i      : in  std_logic;                               -- unused in P3
    scalar_i    : in  std_logic_vector(31 downto 0);           -- unused
    a_i         : in  std_logic_vector(32*SIMD-1 downto 0);    -- rs1 row
    b_i         : in  std_logic_vector(32*SIMD-1 downto 0);    -- rs2 row
    result_o    : out std_logic_vector(32*SIMD-1 downto 0);
    valid_o     : out std_logic;                               -- write result_o now
    done_o      : out std_logic;                               -- P4 (needs the last-row tag)
    v1_stall_i  : in  std_logic;                               -- v1 halt_hdc_lat (P3 only)
    v1_replay_i : in  std_logic                                -- v1 recover_state_wires (P3 only)
  );
end entity;

architecture rtl of hdc_fu_bind is
  signal a, b    : std_logic_vector(32*SIMD-1 downto 0);
  signal valid_r : std_logic := '0';
begin

  -- Operand gating: idle FUs see zeros.
  a <= a_i when sel_i = '1' else (others => '0');
  b <= b_i when sel_i = '1' else (others => '0');

  datapath : process (clk_i, rst_ni)
  begin
    if rst_ni = '0' then
      result_o <= (others => '0');
    elsif rising_edge(clk_i) then
      if v1_stall_i = '0' and en_i = '1' and (valid_i = '1' or v1_replay_i = '1') then
        result_o <= a xor b;
      end if;
    end if;
  end process;

  -- The result of a row is written in the cycle after the row arrived.
  stage2 : process (clk_i, rst_ni)
  begin
    if rst_ni = '0' then
      valid_r <= '0';
    elsif rising_edge(clk_i) then
      valid_r <= valid_i;
    end if;
  end process;

  valid_o <= valid_r;
  done_o  <= '0';

end architecture;
