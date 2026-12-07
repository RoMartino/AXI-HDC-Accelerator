-- SPDX-License-Identifier: Apache-2.0
-- Copyright (c) 2025-2026 Rocco Martino
--
-- Core of the accelerator: issue stage, sequencer, functional units, scratchpad, stream
-- engines and performance counters (block diagram: docs/microarchitecture.md section 2.2).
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
    SPM_NUM             : positive := 4;
    ADDR_WIDTH          : positive := 16;
    SIMD                : positive := 1;
    COUNTER_BITS        : positive := 4;
    PERFORMANCE_COUNTER : boolean  := true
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
    perf_bundle_o     : out std_logic_vector(31 downto 0);
    perf_bind_o       : out std_logic_vector(31 downto 0);
    perf_sim_o        : out std_logic_vector(31 downto 0);
    perf_clip_o       : out std_logic_vector(31 downto 0);
    perf_perm_o       : out std_logic_vector(31 downto 0);
    perf_search_o     : out std_logic_vector(31 downto 0);
    -- status
    busy_o            : out std_logic;                  -- v1 busy (issue cycle to last read)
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
  signal exec, busy, busy_lat                      : std_logic;
  signal opcode                                    : std_logic_vector(7 downto 0);
  signal rs1_bank, rs2_bank, rd_bank               : std_logic_vector(SPM_NUM-1 downto 0);
  signal rs1_dec, rs2_dec, rd_dec                  : std_logic_vector(SPM_NUM-1 downto 0);
  signal c_hvsize, c_rs1, c_rs2, c_rd, c_hvclass   : std_logic_vector(31 downto 0);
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
  signal stall, replay, tag_last, tag_final        : std_logic;
  signal tag_index                                 : std_logic_vector(31 downto 0);
  signal bundle_res, bind_res, sim_res, clip_res, search_res : std_logic_vector(ROW-1 downto 0);
  signal bundle_wr, bind_wr, sim_wr, clip_wr, search_wr : std_logic;
  signal start                                     : std_logic;   -- accept pulse
  signal dist_valid, dist_end, dist_final         : std_logic;
  signal dist_index                                : std_logic_vector(31 downto 0);
  -- stream engines <-> scratchpad
  signal st_rsel, st_wsel                          : std_logic_vector(SPM_NUM-1 downto 0);
  signal st_ren, st_wen, st_rhit                   : std_logic;
  signal st_raddr, st_waddr                        : std_logic_vector(ADDR_WIDTH-1 downto 0);
  signal st_rdata, st_wdata                        : std_logic_vector(ROW-1 downto 0);

begin

  busy_o <= busy;

  u_issue : entity work.hdc_issue
    generic map (SPM_NUM => SPM_NUM, ADDR_WIDTH => ADDR_WIDTH, SIMD => SIMD,
                 COUNTER_BITS => COUNTER_BITS)
    port map (
      clk_i => clk_i, rst_ni => rst_ni,
      hvsize_i => hvsize_i, rs1_i => rs1_i, rs2_i => rs2_i, rd_i => rd_i, hvclass_i => hvclass_i,
      instr_i => instr_i, instr_rep_i => instr_rep_i, rsize_i => rsize_i, wsize_i => wsize_i,
      hvsize_o => c_hvsize, rs1_o => c_rs1, rs2_o => c_rs2, rd_o => c_rd, hvclass_o => c_hvclass,
      instr_rep_o => c_instr_rep,
      seq_next_i => seq_next, seq_busy_i => seq_busy,
      state_o => state, exec_o => exec, busy_o => busy, busy_lat_o => busy_lat,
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
      state_i => state, exec_i => exec, busy_lat_i => busy_lat, opcode_i => opcode,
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
      stall_o => stall, replay_o => replay,
      tag_last_o => tag_last, tag_final_o => tag_final, tag_index_o => tag_index,
      bundle_res_i => bundle_res, bind_res_i => bind_res, sim_res_i => sim_res,
      clip_res_i => clip_res, search_res_i => search_res,
      bundle_wr_i => bundle_wr, bind_wr_i => bind_wr, sim_wr_i => sim_wr, clip_wr_i => clip_wr,
      search_wr_i => search_wr);

  u_fu_bind : entity work.hdc_fu_bind
    generic map (SIMD => SIMD, COUNTER_BITS => COUNTER_BITS)
    port map (
      clk_i => clk_i, rst_ni => rst_ni, start_i => '0', en_i => bind_en, sel_i => bind_sel,
      valid_i => bind_valid, last_i => '0', scalar_i => (others => '0'),
      a_i => rdata0, b_i => rdata1, result_o => bind_res, valid_o => bind_wr, done_o => open,
      v1_stall_i => stall, v1_replay_i => replay);

  u_fu_bundle : entity work.hdc_fu_bundle
    generic map (SIMD => SIMD, COUNTER_BITS => COUNTER_BITS)
    port map (
      clk_i => clk_i, rst_ni => rst_ni, start_i => start, en_i => bundle_en, sel_i => bundle_sel,
      valid_i => bundle_valid, last_i => '0', scalar_i => (others => '0'),
      a_i => rdata0, b_i => rdata1, result_o => bundle_res, valid_o => bundle_wr, done_o => open,
      overflow_o => overflow_set_o, v1_stall_i => stall, v1_replay_i => replay);

  u_fu_clip : entity work.hdc_fu_clip
    generic map (SIMD => SIMD, COUNTER_BITS => COUNTER_BITS)
    port map (
      clk_i => clk_i, rst_ni => rst_ni, start_i => '0', en_i => clip_en, sel_i => clip_sel,
      valid_i => clip_valid, last_i => '0', scalar_i => c_rs2,      -- N: RS2 captured at issue
      a_i => rdata0, b_i => rdata1, result_o => clip_res, valid_o => clip_wr, done_o => open,
      v1_stall_i => stall, v1_replay_i => replay);

  u_fu_sim : entity work.hdc_fu_sim
    generic map (SIMD => SIMD, COUNTER_BITS => COUNTER_BITS)
    port map (
      clk_i => clk_i, rst_ni => rst_ni, start_i => start, en_i => sim_en, sel_i => sim_sel,
      valid_i => sim_valid, last_i => tag_last, final_i => tag_final, scalar_i => tag_index,
      a_i => rdata0, b_i => rdata1, result_o => sim_res, valid_o => sim_wr, done_o => open,
      v1_stall_i => stall, v1_replay_i => replay,
      dist_valid_o => dist_valid, dist_end_o => dist_end, dist_final_o => dist_final,
      dist_index_o => dist_index);

  -- SEARCH follows the distance of hdc_fu_sim and the tags that travel with it.
  u_fu_search : entity work.hdc_fu_search
    generic map (SIMD => SIMD, COUNTER_BITS => COUNTER_BITS)
    port map (
      clk_i => clk_i, rst_ni => rst_ni, start_i => start, en_i => search_en, sel_i => '0',
      valid_i => dist_valid, last_i => dist_end, final_i => dist_final, scalar_i => dist_index,
      a_i => sim_res, b_i => (others => '0'), result_o => search_res, valid_o => search_wr,
      done_o => open, dist_o => search_dist_o, index_o => search_idx_o,
      v1_stall_i => stall, v1_replay_i => replay);

  search_set_o <= search_wr;

  u_spm : entity work.hdc_spm
    generic map (SPM_NUM => SPM_NUM, SIMD => SIMD, ADDR_WIDTH => ADDR_WIDTH)
    port map (
      clk_i => clk_i, rst_ni => rst_ni,
      req_i => spm_req, to_sc_i => spm_to_sc, raddr0_i => spm_raddr0, raddr1_i => spm_raddr1,
      we_i => spm_we, we_word_i => spm_we_word, waddr_i => spm_waddr, wdata_i => spm_wdata,
      rdata0_o => rdata0, rdata1_o => rdata1, rd_gnt_o => open, wr_gnt_o => open,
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

  ---------------------------------------------------------------------------------------------
  -- Performance counters: cycles with the enable of each functional unit high, restarted
  -- when the enable rises and published when it falls (v1 S00_AXI.vhd:1126-1302).
  ---------------------------------------------------------------------------------------------
  gen_perf : if PERFORMANCE_COUNTER generate
    type count_array_t is array (0 to 5) of unsigned(31 downto 0);
    type value_array_t is array (0 to 5) of std_logic_vector(31 downto 0);
    signal en, en_lat : std_logic_vector(5 downto 0) := (others => '0');
    signal count      : count_array_t := (others => (others => '0'));
    signal value      : value_array_t := (others => (others => '0'));
  begin
    en <= search_en & perm_en & clip_en & sim_en & bind_en & bundle_en;

    gen_counter : for k in 0 to 5 generate
      counter : process (clk_i, rst_ni)
      begin
        if rst_ni = '0' then
          count(k)  <= (others => '0');
          en_lat(k) <= '0';
          value(k)  <= (others => '0');
        elsif rising_edge(clk_i) then
          en_lat(k) <= en(k);
          if en(k) = '1' and en_lat(k) = '0' then
            count(k) <= (others => '0');
          elsif en(k) = '1' then
            count(k) <= count(k) + 1;
          end if;
          if en(k) = '0' and en_lat(k) = '1' then
            value(k) <= std_logic_vector(count(k));
          end if;
        end if;
      end process;
    end generate;

    perf_bundle_o <= value(0);
    perf_bind_o   <= value(1);
    perf_sim_o    <= value(2);
    perf_clip_o   <= value(3);
    perf_perm_o   <= value(4);
    perf_search_o <= value(5);
  end generate;

  gen_no_perf : if not PERFORMANCE_COUNTER generate
    perf_bundle_o <= (others => '0');
    perf_bind_o   <= (others => '0');
    perf_sim_o    <= (others => '0');
    perf_clip_o   <= (others => '0');
    perf_perm_o   <= (others => '0');
    perf_search_o <= (others => '0');
  end generate;

end architecture;
