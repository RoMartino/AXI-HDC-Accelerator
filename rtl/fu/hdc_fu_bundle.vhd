-- SPDX-License-Identifier: Apache-2.0
-- Copyright (c) 2025-2026 Rocco Martino
--
-- BUNDLE functional unit: each counter of a counter row (a_i, CB bits per counter) plus the
-- matching bit of the hypervector row (b_i), modulo 2**CB.
--
-- One hypervector row feeds CB consecutive counter rows: in step p (0 .. CB-1) counter k of
-- lane i takes bit p*CN*SIMD + i*CN + k of the hypervector row, CN = 32/CB counters per word:
-- a CB:1 multiplexer per counter, driven by the step counter (P10; until P10 an integer bit
-- offset per lane, which synthesis turned into a multiplexer over the whole row).
-- The step counter restarts at 0 with every instruction (start_i, P4.2.4; v1 cleared it only
-- with the reset, audit A.6); the sequencer counts the counter rows itself to step RS2.
--
-- Natural layout (P4.2.6): counter k of word w is dimension CN*w + k, the order in which CLIP
-- reads the counters. v1 took the CB groups of CN bits of every hypervector word in reverse
-- order before adding them (the permutation pi, audit A.13), so CLIP(BUNDLE(0, x), 1) = pi(x).
--
-- A counter at 2**CB - 1 that adds a 1 wraps to 0 (the defined result, modulo 2**CB); overflow_o
-- is high with the result of a row in which some counter wrapped (P4.2.7: STATUS.overflow; v1
-- wrapped silently, audit A.10).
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
    COUNTER_BITS : positive                                    -- CB: 4, 8, 16 or 32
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
    overflow_o  : out std_logic                               -- a counter of the row wrapped
  );
end entity;

architecture rtl of hdc_fu_bundle is

  constant CN : natural := 32 / COUNTER_BITS;                  -- counters per 32-bit word

  signal counters      : std_logic_vector(32*SIMD-1 downto 0);  -- counter operand
  signal hv            : std_logic_vector(32*SIMD-1 downto 0);  -- hypervector operand
  signal counters_reg  : std_logic_vector(SIMD*CN*COUNTER_BITS-1 downto 0) := (others => '0');
  signal counters_next : std_logic_vector(SIMD*CN*COUNTER_BITS-1 downto 0) := (others => '0');
  signal phase         : natural range 0 to COUNTER_BITS-1 := 0;
  signal hv_bits       : std_logic_vector(SIMD*CN-1 downto 0);  -- bit of each counter (gated)
  signal hv_bits_raw   : std_logic_vector(SIMD*CN-1 downto 0);  -- the same before the gate
  signal step          : boolean;
  signal valid_r       : std_logic := '0';
  signal wrap          : std_logic;                            -- a counter wraps in this step
  signal overflow_r    : std_logic := '0';

begin

  -- Operand gating: idle units see zeros.
  counters <= a_i when sel_i = '1' else (others => '0');
  hv       <= b_i when sel_i = '1' else (others => '0');

  step <= en_i = '1' and valid_i = '1';

  -- The hypervector bit of each counter in this step: bit CN*SIMD*phase + CN*i + k of the row.
  select_bits : process (all)
  begin
    hv_bits     <= (others => '0');
    hv_bits_raw <= (others => '0');
    for p in 0 to COUNTER_BITS-1 loop
      if phase = p then
        for j in 0 to SIMD*CN-1 loop
          hv_bits(j)     <= hv(CN*SIMD*p + j);
          hv_bits_raw(j) <= b_i(CN*SIMD*p + j);
        end loop;
      end if;
    end loop;
  end process;

  -- New counter values: the operand counter, plus one where the hypervector bit is set.
  adders : process (all)
    variable c : std_logic_vector(COUNTER_BITS-1 downto 0);
  begin
    counters_next <= counters_reg;
    if step then
      for i in 0 to SIMD-1 loop
        for k in 0 to CN-1 loop
          c := counters(32*i + COUNTER_BITS*(k+1) - 1 downto 32*i + COUNTER_BITS*k);
          counters_next((i*CN + k + 1)*COUNTER_BITS - 1 downto (i*CN + k)*COUNTER_BITS) <= c;
          if hv_bits(i*CN + k) = '1' then
            counters_next((i*CN + k + 1)*COUNTER_BITS - 1 downto (i*CN + k)*COUNTER_BITS) <=
              std_logic_vector(unsigned(c) + 1);
          end if;
        end loop;
      end loop;
    end if;
  end process;

  -- A counter at all ones that adds a 1 wraps. Detected on the operands before the gate and
  -- gated once at the end (the same result as on the gated operands, a shorter path).
  wraps : process (all)
  begin
    wrap <= '0';
    if step and sel_i = '1' then
      for i in 0 to SIMD-1 loop
        for k in 0 to CN-1 loop
          if hv_bits_raw(i*CN + k) = '1' and
             a_i(32*i + COUNTER_BITS*(k+1) - 1 downto 32*i + COUNTER_BITS*k) =
               (COUNTER_BITS-1 downto 0 => '1') then
            wrap <= '1';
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

  -- Step counter, restarted by every instruction.
  phases : process (clk_i, rst_ni)
  begin
    if rst_ni = '0' then
      phase <= 0;
    elsif rising_edge(clk_i) then
      if start_i = '1' then
        phase <= 0;
      elsif step then
        if phase = COUNTER_BITS - 1 then
          phase <= 0;
        else
          phase <= phase + 1;
        end if;
      end if;
    end if;
  end process;

  stage2 : process (clk_i, rst_ni)
  begin
    if rst_ni = '0' then
      valid_r    <= '0';
      overflow_r <= '0';
    elsif rising_edge(clk_i) then
      valid_r    <= valid_i;
      overflow_r <= wrap;
    end if;
  end process;

  valid_o    <= valid_r;
  overflow_o <= overflow_r;
  done_o     <= '0';

end architecture;
