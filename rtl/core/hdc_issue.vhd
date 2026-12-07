-- SPDX-License-Identifier: Apache-2.0
-- Copyright (c) 2025-2026 Rocco Martino
--
-- Issue stage of the core: the INIT/EXEC state machine, the checks done when an instruction
-- starts, the capture of the operands, the bank decode of the operand addresses, the arming of
-- the functional units, the end-of-instruction pulse and the command of the stream engines.
--
-- How an instruction starts (t0 = the cycle of the opcode pulse instr_i):
--   * in INIT the operands are checked combinationally on the registers; if they pass, the next
--     state is EXEC and the operands are captured (HVSIZE, RS1, RS2, RD, HVCLASS and the
--     opcode): from t1 to the end of the instruction the core sees only the captured copies
--     (the *_o "view" outputs), so later writes to the registers cannot affect it (audit A.1);
--   * busy_o is high in t0 whatever the result;
--   * the functional unit of the opcode is armed (its enable is visible from t1);
--   * the sequencer latches the banks of the operands from the combinational decode of t0;
--   * if a check fails the core stays in INIT with busy high and checks again in every cycle
--     (v1 audit A.3 and N5, fixed in P4.2.3: the exception code exc_code_o is computed but not
--     stored).
-- In EXEC the sequencer (hdc_sequencer) decides when the instruction ends. status_busy_o
-- (STATUS.busy) is busy_o or EXEC, done_set_o pulses when it falls. running_o (EXEC) tells the
-- register file to reject an INSTR write: an accepted instruction is running. The state where a
-- failed check keeps the core waiting in INIT (A.3) is not an accepted instruction: as in v1 a
-- new opcode replaces it, until P4.2.3 removes that state.
--
-- Origin of the logic (v1):
--   HDC_HW_Accelerator_v1_0_S00_AXI.vhd:505-579 (bank decode, transfer command),
--   Controllers/exception_ctrl.vhd:139-219 (INIT checks) and :497 (busy),
--   Controllers/pipeline_ctrl.vhd:203-280 (state and busy registers, FU enables),
--   Controllers/exec_ctrl.vhd:178 (opcode latch).
-- Removed because they never had an effect: the always-true guard of the FU enables
-- (pipeline_ctrl.vhd:254-256) and the second, identical busy register. The v1 done flag
-- (S00_AXI.vhd:593-629, cleared by INTERRUPT bit 1) is now STATUS.done in the register file.

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

use work.hdc_pkg.all;

entity hdc_issue is
  generic (
    SPM_NUM    : positive;
    ADDR_WIDTH : positive;
    SIMD       : positive
  );
  port (
    clk_i          : in  std_logic;
    rst_ni         : in  std_logic;
    -- register file
    hvsize_i       : in  std_logic_vector(31 downto 0);
    rs1_i          : in  std_logic_vector(31 downto 0);
    rs2_i          : in  std_logic_vector(31 downto 0);
    rd_i           : in  std_logic_vector(31 downto 0);
    hvclass_i      : in  std_logic_vector(31 downto 0);
    instr_i        : in  std_logic_vector(7 downto 0);              -- opcode pulse
    instr_rep_i    : in  std_logic_vector(7 downto 0);              -- last accepted opcode
    rsize_i        : in  std_logic_vector(31 downto 0);
    wsize_i        : in  std_logic_vector(31 downto 0);
    -- operands as the core sees them: the registers in INIT, the captured copies in EXEC
    hvsize_o       : out std_logic_vector(31 downto 0);
    rs1_o          : out std_logic_vector(31 downto 0);
    rs2_o          : out std_logic_vector(31 downto 0);
    rd_o           : out std_logic_vector(31 downto 0);
    hvclass_o      : out std_logic_vector(31 downto 0);
    instr_rep_o    : out std_logic_vector(7 downto 0);
    -- from the sequencer: next state and busy while in EXEC
    seq_next_i     : in  std_logic_vector(1 downto 0);
    seq_busy_i     : in  std_logic;
    -- state of the core
    state_o        : out std_logic_vector(1 downto 0);              -- HDC_INIT or HDC_EXEC
    exec_o         : out std_logic;                                 -- EXEC and (pulse or busy_lat)
    busy_o         : out std_logic;                                 -- combinational busy
    busy_lat_o     : out std_logic;                                 -- busy of the previous cycle
    status_busy_o  : out std_logic;                                 -- busy or EXEC (STATUS.busy)
    running_o      : out std_logic;                                 -- EXEC: reject INSTR writes
    done_set_o     : out std_logic;                                 -- status_busy_o fell (pulse)
    opcode_o       : out std_logic_vector(7 downto 0);              -- opcode latched in INIT
    exc_code_o     : out std_logic_vector(31 downto 0);             -- not stored (P4.2.3)
    -- bank of each operand, registered (one-hot, zero when outside the scratchpad)
    rs1_bank_o     : out std_logic_vector(SPM_NUM-1 downto 0);
    rs2_bank_o     : out std_logic_vector(SPM_NUM-1 downto 0);
    rd_bank_o      : out std_logic_vector(SPM_NUM-1 downto 0);
    -- the same, combinational (the sequencer latches them in the issue cycle)
    rs1_dec_o      : out std_logic_vector(SPM_NUM-1 downto 0);
    rs2_dec_o      : out std_logic_vector(SPM_NUM-1 downto 0);
    rd_dec_o       : out std_logic_vector(SPM_NUM-1 downto 0);
    -- functional-unit enables
    bundle_en_o    : out std_logic;
    bind_en_o      : out std_logic;
    sim_en_o       : out std_logic;
    clip_en_o      : out std_logic;
    perm_en_o      : out std_logic;
    search_en_o    : out std_logic;
    -- stream engine command (combinational from the registers, as v1)
    strm_start_o   : out std_logic;
    strm_rd_o      : out std_logic;
    strm_rd_addr_o : out std_logic_vector(ADDR_WIDTH-1 downto 0);
    strm_rd_sel_o  : out std_logic_vector(SPM_NUM-1 downto 0);
    strm_rd_size_o : out std_logic_vector(ADDR_WIDTH-1 downto 0);
    strm_wr_o      : out std_logic;
    strm_wr_addr_o : out std_logic_vector(ADDR_WIDTH-1 downto 0);
    strm_wr_sel_o  : out std_logic_vector(SPM_NUM-1 downto 0);
    strm_wr_size_o : out std_logic_vector(ADDR_WIDTH-1 downto 0)
  );
end entity;

architecture rtl of hdc_issue is

  constant SPM_STRT_ADDR : std_logic_vector(31 downto 0) := x"00000000";

  signal state      : std_logic_vector(1 downto 0) := HDC_INIT;
  signal next_state : std_logic_vector(1 downto 0);
  signal busy       : std_logic;
  signal busy_lat   : std_logic := '0';
  signal opcode     : std_logic_vector(7 downto 0) := (others => '0');

  -- bank decode: combinational (id_*) and registered (*_bank)
  signal id_rs1, id_rs2, id_rd       : std_logic_vector(SPM_NUM-1 downto 0);
  signal rs1_bank, rs2_bank, rd_bank : std_logic_vector(SPM_NUM-1 downto 0);

  -- functional-unit enables
  signal bundle_en, bind_en, sim_en, clip_en, perm_en, search_en : std_logic := '0';
  signal bundle_en_n, bind_en_n, sim_en_n, clip_en_n, perm_en_n, search_en_n : std_logic := '0';

  -- operand capture (P4.2.1): loaded when an instruction is accepted, seen by the core in EXEC
  signal accept                                     : std_logic;
  signal cap_hvsize, cap_rs1, cap_rs2, cap_rd, cap_hvclass : std_logic_vector(31 downto 0);
  signal cap_opcode                                 : std_logic_vector(7 downto 0);
  signal v_hvsize, v_rs1, v_rs2, v_rd, v_hvclass    : std_logic_vector(31 downto 0);
  signal v_instr_rep                                : std_logic_vector(7 downto 0);

  -- end of an instruction
  signal status_busy, status_busy_lat : std_logic;

begin

  -- What the core sees: the registers while idle (INIT), the captured operands while it runs.
  v_hvsize    <= hvsize_i    when state = HDC_INIT else cap_hvsize;
  v_rs1       <= rs1_i       when state = HDC_INIT else cap_rs1;
  v_rs2       <= rs2_i       when state = HDC_INIT else cap_rs2;
  v_rd        <= rd_i        when state = HDC_INIT else cap_rd;
  v_hvclass   <= hvclass_i   when state = HDC_INIT else cap_hvclass;
  v_instr_rep <= instr_rep_i when state = HDC_INIT else cap_opcode;
  hvsize_o    <= v_hvsize;
  rs1_o       <= v_rs1;
  rs2_o       <= v_rs2;
  rd_o        <= v_rd;
  hvclass_o   <= v_hvclass;
  instr_rep_o <= v_instr_rep;

  accept <= '1' when state = HDC_INIT and next_state = HDC_EXEC else '0';

  capture : process (clk_i, rst_ni)
  begin
    if rst_ni = '0' then
      cap_hvsize  <= (others => '0');
      cap_rs1     <= (others => '0');
      cap_rs2     <= (others => '0');
      cap_rd      <= (others => '0');
      cap_hvclass <= (others => '0');
      cap_opcode  <= (others => '0');
    elsif rising_edge(clk_i) then
      if accept = '1' then
        cap_hvsize  <= hvsize_i;
        cap_rs1     <= rs1_i;
        cap_rs2     <= rs2_i;
        cap_rd      <= rd_i;
        cap_hvclass <= hvclass_i;
        cap_opcode  <= instr_rep_i;
      end if;
    end if;
  end process;

  state_o     <= state;
  busy_o      <= busy;
  busy_lat_o  <= busy_lat;
  opcode_o    <= opcode;
  exec_o      <= '1' when (unsigned(instr_i) /= 0 or busy_lat = '1') and state = HDC_EXEC else '0';
  rs1_bank_o  <= rs1_bank;
  rs2_bank_o  <= rs2_bank;
  rd_bank_o   <= rd_bank;
  rs1_dec_o   <= id_rs1;
  rs2_dec_o   <= id_rs2;
  rd_dec_o    <= id_rd;
  bundle_en_o <= bundle_en;
  bind_en_o   <= bind_en;
  sim_en_o    <= sim_en;
  clip_en_o   <= clip_en;
  perm_en_o   <= perm_en;
  search_en_o <= search_en;

  ---------------------------------------------------------------------------------------------
  -- Bank decode of RS1, RS2, RD (bank = address >> ADDR_WIDTH), on the operands the core sees.
  -- RS2 and RD are not decoded in the cycle of a MEMLD/MEMSTR pulse. Everything is zero while
  -- the opcode is zero.
  ---------------------------------------------------------------------------------------------
  decode : process (all)
  begin
    id_rs1 <= (others => '0');
    id_rs2 <= (others => '0');
    id_rd  <= (others => '0');
    if unsigned(v_instr_rep) /= 0 then
      for i in 0 to SPM_NUM-1 loop
        if v_rs1(31 downto ADDR_WIDTH) >= std_logic_vector(unsigned(SPM_STRT_ADDR(31 downto ADDR_WIDTH)) + (i)) and
           v_rs1(31 downto ADDR_WIDTH) <  std_logic_vector(unsigned(SPM_STRT_ADDR(31 downto ADDR_WIDTH)) + (i+1)) then
          id_rs1(i) <= '1';
        end if;
        if instr_i(HVMEMLD_bit_position) /= '1' and instr_i(HVMEMSTR_bit_position) /= '1' then
          if v_rs2(31 downto ADDR_WIDTH) >= std_logic_vector(unsigned(SPM_STRT_ADDR(31 downto ADDR_WIDTH)) + (i)) and
             v_rs2(31 downto ADDR_WIDTH) <  std_logic_vector(unsigned(SPM_STRT_ADDR(31 downto ADDR_WIDTH)) + (i+1)) then
            id_rs2(i) <= '1';
          end if;
          if v_rd(31 downto ADDR_WIDTH)  >= std_logic_vector(unsigned(SPM_STRT_ADDR(31 downto ADDR_WIDTH)) + (i)) and
             v_rd(31 downto ADDR_WIDTH)  <  std_logic_vector(unsigned(SPM_STRT_ADDR(31 downto ADDR_WIDTH)) + (i+1)) then
            id_rd(i) <= '1';
          end if;
        end if;
      end loop;
    end if;
  end process;

  decode_reg : process (clk_i, rst_ni)
  begin
    if rst_ni = '0' then
      rs1_bank <= (others => '0');
      rs2_bank <= (others => '0');
      rd_bank  <= (others => '0');
    elsif rising_edge(clk_i) then
      if unsigned(v_instr_rep) /= 0 then
        rs1_bank <= id_rs1;
        rs2_bank <= id_rs2;
        rd_bank  <= id_rd;
      else
        rs1_bank <= (others => '0');
        rs2_bank <= (others => '0');
        rd_bank  <= (others => '0');
      end if;
    end if;
  end process;

  ---------------------------------------------------------------------------------------------
  -- Next state and busy. In INIT: the checks of v1, in their order. In EXEC: the sequencer.
  ---------------------------------------------------------------------------------------------
  control : process (all)
    variable ovf_rs1, ovf_rs2, ovf_rd : std_logic_vector(ADDR_WIDTH downto 0);
    variable code : std_logic_vector(31 downto 0);
  begin
    next_state <= HDC_INIT;
    busy       <= '0';
    code       := (others => '0');
    if unsigned(instr_i) /= 0 or busy_lat = '1' then
      case state is
        when HDC_INIT =>
          ovf_rs1 := std_logic_vector(resize(('0' & unsigned(rs1_i(ADDR_WIDTH-1 downto 0)))
                     + unsigned(hvsize_i(ADDR_WIDTH-1 downto 0)) - 1, ADDR_WIDTH+1));
          ovf_rs2 := std_logic_vector(resize(('0' & unsigned(rs2_i(ADDR_WIDTH-1 downto 0)))
                     + unsigned(hvsize_i(ADDR_WIDTH-1 downto 0)) - 1, ADDR_WIDTH+1));
          ovf_rd  := std_logic_vector(resize(('0' & unsigned(rd_i(ADDR_WIDTH-1 downto 0)))
                     + unsigned(hvsize_i(ADDR_WIDTH-1 downto 0)) - 1, ADDR_WIDTH+1));
          if hvsize_i(ADDR_WIDTH-1 downto 0) = (ADDR_WIDTH-1 downto 0 => '0') then
            null;                                                    -- HVSIZE = 0: stuck (A.3)
          elsif hvsize_i(1 downto 0) /= "00" then
            code := ILLEGAL_VECTOR_SIZE_EXCEPT_CODE;
          elsif (unsigned(rs1_i(31 downto ADDR_WIDTH)) > SPM_NUM - 1) or
                (unsigned(rs2_i(31 downto ADDR_WIDTH)) > SPM_NUM - 1) or
                (unsigned(rd_i(31 downto ADDR_WIDTH))  > SPM_NUM - 1) then
            code := ILLEGAL_ADDRESS_EXCEPT_CODE;
          elsif id_rs1 = id_rs2 and unsigned(id_rs1) /= 0 and unsigned(id_rs2) /= 0
                and unsigned(instr_i) /= 8 then
            code := READ_SAME_SCARTCHPAD_EXCEPT_CODE;
          elsif ovf_rs1(ADDR_WIDTH) = '1' then
            -- the per-bank codes of v1 (its ladder only ever selects bank A or the fallback)
            if unsigned(rs1_i(31 downto ADDR_WIDTH)) > 0 then
              code := SPM_A_OVERFLOW_RS1_EXCEPT_CODE;
            else
              code := SCRATCHPAD_OVERFLOW_EXCEPT_CODE;
            end if;
          elsif ovf_rs2(ADDR_WIDTH) = '1' then
            if unsigned(rs2_i(31 downto ADDR_WIDTH)) > 0 then
              code := SPM_A_OVERFLOW_RS2_EXCEPT_CODE;
            else
              code := SCRATCHPAD_OVERFLOW_EXCEPT_CODE;
            end if;
          elsif ovf_rd(ADDR_WIDTH) = '1' then
            if unsigned(rd_i(31 downto ADDR_WIDTH)) > 0 then
              code := SPM_A_OVERFLOW_RD_EXCEPT_CODE;
            else
              code := SCRATCHPAD_OVERFLOW_EXCEPT_CODE;
            end if;
          else
            next_state <= HDC_EXEC;
          end if;
          busy <= '1';                                               -- whatever the checks say
        when HDC_EXEC =>
          next_state <= seq_next_i;
          busy       <= seq_busy_i;
        when others =>
          null;
      end case;
    end if;
    exc_code_o <= code;
  end process;

  state_reg : process (clk_i, rst_ni)
  begin
    if rst_ni = '0' then
      state           <= HDC_INIT;
      busy_lat        <= '0';
      opcode          <= (others => '0');
      status_busy_lat <= '0';
    elsif rising_edge(clk_i) then
      state           <= next_state;
      busy_lat        <= busy;
      status_busy_lat <= status_busy;
      if state = HDC_INIT then
        opcode <= instr_rep_i;                                       -- re-latched in every INIT cycle
      end if;
    end if;
  end process;

  -- STATUS.busy: from the issue cycle to the last cycle in EXEC (PERM writes its last row
  -- after busy_o has fallen). The end of an instruction is the falling edge.
  status_busy   <= '1' when busy = '1' or state = HDC_EXEC else '0';
  status_busy_o <= status_busy;
  done_set_o    <= status_busy_lat and not status_busy;
  running_o     <= '1' when state = HDC_EXEC else '0';

  ---------------------------------------------------------------------------------------------
  -- Functional-unit enables: armed in INIT by the opcode pulse, cleared when the core is not
  -- busy. SEARCH arms the similarity unit too.
  ---------------------------------------------------------------------------------------------
  enables : process (all)
  begin
    bundle_en_n <= bundle_en;
    bind_en_n   <= bind_en;
    sim_en_n    <= sim_en;
    clip_en_n   <= clip_en;
    perm_en_n   <= perm_en;
    search_en_n <= search_en;
    if busy = '0' then
      bundle_en_n <= '0';
      bind_en_n   <= '0';
      sim_en_n    <= '0';
      clip_en_n   <= '0';
      perm_en_n   <= '0';
      search_en_n <= '0';
    end if;
    if state = HDC_INIT then
      if instr_i(HVBUNDLE_bit_position) = '1' then
        bundle_en_n <= '1';
      elsif instr_i(HVBIND_bit_position) = '1' then
        bind_en_n <= '1';
      elsif instr_i(HVSIM_bit_position) = '1' then
        sim_en_n <= '1';
      elsif instr_i(HVCLIP_bit_position) = '1' then
        clip_en_n <= '1';
      elsif instr_i(HVPERM_bit_position) = '1' then
        perm_en_n <= '1';
      elsif instr_i(HVSEARCH_bit_position) = '1' then
        search_en_n <= '1';
        sim_en_n    <= '1';
      end if;
    end if;
  end process;

  enables_reg : process (clk_i, rst_ni)
  begin
    if rst_ni = '0' then
      bundle_en <= '0';
      bind_en   <= '0';
      sim_en    <= '0';
      clip_en   <= '0';
      perm_en   <= '0';
      search_en <= '0';
    elsif rising_edge(clk_i) then
      bundle_en <= bundle_en_n;
      bind_en   <= bind_en_n;
      sim_en    <= sim_en_n;
      clip_en   <= clip_en_n;
      perm_en   <= perm_en_n;
      search_en <= search_en_n;
    end if;
  end process;

  ---------------------------------------------------------------------------------------------
  -- Stream engine command: bank of RS1 (combinational decode), address, size, direction.
  ---------------------------------------------------------------------------------------------
  stream_cmd : process (all)
  begin
    if instr_i(HVMEMSTR_bit_position) = '1' then
      strm_rd_addr_o <= rs1_i(ADDR_WIDTH-1 downto 0);
      strm_rd_sel_o  <= id_rs1;
      strm_rd_size_o <= rsize_i(ADDR_WIDTH-1 downto 0);
      strm_rd_o      <= '1';
    else
      strm_rd_addr_o <= (others => '0');
      strm_rd_sel_o  <= (others => '0');
      strm_rd_size_o <= (others => '0');
      strm_rd_o      <= '0';
    end if;
    if instr_i(HVMEMLD_bit_position) = '1' then
      strm_wr_addr_o <= rs1_i(ADDR_WIDTH-1 downto 0);
      strm_wr_sel_o  <= id_rs1;
      strm_wr_size_o <= wsize_i(ADDR_WIDTH-1 downto 0);
      strm_wr_o      <= '1';
    else
      strm_wr_addr_o <= (others => '0');
      strm_wr_sel_o  <= (others => '0');
      strm_wr_size_o <= (others => '0');
      strm_wr_o      <= '0';
    end if;
  end process;

  strm_start_o <= instr_i(HVMEMSTR_bit_position) or instr_i(HVMEMLD_bit_position);

end architecture;
