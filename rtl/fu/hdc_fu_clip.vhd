-- SPDX-License-Identifier: Apache-2.0
-- Copyright (c) 2025-2026 Rocco Martino
--
-- CLIP functional unit: one result bit per counter, '1' if the counter is greater than the
-- threshold floor(N/2), N = scalar_i (the operand captured at issue). The compare is exact for
-- every N (v1 truncated the threshold to CB bits, audit A.10); the issue stage raises
-- ILLEGAL_OPERAND for N >= 2**CB, so the core only ever runs N < 2**CB (P4.2.7).
--
-- Every counter row gives SIMD*32/CB result bits; after CB counter rows the output register
-- holds one full hypervector row and valid_o asks the sequencer to write it. The new bits
-- enter at the top of the output register and shift down, so the bits of the first counter
-- row end at the bottom (natural order).
--
-- Uniform FU interface (docs/microarchitecture.md section 5). Latency 1 after the CB-th row.
-- Port of v1: hdl/FUs/clipping_unit.vhd, the CLIP operands of Controllers/mappings.vhd:207-210
-- and the CLIP stage 2 of Controllers/pipeline_ctrl.vhd:185-189.

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

entity hdc_fu_clip is
  generic (
    SIMD         : positive;
    COUNTER_BITS : positive
  );
  port (
    clk_i       : in  std_logic;
    rst_ni      : in  std_logic;
    start_i     : in  std_logic;                               -- unused in P3
    en_i        : in  std_logic;
    sel_i       : in  std_logic;
    valid_i     : in  std_logic;
    last_i      : in  std_logic;                               -- unused in P3
    scalar_i    : in  std_logic_vector(31 downto 0);           -- N, number of bundled HVs
    a_i         : in  std_logic_vector(32*SIMD-1 downto 0);    -- counter row (rs1)
    b_i         : in  std_logic_vector(32*SIMD-1 downto 0);    -- unused
    result_o    : out std_logic_vector(32*SIMD-1 downto 0);    -- hypervector row
    valid_o     : out std_logic;
    done_o      : out std_logic
  );
end entity;

architecture rtl of hdc_fu_clip is

  constant CN      : natural := 32 / COUNTER_BITS;
  constant BLOCK_W : natural := SIMD * CN;                     -- result bits per counter row

  -- ceil(log2(n)), at least 1 (v1 clog2)
  function clog2(n : natural) return natural is
    variable v : natural;
    variable r : natural := 0;
  begin
    if n <= 1 then
      return 1;
    end if;
    v := n - 1;
    while v > 0 loop
      v := v / 2;
      r := r + 1;
    end loop;
    return r;
  end function;

  constant CNT_W : natural := clog2(COUNTER_BITS);

  signal counters  : std_logic_vector(32*SIMD-1 downto 0);
  signal n         : std_logic_vector(31 downto 0);
  signal cnt_r     : unsigned(CNT_W-1 downto 0) := (others => '0');
  signal out_r     : std_logic_vector(32*SIMD-1 downto 0) := (others => '0');
  signal block_b   : std_logic_vector(BLOCK_W-1 downto 0);
  signal do_step   : std_logic;
  signal valid_r   : std_logic := '0';

begin

  -- Operand gating.
  counters <= a_i      when sel_i = '1' else (others => '0');
  n        <= scalar_i when sel_i = '1' else (others => '0');

  do_step <= '1' when en_i = '1' and valid_i = '1' else '0';

  compare : process (all)
    variable thr : unsigned(30 downto 0);
    variable blk : std_logic_vector(BLOCK_W-1 downto 0);
    variable idx : integer;
    variable c   : unsigned(COUNTER_BITS-1 downto 0);
  begin
    thr := unsigned(n(31 downto 1));                           -- floor(N/2), all its bits
    idx := 0;
    for i in 0 to SIMD-1 loop
      for k in 0 to CN-1 loop
        c := unsigned(counters(32*i + COUNTER_BITS*(k+1) - 1 downto 32*i + COUNTER_BITS*k));
        -- the whole counter against the whole floor(N/2): at COUNTER_BITS = 32 a counter can
        -- reach 2**31 and more, which a 31-bit comparison would drop (P4.3)
        if resize(c, 32) <= resize(thr, 32) then
          blk(idx) := '0';
        else
          blk(idx) := '1';
        end if;
        idx := idx + 1;
      end loop;
    end loop;
    block_b <= blk;
  end process;

  shift : process (clk_i, rst_ni)
  begin
    if rst_ni = '0' then
      cnt_r <= (others => '0');
      out_r <= (others => '0');
    elsif rising_edge(clk_i) then
      if do_step = '1' then
        if BLOCK_W = 32*SIMD then
          out_r <= block_b;
        else
          out_r <= block_b & out_r(32*SIMD-1 downto BLOCK_W);
        end if;
        if cnt_r = to_unsigned(COUNTER_BITS-1, CNT_W) then
          cnt_r <= (others => '0');
        else
          cnt_r <= cnt_r + 1;
        end if;
      else
        cnt_r <= (others => '0');
      end if;
    end if;
  end process;

  -- A full hypervector row is ready after the CB-th counter row.
  stage2 : process (clk_i, rst_ni)
  begin
    if rst_ni = '0' then
      valid_r <= '0';
    elsif rising_edge(clk_i) then
      if to_integer(cnt_r) = COUNTER_BITS - 1 then
        valid_r <= valid_i;
      else
        valid_r <= '0';
      end if;
    end if;
  end process;

  result_o <= out_r;
  valid_o  <= valid_r;
  done_o   <= '0';

end architecture;
