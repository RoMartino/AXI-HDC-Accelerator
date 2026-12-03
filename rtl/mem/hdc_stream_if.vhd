-- SPDX-License-Identifier: Apache-2.0
-- Copyright (c) 2025-2026 Rocco Martino
--
-- The two stream engines: MEMLD (AXI4-Stream in -> scratchpad) and MEMSTR (scratchpad ->
-- AXI4-Stream out). One row per beat.
--
-- Port of the DMA part of hdl/HDC_Scratchpad_Memory_Interface.vhd (lines 173-311, 356-375,
-- 418-439, 482-487) with the same behaviour cycle by cycle, defects included (they are fixed
-- one by one in P4):
--   * a transfer starts on the opcode pulse with the address, size and bank of that cycle,
--     but in the start cycle the engine still uses the bank of the previous transfer (A.4);
--   * MEMLD counts the beats with TVALID, not with TVALID and TREADY (A.4); TLAST ends it
--     early and leaves the beat counter full (board-lab finding);
--   * MEMSTR reads one row ahead whatever TREADY does, so backpressure loses data (A.5).

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

entity hdc_stream_if is
  generic (
    SPM_NUM    : positive;
    SIMD       : positive;
    ADDR_WIDTH : positive
  );
  port (
    clk_i           : in  std_logic;
    rst_ni          : in  std_logic;
    -- transfer command (from hdc_issue; combinational from the registers, as in v1)
    start_i         : in  std_logic;                                -- opcode pulse of MEMLD or MEMSTR
    rd_i            : in  std_logic;                                -- MEMSTR
    rd_addr_i       : in  std_logic_vector(ADDR_WIDTH-1 downto 0);
    rd_sel_i        : in  std_logic_vector(SPM_NUM-1 downto 0);
    rd_size_i       : in  std_logic_vector(ADDR_WIDTH-1 downto 0);  -- bytes
    wr_i            : in  std_logic;                                -- MEMLD
    wr_addr_i       : in  std_logic_vector(ADDR_WIDTH-1 downto 0);
    wr_sel_i        : in  std_logic_vector(SPM_NUM-1 downto 0);
    wr_size_i       : in  std_logic_vector(ADDR_WIDTH-1 downto 0);  -- bytes
    -- AXI4-Stream (TDATA in goes straight to the scratchpad)
    s_axis_tvalid_i : in  std_logic;
    s_axis_tlast_i  : in  std_logic;
    m_axis_tdata_o  : out std_logic_vector(32*SIMD-1 downto 0);
    m_axis_tvalid_o : out std_logic;
    m_axis_tready_i : in  std_logic;
    m_axis_tlast_o  : out std_logic;
    -- scratchpad stream ports (hdc_spm)
    spm_rsel_o      : out std_logic_vector(SPM_NUM-1 downto 0);
    spm_ren_o       : out std_logic;
    spm_raddr_o     : out std_logic_vector(ADDR_WIDTH-1 downto 0);
    spm_rhit_i      : in  std_logic;
    spm_rdata_i     : in  std_logic_vector(32*SIMD-1 downto 0);
    spm_wsel_o      : out std_logic_vector(SPM_NUM-1 downto 0);
    spm_wen_o       : out std_logic;
    spm_waddr_o     : out std_logic_vector(ADDR_WIDTH-1 downto 0);
    -- status
    busy_o          : out std_logic                                 -- a transfer is running
  );
end entity;

architecture rtl of hdc_stream_if is

  -- MEMSTR (read) engine
  signal reading      : std_logic;
  signal reading_c    : std_logic;                                  -- v1 DMA_reading_int
  signal r_addr       : std_logic_vector(ADDR_WIDTH-1 downto 0);
  signal r_size       : std_logic_vector(ADDR_WIDTH-1 downto 0);
  signal r_sel        : std_logic_vector(SPM_NUM-1 downto 0);
  signal r_count      : integer;                                    -- bytes sent
  signal data_valid   : std_logic;
  signal m_tvalid     : std_logic;
  -- MEMLD (write) engine
  signal writing      : std_logic;
  signal writing_c    : std_logic;                                  -- v1 DMA_writing_int
  signal w_addr       : std_logic_vector(ADDR_WIDTH-1 downto 0);
  signal w_size       : std_logic_vector(ADDR_WIDTH-1 downto 0);
  signal w_sel        : std_logic_vector(SPM_NUM-1 downto 0);
  signal w_count      : integer;                                    -- bytes received

begin

  busy_o          <= reading or writing;
  m_axis_tvalid_o <= m_tvalid;
  spm_rsel_o      <= r_sel;
  spm_ren_o       <= reading_c;
  spm_raddr_o     <= r_addr;
  spm_wsel_o      <= w_sel;
  spm_wen_o       <= writing_c;
  spm_waddr_o     <= w_addr;

  engines : process (clk_i, rst_ni)
  begin
    if rst_ni = '0' then
      reading    <= '0';
      writing    <= '0';
      r_addr     <= (others => '0');
      r_size     <= (others => '0');
      r_sel      <= (others => '0');
      r_count    <= 0;
      w_addr     <= (others => '0');
      w_size     <= (others => '0');
      w_count    <= 0;
      w_sel      <= (others => '0');
      data_valid <= '0';
    elsif rising_edge(clk_i) then

      -- MEMSTR
      if (r_count >= to_integer(unsigned(r_size))) and (reading = '1') then
        reading    <= '0';                                          -- end of transfer
        r_count    <= 0;
        r_addr     <= (others => '0');
        data_valid <= '0';
      elsif (start_i and rd_i and (not reading)) then
        reading    <= '1';                                          -- start
        r_addr     <= rd_addr_i;
        r_size     <= rd_size_i;
        r_sel      <= rd_sel_i;
        data_valid <= '0';
      elsif (reading_c) then
        if (reading = '1') and (data_valid = '0') then
          data_valid <= '1';                                        -- first row read, ask the next
          r_addr     <= std_logic_vector(unsigned(r_addr) + 4*SIMD);
        end if;
        if m_axis_tready_i = '1' and m_tvalid = '1' and (r_count < to_integer(unsigned(r_size))) then
          r_count <= r_count + 4*SIMD;                              -- beat accepted
          r_addr  <= std_logic_vector(unsigned(r_addr) + 4*SIMD);
        end if;
      end if;

      -- MEMLD
      if (w_count >= to_integer(unsigned(w_size))) and (writing = '1') then
        writing <= '0';                                             -- end of transfer
        w_addr  <= (others => '0');
        w_size  <= (others => '0');
        w_count <= 0;
      elsif (start_i and wr_i and (not writing)) then
        writing <= '1';                                             -- start
        w_addr  <= wr_addr_i;
        w_size  <= wr_size_i;
        w_sel   <= wr_sel_i;
      elsif (writing_c) then
        if s_axis_tvalid_i = '1' then                               -- counted on TVALID alone
          w_count <= w_count + 4*SIMD;
          w_addr  <= std_logic_vector(unsigned(w_addr) + 4*SIMD);
          if s_axis_tlast_i = '1' then                              -- early end, counter kept
            writing <= '0';
            w_size  <= std_logic_vector(to_unsigned(w_count + 4*SIMD, ADDR_WIDTH));
          end if;
        end if;
      end if;

    end if;
  end process;

  -- "Transfer active in this cycle": already in the start cycle, no longer in the last.
  activity : process (all)
  begin
    reading_c <= reading;
    if (r_count >= to_integer(unsigned(r_size))) and (reading = '1') then
      reading_c <= '0';
    elsif (start_i and rd_i and (not reading)) then
      reading_c <= '1';
    end if;
    writing_c <= writing;
    if (w_count >= to_integer(unsigned(w_size))) and (writing = '1') then
      writing_c <= '0';
    elsif (start_i and wr_i and (not writing)) then
      writing_c <= '1';
    end if;
  end process;

  -- Output stream: the RAM output of the row read in the previous cycle.
  output : process (all)
  begin
    m_tvalid       <= '0';
    m_axis_tdata_o <= (others => '0');
    if spm_rhit_i = '1' and reading_c = '1' and data_valid = '1' then
      if r_count < to_integer(unsigned(r_size)) then
        m_tvalid <= '1';
      end if;
      m_axis_tdata_o <= spm_rdata_i;
    end if;
    m_axis_tlast_o <= '0';
    if reading_c = '1' and data_valid = '1' then
      if r_count + 4*SIMD >= to_integer(unsigned(r_size)) then
        m_axis_tlast_o <= '1';
      end if;
    end if;
  end process;

end architecture;
