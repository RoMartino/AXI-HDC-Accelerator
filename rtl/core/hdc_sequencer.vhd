-- SPDX-License-Identifier: Apache-2.0
-- Copyright (c) 2025-2026 Rocco Martino
--
-- Sequencer of the core: everything that happens while an instruction runs (state EXEC).
--
--   * address pointers (RS1, RS2, RD) and byte counters (bytes left to read, to write), loaded
--     in INIT and updated row by row in EXEC; SIM and SEARCH count rows and classes instead;
--   * read requests to the scratchpad, one row per port per cycle, and the read strobes that
--     tell each functional unit a row has arrived (two cycles later); SIM and SEARCH rows carry
--     their tags with the strobe (last row of a vector or class, last row of the instruction,
--     class index);
--   * PERM: k mod R and the wrap of the destination;
--   * writes: a row is written when the functional unit raises its strobe; the lane mask, the
--     address and the data (the FU result, or for PERM the row just read);
--   * the end of the instruction (next state, busy).
--
-- P3 port of v1, corrected in P4.2. The operands come from hdc_issue, which shows the registers
-- while the core is idle and the operands captured at issue while it runs, and the banks are
-- latched from the decode of the issue cycle. INIT reads the opcode of the register file
-- (instr_rep_i), EXEC the opcode latched by hdc_issue (opcode_i): in EXEC the two are the same
-- value, both loaded in the issue cycle, but opcode_i is a register while instr_rep_i passes
-- the INIT/EXEC multiplexer of hdc_issue (P10; v1 used instr_rep for PERM in EXEC; check_flags
-- compares them). The "halt/recover" path of v1 (a write due while RD decodes to no bank,
-- reachable only by rewriting RD during an instruction) could not fire after P4.2.1 and P4.2.3
-- (RD is checked at issue and captured) and was removed in P4.2.10, with its saved write data
-- and the v1_stall/v1_replay inputs of the functional units. Origin of the logic:
--   Controllers/exec_ctrl.vhd:85-397 (registers; without the opcode latch, now in hdc_issue),
--   Controllers/exception_ctrl.vhd:221-489 (EXEC branch),
--   Controllers/pipeline_ctrl.vhd:167-203 (grant delay, read strobes, PERM strobes, halt latch),
--   Controllers/mappings.vhd:87-146 and 213-219 (write data, PERM operand, operand gates).
-- Removed because they never had an effect: the always-true guard of the register process
-- (exec_ctrl.vhd:171-174), the INIT branch "with grant" (exec_ctrl.vhd:217-264; the grant is
-- zero in INIT, since read requests exist only in EXEC), outputs forced to zero
-- (exec_ctrl.vhd:125-128), and a second, identical copy of the SIM read strobe.
--
-- v1 computed the write controls in one combinational process that read back its own outputs
-- (wb_ready, the write requests, the write address) and settled over delta cycles. Here they
-- are computed in the order that process settles to: first the write strobe, then the per-
-- opcode requests, then the lane mask from the final values.

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use ieee.math_real.all;

use work.hdc_pkg.all;

entity hdc_sequencer is
  generic (
    SPM_NUM      : positive;
    ADDR_WIDTH   : positive;
    SIMD         : positive;
    COUNTER_BITS : positive
  );
  port (
    clk_i          : in  std_logic;
    rst_ni         : in  std_logic;
    -- operands (hdc_issue: the registers in INIT, the captured operands in EXEC)
    hvsize_i       : in  std_logic_vector(31 downto 0);
    hvclass_i      : in  std_logic_vector(31 downto 0);
    rs1_i          : in  std_logic_vector(31 downto 0);
    rs2_i          : in  std_logic_vector(31 downto 0);
    rd_i           : in  std_logic_vector(31 downto 0);
    instr_rep_i    : in  std_logic_vector(7 downto 0);
    -- from hdc_issue
    state_i        : in  std_logic_vector(1 downto 0);
    exec_i         : in  std_logic;
    opcode_i       : in  std_logic_vector(7 downto 0);              -- latched opcode (EXEC)
    rs1_bank_i     : in  std_logic_vector(SPM_NUM-1 downto 0);
    rs2_bank_i     : in  std_logic_vector(SPM_NUM-1 downto 0);
    rd_bank_i      : in  std_logic_vector(SPM_NUM-1 downto 0);
    rs1_dec_i      : in  std_logic_vector(SPM_NUM-1 downto 0);      -- the same, combinational
    rs2_dec_i      : in  std_logic_vector(SPM_NUM-1 downto 0);
    rd_dec_i       : in  std_logic_vector(SPM_NUM-1 downto 0);
    bundle_en_i    : in  std_logic;
    bind_en_i      : in  std_logic;
    sim_en_i       : in  std_logic;
    clip_en_i      : in  std_logic;
    perm_en_i      : in  std_logic;
    strm_busy_i    : in  std_logic;                                 -- a transfer runs
    -- to hdc_issue
    next_state_o   : out std_logic_vector(1 downto 0);
    busy_o         : out std_logic;
    -- scratchpad (hdc_spm)
    spm_req_o      : out std_logic_vector(SPM_NUM-1 downto 0);
    spm_to_sc_o    : out std_logic_vector(2*SPM_NUM-1 downto 0);
    spm_raddr0_o   : out std_logic_vector(ADDR_WIDTH-1 downto 0);
    spm_raddr1_o   : out std_logic_vector(ADDR_WIDTH-1 downto 0);
    spm_we_o       : out std_logic_vector(SPM_NUM-1 downto 0);
    spm_we_word_o  : out std_logic_vector(SIMD-1 downto 0);
    spm_waddr_o    : out std_logic_vector(ADDR_WIDTH-1 downto 0);
    spm_wdata_o    : out std_logic_vector(32*SIMD-1 downto 0);
    spm_rdata0_i   : in  std_logic_vector(32*SIMD-1 downto 0);       -- for PERM
    -- functional units: read strobes, gates and v1 timing signals
    bundle_valid_o : out std_logic;
    bind_valid_o   : out std_logic;
    sim_valid_o    : out std_logic;                                 -- also the SEARCH strobe
    clip_valid_o   : out std_logic;
    bundle_sel_o   : out std_logic;
    bind_sel_o     : out std_logic;
    sim_sel_o      : out std_logic;
    clip_sel_o     : out std_logic;
    -- tags of the SIM/SEARCH row on the read data (with sim_valid_o): the row closes a vector
    -- or class, it is the last of the instruction, its class index
    tag_last_o     : out std_logic;
    tag_final_o    : out std_logic;
    tag_index_o    : out std_logic_vector(31 downto 0);
    -- functional units: results and write strobes
    bundle_res_i   : in  std_logic_vector(32*SIMD-1 downto 0);
    bind_res_i     : in  std_logic_vector(32*SIMD-1 downto 0);
    sim_res_i      : in  std_logic_vector(32*SIMD-1 downto 0);
    clip_res_i     : in  std_logic_vector(32*SIMD-1 downto 0);
    search_res_i   : in  std_logic_vector(32*SIMD-1 downto 0);
    bundle_wr_i    : in  std_logic;
    bind_wr_i      : in  std_logic;
    sim_wr_i       : in  std_logic;
    clip_wr_i      : in  std_logic;
    search_wr_i    : in  std_logic
  );
end entity;

architecture rtl of hdc_sequencer is

  constant C_S_AXI_DATA_WIDTH : integer := 32;
  constant COUNTERS_NUMBER    : natural := DATA_WIDTH / COUNTER_BITS;
  constant SIMD_BITS          : natural := integer(ceil(log2(real(SIMD))));
  constant SIMD_RD_BYTES      : integer := SIMD*DATA_WIDTH/8;        -- bytes per row

  -- pointers and counters (v1 exec_ctrl)
  signal AXI_RS1_lat, AXI_RS2_lat         : std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0) := (others => '0');
  signal AXI_RD_lat                       : std_logic_vector(ADDR_WIDTH-1 downto 0)        := (others => '0');
  signal HVSIZE_READ                      : std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0) := (others => '0');
  signal HVSIZE_WRITE                     : std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0) := (others => '0');
  signal rs1_sc, rs2_sc, rd_sc            : std_logic_vector(SPM_NUM-1 downto 0) := (others => '0');

  -- PERM: rows R, k mod R (restoring division when k >= R), destination row of the next write
  constant ROW_LSB    : natural := log2(SIMD_RD_BYTES);
  constant ROWS_W     : natural := ADDR_WIDTH - ROW_LSB + 1;        -- R <= 2^AW / row bytes
  signal v_rows       : unsigned(ROWS_W-1 downto 0);
  signal perm_rows    : unsigned(ROWS_W-1 downto 0) := (others => '0');
  signal perm_k       : unsigned(31 downto 0) := (others => '0');
  signal perm_rem     : unsigned(ROWS_W downto 0) := (others => '0');
  signal perm_steps   : natural range 0 to 32 := 0;
  signal perm_ready   : std_logic := '0';
  signal perm_dst     : unsigned(ROWS_W-1 downto 0) := (others => '0');
  -- k < R and RD + k rows, one cycle ahead of INIT (P10, see perm_ahead)
  signal perm_near    : std_logic := '0';
  signal perm_rd_k    : unsigned(ADDR_WIDTH-1 downto 0) := (others => '0');
  -- BUNDLE: counter rows read for the current hypervector row (0 .. CB-1)
  signal bundle_sub   : natural range 0 to COUNTER_BITS-1 := 0;
  -- SIM and SEARCH (P4.2.2): row of the class being read, rows per class R, class being read,
  -- classes C (1 for SIM), the query address; reads go on while s_class /= s_classes
  signal s_row, s_rows        : unsigned(ROWS_W-1 downto 0) := (others => '0');
  signal s_class, s_classes   : unsigned(31 downto 0) := (others => '0');
  signal s_head               : std_logic_vector(31 downto 0) := (others => '0');
  signal s_more, s_simsearch  : std_logic;
  signal t_last, t_final      : std_logic;
  -- the end conditions as registered flags (P10), kept equal to the compares on the counters
  -- they replace (check_flags): bytes left to read, bytes left to write (BIND, BUNDLE, CLIP,
  -- PERM; SIM and SEARCH write), classes left to read, the row read is the last of its class,
  -- the class read is the last one, and R = 1 (the next class starts on a last row)
  signal rd_more, wr_more     : std_logic := '0';
  signal more_r, last_r       : std_logic := '0';
  signal cls_last_r, rows_one : std_logic := '0';
  -- the tags, delayed like the read data (SPM_READ_LATENCY cycles)
  type tag_index_t is array (1 to SPM_READ_LATENCY) of unsigned(31 downto 0);
  signal tag_last_d, tag_final_d : std_logic_vector(1 to SPM_READ_LATENCY) := (others => '0');
  signal tag_index_d          : tag_index_t := (others => (others => '0'));

  -- read strobes and latches (v1 pipeline_ctrl)
  signal gnt                             : std_logic := '0';
  -- grant delayed by 1 .. SPM_READ_LATENCY-1 cycles; the read strobes add the last cycle
  signal gnt_dly                          : std_logic_vector(1 to SPM_READ_LATENCY-1) := (others => '0');
  signal gnt_lat                          : std_logic;
  signal bundle_s1, bind_s1, sim_s1, clip_s1, perm_s1 : std_logic := '0';

  -- write side
  signal wb_ready                         : std_logic;
  signal sci_we                           : std_logic_vector(SPM_NUM-1 downto 0);
  signal sci_req                          : std_logic_vector(SPM_NUM-1 downto 0);
  signal waddr                            : std_logic_vector(ADDR_WIDTH-1 downto 0);
  signal wdata                           : std_logic_vector(SIMD*DATA_WIDTH-1 downto 0);

  signal fu_gate                          : std_logic;

  -- lane write mask of the instruction (P10), set in INIT: SIM and SEARCH write one word, at
  -- the lane of RD; every other instruction writes whole rows
  signal wmask                            : std_logic_vector(SIMD-1 downto 0) := (others => '1');

begin

  ---------------------------------------------------------------------------------------------
  -- EXEC: requests, write strobe, next state, lane mask (v1 exception_ctrl)
  ---------------------------------------------------------------------------------------------
  exec_ctrl : process (all)
    variable v_next  : std_logic_vector(1 downto 0);
    variable v_busy  : std_logic;
    variable v_wb    : std_logic;
    variable v_req   : std_logic_vector(SPM_NUM-1 downto 0);
    variable v_we    : std_logic_vector(SPM_NUM-1 downto 0);
    variable v_tosc  : std_logic_vector(2*SPM_NUM-1 downto 0);
    variable v_ra0   : std_logic_vector(ADDR_WIDTH-1 downto 0);
    variable v_ra1   : std_logic_vector(ADDR_WIDTH-1 downto 0);
    variable v_wa    : std_logic_vector(ADDR_WIDTH-1 downto 0);

    procedure read_both is
    begin
      for i in 0 to SPM_NUM-1 loop
        if rs1_sc(i) = '1' then v_tosc(2*i)   := '1'; end if;
        if rs2_sc(i) = '1' then v_tosc(2*i+1) := '1'; end if;
      end loop;
      v_req := rs1_bank_i or rs2_bank_i;
      v_ra0 := AXI_RS1_lat(ADDR_WIDTH-1 downto 0);
      v_ra1 := AXI_RS2_lat(ADDR_WIDTH-1 downto 0);
    end procedure;

    procedure read_rs1 is
    begin
      for i in 0 to SPM_NUM-1 loop
        if rs1_sc(i) = '1' then v_tosc(2*i) := '1'; end if;
      end loop;
      v_req := rs1_bank_i;
      v_ra0 := AXI_RS1_lat(ADDR_WIDTH-1 downto 0);
    end procedure;

    procedure write_rd is
    begin
      if v_wb = '1' then
        v_we := rd_sc;
        v_wa := AXI_RD_lat;
      end if;
    end procedure;

  begin
    v_next := HDC_INIT;
    v_busy := '0';
    v_wb   := '0';
    v_req  := (others => '0');
    v_we   := (others => '0');
    v_tosc := (others => '0');
    v_ra0  := (others => '0');
    v_ra1  := (others => '0');
    v_wa   := (others => '0');

    if exec_i = '1' then
      -- 1. write strobe: one per opcode, ORed (v1 sets wb_ready in each opcode branch)
      if opcode_i(HVBUNDLE_bit_position) = '1' and bundle_wr_i = '1' then
        v_wb := '1';
      end if;
      if opcode_i(HVCLIP_bit_position) = '1' and clip_wr_i = '1' then
        v_wb := '1';
      end if;
      if opcode_i(HVBIND_bit_position) = '1' and bind_wr_i = '1' then
        v_wb := '1';
      end if;
      if opcode_i(HVSIM_bit_position) = '1' and sim_wr_i = '1' then
        v_wb := '1';
      end if;
      if opcode_i(HVPERM_bit_position) = '1' and perm_s1 = '1' then
        v_wb := '1';
      end if;
      if opcode_i(HVSEARCH_bit_position) = '1' and search_wr_i = '1' then
        v_wb := '1';                                                -- one write (check_writes)
      end if;

      -- 2. per opcode, in the v1 order (the last assignment wins): reads, end, write request
      if opcode_i(HVBUNDLE_bit_position) = '1' then
        if rd_more = '1' then
          read_both;
          v_next := HDC_EXEC; v_busy := '1';
        elsif wr_more = '0' then
          v_next := HDC_INIT;
        else
          v_next := HDC_EXEC; v_busy := '1';
        end if;
        write_rd;
      end if;

      if opcode_i(HVCLIP_bit_position) = '1' then
        if rd_more = '1' then
          read_rs1;
        end if;
        if wr_more = '1' then
          v_next := HDC_EXEC; v_busy := '1';
        end if;
        write_rd;
      end if;

      if opcode_i(HVBIND_bit_position) = '1' then
        if rd_more = '1' then
          read_both;
          v_next := HDC_EXEC; v_busy := '1';
        elsif wr_more = '0' then
          v_next := HDC_INIT;
        else
          v_next := HDC_EXEC; v_busy := '1';
        end if;
        write_rd;
      end if;

      if opcode_i(HVSIM_bit_position) = '1' then
        if s_more = '1' then
          read_both;
          v_next := HDC_EXEC; v_busy := '1';
        elsif wr_more = '0' then
          v_next := HDC_INIT;
        else
          v_next := HDC_EXEC; v_busy := '1';
        end if;
        write_rd;
      end if;

      if opcode_i(HVPERM_bit_position) = '1' then
        if rd_more = '1' and perm_ready = '1' then
          read_rs1;
        end if;
        if wr_more = '1' then
          v_next := HDC_EXEC; v_busy := '1';
        else
          v_next := HDC_INIT;
        end if;
        write_rd;
      end if;

      -- MEMLD, MEMSTR: the transfer runs in hdc_stream_if; the instruction lasts as long as it
      if opcode_i(HVMEMLD_bit_position) = '1' or opcode_i(HVMEMSTR_bit_position) = '1' then
        if strm_busy_i = '1' then
          v_next := HDC_EXEC; v_busy := '1';
        end if;
      end if;

      if opcode_i(HVSEARCH_bit_position) = '1' then
        if s_more = '1' then
          read_both;
        end if;
        if wr_more = '1' then
          v_next := HDC_EXEC; v_busy := '1';
        else
          v_next := HDC_INIT;
        end if;
        write_rd;
      end if;

    end if;

    next_state_o  <= v_next;
    busy_o        <= v_busy;
    wb_ready      <= v_wb;
    sci_req       <= v_req;
    sci_we        <= v_we;
    spm_to_sc_o   <= v_tosc;
    spm_raddr0_o  <= v_ra0;
    spm_raddr1_o  <= v_ra1;
    waddr         <= v_wa;
  end process;

  -- Lane write mask: a register of the instruction (P10). The scratchpad uses it only with a
  -- write request (spm_we_o), so it needs no gate. Until P10 it was computed at every write
  -- from the bytes left to write and the lanes of the write address (v1 exception_ctrl, where
  -- HVSIZE could end inside a row): since P4.2.4 HVSIZE is a whole number of rows and every
  -- address is row-aligned, so that computation always gave all lanes, or for the one word of
  -- SIM and SEARCH the lane of RD. check_writes asserts the conditions that make it so.
  spm_we_word_o <= wmask;

  gnt         <= or sci_req;
  s_simsearch <= opcode_i(HVSIM_bit_position) or opcode_i(HVSEARCH_bit_position);
  s_more      <= more_r;                                      -- s_class /= s_classes
  t_last      <= last_r;                                      -- s_row = s_rows - 1
  t_final     <= last_r and cls_last_r;                       -- ... and s_class = s_classes - 1
  v_rows      <= resize(unsigned(hvsize_i(31 downto ROW_LSB)), ROWS_W);   -- whole rows (checked)
  spm_req_o   <= sci_req;
  spm_we_o    <= sci_we;
  spm_waddr_o <= waddr;

  ---------------------------------------------------------------------------------------------
  -- Pointers and counters (v1 exec_ctrl). Loaded in every INIT cycle, updated in EXEC.
  ---------------------------------------------------------------------------------------------
  counters : process (clk_i, rst_ni)
    variable v_write, v_read, v_classes : unsigned(31 downto 0);
  begin
    if rst_ni = '0' then
      rs1_sc          <= (others => '0');
      rs2_sc          <= (others => '0');
      rd_sc           <= (others => '0');
      AXI_RS1_lat     <= (others => '0');
      AXI_RS2_lat     <= (others => '0');
      AXI_RD_lat      <= (others => '0');
      HVSIZE_READ     <= (others => '0');
      HVSIZE_WRITE    <= (others => '0');
      s_row           <= (others => '0');
      s_rows          <= (others => '0');
      s_class         <= (others => '0');
      s_classes       <= (others => '0');
      s_head          <= (others => '0');
      perm_rows       <= (others => '0');
      perm_k          <= (others => '0');
      perm_rem        <= (others => '0');
      perm_steps      <= 0;
      perm_ready      <= '0';
      perm_dst        <= (others => '0');
      bundle_sub      <= 0;
      wmask           <= (others => '1');
      rd_more         <= '0';
      wr_more         <= '0';
      more_r          <= '0';
      last_r          <= '0';
      cls_last_r      <= '0';
      rows_one        <= '0';
    elsif rising_edge(clk_i) then
      case state_i is
        when HDC_INIT =>
          -- RD; for PERM shifted by k' = k mod R rows when k < R (otherwise once k mod R is known)
          perm_rows  <= v_rows;
          perm_k     <= unsigned(rs2_i);
          perm_rem   <= (others => '0');
          perm_steps <= 0;
          perm_dst   <= resize(unsigned(rs2_i), perm_dst'length);
          if instr_rep_i(HVPERM_bit_position) = '1' and perm_near = '1' then
            perm_ready <= '1';
            AXI_RD_lat <= std_logic_vector(perm_rd_k);
          else
            perm_ready <= not instr_rep_i(HVPERM_bit_position);
            AXI_RD_lat <= rd_i(ADDR_WIDTH-1 downto 0);
          end if;
          bundle_sub <= 0;

          -- lane write mask: one word at the lane of RD (SIM, SEARCH), whole rows otherwise
          if instr_rep_i(HVSIM_bit_position) = '1' or instr_rep_i(HVSEARCH_bit_position) = '1' then
            wmask <= (others => '0');
            wmask(to_integer(unsigned(rd_i(SIMD_BITS+1 downto 0))) / 4) <= '1';
          else
            wmask <= (others => '1');
          end if;

          rs1_sc <= rs1_dec_i;                                      -- banks of the issue cycle
          rs2_sc <= rs2_dec_i;
          rd_sc  <= rd_dec_i;

          -- bytes to write
          if instr_rep_i(HVBUNDLE_bit_position) = '1' then
            v_write := resize(unsigned(hvsize_i) * DATA_WIDTH/COUNTERS_NUMBER, v_write'length);
          elsif instr_rep_i(HVSIM_bit_position) = '1' then
            v_write := to_unsigned(4, v_write'length);
          elsif instr_rep_i(HVSEARCH_bit_position) = '1' then
            v_write := to_unsigned(4, v_write'length);
          else
            v_write := unsigned(hvsize_i);
          end if;
          HVSIZE_WRITE <= std_logic_vector(v_write);
          wr_more      <= '1' when v_write /= 0 else '0';

          -- read pointers and bytes to read
          AXI_RS1_lat <= rs1_i;
          AXI_RS2_lat <= rs2_i;
          if instr_rep_i(HVBUNDLE_bit_position) = '1' or instr_rep_i(HVCLIP_bit_position) = '1' then
            v_read := resize(unsigned(hvsize_i) * DATA_WIDTH/COUNTERS_NUMBER, v_read'length);
          else
            v_read := unsigned(hvsize_i);
          end if;
          HVSIZE_READ <= std_logic_vector(v_read);
          rd_more     <= '1' when v_read /= 0 else '0';
          -- SIM and SEARCH: R rows per class, C classes (HVCLASS for SEARCH, 1 for SIM)
          s_row     <= (others => '0');
          s_rows    <= v_rows;
          s_class   <= (others => '0');
          s_head    <= rs1_i;
          if instr_rep_i(HVSEARCH_bit_position) = '1' then
            v_classes := unsigned(hvclass_i);
          elsif instr_rep_i(HVSIM_bit_position) = '1' then
            v_classes := to_unsigned(1, v_classes'length);
          else
            v_classes := (others => '0');
          end if;
          s_classes  <= v_classes;
          -- the flags of s_row = 0, s_class = 0 (modulo 2**width, as the compares)
          more_r     <= '1' when v_classes /= 0 else '0';
          cls_last_r <= '1' when v_classes = 1 else '0';
          last_r     <= '1' when v_rows = 1 else '0';
          rows_one   <= '1' when v_rows = 1 else '0';

        when HDC_EXEC =>
          rs1_sc <= rs1_bank_i;                                     -- re-latched (constant in EXEC)
          rs2_sc <= rs2_bank_i;
          rd_sc  <= rd_bank_i;

          -- PERM with k >= R: k mod R by restoring division, one bit of k per cycle; then the
          -- write pointer starts at row k mod R of RD
          if opcode_i(HVPERM_bit_position) = '1' and perm_ready = '0' then
            if perm_steps < 32 then
              if (perm_rem(perm_rem'high-1 downto 0) & perm_k(31)) >= ('0' & perm_rows) then
                perm_rem <= (perm_rem(perm_rem'high-1 downto 0) & perm_k(31)) - ('0' & perm_rows);
              else
                perm_rem <= perm_rem(perm_rem'high-1 downto 0) & perm_k(31);
              end if;
              perm_k     <= perm_k(30 downto 0) & '0';
              perm_steps <= perm_steps + 1;
            else
              perm_ready <= '1';
              perm_dst   <= resize(perm_rem, perm_dst'length);
              AXI_RD_lat <= std_logic_vector(unsigned(rd_i(ADDR_WIDTH-1 downto 0))
                            + shift_left(resize(perm_rem, ADDR_WIDTH), ROW_LSB));
            end if;
          end if;

          -- write side
          if wb_ready = '1' then
            if opcode_i(HVPERM_bit_position) = '1' then
              -- PERM: destination row (r + k') mod R; back to RD after the last row of RD
              if perm_dst = perm_rows - 1 then
                AXI_RD_lat <= rd_i(ADDR_WIDTH-1 downto 0);
                perm_dst   <= (others => '0');
              else
                AXI_RD_lat <= std_logic_vector(unsigned(AXI_RD_lat) + SIMD_RD_BYTES);
                perm_dst   <= perm_dst + 1;
              end if;
            else
              AXI_RD_lat <= std_logic_vector(unsigned(AXI_RD_lat) + SIMD_RD_BYTES);
            end if;
            if to_integer(unsigned(HVSIZE_WRITE)) >= SIMD_RD_BYTES then
              HVSIZE_WRITE <= std_logic_vector(unsigned(HVSIZE_WRITE) - SIMD_RD_BYTES);
            else
              HVSIZE_WRITE <= (others => '0');
            end if;
            wr_more <= '1' when unsigned(HVSIZE_WRITE) > SIMD_RD_BYTES else '0';
          end if;

          -- read pointers: SIM and SEARCH step row by row and class by class (the query
          -- pointer goes back to its first row after the last row of every class)
          if s_simsearch = '1' and gnt = '1' then
            AXI_RS2_lat <= std_logic_vector(unsigned(AXI_RS2_lat) + SIMD_RD_BYTES);
            if t_last = '1' then
              s_row       <= (others => '0');
              s_class     <= s_class + 1;
              AXI_RS1_lat <= s_head;
              -- next row: row 0 of class s_class + 1
              last_r      <= rows_one;
              more_r      <= not cls_last_r;
              cls_last_r  <= '1' when s_class + 2 = s_classes else '0';
            else
              s_row       <= s_row + 1;
              AXI_RS1_lat <= std_logic_vector(unsigned(AXI_RS1_lat) + SIMD_RD_BYTES);
              last_r      <= '1' when s_row + 2 = s_rows else '0';
            end if;
          end if;
          if s_simsearch = '0' and to_integer(unsigned(HVSIZE_READ)) >= SIMD_RD_BYTES and gnt = '1' then
            AXI_RS1_lat <= std_logic_vector(unsigned(AXI_RS1_lat) + SIMD_RD_BYTES);

            if opcode_i(HVBUNDLE_bit_position) = '1' then
              -- BUNDLE: the hypervector row serves CB counter rows (counted on the reads)
              if bundle_sub = COUNTER_BITS - 1 then
                bundle_sub  <= 0;
                AXI_RS2_lat <= std_logic_vector(unsigned(AXI_RS2_lat) + SIMD_RD_BYTES);
              else
                bundle_sub  <= bundle_sub + 1;
              end if;
            else
              AXI_RS2_lat <= std_logic_vector(unsigned(AXI_RS2_lat) + SIMD_RD_BYTES);
            end if;

          end if;

          -- bytes left to read (BIND, BUNDLE, CLIP, PERM)
          if gnt = '1' and s_simsearch = '0' then
            if to_integer(unsigned(HVSIZE_READ)) >= SIMD_RD_BYTES then
              HVSIZE_READ <= std_logic_vector(unsigned(HVSIZE_READ) - SIMD_RD_BYTES);
            else
              HVSIZE_READ <= (others => '0');
            end if;
            rd_more <= '1' when unsigned(HVSIZE_READ) > SIMD_RD_BYTES else '0';
          end if;

        when others =>
          null;
      end case;
    end if;
  end process;

  -- What makes the register mask exact (simulation only): a core write always has a whole row
  -- left to write, except the single word of SIM and SEARCH (HVSIZE_WRITE = 4).
  check_writes : process (clk_i)
  begin
    if rising_edge(clk_i) then
      if rst_ni = '1' and wb_ready = '1' then
        if opcode_i(HVSIM_bit_position) = '1' or opcode_i(HVSEARCH_bit_position) = '1' then
          assert unsigned(HVSIZE_WRITE) = 4
            report "hdc_sequencer: SIM/SEARCH write with HVSIZE_WRITE /= 4" severity failure;
        else
          assert unsigned(HVSIZE_WRITE) >= SIMD_RD_BYTES
            report "hdc_sequencer: a write with less than a row left" severity failure;
        end if;
      end if;
    end if;
  end process;

  -- PERM with k < R starts writing at row k of RD: k < R (32-bit compare with HVSIZE / row) and
  -- RD + k rows, computed from the operands one cycle ahead (P10: in the INIT cycle itself the
  -- path register file -> compare -> RD pointer had 12 levels). INIT uses them only in the
  -- issue cycle t0, where they come from the operands of t0-1: the same values, because the
  -- register file stores no operand in the cycle before an INSTR write (the rule hdc_issue's
  -- operand checks rely on, asserted there), and in t0-1 the core is in INIT (an INSTR written
  -- while it runs is rejected), so the operand view is the register file in both cycles.
  perm_ahead : process (clk_i, rst_ni)
  begin
    if rst_ni = '0' then
      perm_near <= '0';
      perm_rd_k <= (others => '0');
    elsif rising_edge(clk_i) then
      perm_near <= '1' when unsigned(rs2_i) < v_rows else '0';
      perm_rd_k <= unsigned(rd_i(ADDR_WIDTH-1 downto 0))
                   + shift_left(unsigned(rs2_i(ADDR_WIDTH-1 downto 0)), ROW_LSB);
    end if;
  end process;

  -- What makes perm_ahead exact (simulation only): the values INIT loads in the issue cycle t0
  -- are k < R and RD + k rows of the operands of t0. Checked in t1, the first EXEC cycle, where
  -- the operand view shows the operands captured in t0, against the values perm_ahead held in t0.
  check_perm_ahead : process (clk_i)
    variable near_t0 : std_logic := '0';
    variable rd_k_t0 : unsigned(ADDR_WIDTH-1 downto 0) := (others => '0');
    variable init_t0 : boolean := false;
  begin
    if rising_edge(clk_i) then
      if rst_ni = '1' and init_t0 and state_i = HDC_EXEC then
        assert (near_t0 = '1') = (unsigned(rs2_i) < v_rows) and
               rd_k_t0 = unsigned(rd_i(ADDR_WIDTH-1 downto 0))
                         + shift_left(unsigned(rs2_i(ADDR_WIDTH-1 downto 0)), ROW_LSB)
          report "hdc_sequencer: perm_ahead differs from the operands of the issue cycle"
          severity failure;
      end if;
      near_t0 := perm_near;
      rd_k_t0 := perm_rd_k;
      init_t0 := rst_ni = '1' and state_i = HDC_INIT;
    end if;
  end process;

  -- The end flags are the compares they replace, in every cycle (the counters and the flags
  -- load together in INIT and step together in EXEC); simulation only.
  check_flags : process (clk_i)
  begin
    if rising_edge(clk_i) then
      if rst_ni = '1' then
        assert rd_more = (or HVSIZE_READ) and wr_more = (or HVSIZE_WRITE) and
               more_r = (or std_logic_vector(s_class xor s_classes)) and
               (last_r = '1') = (s_row = s_rows - 1) and
               (cls_last_r = '1') = (s_class = s_classes - 1) and
               (rows_one = '1') = (s_rows = 1)
          report "hdc_sequencer: an end flag differs from its counters" severity failure;
        assert exec_i = '0' or opcode_i = instr_rep_i
          report "hdc_sequencer: the latched opcode differs from the captured one in EXEC"
          severity failure;
      end if;
    end if;
  end process;

  ---------------------------------------------------------------------------------------------
  -- Read strobes: a row requested in cycle t reaches the read register in t+SPM_READ_LATENCY
  -- (v1 pipeline_ctrl, latency 2). SEARCH uses the SIM strobe.
  ---------------------------------------------------------------------------------------------
  strobes : process (clk_i, rst_ni)
  begin
    if rst_ni = '0' then
      gnt_dly     <= (others => '0');
      tag_last_d  <= (others => '0');
      tag_final_d <= (others => '0');
      tag_index_d <= (others => (others => '0'));
      bundle_s1 <= '0';
      bind_s1   <= '0';
      sim_s1    <= '0';
      clip_s1   <= '0';
      perm_s1   <= '0';
    elsif rising_edge(clk_i) then
      gnt_dly   <= gnt & gnt_dly(1 to SPM_READ_LATENCY-2);
      -- the tags of the row read in this cycle, delayed like its data
      tag_last_d(1)  <= gnt and t_last;
      tag_final_d(1) <= gnt and t_final;
      tag_index_d(1) <= s_class;
      for k in 2 to SPM_READ_LATENCY loop
        tag_last_d(k)  <= tag_last_d(k-1);
        tag_final_d(k) <= tag_final_d(k-1);
        tag_index_d(k) <= tag_index_d(k-1);
      end loop;
      bundle_s1 <= gnt_lat and bundle_en_i;
      bind_s1   <= gnt_lat and bind_en_i;
      sim_s1    <= gnt_lat and sim_en_i;
      clip_s1   <= gnt_lat and clip_en_i;
      perm_s1   <= gnt_lat and perm_en_i;
    end if;
  end process;

  gnt_lat <= gnt_dly(SPM_READ_LATENCY-1);

  bundle_valid_o <= bundle_s1;
  bind_valid_o   <= bind_s1;
  sim_valid_o    <= sim_s1;
  clip_valid_o   <= clip_s1;
  tag_last_o     <= tag_last_d(SPM_READ_LATENCY);
  tag_final_o    <= tag_final_d(SPM_READ_LATENCY);
  tag_index_o    <= std_logic_vector(tag_index_d(SPM_READ_LATENCY));

  ---------------------------------------------------------------------------------------------
  -- Operand gates of the functional units: open in EXEC for the latched opcode (v1 mappings;
  -- its extra condition, opcode /= 0 or busy in the previous cycle, holds in every EXEC cycle).
  -- That is exactly when hdc_issue arms the unit: its enable register is set by the accept of
  -- the issue cycle (the first EXEC cycle follows it) and cleared after the cycle in which busy
  -- falls (the last EXEC cycle). Since P10 the gates are those registers, which drive the
  -- operand gates of SIMD x 32 bits directly instead of through state AND opcode;
  -- check_gates compares the two in every cycle (simulation).
  ---------------------------------------------------------------------------------------------
  fu_gate      <= '1' when state_i = HDC_EXEC else '0';
  bundle_sel_o <= bundle_en_i;
  bind_sel_o   <= bind_en_i;
  clip_sel_o   <= clip_en_i;
  sim_sel_o    <= sim_en_i;                                 -- armed for SIM and SEARCH

  check_gates : process (clk_i)
  begin
    if rising_edge(clk_i) then
      assert rst_ni = '0' or
             (bundle_en_i = (fu_gate and opcode_i(HVBUNDLE_bit_position)) and
              bind_en_i   = (fu_gate and opcode_i(HVBIND_bit_position)) and
              clip_en_i   = (fu_gate and opcode_i(HVCLIP_bit_position)) and
              sim_en_i    = (fu_gate and (opcode_i(HVSIM_bit_position) or
                                          opcode_i(HVSEARCH_bit_position))))
        report "hdc_sequencer: an arming register differs from EXEC and the opcode"
        severity failure;
    end if;
  end process;

  ---------------------------------------------------------------------------------------------
  -- Write data: in EXEC, the result of the FU of the latched opcode, or for PERM the row just
  -- read (v1 mappings; zero in INIT).
  ---------------------------------------------------------------------------------------------
  write_data : process (all)
  begin
    wdata <= (others => '0');
    if state_i = HDC_EXEC then
      if opcode_i(HVBUNDLE_bit_position) = '1' then
        wdata <= bundle_res_i;
      elsif opcode_i(HVBIND_bit_position) = '1' then
        wdata <= bind_res_i;
      elsif opcode_i(HVSIM_bit_position) = '1' then
        wdata <= sim_res_i;
      elsif opcode_i(HVCLIP_bit_position) = '1' then
        wdata <= clip_res_i;
      elsif opcode_i(HVPERM_bit_position) = '1' then
        wdata <= spm_rdata0_i;
      elsif opcode_i(HVSEARCH_bit_position) = '1' then
        wdata <= search_res_i;
      end if;
    end if;
  end process;

  spm_wdata_o <= wdata;

end architecture;
