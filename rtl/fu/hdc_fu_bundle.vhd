-- SPDX-License-Identifier: Apache-2.0
-- Copyright (c) 2025-2026 Rocco Martino
--
-- BUNDLE functional unit: each counter of a counter row (a_i, CB bits per counter) plus the
-- matching bit of the hypervector row (b_i), modulo 2**CB.
--
-- One hypervector row feeds CB consecutive counter rows: in step p (0 .. CB-1) counter k of
-- lane i takes bit p*CN*SIMD + i*CN + k of the hypervector row, CN = 32/CB counters per word.
-- The step counter restarts at 0 with every instruction (start_i, P4.2.4; v1 cleared it only
-- with the reset, audit A.6); the sequencer counts the counter rows itself to step RS2.
--
-- v1 layout: before the addition the CB groups of CN bits of every hypervector word are taken
-- in reverse order (the permutation pi, audit A.13). P4.2.6 removes it, here, in one place.
--
-- Uniform FU interface (docs/microarchitecture.md section 5). Latency 1.
-- Port of v1: hdl/FUs/bundling_unit.vhd, the BUNDLE operands of
-- Controllers/mappings.vhd:177-185 and the BUNDLE stage 2 of Controllers/pipeline_ctrl.vhd:170.

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

use work.hdc_pkg.all;

entity hdc_fu_bundle is
  generic (
    SIMD         : positive;
    COUNTER_BITS : positive                                    -- CB: 4, 8 or 16
  );
  port (
    clk_i       : in  std_logic;
    rst_ni      : in  std_logic;
    start_i     : in  std_logic;                               -- issue pulse: step counter to 0
    en_i        : in  std_logic;
    sel_i       : in  std_logic;
    valid_i     : in  std_logic;
    last_i      : in  std_logic;                               -- unused in P3
    scalar_i    : in  std_logic_vector(31 downto 0);           -- unused
    a_i         : in  std_logic_vector(32*SIMD-1 downto 0);    -- counter row (rs1)
    b_i         : in  std_logic_vector(32*SIMD-1 downto 0);    -- hypervector row (rs2)
    result_o    : out std_logic_vector(32*SIMD-1 downto 0);    -- updated counter row
    valid_o     : out std_logic;
    done_o      : out std_logic;
    v1_stall_i  : in  std_logic;
    v1_replay_i : in  std_logic
  );
end entity;

architecture rtl of hdc_fu_bundle is

  constant CN : natural := 32 / COUNTER_BITS;                  -- counters per 32-bit word

  signal counters      : std_logic_vector(32*SIMD-1 downto 0);  -- counter operand
  signal hv            : std_logic_vector(32*SIMD-1 downto 0);  -- hypervector operand, pi applied
  signal counters_reg  : std_logic_vector(SIMD*CN*COUNTER_BITS-1 downto 0) := (others => '0');
  signal counters_next : std_logic_vector(SIMD*CN*COUNTER_BITS-1 downto 0) := (others => '0');
  signal offset        : array_2d_int(SIMD-1 downto 0);        -- = CN*i + CN*SIMD*phase
  signal phase         : integer := 0;
  signal step          : boolean;
  signal valid_r       : std_logic := '0';

begin

  -- Operand gating and the v1 permutation pi of the hypervector row.
  operands : process (all)
  begin
    counters <= (others => '0');
    hv       <= (others => '0');
    if sel_i = '1' then
      counters <= a_i;
      for i in 0 to SIMD-1 loop
        for k in 0 to COUNTER_BITS-1 loop
          hv(32*i + CN*(k+1) - 1 downto 32*i + CN*k) <=
            b_i(32*(i+1) - 1 - CN*k downto 32*(i+1) - CN*(k+1));
        end loop;
      end loop;
    end if;
  end process;

  step <= en_i = '1' and v1_stall_i = '0' and (valid_i = '1' or v1_replay_i = '1');

  -- New counter values: the operand counter, plus one where the hypervector bit is set.
  adders : process (all)
  begin
    counters_next <= counters_reg;
    if step then
      for i in 0 to SIMD-1 loop
        for k in 0 to CN-1 loop
          counters_next((i*CN + k + 1)*COUNTER_BITS - 1 downto (i*CN + k)*COUNTER_BITS) <=
            counters(32*i + COUNTER_BITS*(k+1) - 1 downto 32*i + COUNTER_BITS*k);
          if hv(offset(i) + k) = '1' then
            counters_next((i*CN + k + 1)*COUNTER_BITS - 1 downto (i*CN + k)*COUNTER_BITS) <=
              std_logic_vector(unsigned(counters(32*i + COUNTER_BITS*(k+1) - 1
                                                 downto 32*i + COUNTER_BITS*k)) + 1);
          end if;
        end loop;
      end loop;
    end if;
  end process;

  -- The counters are cleared by rst_ni; result_o is not (as in v1): it keeps its value while
  -- rst_ni is low.
  result : process (clk_i, rst_ni)
  begin
    if rst_ni = '0' then
      counters_reg <= (others => '0');
    elsif rising_edge(clk_i) then
      if step then
        counters_reg <= counters_next;
        for i in 0 to SIMD-1 loop
          for k in 0 to CN-1 loop
            result_o(32*i + COUNTER_BITS*(k+1) - 1 downto 32*i + COUNTER_BITS*k) <=
              counters_next((i*CN + k + 1)*COUNTER_BITS - 1 downto (i*CN + k)*COUNTER_BITS);
          end loop;
        end loop;
      end if;
    end if;
  end process;

  -- Step counter and bit offsets, restarted by every instruction.
  phases : process (clk_i, rst_ni)
  begin
    if rst_ni = '0' then
      phase <= 0;
      for i in 0 to SIMD-1 loop
        offset(i) <= CN*i;
      end loop;
    elsif rising_edge(clk_i) then
      if start_i = '1' then
        phase <= 0;
        for i in 0 to SIMD-1 loop
          offset(i) <= CN*i;
        end loop;
      elsif step then
        for i in 0 to SIMD-1 loop
          offset(i) <= offset(i) + CN*SIMD;
        end loop;
        phase <= phase + 1;
        if phase = COUNTER_BITS - 1 then
          phase <= 0;
          for i in 0 to SIMD-1 loop
            offset(i) <= CN*i;
          end loop;
        end if;
      end if;
    end if;
  end process;

  stage2 : process (clk_i, rst_ni)
  begin
    if rst_ni = '0' then
      valid_r <= '0';
    elsif rising_edge(clk_i) then
      valid_r <= valid_i;
    end if;
  end process;

  valid_o    <= valid_r;
  done_o     <= '0';

end architecture;
