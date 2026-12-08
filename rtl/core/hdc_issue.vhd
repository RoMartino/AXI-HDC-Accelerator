-- SPDX-License-Identifier: Apache-2.0
-- Copyright (c) 2025-2026 Rocco Martino
--
-- Issue stage of the core: the INIT/EXEC state machine, the checks done when an instruction
-- starts, the capture of the operands, the bank decode of the operand addresses, the arming of
-- the functional units, the end-of-instruction pulse and the command of the stream engines.
--
-- How an instruction starts (t0 = the cycle of the opcode pulse instr_i):
--   * in INIT the outcome of the operand checks of the opcode, computed ahead from the
--     registers by a two-stage pipeline (see precheck), is selected; if they pass, the next
--     state is EXEC and the operands are captured (HVSIZE, RS1, RS2, RD, HVCLASS and the
--     opcode): from t1 to the end of the instruction the core sees only the captured copies
--     (the *_o "view" outputs), so later writes to the registers cannot affect it (audit A.1);
--   * busy_o is high in t0 whatever the result;
--   * the functional unit of the opcode is armed (its enable is visible from t1);
--   * the sequencer latches the banks of the operands from the combinational decode of t0;
--   * the checks are those of rtl/regmap.yaml for the opcode (P4.2.3): if one fails, the
--     exception (exc_set_o, code, operand) goes to the register file (STATUS.error, EXC_CODE,
--     EXC_INFO), the instruction is discarded and the core stays idle; nothing runs later.
-- In EXEC the sequencer (hdc_sequencer) decides when the instruction ends. status_busy_o
-- (STATUS.busy) is busy_o or EXEC; done_set_o pulses in the last EXEC cycle. running_o (EXEC)
-- tells the register file to reject an INSTR write: an accepted instruction is running.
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
use work.hdc_regmap_pkg.all;

entity hdc_issue is
  generic (
    SPM_NUM      : positive;
    ADDR_WIDTH   : positive;
    SIMD         : positive;
    COUNTER_BITS : positive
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
    exec_o         : out std_logic;                                 -- state = EXEC
    busy_o         : out std_logic;                                 -- combinational busy
    status_busy_o  : out std_logic;                                 -- busy or EXEC (STATUS.busy)
    running_o      : out std_logic;                                 -- EXEC: reject INSTR writes
    start_o        : out std_logic;                                 -- an instruction is accepted
    done_set_o     : out std_logic;                                 -- status_busy_o fell (pulse)
    opcode_o       : out std_logic_vector(7 downto 0);              -- opcode latched in INIT
    exc_set_o      : out std_logic;                                 -- the checks failed (pulse)
    exc_code_o     : out std_logic_vector(15 downto 0);             -- EXC_CODE of the exception
    exc_info_o     : out std_logic_vector(11 downto 0);             -- EXC_INFO: operand & opcode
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
    strm_rd_size_o : out std_logic_vector(ADDR_WIDTH downto 0);     -- bytes (up to a bank)
    strm_wr_o      : out std_logic;
    strm_wr_addr_o : out std_logic_vector(ADDR_WIDTH-1 downto 0);
    strm_wr_sel_o  : out std_logic_vector(SPM_NUM-1 downto 0);
    strm_wr_size_o : out std_logic_vector(ADDR_WIDTH downto 0);
    -- the transfer of an accepted MEMLD/MEMSTR (hdc_stream_if)
    strm_busy_i        : in  std_logic;
    strm_tlast_error_i : in  std_logic                              -- MEMLD: TLAST mismatch
  );
end entity;

architecture rtl of hdc_issue is

  constant SPM_STRT_ADDR : std_logic_vector(31 downto 0) := x"00000000";
  constant ROW_LSB       : natural := log2(4*SIMD);              -- byte-offset bits of a row
  -- a SEARCH reads at most one class per row of a bank: HVCLASS above that is an overflow
  constant MAX_CLASSES   : natural := 2**(ADDR_WIDTH - ROW_LSB);
  constant CLASS_W       : natural := ADDR_WIDTH - ROW_LSB + 1;

  signal state      : std_logic_vector(1 downto 0) := HDC_INIT;
  signal next_state : std_logic_vector(1 downto 0);
  signal busy       : std_logic;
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

  -- end of an instruction, exceptions
  signal status_busy : std_logic;
  signal exc_code    : std_logic_vector(15 downto 0);
  signal exc_operand : std_logic_vector(3 downto 0);
  signal issue_exc, xfer_exc : std_logic;

  type regmap_operands_t is array (0 to 2) of std_logic_vector(3 downto 0);

  -- outcome of the operand checks of one opcode
  type check_t is record
    code : std_logic_vector(15 downto 0);
    opnd : std_logic_vector(3 downto 0);
  end record;
  type checks_t is array (0 to OPCODE_WIDTH-1) of check_t;
  constant CHECK_OK : check_t := (code => EXC_CODE_NONE, opnd => (others => '0'));

  -- the check pipeline: stage 1 (operands, classes footprint), stage 2 (outcome per opcode)
  signal p_hvsize, p_rs1, p_rs2, p_rd, p_hvclass, p_wsize, p_rsize : std_logic_vector(31 downto 0)
    := (others => '0');
  signal q_hvsize, q_rs1, q_rs2, q_rd, q_hvclass, q_wsize, q_rsize : std_logic_vector(31 downto 0)
    := (others => '0');
  signal p_cls_len : unsigned(39 downto 0) := (others => '0');
  -- stage 1 also adds each operand offset to the footprints it can have (P10), so that stage 2
  -- only compares: end = offset + footprint, per operand (RS1, RS2, RD)
  type ends_t is array (0 to 2) of unsigned(39 downto 0);
  signal p_end_hv, p_end_cnt, p_end_word, p_end_bw, p_end_br : ends_t := (others => (others => '0'));
  signal chk       : checks_t := (others => CHECK_OK);
  signal sel       : check_t;

  -- N < 2**COUNTER_BITS: no bit of N at or above COUNTER_BITS is set (always true at
  -- COUNTER_BITS = 32; a slice rs2(31 downto 32) would be null, and numeric_std's "/=" returns
  -- TRUE for a null argument, P4.3)
  function fits_counter(n : std_logic_vector(31 downto 0)) return boolean is
  begin
    for i in COUNTER_BITS to 31 loop
      if n(i) = '1' then
        return false;
      end if;
    end loop;
    return true;
  end function;

  -- The checks of rtl/regmap.yaml for the opcode of bit op (python/hdcref/isa.py is the same
  -- rules in Python): the first failing check in the order of the exc_code priority.
  function check_operands(op : natural;
                          hvsize, rs1, rs2, rd, hvclass, wsize, rsize : std_logic_vector(31 downto 0);
                          cls_len : unsigned(39 downto 0);
                          end_hv, end_cnt, end_word, end_bw, end_br : ends_t) return check_t is
    constant BANK_BYTES : unsigned(39 downto 0) := to_unsigned(2**ADDR_WIDTH, 40);
    type role_t is (NONE, HV, COUNTERS, CLASSES, WORD, BUFFER_W, BUFFER_R);
    type roles_t is array (0 to 2) of role_t;                         -- RS1, RS2, RD
    type addrs_t is array (0 to 2) of std_logic_vector(31 downto 0);
    type lens_t is array (0 to 2) of unsigned(39 downto 0);
    constant OPERAND_OF : regmap_operands_t := (EXC_OPERAND_RS1, EXC_OPERAND_RS2, EXC_OPERAND_RD);
    variable roles   : roles_t := (NONE, NONE, NONE);
    variable size    : unsigned(31 downto 0) := unsigned(hvsize);
    variable size_op : std_logic_vector(3 downto 0) := EXC_OPERAND_HVSIZE;
    variable addrs   : addrs_t := (rs1, rs2, rd);
    variable lens    : lens_t;
    variable addr    : std_logic_vector(31 downto 0);
    variable result  : check_t := CHECK_OK;

    -- footprint in bytes of an operand of role r (no wrap-around: 40 bits)
    function footprint(r : role_t) return unsigned is
    begin
      case r is
        when HV       => return resize(unsigned(hvsize), 40);
        when COUNTERS => return resize(unsigned(hvsize) * to_unsigned(COUNTER_BITS, 8), 40);
        when CLASSES  => return cls_len;
        when WORD     => return to_unsigned(4, 40);
        when BUFFER_W => return resize(unsigned(wsize), 40);
        when BUFFER_R => return resize(unsigned(rsize), 40);
        when NONE     => return to_unsigned(0, 40);
      end case;
    end function;

    function offset(a : std_logic_vector(31 downto 0)) return unsigned is
    begin
      return resize(unsigned(a(ADDR_WIDTH-1 downto 0)), 40);
    end function;

    -- offset of operand k (RS1, RS2, RD) + its footprint of role r: precomputed in stage 1,
    -- except the SEARCH classes (their footprint HVCLASS * HVSIZE is itself a stage-1 register)
    function role_end(k : natural; r : role_t) return unsigned is
      variable a : std_logic_vector(31 downto 0);
    begin
      case k is
        when 0      => a := rs1;
        when 1      => a := rs2;
        when others => a := rd;
      end case;
      case r is
        when HV       => return end_hv(k);
        when COUNTERS => return end_cnt(k);
        when CLASSES  => return offset(a) + cls_len;
        when WORD     => return end_word(k);
        when BUFFER_W => return end_bw(k);
        when BUFFER_R => return end_br(k);
        when NONE     => return offset(a);
      end case;
    end function;

    function same_bank(a, b : std_logic_vector(31 downto 0)) return boolean is
    begin
      return a(31 downto ADDR_WIDTH) = b(31 downto ADDR_WIDTH);
    end function;

    -- footprints [a, ea) and [b, eb), of lengths la and lb, share a byte
    function overlap(a : std_logic_vector(31 downto 0); la, ea : unsigned;
                     b : std_logic_vector(31 downto 0); lb, eb : unsigned) return boolean is
    begin
      return same_bank(a, b) and la /= 0 and lb /= 0 and offset(a) < eb and offset(b) < ea;
    end function;

    procedure raise(code, opnd : std_logic_vector) is
    begin
      if result.code = EXC_CODE_NONE then
        result := (code => code, opnd => opnd);
      end if;
    end procedure;
  begin
    -- roles of RS1, RS2, RD and the size operand of the opcode (regmap.yaml, uses)
    case op is
      when OPCODE_BIND_BIT   => roles := (HV, HV, HV);
      when OPCODE_BUNDLE_BIT => roles := (COUNTERS, HV, COUNTERS);
      when OPCODE_CLIP_BIT   => roles := (COUNTERS, NONE, HV);
      when OPCODE_PERM_BIT   => roles := (HV, NONE, HV);
      when OPCODE_SIM_BIT    => roles := (HV, HV, WORD);
      when OPCODE_SEARCH_BIT => roles := (HV, CLASSES, WORD);
      when OPCODE_MEMLD_BIT  =>
        roles   := (BUFFER_W, NONE, NONE);
        size    := unsigned(wsize);
        size_op := EXC_OPERAND_WSIZE;
      when others            =>                                     -- MEMSTR
        roles   := (BUFFER_R, NONE, NONE);
        size    := unsigned(rsize);
        size_op := EXC_OPERAND_RSIZE;
    end case;
    for k in 0 to 2 loop
      lens(k) := footprint(roles(k));
    end loop;
    -- ILLEGAL_VECTOR_SIZE: zero, not a whole number of rows, or larger than a bank
    if size = 0 or size(ROW_LSB-1 downto 0) /= (ROW_LSB-1 downto 0 => '0') or
       resize(size, 40) > BANK_BYTES then
      raise(EXC_CODE_ILLEGAL_VECTOR_SIZE, size_op);
    end if;
    -- ILLEGAL_ADDRESS: an address operand outside the banks or not aligned to the row
    for k in 0 to 2 loop
      addr := addrs(k);
      if roles(k) /= NONE and (unsigned(addr(31 downto ADDR_WIDTH)) > SPM_NUM - 1 or
                               addr(ROW_LSB-1 downto 0) /= (ROW_LSB-1 downto 0 => '0')) then
        raise(EXC_CODE_ILLEGAL_ADDRESS, OPERAND_OF(k));
      end if;
    end loop;
    -- SCRATCHPAD_OVERFLOW: a footprint beyond the end of its bank
    for k in 0 to 2 loop
      if roles(k) /= NONE and role_end(k, roles(k)) > BANK_BYTES then
        raise(EXC_CODE_SCRATCHPAD_OVERFLOW, OPERAND_OF(k));
      end if;
    end loop;
    -- ILLEGAL_OPERAND: CLIP with N >= 2**CB (N does not fit a counter), SEARCH over no class
    if op = OPCODE_CLIP_BIT and not fits_counter(rs2) then
      raise(EXC_CODE_ILLEGAL_OPERAND, EXC_OPERAND_RS2);
    end if;
    if roles(1) = CLASSES and unsigned(hvclass) = 0 then
      raise(EXC_CODE_ILLEGAL_OPERAND, EXC_OPERAND_HVCLASS);
    end if;
    -- READ_SAME_SCRATCHPAD: the two sources in one bank
    if roles(1) /= NONE and same_bank(rs1, rs2) then
      raise(EXC_CODE_READ_SAME_SCRATCHPAD, EXC_OPERAND_RS2);
    end if;
    -- WRITE_SAME_SCRATCHPAD: RD overlaps a source, except the allowed exact aliases
    if roles(2) /= NONE then
      for k in 0 to 1 loop
        if roles(k) /= NONE and overlap(rd, lens(2), role_end(2, roles(2)),
                                        addrs(k), lens(k), role_end(k, roles(k))) and
           not (rd = addrs(k) and (op = OPCODE_BIND_BIT or op = OPCODE_SIM_BIT or
                                   op = OPCODE_SEARCH_BIT or (op = OPCODE_BUNDLE_BIT and k = 0))) then
          raise(EXC_CODE_WRITE_SAME_SCRATCHPAD, EXC_OPERAND_RD);
        end if;
      end loop;
    end if;
    return result;
  end function;

  -- TEMPORARY (equivalence check): the function as it was before P10, simulation only
  -- The checks of rtl/regmap.yaml for the opcode of bit op (python/hdcref/isa.py is the same
  -- rules in Python): the first failing check in the order of the exc_code priority.
  function check_operands_ref(op : natural;
                          hvsize, rs1, rs2, rd, hvclass, wsize, rsize : std_logic_vector(31 downto 0);
                          cls_len : unsigned(39 downto 0)) return check_t is
    constant BANK_BYTES : unsigned(39 downto 0) := to_unsigned(2**ADDR_WIDTH, 40);
    type role_t is (NONE, HV, COUNTERS, CLASSES, WORD, BUFFER_W, BUFFER_R);
    type roles_t is array (0 to 2) of role_t;                         -- RS1, RS2, RD
    type addrs_t is array (0 to 2) of std_logic_vector(31 downto 0);
    type lens_t is array (0 to 2) of unsigned(39 downto 0);
    constant OPERAND_OF : regmap_operands_t := (EXC_OPERAND_RS1, EXC_OPERAND_RS2, EXC_OPERAND_RD);
    variable roles   : roles_t := (NONE, NONE, NONE);
    variable size    : unsigned(31 downto 0) := unsigned(hvsize);
    variable size_op : std_logic_vector(3 downto 0) := EXC_OPERAND_HVSIZE;
    variable addrs   : addrs_t := (rs1, rs2, rd);
    variable lens    : lens_t;
    variable addr    : std_logic_vector(31 downto 0);
    variable result  : check_t := CHECK_OK;

    -- footprint in bytes of an operand of role r (no wrap-around: 40 bits)
    function footprint(r : role_t) return unsigned is
    begin
      case r is
        when HV       => return resize(unsigned(hvsize), 40);
        when COUNTERS => return resize(unsigned(hvsize) * to_unsigned(COUNTER_BITS, 8), 40);
        when CLASSES  => return cls_len;
        when WORD     => return to_unsigned(4, 40);
        when BUFFER_W => return resize(unsigned(wsize), 40);
        when BUFFER_R => return resize(unsigned(rsize), 40);
        when NONE     => return to_unsigned(0, 40);
      end case;
    end function;

    function offset(a : std_logic_vector(31 downto 0)) return unsigned is
    begin
      return resize(unsigned(a(ADDR_WIDTH-1 downto 0)), 40);
    end function;

    function same_bank(a, b : std_logic_vector(31 downto 0)) return boolean is
    begin
      return a(31 downto ADDR_WIDTH) = b(31 downto ADDR_WIDTH);
    end function;

    -- footprints [a, a+la) and [b, b+lb) share a byte
    function overlap(a : std_logic_vector(31 downto 0); la : unsigned;
                     b : std_logic_vector(31 downto 0); lb : unsigned) return boolean is
    begin
      return same_bank(a, b) and la /= 0 and lb /= 0 and
             offset(a) < offset(b) + lb and offset(b) < offset(a) + la;
    end function;

    procedure raise(code, opnd : std_logic_vector) is
    begin
      if result.code = EXC_CODE_NONE then
        result := (code => code, opnd => opnd);
      end if;
    end procedure;
  begin
    -- roles of RS1, RS2, RD and the size operand of the opcode (regmap.yaml, uses)
    case op is
      when OPCODE_BIND_BIT   => roles := (HV, HV, HV);
      when OPCODE_BUNDLE_BIT => roles := (COUNTERS, HV, COUNTERS);
      when OPCODE_CLIP_BIT   => roles := (COUNTERS, NONE, HV);
      when OPCODE_PERM_BIT   => roles := (HV, NONE, HV);
      when OPCODE_SIM_BIT    => roles := (HV, HV, WORD);
      when OPCODE_SEARCH_BIT => roles := (HV, CLASSES, WORD);
      when OPCODE_MEMLD_BIT  =>
        roles   := (BUFFER_W, NONE, NONE);
        size    := unsigned(wsize);
        size_op := EXC_OPERAND_WSIZE;
      when others            =>                                     -- MEMSTR
        roles   := (BUFFER_R, NONE, NONE);
        size    := unsigned(rsize);
        size_op := EXC_OPERAND_RSIZE;
    end case;
    for k in 0 to 2 loop
      lens(k) := footprint(roles(k));
    end loop;
    -- ILLEGAL_VECTOR_SIZE: zero, not a whole number of rows, or larger than a bank
    if size = 0 or size(ROW_LSB-1 downto 0) /= (ROW_LSB-1 downto 0 => '0') or
       resize(size, 40) > BANK_BYTES then
      raise(EXC_CODE_ILLEGAL_VECTOR_SIZE, size_op);
    end if;
    -- ILLEGAL_ADDRESS: an address operand outside the banks or not aligned to the row
    for k in 0 to 2 loop
      addr := addrs(k);
      if roles(k) /= NONE and (unsigned(addr(31 downto ADDR_WIDTH)) > SPM_NUM - 1 or
                               addr(ROW_LSB-1 downto 0) /= (ROW_LSB-1 downto 0 => '0')) then
        raise(EXC_CODE_ILLEGAL_ADDRESS, OPERAND_OF(k));
      end if;
    end loop;
    -- SCRATCHPAD_OVERFLOW: a footprint beyond the end of its bank
    for k in 0 to 2 loop
      if roles(k) /= NONE and offset(addrs(k)) + lens(k) > BANK_BYTES then
        raise(EXC_CODE_SCRATCHPAD_OVERFLOW, OPERAND_OF(k));
      end if;
    end loop;
    -- ILLEGAL_OPERAND: CLIP with N >= 2**CB (N does not fit a counter), SEARCH over no class
    if op = OPCODE_CLIP_BIT and not fits_counter(rs2) then
      raise(EXC_CODE_ILLEGAL_OPERAND, EXC_OPERAND_RS2);
    end if;
    if roles(1) = CLASSES and unsigned(hvclass) = 0 then
      raise(EXC_CODE_ILLEGAL_OPERAND, EXC_OPERAND_HVCLASS);
    end if;
    -- READ_SAME_SCRATCHPAD: the two sources in one bank
    if roles(1) /= NONE and same_bank(rs1, rs2) then
      raise(EXC_CODE_READ_SAME_SCRATCHPAD, EXC_OPERAND_RS2);
    end if;
    -- WRITE_SAME_SCRATCHPAD: RD overlaps a source, except the allowed exact aliases
    if roles(2) /= NONE then
      for k in 0 to 1 loop
        if roles(k) /= NONE and overlap(rd, lens(2), addrs(k), lens(k)) and
           not (rd = addrs(k) and (op = OPCODE_BIND_BIT or op = OPCODE_SIM_BIT or
                                   op = OPCODE_SEARCH_BIT or (op = OPCODE_BUNDLE_BIT and k = 0))) then
          raise(EXC_CODE_WRITE_SAME_SCRATCHPAD, EXC_OPERAND_RD);
        end if;
      end loop;
    end if;
    return result;
  end function;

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
  opcode_o    <= opcode;
  exec_o      <= '1' when state = HDC_EXEC else '0';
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
  -- Operand checks (rtl/regmap.yaml, in the order of the exc_code priority, operands in the
  -- order RS1, RS2, RD), computed ahead for each of the eight opcodes in two pipeline stages
  -- from the operand registers, and selected by the opcode pulse (P4.2 timing closure: done in
  -- the pulse cycle they were a 16 ns path at the Zybo configuration).
  --
  -- The result used in the pulse cycle t0 comes from the registers as they were in cycle t0-2.
  -- That is exact because the AXI4-Lite slave stores at most one write every three cycles
  -- (hdc_axil_regs: AWREADY waits for the write response), so no operand register can change
  -- in the cycle before the INSTR write; the assertion below checks it in simulation.
  ---------------------------------------------------------------------------------------------
  precheck : process (clk_i)
    constant BANK_BYTES : unsigned(39 downto 0) := to_unsigned(2**ADDR_WIDTH, 40);
    variable offs : ends_t;
  begin
    if rising_edge(clk_i) then
      offs(0) := resize(unsigned(rs1_i(ADDR_WIDTH-1 downto 0)), 40);
      offs(1) := resize(unsigned(rs2_i(ADDR_WIDTH-1 downto 0)), 40);
      offs(2) := resize(unsigned(rd_i(ADDR_WIDTH-1 downto 0)), 40);
      -- stage 1: the operands, and the footprint of the SEARCH classes (HVCLASS * HVSIZE)
      p_hvsize  <= hvsize_i;
      p_rs1     <= rs1_i;
      p_rs2     <= rs2_i;
      p_rd      <= rd_i;
      p_hvclass <= hvclass_i;
      p_wsize   <= wsize_i;
      p_rsize   <= rsize_i;
      if unsigned(hvclass_i) > MAX_CLASSES then
        p_cls_len <= BANK_BYTES + 1;               -- more classes than rows in a bank: overflow
      else
        p_cls_len <= resize(unsigned(hvclass_i(CLASS_W-1 downto 0)) *
                            unsigned(hvsize_i(ADDR_WIDTH downto 0)), 40);
      end if;
      -- the operand ends, offset + footprint (the footprints of check_operands)
      for k in 0 to 2 loop
        p_end_hv(k)   <= offs(k) + resize(unsigned(hvsize_i), 40);
        p_end_cnt(k)  <= offs(k) + resize(unsigned(hvsize_i) * to_unsigned(COUNTER_BITS, 8), 40);
        p_end_word(k) <= offs(k) + 4;
        p_end_bw(k)   <= offs(k) + resize(unsigned(wsize_i), 40);
        p_end_br(k)   <= offs(k) + resize(unsigned(rsize_i), 40);
      end loop;
      -- stage 2: the outcome for each opcode
      for op in 0 to OPCODE_WIDTH-1 loop
        chk(op) <= check_operands(op, p_hvsize, p_rs1, p_rs2, p_rd, p_hvclass, p_wsize, p_rsize,
                                  p_cls_len, p_end_hv, p_end_cnt, p_end_word, p_end_bw, p_end_br);
        -- TEMPORARY: the same outcome as before P10 (simulation only)
        assert check_operands(op, p_hvsize, p_rs1, p_rs2, p_rd, p_hvclass, p_wsize, p_rsize,
                              p_cls_len, p_end_hv, p_end_cnt, p_end_word, p_end_bw, p_end_br) =
               check_operands_ref(op, p_hvsize, p_rs1, p_rs2, p_rd, p_hvclass, p_wsize, p_rsize,
                                  p_cls_len)
          report "hdc_issue: precheck differs from the reference" severity failure;
      end loop;
      -- for the assertion: the operands the outcome was computed from
      q_hvsize  <= p_hvsize;
      q_rs1     <= p_rs1;
      q_rs2     <= p_rs2;
      q_rd      <= p_rd;
      q_hvclass <= p_hvclass;
      q_wsize   <= p_wsize;
      q_rsize   <= p_rsize;
    end if;
  end process;

  -- the outcome of the opcode of the pulse (one-hot)
  select_check : process (all)
  begin
    sel <= CHECK_OK;
    for op in 0 to OPCODE_WIDTH-1 loop
      if instr_i(op) = '1' then
        sel <= chk(op);
      end if;
    end loop;
  end process;

  stable_operands : process (clk_i)
  begin
    if rising_edge(clk_i) then
      assert not (rst_ni = '1' and state = HDC_INIT and unsigned(instr_i) /= 0 and
                  (q_hvsize /= hvsize_i or q_rs1 /= rs1_i or q_rs2 /= rs2_i or q_rd /= rd_i or
                   q_hvclass /= hvclass_i or q_wsize /= wsize_i or q_rsize /= rsize_i))
        report "hdc_issue: an operand register changed in the cycle before the INSTR write"
        severity failure;
    end if;
  end process;

  ---------------------------------------------------------------------------------------------
  -- Next state and busy. In INIT, an opcode pulse is accepted (next state EXEC) if its checks
  -- pass, otherwise it raises the exception and is discarded (the core stays in INIT, busy only
  -- in the pulse cycle). In EXEC: the sequencer. The opcode is always one of the eight
  -- (hdc_axil_regs raises ILLEGAL_INSTRUCTION for any other INSTR value and passes no pulse).
  ---------------------------------------------------------------------------------------------
  control : process (all)
  begin
    next_state <= HDC_INIT;
    busy       <= '0';
    case state is
      when HDC_INIT =>
        if unsigned(instr_i) /= 0 then
          busy <= '1';
          if sel.code = EXC_CODE_NONE then
            next_state <= HDC_EXEC;
          end if;
        end if;
      when HDC_EXEC =>
        -- (v1 also required an opcode pulse or busy in the previous cycle: always true in EXEC,
        -- whose first cycle follows the busy issue cycle and whose other cycles follow busy
        -- EXEC cycles)
        next_state <= seq_next_i;
        busy       <= seq_busy_i;
      when others =>
        null;
    end case;
  end process;
  exc_code    <= sel.code;
  exc_operand <= sel.opnd;

  -- An exception: the checks of an opcode pulse failed, or a MEMLD ended on a TLAST mismatch
  -- (in its last EXEC cycle, instead of done). The register file records it.
  issue_exc  <= '1' when state = HDC_INIT and unsigned(instr_i) /= 0 and exc_code /= EXC_CODE_NONE
                else '0';
  xfer_exc   <= '1' when state = HDC_EXEC and next_state = HDC_INIT and
                         v_instr_rep(OPCODE_MEMLD_BIT) = '1' and strm_tlast_error_i = '1' else '0';
  exc_set_o  <= issue_exc or xfer_exc;
  exc_code_o <= EXC_CODE_TLAST_MISMATCH when xfer_exc = '1' else exc_code;
  exc_info_o <= (EXC_OPERAND_WSIZE & v_instr_rep) when xfer_exc = '1'
                else (exc_operand & v_instr_rep);

  state_reg : process (clk_i, rst_ni)
  begin
    if rst_ni = '0' then
      state    <= HDC_INIT;
      opcode   <= (others => '0');
    elsif rising_edge(clk_i) then
      state    <= next_state;
      if state = HDC_INIT then
        opcode <= instr_rep_i;                                       -- re-latched in every INIT cycle
      end if;
    end if;
  end process;

  -- STATUS.busy: from the issue cycle to the last cycle in EXEC (PERM writes its last row
  -- after busy_o has fallen). An accepted instruction ends with done in its last EXEC cycle.
  status_busy   <= '1' when busy = '1' or state = HDC_EXEC else '0';
  status_busy_o <= status_busy;
  done_set_o    <= '1' when state = HDC_EXEC and next_state = HDC_INIT and xfer_exc = '0' else '0';
  running_o     <= '1' when state = HDC_EXEC else '0';
  start_o       <= accept;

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
    if accept = '1' then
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
      strm_rd_size_o <= rsize_i(ADDR_WIDTH downto 0);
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
      strm_wr_size_o <= wsize_i(ADDR_WIDTH downto 0);
      strm_wr_o      <= '1';
    else
      strm_wr_addr_o <= (others => '0');
      strm_wr_sel_o  <= (others => '0');
      strm_wr_size_o <= (others => '0');
      strm_wr_o      <= '0';
    end if;
  end process;

  strm_start_o <= accept and (instr_i(HVMEMSTR_bit_position) or instr_i(HVMEMLD_bit_position));

end architecture;
