-- SPDX-License-Identifier: Apache-2.0
-- Copyright (c) 2025-2026 Rocco Martino
--
-- Core of the accelerator: issue stage, sequencer, functional units, scratchpad and stream
-- engines (block diagram: docs/microarchitecture.md section 2.2). The performance counters are
-- in the register file (P4.2.9).
--
-- SEARCH chains two functional units: hdc_fu_sim computes the distance of each class and
-- hdc_fu_search keeps the nearest one, so the popcount is not duplicated.
--
-- hdc_issue captures the operands when it accepts an instruction (P4.2.1): while the
-- instruction runs, nothing else in the core reads the register file.

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

use work.hdc_pkg.all;

entity hdc_core is
  generic (
    SPM_NUM      : positive := 4;
    ADDR_WIDTH   : positive := 16;
    SIMD         : positive := 1;
    COUNTER_BITS : positive := 4
  );
  port (
    clk_i             : in  std_logic;
    rst_ni            : in  std_logic;
    -- register file
    hvsize_i          : in  std_logic_vector(31 downto 0);
    rs1_i             : in  std_logic_vector(31 downto 0);
    rs2_i             : in  std_logic_vector(31 downto 0);
    rd_i              : in  std_logic_vector(31 downto 0);
    instr_i           : in  std_logic_vector(7 downto 0);
    instr_rep_i       : in  std_logic_vector(7 downto 0);
    hvclass_i         : in  std_logic_vector(31 downto 0);
    rsize_i           : in  std_logic_vector(31 downto 0);
    wsize_i           : in  std_logic_vector(31 downto 0);
    -- status
    status_busy_o     : out std_logic;                  -- STATUS.busy
    running_o         : out std_logic;                  -- an accepted instruction runs
    exc_set_o         : out std_logic;                  -- an exception (pulse)
    exc_code_o        : out std_logic_vector(15 downto 0);
    exc_info_o        : out std_logic_vector(11 downto 0);
    overflow_set_o    : out std_logic;                  -- a BUNDLE counter wrapped (pulse)
    search_set_o      : out std_logic;                  -- a SEARCH writes its result (pulse)
    search_dist_o     : out std_logic_vector(31 downto 0);
    search_idx_o      : out std_logic_vector(31 downto 0);
    done_set_o        : out std_logic;                  -- an instruction ended (pulse)
    load_store_busy_o : out std_logic;
    -- AXI4-Stream
    s_axis_tdata_i    : in  std_logic_vector(32*SIMD-1 downto 0);
    s_axis_tvalid_i   : in  std_logic;
    s_axis_tready_o   : out std_logic;
    s_axis_tlast_i    : in  std_logic;
    m_axis_tdata_o    : out std_logic_vector(32*SIMD-1 downto 0);
    m_axis_tvalid_o   : out std_logic;
    m_axis_tready_i   : in  std_logic;
    m_axis_tlast_o    : out std_logic
  );
end entity;

architecture rtl of hdc_core is

  constant ROW : natural := 32*SIMD;

  -- issue
  signal state                                     : std_logic_vector(1 downto 0);
  signal exec, busy                                : std_logic;
  signal opcode                                    : std_logic_vector(7 downto 0);
  signal rs1_bank, rs2_bank, rd_bank               : std_logic_vector(SPM_NUM-1 downto 0);
  signal rs1_dec, rs2_dec, rd_dec                  : std_logic_vector(SPM_NUM-1 downto 0);
  signal c_hvsize, c_rs1, c_rs2, c_rd, c_hvclass   : std_logic_vector(31 downto 0);
  signal cap_rs2                                   : std_logic_vector(31 downto 0);
  signal c_instr_rep                               : std_logic_vector(7 downto 0);
  signal bundle_en, bind_en, sim_en, clip_en, perm_en, search_en : std_logic;
  signal seq_next                                  : std_logic_vector(1 downto 0);
  signal seq_busy                                  : std_logic;
  signal strm_start, strm_rd, strm_wr              : std_logic;
  signal strm_rd_addr, strm_wr_addr               : std_logic_vector(ADDR_WIDTH-1 downto 0);
  signal strm_rd_size, strm_wr_size               : std_logic_vector(ADDR_WIDTH downto 0);
  signal strm_busy, strm_tlast_error              : std_logic;
  signal strm_rd_sel, strm_wr_sel                  : std_logic_vector(SPM_NUM-1 downto 0);
  -- sequencer <-> scratchpad
  signal spm_req, spm_we                           : std_logic_vector(SPM_NUM-1 downto 0);
  signal spm_to_sc                                 : std_logic_vector(2*SPM_NUM-1 downto 0);
  signal spm_raddr0, spm_raddr1, spm_waddr         : std_logic_vector(ADDR_WIDTH-1 downto 0);
  signal spm_we_word                               : std_logic_vector(SIMD-1 downto 0);
  signal spm_wdata, rdata0, rdata1                 : std_logic_vector(ROW-1 downto 0);
  -- sequencer <-> functional units
  signal bundle_valid, bind_valid, sim_valid, clip_valid : std_logic;
  signal bundle_sel, bind_sel, sim_sel, clip_sel   : std_logic;
  signal tag_last, tag_final                       : std_logic;
  signal tag_index                                 : std_logic_vector(31 downto 0);
  signal bundle_res, bind_res, sim_res, clip_res, search_res : std_logic_vector(ROW-1 downto 0);
  signal bundle_wr, bind_wr, sim_wr, clip_wr, search_wr : std_logic;
  signal start                                     : std_logic;   -- accept pulse
  signal fu_start                                  : std_logic := '0';   -- the same, one cycle later
  signal dist_valid, dist_end, dist_final         : std_logic;
  signal dist_index                                : std_logic_vector(31 downto 0);
  -- stream engines <-> scratchpad
  signal st_rsel, st_wsel                          : std_logic_vector(SPM_NUM-1 downto 0);
  signal st_ren, st_wen, st_rhit                   : std_logic;
  signal st_raddr, st_waddr                        : std_logic_vector(ADDR_WIDTH-1 downto 0);
  signal st_rdata, st_wdata                        : std_logic_vector(ROW-1 downto 0);
  -- simulation only (check_read_data): the read data registers hold a row read in the cycle before
  signal rdata0_read, rdata1_read                  : std_logic;

begin

  u_issue : entity work.hdc_issue
    generic map (SPM_NUM => SPM_NUM, ADDR_WIDTH => ADDR_WIDTH, SIMD => SIMD,
                 COUNTER_BITS => COUNTER_BITS)
    port map (
      clk_i => clk_i, rst_ni => rst_ni,
      hvsize_i => hvsize_i, rs1_i => rs1_i, rs2_i => rs2_i, rd_i => rd_i, hvclass_i => hvclass_i,
      instr_i => instr_i, instr_rep_i => instr_rep_i, rsize_i => rsize_i, wsize_i => wsize_i,
      hvsize_o => c_hvsize, rs1_o => c_rs1, rs2_o => c_rs2, rd_o => c_rd, hvclass_o => c_hvclass,
      rs2_cap_o => cap_rs2,
      instr_rep_o => c_instr_rep,
      seq_next_i => seq_next, seq_busy_i => seq_busy,
      state_o => state, exec_o => exec, busy_o => busy, 
      status_busy_o => status_busy_o, running_o => running_o, done_set_o => done_set_o,
      start_o => start,
      opcode_o => opcode, exc_set_o => exc_set_o, exc_code_o => exc_code_o,
      exc_info_o => exc_info_o,
      rs1_bank_o => rs1_bank, rs2_bank_o => rs2_bank, rd_bank_o => rd_bank,
      rs1_dec_o => rs1_dec, rs2_dec_o => rs2_dec, rd_dec_o => rd_dec,
      bundle_en_o => bundle_en, bind_en_o => bind_en, sim_en_o => sim_en,
      clip_en_o => clip_en, perm_en_o => perm_en, search_en_o => search_en,
      strm_start_o => strm_start,
      strm_rd_o => strm_rd, strm_rd_addr_o => strm_rd_addr, strm_rd_sel_o => strm_rd_sel,
      strm_rd_size_o => strm_rd_size,
      strm_wr_o => strm_wr, strm_wr_addr_o => strm_wr_addr, strm_wr_sel_o => strm_wr_sel,
      strm_wr_size_o => strm_wr_size,
      strm_busy_i => strm_busy, strm_tlast_error_i => strm_tlast_error);

  u_sequencer : entity work.hdc_sequencer
    generic map (SPM_NUM => SPM_NUM, ADDR_WIDTH => ADDR_WIDTH, SIMD => SIMD,
                 COUNTER_BITS => COUNTER_BITS)
    port map (
      clk_i => clk_i, rst_ni => rst_ni,
      hvsize_i => c_hvsize, hvclass_i => c_hvclass, rs1_i => c_rs1, rs2_i => c_rs2, rd_i => c_rd,
      instr_rep_i => c_instr_rep,
      state_i => state, exec_i => exec, opcode_i => opcode,
      rs1_bank_i => rs1_bank, rs2_bank_i => rs2_bank, rd_bank_i => rd_bank,
      rs1_dec_i => rs1_dec, rs2_dec_i => rs2_dec, rd_dec_i => rd_dec,
      bundle_en_i => bundle_en, bind_en_i => bind_en, sim_en_i => sim_en,
      clip_en_i => clip_en, perm_en_i => perm_en, strm_busy_i => strm_busy,
      next_state_o => seq_next, busy_o => seq_busy,
      spm_req_o => spm_req, spm_to_sc_o => spm_to_sc, spm_raddr0_o => spm_raddr0,
      spm_raddr1_o => spm_raddr1, spm_we_o => spm_we, spm_we_word_o => spm_we_word,
      spm_waddr_o => spm_waddr, spm_wdata_o => spm_wdata, spm_rdata0_i => rdata0,
      bundle_valid_o => bundle_valid, bind_valid_o => bind_valid, sim_valid_o => sim_valid,
      clip_valid_o => clip_valid,
      bundle_sel_o => bundle_sel, bind_sel_o => bind_sel, sim_sel_o => sim_sel,
      clip_sel_o => clip_sel,
      tag_last_o => tag_last, tag_final_o => tag_final, tag_index_o => tag_index,
      bundle_res_i => bundle_res, bind_res_i => bind_res, sim_res_i => sim_res,
      clip_res_i => clip_res, search_res_i => search_res,
      bundle_wr_i => bundle_wr, bind_wr_i => bind_wr, sim_wr_i => sim_wr, clip_wr_i => clip_wr,
      search_wr_i => search_wr);

  -- The functional units restart (BUNDLE step counter, SIM sums, SEARCH best distance) one cycle
  -- after the issue cycle t0 (P10): the accept of t0 comes from the selected operand check and
  -- fanned out to their 32*SIMD-bit state (the issue pulse -> SIM lane sums, 5 levels, +0.43 ns
  -- in the 100 MHz build at SIMD 16). The first row of an instruction reaches a unit in t0 + 3
  -- at the earliest (read request in t1, the read latency, the read strobe), and the rows of
  -- the previous instruction are done before t0 (it ends after its last write), so the unit
  -- state at every row is the same.
  fu_start_reg : process (clk_i, rst_ni)
  begin
    if rst_ni = '0' then
      fu_start <= '0';
    elsif rising_edge(clk_i) then
      fu_start <= start;
      assert not ((start = '1' or fu_start = '1') and
                  (bundle_valid = '1' or sim_valid = '1' or dist_valid = '1'))
        report "hdc_core: a row reaches a functional unit before it restarts" severity failure;
    end if;
  end process;

  u_fu_bind : entity work.hdc_fu_bind
    generic map (SIMD => SIMD, COUNTER_BITS => COUNTER_BITS)
    port map (
      clk_i => clk_i, rst_ni => rst_ni, start_i => '0', en_i => bind_en, sel_i => bind_sel,
      valid_i => bind_valid, last_i => '0', scalar_i => (others => '0'),
      a_i => rdata0, b_i => rdata1, result_o => bind_res, valid_o => bind_wr, done_o => open);

  u_fu_bundle : entity work.hdc_fu_bundle
    generic map (SIMD => SIMD, COUNTER_BITS => COUNTER_BITS)
    port map (
      clk_i => clk_i, rst_ni => rst_ni, start_i => fu_start, en_i => bundle_en, sel_i => bundle_sel,
      valid_i => bundle_valid, last_i => '0', scalar_i => (others => '0'),
      a_i => rdata0, b_i => rdata1, result_o => bundle_res, valid_o => bundle_wr, done_o => open,
      overflow_o => overflow_set_o);

  -- CLIP takes N from the capture register itself, not from the operand view (P10): the view
  -- is the register file in INIT, where the gate of the unit is closed (N gated to 0), and the
  -- captured value in EXEC, so the unit sees the same N in every cycle, without the path from
  -- the RS2 register of the register file through the view multiplexer to its comparators.
  u_fu_clip : entity work.hdc_fu_clip
    generic map (SIMD => SIMD, COUNTER_BITS => COUNTER_BITS)
    port map (
      clk_i => clk_i, rst_ni => rst_ni, start_i => '0', en_i => clip_en, sel_i => clip_sel,
      valid_i => clip_valid, last_i => '0', scalar_i => cap_rs2,    -- N: RS2 captured at issue
      a_i => rdata0, b_i => rdata1, result_o => clip_res, valid_o => clip_wr, done_o => open);

  -- The distance of a vector or class of a bank has at most 8 * 2**ADDR_WIDTH bits set: SIM
  -- adds its lanes on ADDR_WIDTH + 4 bits (P10), zero-extended to 32 on its result.
  u_fu_sim : entity work.hdc_fu_sim
    generic map (SIMD => SIMD, COUNTER_BITS => COUNTER_BITS,
                 DIST_BITS => minimum(ADDR_WIDTH + 4, SIMILARITY_BITS))
    port map (
      clk_i => clk_i, rst_ni => rst_ni, start_i => fu_start, en_i => sim_en, sel_i => sim_sel,
      valid_i => sim_valid, last_i => tag_last, final_i => tag_final, scalar_i => tag_index,
      a_i => rdata0, b_i => rdata1, result_o => sim_res, valid_o => sim_wr, done_o => open,
      dist_valid_o => dist_valid, dist_end_o => dist_end, dist_final_o => dist_final,
      dist_index_o => dist_index);

  -- SEARCH follows the distance of hdc_fu_sim and the tags that travel with it.
  u_fu_search : entity work.hdc_fu_search
    generic map (SIMD => SIMD, COUNTER_BITS => COUNTER_BITS)
    port map (
      clk_i => clk_i, rst_ni => rst_ni, start_i => fu_start, en_i => search_en, sel_i => '0',
      valid_i => dist_valid, last_i => dist_end, final_i => dist_final, scalar_i => dist_index,
      a_i => sim_res, b_i => (others => '0'), result_o => search_res, valid_o => search_wr,
      done_o => open, dist_o => search_dist_o, index_o => search_idx_o);

  search_set_o <= search_wr;

  u_spm : entity work.hdc_spm
    generic map (SPM_NUM => SPM_NUM, SIMD => SIMD, ADDR_WIDTH => ADDR_WIDTH)
    port map (
      clk_i => clk_i, rst_ni => rst_ni,
      req_i => spm_req, to_sc_i => spm_to_sc, raddr0_i => spm_raddr0, raddr1_i => spm_raddr1,
      we_i => spm_we, we_word_i => spm_we_word, waddr_i => spm_waddr, wdata_i => spm_wdata,
      rdata0_o => rdata0, rdata1_o => rdata1, rd_gnt_o => open, wr_gnt_o => open,
      rdata0_read_o => rdata0_read, rdata1_read_o => rdata1_read,
      strm_rsel_i => st_rsel, strm_ren_i => st_ren, strm_raddr_i => st_raddr,
      strm_rhit_o => st_rhit, strm_rdata_o => st_rdata,
      strm_wsel_i => st_wsel, strm_wen_i => st_wen, strm_waddr_i => st_waddr,
      strm_wdata_i => st_wdata);

  u_stream : entity work.hdc_stream_if
    generic map (SPM_NUM => SPM_NUM, SIMD => SIMD, ADDR_WIDTH => ADDR_WIDTH)
    port map (
      clk_i => clk_i, rst_ni => rst_ni,
      start_i => strm_start,
      rd_i => strm_rd, rd_addr_i => strm_rd_addr, rd_sel_i => strm_rd_sel, rd_size_i => strm_rd_size,
      wr_i => strm_wr, wr_addr_i => strm_wr_addr, wr_sel_i => strm_wr_sel, wr_size_i => strm_wr_size,
      s_axis_tdata_i => s_axis_tdata_i, s_axis_tvalid_i => s_axis_tvalid_i,
      s_axis_tready_o => s_axis_tready_o, s_axis_tlast_i => s_axis_tlast_i,
      m_axis_tdata_o => m_axis_tdata_o, m_axis_tvalid_o => m_axis_tvalid_o,
      m_axis_tready_i => m_axis_tready_i, m_axis_tlast_o => m_axis_tlast_o,
      spm_rsel_o => st_rsel, spm_ren_o => st_ren, spm_raddr_o => st_raddr,
      spm_rhit_i => st_rhit, spm_rdata_i => st_rdata,
      spm_wsel_o => st_wsel, spm_wen_o => st_wen, spm_waddr_o => st_waddr,
      spm_wdata_o => st_wdata,
      busy_o => strm_busy, tlast_error_o => strm_tlast_error);

  load_store_busy_o <= strm_busy;

  -- What makes the P10 changes of the core exact (simulation only):
  --   * CLIP reads N from the capture register: whenever the unit is armed, the operand view is
  --     that register (the view of the sequencer and the other units);
  --   * the read data registers have no reset and no enable (hdc_spm): every row a unit takes
  --     (its read strobe; the PERM write) is a row read from a bank, two cycles after its request,
  --     never what the registers hold during or right after a reset.
  check_core : process (clk_i)
  begin
    if rising_edge(clk_i) then
      if rst_ni = '1' then
        assert clip_en = '0' or c_rs2 = cap_rs2
          report "hdc_core: CLIP armed while the operand view differs from the captured RS2"
          severity failure;
        if bundle_valid = '1' or bind_valid = '1' or sim_valid = '1' or clip_valid = '1' or
           ((or spm_we) = '1' and opcode(HVPERM_bit_position) = '1') then
          assert rdata0_read = '1'
            report "hdc_core: a unit takes read data port 0 that no bank read" severity failure;
        end if;
        if bundle_valid = '1' or bind_valid = '1' or sim_valid = '1' then
          assert rdata1_read = '1'
            report "hdc_core: a unit takes read data port 1 that no bank read" severity failure;
        end if;
      end if;
    end if;
  end process;


end architecture;
