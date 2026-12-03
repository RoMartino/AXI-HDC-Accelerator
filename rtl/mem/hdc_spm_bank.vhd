-- SPDX-License-Identifier: Apache-2.0
-- Copyright (c) 2025-2026 Rocco Martino
--
-- One scratchpad bank: SIMD lane RAMs of 32 bits, one row (SIMD lanes) per address.
--
-- Each lane is a simple dual-port RAM in the Xilinx template that infers block RAM: one
-- write port with a per-lane enable, one read port that is always enabled and has one cycle
-- of latency (read-first on an address collision, because the read uses the old contents).
-- The contents start at zero. Same behaviour as v1 hdl/HDC_Scratchpad_Memory.vhd, which
-- gave every lane its own address port; v1 always drives the same address on every lane of a
-- bank, so one address per bank is exact.

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

entity hdc_spm_bank is
  generic (
    SIMD   : positive;   -- lanes per row
    ROW_AW : positive    -- row address bits: ADDR_WIDTH - log2(SIMD) - 2
  );
  port (
    clk_i   : in  std_logic;
    we_i    : in  std_logic_vector(SIMD-1 downto 0);       -- write enable per lane
    waddr_i : in  std_logic_vector(ROW_AW-1 downto 0);
    wdata_i : in  std_logic_vector(32*SIMD-1 downto 0);
    raddr_i : in  std_logic_vector(ROW_AW-1 downto 0);
    rdata_o : out std_logic_vector(32*SIMD-1 downto 0)     -- registered, one cycle after raddr_i
  );
end entity;

architecture rtl of hdc_spm_bank is
  type ram_t is array (0 to 2**ROW_AW - 1) of std_logic_vector(31 downto 0);
begin

  gen_lanes : for l in 0 to SIMD-1 generate
    signal mem : ram_t := (others => (others => '0'));
    attribute ram_style : string;
    attribute ram_style of mem : signal is "block";
  begin
    lane : process (clk_i)
    begin
      if rising_edge(clk_i) then
        if we_i(l) = '1' then
          mem(to_integer(unsigned(waddr_i))) <= wdata_i(32*l+31 downto 32*l);
        end if;
        rdata_o(32*l+31 downto 32*l) <= mem(to_integer(unsigned(raddr_i)));
      end if;
    end process;
  end generate;

end architecture;
