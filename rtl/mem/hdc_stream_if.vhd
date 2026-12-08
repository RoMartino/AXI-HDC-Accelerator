-- SPDX-License-Identifier: Apache-2.0
-- Copyright (c) 2025-2026 Rocco Martino
--
-- The two stream engines: MEMLD (AXI4-Stream in -> scratchpad) and MEMSTR (scratchpad ->
-- AXI4-Stream out). One row per beat. A transfer is an instruction: it starts when the core
-- accepts it (start_i, with the operands captured at issue: bank, address, bytes) and the core
-- stays busy until busy_o falls.
--
-- MEMLD:
--   * TREADY is high exactly while the transfer runs (registered state of this transfer, never
--     the bank of the previous one: audit A.4);
--   * a beat counts when TVALID and TREADY are both high (A.4: v1 counted TVALID alone);
--   * every accepted beat is registered and written one cycle later (data, address and enable
--     come from registers: the stream never drives the RAMs combinationally); the data and
--     address registers load on TVALID while the transfer runs, independently of the start
--     of a transfer (P10: no path from the issue checks to their 512 enables);
--   * the transfer ends at the first of the last declared beat (WSIZE) and a beat with TLAST;
--     if they do not coincide, tlast_error_o is high when busy_o falls (TLAST_MISMATCH): the
--     beats received are written, the beats after WSIZE of a longer packet stay in the stream.
--
-- MEMSTR:
--   * rows are read ahead into a 3-entry output FIFO (one cycle of RAM latency); a read is
--     issued only when the FIFO has room for it, so TDATA and TLAST stay stable while TVALID is
--     high and TREADY low (A.5: v1 read one row ahead whatever TREADY did and lost rows);
--   * the FIFO is a ring of three row registers with a read and a write pointer (P10; until
--     P10 a shift register): an entry is written only by the row that arrives, at the write
--     pointer, so TREADY moves the read pointer and the count, never the 3 x 513 data bits,
--     and the start of a transfer only clears the pointers;
--   * TVALID and TLAST come from registers, TDATA and TLAST from the entry at the read pointer
--     (a 3:1 multiplexer of registers); TLAST is on the last beat. While TVALID is low, TDATA
--     shows a stale entry (until P10 another stale entry: TDATA is not defined then);
--   * the transfer ends when the last beat has been accepted.
--
-- Both engines restart their counters at every start (v1 kept the MEMLD beat counter after a
-- packet that ended on TLAST, so the next load of the same size ended at once). Port of the
-- DMA part of hdl/HDC_Scratchpad_Memory_Interface.vhd, rewritten in P4.2.5.

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

use work.hdc_pkg.all;

entity hdc_stream_if is
  generic (
    SPM_NUM    : positive;
    SIMD       : positive;
    ADDR_WIDTH : positive
  );
  port (
    clk_i           : in  std_logic;
    rst_ni          : in  std_logic;
    -- transfer command (from hdc_issue, the cycle an instruction is accepted)
    start_i         : in  std_logic;                                -- accepted MEMLD or MEMSTR
    rd_i            : in  std_logic;                                -- MEMSTR
    rd_addr_i       : in  std_logic_vector(ADDR_WIDTH-1 downto 0);
    rd_sel_i        : in  std_logic_vector(SPM_NUM-1 downto 0);
    rd_size_i       : in  std_logic_vector(ADDR_WIDTH downto 0);    -- bytes, whole rows, <= bank
    wr_i            : in  std_logic;                                -- MEMLD
    wr_addr_i       : in  std_logic_vector(ADDR_WIDTH-1 downto 0);
    wr_sel_i        : in  std_logic_vector(SPM_NUM-1 downto 0);
    wr_size_i       : in  std_logic_vector(ADDR_WIDTH downto 0);    -- bytes, whole rows, <= bank
    -- AXI4-Stream
    s_axis_tdata_i  : in  std_logic_vector(32*SIMD-1 downto 0);
    s_axis_tvalid_i : in  std_logic;
    s_axis_tready_o : out std_logic;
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
    spm_wdata_o     : out std_logic_vector(32*SIMD-1 downto 0);
    -- status
    busy_o          : out std_logic;                                -- a transfer is running
    tlast_error_o   : out std_logic                                 -- the MEMLD ended on a TLAST mismatch
  );
end entity;

architecture rtl of hdc_stream_if is

  constant ROW      : natural := 32*SIMD;
  constant ROW_LSB  : natural := log2(4*SIMD);
  constant BEATS_W  : natural := ADDR_WIDTH - ROW_LSB + 1;        -- beats <= rows of a bank
  constant QDEPTH   : natural := 3;

  -- MEMLD
  signal writing     : std_logic := '0';
  signal w_sel       : std_logic_vector(SPM_NUM-1 downto 0) := (others => '0');
  signal w_addr      : unsigned(ADDR_WIDTH-1 downto 0) := (others => '0');
  signal w_left      : unsigned(BEATS_W-1 downto 0) := (others => '0');   -- beats still expected
  signal w_mismatch  : std_logic := '0';
  signal w_wen       : std_logic := '0';                          -- registered write port
  signal w_waddr     : unsigned(ADDR_WIDTH-1 downto 0) := (others => '0');
  signal w_wdata     : std_logic_vector(ROW-1 downto 0) := (others => '0');
  signal s_ready     : std_logic;

  -- MEMSTR
  type queue_t is array (0 to QDEPTH-1) of std_logic_vector(ROW downto 0);   -- TLAST & data
  signal reading     : std_logic := '0';
  signal r_sel       : std_logic_vector(SPM_NUM-1 downto 0) := (others => '0');
  signal r_addr      : unsigned(ADDR_WIDTH-1 downto 0) := (others => '0');
  signal r_reads     : unsigned(BEATS_W-1 downto 0) := (others => '0');   -- rows still to read
  signal r_beats     : unsigned(BEATS_W-1 downto 0) := (others => '0');   -- beats still to send
  signal r_inflight  : std_logic := '0';                          -- a row read last cycle
  signal r_inflast   : std_logic := '0';                          -- ... and it is the last one
  signal q           : queue_t := (others => (others => '0'));
  signal q_count     : natural range 0 to QDEPTH := 0;
  signal q_rd, q_wr  : natural range 0 to QDEPTH-1 := 0;        -- ring pointers
  signal r_ren       : std_logic;
  signal m_valid     : std_logic;

  function rows(bytes : std_logic_vector) return unsigned is
  begin
    return resize(unsigned(bytes(bytes'high downto ROW_LSB)), BEATS_W);
  end function;

  function next_slot(k : natural) return natural is
  begin
    if k = QDEPTH - 1 then
      return 0;
    end if;
    return k + 1;
  end function;

begin

  ---------------------------------------------------------------------------------------------
  -- MEMLD
  ---------------------------------------------------------------------------------------------
  s_ready         <= writing;
  s_axis_tready_o <= s_ready;

  memld : process (clk_i, rst_ni)
    variable last_declared : boolean;
  begin
    if rst_ni = '0' then
      writing    <= '0';
      w_sel      <= (others => '0');
      w_addr     <= (others => '0');
      w_left     <= (others => '0');
      w_mismatch <= '0';
      w_wen      <= '0';
    elsif rising_edge(clk_i) then
      w_wen <= '0';
      if start_i = '1' and wr_i = '1' then
        writing    <= '1';
        w_sel      <= wr_sel_i;
        w_addr     <= unsigned(wr_addr_i);
        w_left     <= rows(wr_size_i);
        w_mismatch <= '0';
      elsif writing = '1' and s_axis_tvalid_i = '1' then          -- a beat is accepted
        w_wen         <= '1';
        w_addr        <= w_addr + 4*SIMD;
        w_left        <= w_left - 1;
        last_declared := w_left = 1;
        if last_declared or s_axis_tlast_i = '1' then
          writing <= '0';
          if last_declared /= (s_axis_tlast_i = '1') then
            w_mismatch <= '1';
          end if;
        end if;
      end if;
    end if;
  end process;

  -- The beat and its address, registered for the write of the next cycle. No start term: a
  -- transfer starts only while no transfer runs (writing = '0'), so this is the beat branch
  -- above whatever start_i does.
  memld_beat : process (clk_i, rst_ni)
  begin
    if rst_ni = '0' then
      w_waddr <= (others => '0');
      w_wdata <= (others => '0');
    elsif rising_edge(clk_i) then
      assert not (start_i = '1' and writing = '1')
        report "hdc_stream_if: a transfer starts while a MEMLD runs" severity failure;
      if writing = '1' and s_axis_tvalid_i = '1' then
        w_waddr <= w_addr;
        w_wdata <= s_axis_tdata_i;
      end if;
    end if;
  end process;

  spm_wsel_o  <= w_sel;
  spm_wen_o   <= w_wen;
  spm_waddr_o <= std_logic_vector(w_waddr);
  spm_wdata_o <= w_wdata;

  ---------------------------------------------------------------------------------------------
  -- MEMSTR: read a row when the output FIFO has room for it (count + read in flight < 3).
  ---------------------------------------------------------------------------------------------
  r_ren   <= '1' when reading = '1' and r_reads /= 0 and
                      ((r_inflight = '0' and q_count < QDEPTH) or
                       (r_inflight = '1' and q_count < QDEPTH - 1)) else '0';
  m_valid <= '1' when q_count /= 0 else '0';

  memstr : process (clk_i, rst_ni)
    variable count : natural range 0 to QDEPTH;
  begin
    if rst_ni = '0' then
      reading    <= '0';
      r_sel      <= (others => '0');
      r_addr     <= (others => '0');
      r_reads    <= (others => '0');
      r_beats    <= (others => '0');
      r_inflight <= '0';
      r_inflast  <= '0';
      q_count    <= 0;
      q_rd       <= 0;
      q_wr       <= 0;
    elsif rising_edge(clk_i) then
      if start_i = '1' and rd_i = '1' then
        reading    <= '1';
        r_sel      <= rd_sel_i;
        r_addr     <= unsigned(rd_addr_i);
        r_reads    <= rows(rd_size_i);
        r_beats    <= rows(rd_size_i);
        r_inflight <= '0';
        r_inflast  <= '0';
        q_count    <= 0;
        q_rd       <= 0;
        q_wr       <= 0;
      else
        count := q_count;
        -- a beat leaves
        if m_valid = '1' and m_axis_tready_i = '1' then
          q_rd    <= next_slot(q_rd);
          count   := count - 1;
          r_beats <= r_beats - 1;
          if r_beats = 1 then
            reading <= '0';                                        -- the last beat is taken
          end if;
        end if;
        -- the row read last cycle arrives (RAM output), at the write pointer (queue_data)
        if r_inflight = '1' then
          assert spm_rhit_i = '1'
            report "hdc_stream_if: a MEMSTR row read was not granted" severity failure;
          q_wr  <= next_slot(q_wr);
          count := count + 1;
        end if;
        q_count <= count;
        -- a row is read this cycle
        r_inflight <= r_ren;
        r_inflast  <= '1' when r_reads = 1 else '0';
        if r_ren = '1' then
          r_addr  <= r_addr + 4*SIMD;
          r_reads <= r_reads - 1;
        end if;
      end if;
    end if;
  end process;

  -- The rows of the ring: an entry is written by the row that arrives, at the write pointer. A
  -- row is in flight only while a transfer runs, never in the cycle of a start (the previous
  -- MEMSTR ended with its last beat taken, so its reads and the ring are done).
  queue_data : process (clk_i, rst_ni)
  begin
    if rst_ni = '0' then
      q <= (others => (others => '0'));
    elsif rising_edge(clk_i) then
      assert not (start_i = '1' and (reading = '1' or r_inflight = '1' or q_count /= 0))
        report "hdc_stream_if: a transfer starts while a MEMSTR runs" severity failure;
      if r_inflight = '1' then
        q(q_wr) <= r_inflast & spm_rdata_i;
      end if;
    end if;
  end process;

  spm_rsel_o      <= r_sel;
  spm_ren_o       <= r_ren;
  spm_raddr_o     <= std_logic_vector(r_addr);
  m_axis_tvalid_o <= m_valid;
  m_axis_tdata_o  <= q(q_rd)(ROW-1 downto 0);
  m_axis_tlast_o  <= q(q_rd)(ROW) and m_valid;

  -- busy until the last row is written (MEMLD) or the last beat is taken (MEMSTR)
  busy_o        <= writing or w_wen or reading;
  tlast_error_o <= w_mismatch;

end architecture;
