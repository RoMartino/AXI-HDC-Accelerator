-- SPDX-License-Identifier: Apache-2.0
-- Copyright (c) 2025-2026 Rocco Martino
--
-- AXI4-Lite slave and register file of the accelerator: the map of rtl/regmap.yaml (constants
-- in the generated package hdc_regmap_pkg, documentation in docs/register-map.md).
--
--   0x00 HVSIZE  0x08 RS1  0x0C RS2  0x10 RD  0x18 HVCLASS  0x20 RSIZE  0x24 WSIZE  0x7C TEST
--                read/write operand registers
--   0x14 INSTR   writing it issues an instruction: if the core is running one, or is held in
--                reset (rst_ni, the cycles of its release, the cycle after a soft reset), the
--                write is rejected (nothing changes except STATUS.rejected: the instruction is
--                not accepted, so no done or error will follow); otherwise, if the value is
--                one of the eight opcodes it is passed to the core as a one-cycle pulse
--                (instr_o) and becomes the value INSTR reads (the last accepted opcode), and
--                any other value raises ILLEGAL_INSTRUCTION here (INSTR keeps its value)
--   0x2C SIMD, 0x30 SPM_NUM, 0x4C ID, 0x50 VERSION, 0x54 CONFIG: read-only identity
--   0x34-0x48 PERF_*: performance counters (read only): the cycles with STATUS.busy = 1, per type
--                of the instruction that runs (the last accepted opcode; MEMLD and MEMSTR have
--                no counter), modulo 2**32; cleared by the AXI reset and CONTROL.perf_clear only.
--                Read 0 with PERFORMANCE_COUNTER = false.
--   0x58 STATUS  busy (live) and the sticky flags done, error, overflow, rejected: set by the
--                hardware, cleared by writing 1 (W1C); a flag set in the same cycle as a write
--                that clears it stays set
--   0x5C CONTROL irq_en_done, irq_en_error (read/write); soft_reset (write 1: one-cycle
--                soft_reset_o, which resets the core, and the fields marked "clear" for a soft
--                reset in regmap.yaml; core status pulses in that cycle and the next one are
--                ignored, the core being reset the next cycle); perf_clear (write 1: the
--                performance counters are 0 from the next cycle)
--   0x60 EXC_CODE, 0x6C EXC_INFO: the first exception since STATUS.error was cleared (captured
--                when error goes to 1, or when an exception comes in the cycle of the write
--                that clears it), cleared with error: EXC_CODE /= 0 if and only if error = 1
--   0x64 SEARCH_DIST, 0x68 SEARCH_IDX: distance and index found by the last SEARCH that ended
--                with done (written when it writes its result)
--   other words (HVTYPE 0x04, HDC_REQ 0x1C, INTERRUPT 0x28, 0x70-0x78): reserved, read 0
--
-- Bus (P4.2.8, notes of regmap.yaml): the slave decodes the low 12 address bits (4 KiB); a
-- read of a word of the map answers OKAY (reserved words and bits read 0), a read at 0x80 or
-- above SLVERR with data 0; a write answers SLVERR and changes nothing when its offset is 0x80
-- or above, when the word has no writable field (reserved, read only) or when WSTRB is not
-- 0b1111; writes to read-only bits of a writable word are ignored. A read address is accepted
-- only when no read response is waiting (v1 accepted it while RVALID was high and lost the
-- response, audit A.8). irq_o = (done and irq_en_done) or (error and irq_en_error).
-- The register file and the core run on the same clock (hdc_accel_top).

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

use work.hdc_regmap_pkg.all;

entity hdc_axil_regs is
  generic (
    SIMD                : natural;
    SPM_NUM             : natural;
    COUNTER_BITS        : natural;
    ADDR_WIDTH          : natural;
    PERFORMANCE_COUNTER : boolean;
    C_S_AXI_DATA_WIDTH  : integer := 32;
    C_S_AXI_ADDR_WIDTH  : integer := REGMAP_DECODE_BITS
  );
  port (
    -- AXI4-Lite slave
    s_axi_aclk_i    : in  std_logic;
    s_axi_aresetn_i : in  std_logic;
    s_axi_awaddr_i  : in  std_logic_vector(C_S_AXI_ADDR_WIDTH-1 downto 0);
    s_axi_awvalid_i : in  std_logic;
    s_axi_awready_o : out std_logic;
    s_axi_wdata_i   : in  std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
    s_axi_wstrb_i   : in  std_logic_vector((C_S_AXI_DATA_WIDTH/8)-1 downto 0);
    s_axi_wvalid_i  : in  std_logic;
    s_axi_wready_o  : out std_logic;
    s_axi_bresp_o   : out std_logic_vector(1 downto 0);
    s_axi_bvalid_o  : out std_logic;
    s_axi_bready_i  : in  std_logic;
    s_axi_araddr_i  : in  std_logic_vector(C_S_AXI_ADDR_WIDTH-1 downto 0);
    s_axi_arvalid_i : in  std_logic;
    s_axi_arready_o : out std_logic;
    s_axi_rdata_o   : out std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
    s_axi_rresp_o   : out std_logic_vector(1 downto 0);
    s_axi_rvalid_o  : out std_logic;
    s_axi_rready_i  : in  std_logic;
    -- operand registers to the core (the core captures them when it accepts an instruction)
    hvsize_o        : out std_logic_vector(31 downto 0);
    rs1_o           : out std_logic_vector(31 downto 0);
    rs2_o           : out std_logic_vector(31 downto 0);
    rd_o            : out std_logic_vector(31 downto 0);
    instr_o         : out std_logic_vector(7 downto 0);     -- one-cycle pulse of an accepted opcode
    instr_rep_o     : out std_logic_vector(7 downto 0);     -- last accepted opcode
    hvclass_o       : out std_logic_vector(31 downto 0);
    rsize_o         : out std_logic_vector(31 downto 0);
    wsize_o         : out std_logic_vector(31 downto 0);
    -- core status
    busy_i          : in  std_logic;                        -- STATUS.busy
    running_i       : in  std_logic;                        -- an accepted instruction runs
    core_reset_i    : in  std_logic;                        -- the core is held in reset
    done_set_i      : in  std_logic;                        -- an instruction ended (pulse)
    exc_set_i       : in  std_logic;                        -- an instruction raised (pulse)
    exc_code_i      : in  std_logic_vector(15 downto 0);    -- its EXC_CODE
    exc_info_i      : in  std_logic_vector(11 downto 0);    -- its EXC_INFO (operand & opcode)
    overflow_set_i  : in  std_logic;                        -- a BUNDLE counter wrapped (pulse)
    search_set_i    : in  std_logic;                        -- a SEARCH ends (pulse)
    search_dist_i   : in  std_logic_vector(31 downto 0);    -- its distance and index
    search_idx_i    : in  std_logic_vector(31 downto 0);
    irq_o           : out std_logic;                        -- interrupt (level)
    soft_reset_o    : out std_logic                         -- CONTROL.soft_reset (pulse)
  );
end entity;

architecture rtl of hdc_axil_regs is

  constant ADDR_LSB    : integer := (C_S_AXI_DATA_WIDTH/32) + 1;
  constant RESP_OKAY   : std_logic_vector(1 downto 0) := "00";
  constant RESP_SLVERR : std_logic_vector(1 downto 0) := "10";

  subtype word_t is std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
  type perf_t is array (REG_PERF_BUNDLE_INDEX to REG_PERF_SEARCH_INDEX) of unsigned(31 downto 0);

  constant CONFIG_WORD : word_t :=
    pack_config(SIMD, SPM_NUM, COUNTER_BITS, ADDR_WIDTH, PERFORMANCE_COUNTER);

  signal axi_awaddr  : std_logic_vector(C_S_AXI_ADDR_WIDTH-1 downto 0);
  signal axi_awready : std_logic;
  signal axi_wready  : std_logic;
  signal axi_bresp   : std_logic_vector(1 downto 0);
  signal axi_bvalid  : std_logic;
  signal axi_araddr  : std_logic_vector(C_S_AXI_ADDR_WIDTH-1 downto 0);
  signal axi_arready : std_logic;
  signal axi_rdata   : word_t;
  signal axi_rresp   : std_logic_vector(1 downto 0);
  signal axi_rvalid  : std_logic;
  signal aw_en       : std_logic;
  signal reg_wren    : std_logic;
  signal reg_rden    : std_logic;
  signal reg_out     : word_t;
  signal widx        : natural;                               -- word index of the write
  signal wr_ok       : boolean;                               -- the write has an effect
  signal soft_reset, perf_clear : std_logic;
  signal operand_wr_d : std_logic := '0';                     -- an operand written last cycle

  -- storage
  signal hvsize, rs1, rs2, rd, hvclass, rsize, wsize, test : word_t;
  signal control     : word_t;                                -- only the rw bits are stored
  signal instr_pulse : word_t;                                -- accepted opcode, one cycle
  signal instr_last  : word_t;                                -- last accepted opcode
  signal st_done, st_rejected, st_error, st_overflow : std_logic;
  signal exc_code : std_logic_vector(EXC_CODE_WIDTH-1 downto 0);
  signal exc_info : std_logic_vector(EXC_INFO_OPERAND_MSB downto 0);
  signal search_dist, search_idx : word_t;
  signal perf        : perf_t;


  -- the value written to INSTR is one of the eight one-hot opcodes
  function legal_opcode(v : std_logic_vector) return boolean is
  begin
    return unsigned(v(v'high downto OPCODE_WIDTH)) = 0 and
           (v(OPCODE_WIDTH-1 downto 0) = OPCODE_BIND or v(OPCODE_WIDTH-1 downto 0) = OPCODE_BUNDLE or
            v(OPCODE_WIDTH-1 downto 0) = OPCODE_CLIP or v(OPCODE_WIDTH-1 downto 0) = OPCODE_PERM or
            v(OPCODE_WIDTH-1 downto 0) = OPCODE_SIM or v(OPCODE_WIDTH-1 downto 0) = OPCODE_SEARCH or
            v(OPCODE_WIDTH-1 downto 0) = OPCODE_MEMLD or v(OPCODE_WIDTH-1 downto 0) = OPCODE_MEMSTR);
  end function;

  -- opcode bit counted by a performance counter
  function perf_opcode_bit(idx : natural) return natural is
  begin
    case idx is
      when REG_PERF_BUNDLE_INDEX => return OPCODE_BUNDLE_BIT;
      when REG_PERF_BIND_INDEX   => return OPCODE_BIND_BIT;
      when REG_PERF_SIM_INDEX    => return OPCODE_SIM_BIT;
      when REG_PERF_CLIP_INDEX   => return OPCODE_CLIP_BIT;
      when REG_PERF_PERM_INDEX   => return OPCODE_PERM_BIT;
      when others                => return OPCODE_SEARCH_BIT;
    end case;
  end function;

  -- the word holds a field software can write (rw, w1c, w1p, cmd)
  function writable(idx : natural) return boolean is
  begin
    case idx is
      when REG_HVSIZE_INDEX | REG_RS1_INDEX | REG_RS2_INDEX | REG_RD_INDEX | REG_INSTR_INDEX |
           REG_HVCLASS_INDEX | REG_RSIZE_INDEX | REG_WSIZE_INDEX | REG_STATUS_INDEX |
           REG_CONTROL_INDEX | REG_TEST_INDEX => return true;
      when others => return false;
    end case;
  end function;

begin

  s_axi_awready_o <= axi_awready;
  s_axi_wready_o  <= axi_wready;
  s_axi_bresp_o   <= axi_bresp;
  s_axi_bvalid_o  <= axi_bvalid;
  s_axi_arready_o <= axi_arready;
  s_axi_rdata_o   <= axi_rdata;
  s_axi_rresp_o   <= axi_rresp;
  s_axi_rvalid_o  <= axi_rvalid;

  -- Write address: accepted together with the data, one transaction at a time. AWREADY is not
  -- raised again before the write response has been taken (aw_en), so two writes are stored
  -- at least three cycles apart (write in cycle t, response taken in t+1 at the earliest, the
  -- next AWREADY in t+2, the next write in t+3).
  --
  -- hdc_issue relies on one consequence, and only on that one: NO OPERAND REGISTER (HVSIZE,
  -- RS1, RS2, RD, HVCLASS, RSIZE, WSIZE) IS WRITTEN IN THE CYCLE IMMEDIATELY BEFORE A WRITE TO
  -- INSTR. Its operand checks are computed ahead from the registers of two cycles before the
  -- opcode pulse (hdc_issue, precheck). A change to this channel that breaks the rule breaks
  -- those checks: the assertion in write_regs stops the simulation, and the unit test
  -- test_regs_write_spacing (sim/unit/v2/test_regs_v2.py) measures the spacing.
  aw_channel : process (s_axi_aclk_i)
  begin
    if rising_edge(s_axi_aclk_i) then
      if s_axi_aresetn_i = '0' then
        axi_awready <= '0';
        aw_en       <= '1';
        axi_awaddr  <= (others => '0');
      else
        if axi_awready = '0' and s_axi_awvalid_i = '1' and s_axi_wvalid_i = '1' and aw_en = '1' then
          axi_awready <= '1';
          aw_en       <= '0';
          axi_awaddr  <= s_axi_awaddr_i;
        elsif s_axi_bready_i = '1' and axi_bvalid = '1' then
          axi_awready <= '0';
          aw_en       <= '1';
        else
          axi_awready <= '0';
        end if;
      end if;
    end if;
  end process;

  w_channel : process (s_axi_aclk_i)
  begin
    if rising_edge(s_axi_aclk_i) then
      if s_axi_aresetn_i = '0' then
        axi_wready <= '0';
      else
        if axi_wready = '0' and s_axi_wvalid_i = '1' and s_axi_awvalid_i = '1' and aw_en = '1' then
          axi_wready <= '1';
        else
          axi_wready <= '0';
        end if;
      end if;
    end if;
  end process;

  reg_wren <= axi_wready and s_axi_wvalid_i and axi_awready and s_axi_awvalid_i;
  widx     <= to_integer(unsigned(axi_awaddr(REGMAP_DECODE_BITS-1 downto ADDR_LSB)));
  -- a write has an effect only on a writable word of the map, with all four byte strobes
  wr_ok    <= widx < REGMAP_NUM_WORDS and writable(widx) and s_axi_wstrb_i = "1111";

  ---------------------------------------------------------------------------------------------
  -- Register writes. INSTR: accepted only while the core is idle (and no pulse is in flight).
  -- STATUS: the hardware sets the flags; a write of 1 clears them, but a set in the same cycle
  -- wins.
  ---------------------------------------------------------------------------------------------
  write_regs : process (s_axi_aclk_i)
    variable instr_write, clear_done, clear_rejected, set_rejected, clear_error : boolean;
    variable clear_overflow, do_soft_reset, core_ok : boolean;
    variable set_error : boolean;
    variable new_code  : std_logic_vector(EXC_CODE_WIDTH-1 downto 0);
    variable new_info  : std_logic_vector(EXC_INFO_OPERAND_MSB downto 0);
    variable value : word_t;
  begin
    if rising_edge(s_axi_aclk_i) then
      instr_pulse <= (others => '0');
      soft_reset  <= '0';
      perf_clear  <= '0';
      operand_wr_d <= '0';
      if reg_wren = '1' and wr_ok and
         (widx = REG_HVSIZE_INDEX or widx = REG_RS1_INDEX or widx = REG_RS2_INDEX or
          widx = REG_RD_INDEX or widx = REG_HVCLASS_INDEX or widx = REG_RSIZE_INDEX or
          widx = REG_WSIZE_INDEX) then
        operand_wr_d <= '1';
      end if;
      if s_axi_aresetn_i = '0' then
        hvsize      <= REG_HVSIZE_RESET;
        rs1         <= REG_RS1_RESET;
        rs2         <= REG_RS2_RESET;
        rd          <= REG_RD_RESET;
        hvclass     <= REG_HVCLASS_RESET;
        rsize       <= REG_RSIZE_RESET;
        wsize       <= REG_WSIZE_RESET;
        test        <= REG_TEST_RESET;
        control     <= REG_CONTROL_RESET;
        instr_last  <= REG_INSTR_RESET;
        st_done     <= '0';
        st_rejected <= '0';
        st_error    <= '0';
        st_overflow <= '0';
        exc_code    <= (others => '0');
        exc_info    <= (others => '0');
        search_dist <= REG_SEARCH_DIST_RESET;
        search_idx  <= REG_SEARCH_IDX_RESET;
      else
        -- the core status pulses count unless a soft reset is under way (the core is reset in
        -- the cycle after the CONTROL write, and runs normally until then)
        core_ok := soft_reset = '0';
        if search_set_i = '1' and core_ok then
          search_dist <= search_dist_i;
          search_idx  <= search_idx_i;
        end if;
        instr_write    := false;
        clear_done     := false;
        clear_rejected := false;
        clear_error    := false;
        clear_overflow := false;
        do_soft_reset  := false;
        if reg_wren = '1' and wr_ok then
          case widx is
            when REG_HVSIZE_INDEX  => hvsize  <= s_axi_wdata_i;
            when REG_RS1_INDEX     => rs1     <= s_axi_wdata_i;
            when REG_RS2_INDEX     => rs2     <= s_axi_wdata_i;
            when REG_RD_INDEX      => rd      <= s_axi_wdata_i;
            when REG_HVCLASS_INDEX => hvclass <= s_axi_wdata_i;
            when REG_RSIZE_INDEX   => rsize   <= s_axi_wdata_i;
            when REG_WSIZE_INDEX   => wsize   <= s_axi_wdata_i;
            when REG_TEST_INDEX    => test    <= s_axi_wdata_i;
            when REG_CONTROL_INDEX =>
              control <= s_axi_wdata_i and REG_CONTROL_RW_MASK;
              do_soft_reset := s_axi_wdata_i(CONTROL_SOFT_RESET_BIT) = '1';
              if s_axi_wdata_i(CONTROL_PERF_CLEAR_BIT) = '1' then
                perf_clear <= '1';
              end if;
            when REG_INSTR_INDEX   =>
              instr_write := true;
            when REG_STATUS_INDEX  =>
              value := s_axi_wdata_i;
              clear_done     := value(STATUS_DONE_BIT) = '1';
              clear_rejected := value(STATUS_REJECTED_BIT) = '1';
              clear_error    := value(STATUS_ERROR_BIT) = '1';
              clear_overflow := value(STATUS_OVERFLOW_BIT) = '1';
            when others =>
              null;                                         -- read-only or reserved
          end case;
        end if;
        -- INSTR: reject (an opcode pulse still in flight counts as running), raise
        -- ILLEGAL_INSTRUCTION, or accept. The core reports the exceptions of its checks.
        set_rejected := false;
        set_error    := exc_set_i = '1' and core_ok;
        new_code     := exc_code_i;
        new_info     := exc_info_i;
        if instr_write then
          value := s_axi_wdata_i;
          if running_i = '1' or core_reset_i = '1' or unsigned(instr_pulse) /= 0 then
            set_rejected := true;                                  -- the pulse would be lost
          elsif not legal_opcode(value) then
            set_error := true;
            new_code  := EXC_CODE_ILLEGAL_INSTRUCTION;
            new_info  := EXC_OPERAND_INSTR & x"00";              -- no opcode is shown
          else
            instr_pulse <= value;
            instr_last  <= value;
          end if;
        end if;
        -- the rule hdc_issue relies on (see aw_channel); simulation only
        assert not (instr_write and operand_wr_d = '1')
          report "hdc_axil_regs: an operand register was written in the cycle before INSTR"
          severity failure;
        -- error, EXC_CODE, EXC_INFO: the first exception is kept until error is cleared; one that
        -- comes in the cycle of the clearing write wins and is recorded
        if set_error then
          st_error <= '1';
          if st_error = '0' or clear_error then
            exc_code <= new_code;
            exc_info <= new_info;
          end if;
        elsif clear_error then
          st_error <= '0';
          exc_code <= (others => '0');
          exc_info <= (others => '0');
        end if;
        -- sticky flags: set wins over clear
        if done_set_i = '1' and core_ok then
          st_done <= '1';
        elsif clear_done then
          st_done <= '0';
        end if;
        if set_rejected then
          st_rejected <= '1';
        elsif clear_rejected then
          st_rejected <= '0';
        end if;
        if overflow_set_i = '1' and core_ok then
          st_overflow <= '1';
        elsif clear_overflow then
          st_overflow <= '0';
        end if;
        -- soft reset: the core is reset in the next cycle (soft_reset_o); the fields marked
        -- "clear" for a soft reset return to their reset value now (it wins over any set)
        if do_soft_reset then
          soft_reset  <= '1';
          instr_pulse <= (others => '0');
          instr_last  <= REG_INSTR_RESET;
          st_done     <= '0';
          st_rejected <= '0';
          st_error    <= '0';
          st_overflow <= '0';
          exc_code    <= (others => '0');
          exc_info    <= (others => '0');
          search_dist <= REG_SEARCH_DIST_RESET;
          search_idx  <= REG_SEARCH_IDX_RESET;
        end if;
      end if;
    end if;
  end process;

  -- Write response.
  b_channel : process (s_axi_aclk_i)
  begin
    if rising_edge(s_axi_aclk_i) then
      if s_axi_aresetn_i = '0' then
        axi_bvalid <= '0';
        axi_bresp  <= "00";
      else
        if axi_awready = '1' and s_axi_awvalid_i = '1' and axi_wready = '1' and s_axi_wvalid_i = '1'
           and axi_bvalid = '0' then
          axi_bvalid <= '1';
          axi_bresp  <= RESP_OKAY when wr_ok else RESP_SLVERR;
        elsif s_axi_bready_i = '1' and axi_bvalid = '1' then
          axi_bvalid <= '0';
        end if;
      end if;
    end if;
  end process;

  -- Read address: accepted only when no read response is waiting (audit A.8).
  ar_channel : process (s_axi_aclk_i)
  begin
    if rising_edge(s_axi_aclk_i) then
      if s_axi_aresetn_i = '0' then
        axi_arready <= '0';
        axi_araddr  <= (others => '1');
      else
        if axi_arready = '0' and s_axi_arvalid_i = '1' and axi_rvalid = '0' then
          axi_arready <= '1';
          axi_araddr  <= s_axi_araddr_i;
        else
          axi_arready <= '0';
        end if;
      end if;
    end if;
  end process;

  r_channel : process (s_axi_aclk_i)
  begin
    if rising_edge(s_axi_aclk_i) then
      if s_axi_aresetn_i = '0' then
        axi_rvalid <= '0';
        axi_rresp  <= "00";
      else
        if axi_arready = '1' and s_axi_arvalid_i = '1' and axi_rvalid = '0' then
          axi_rvalid <= '1';
          if to_integer(unsigned(axi_araddr(REGMAP_DECODE_BITS-1 downto ADDR_LSB))) < REGMAP_NUM_WORDS then
            axi_rresp <= RESP_OKAY;
          else
            axi_rresp <= RESP_SLVERR;                          -- 0x80 and above
          end if;
        elsif axi_rvalid = '1' and s_axi_rready_i = '1' then
          axi_rvalid <= '0';
        end if;
      end if;
    end if;
  end process;

  -- Read multiplexer.
  read_mux : process (all)
    variable idx    : integer;
    variable status : word_t;
  begin
    status := (others => '0');
    status(STATUS_BUSY_BIT)     := busy_i;
    status(STATUS_DONE_BIT)     := st_done;
    status(STATUS_ERROR_BIT)    := st_error;
    status(STATUS_OVERFLOW_BIT) := st_overflow;
    status(STATUS_REJECTED_BIT) := st_rejected;
    idx := to_integer(unsigned(axi_araddr(REGMAP_DECODE_BITS-1 downto ADDR_LSB)));
    case idx is
      when REG_HVSIZE_INDEX  => reg_out <= hvsize;
      when REG_RS1_INDEX     => reg_out <= rs1;
      when REG_RS2_INDEX     => reg_out <= rs2;
      when REG_RD_INDEX      => reg_out <= rd;
      when REG_INSTR_INDEX   => reg_out <= instr_last;
      when REG_HVCLASS_INDEX => reg_out <= hvclass;
      when REG_RSIZE_INDEX   => reg_out <= rsize;
      when REG_WSIZE_INDEX   => reg_out <= wsize;
      when REG_SIMD_INDEX    => reg_out <= pack_simd(SIMD);
      when REG_SPM_NUM_INDEX => reg_out <= pack_spm_num(SPM_NUM);
      when REG_PERF_BUNDLE_INDEX to REG_PERF_SEARCH_INDEX =>
        reg_out <= std_logic_vector(perf(idx));
      when REG_ID_INDEX      => reg_out <= REG_ID_RESET;
      when REG_VERSION_INDEX => reg_out <= REG_VERSION_RESET;
      when REG_CONFIG_INDEX  => reg_out <= CONFIG_WORD;
      when REG_STATUS_INDEX  => reg_out <= status;
      when REG_CONTROL_INDEX => reg_out <= control;
      when REG_SEARCH_DIST_INDEX => reg_out <= search_dist;
      when REG_SEARCH_IDX_INDEX  => reg_out <= search_idx;
      when REG_EXC_CODE_INDEX =>
        reg_out <= (others => '0');
        reg_out(EXC_CODE_CODE_MSB downto EXC_CODE_CODE_LSB) <= exc_code;
      when REG_EXC_INFO_INDEX =>
        reg_out <= (others => '0');
        reg_out(EXC_INFO_OPERAND_MSB downto EXC_INFO_OPCODE_LSB) <= exc_info;
      when REG_TEST_INDEX    => reg_out <= test;
      when others            => reg_out <= (others => '0');      -- reserved, 0x80 and above
    end case;
  end process;

  reg_rden <= axi_arready and s_axi_arvalid_i and (not axi_rvalid);

  r_data : process (s_axi_aclk_i)
  begin
    if rising_edge(s_axi_aclk_i) then
      if s_axi_aresetn_i = '0' then
        axi_rdata <= (others => '0');
      elsif reg_rden = '1' then
        axi_rdata <= reg_out;
      end if;
    end if;
  end process;

  -- Performance counters: every cycle with STATUS.busy = 1 counts for the type of the last
  -- accepted opcode (the instruction that runs, including one that ends with an exception).
  gen_perf : if PERFORMANCE_COUNTER generate
    perf_count : process (s_axi_aclk_i)
    begin
      if rising_edge(s_axi_aclk_i) then
        if s_axi_aresetn_i = '0' or perf_clear = '1' then
          perf <= (others => (others => '0'));
        elsif busy_i = '1' then
          for k in perf'range loop
            if instr_last(perf_opcode_bit(k)) = '1' then
              perf(k) <= perf(k) + 1;
            end if;
          end loop;
        end if;
      end if;
    end process;
  end generate;

  gen_no_perf : if not PERFORMANCE_COUNTER generate
    perf <= (others => (others => '0'));
  end generate;

  hvsize_o    <= hvsize;
  rs1_o       <= rs1;
  rs2_o       <= rs2;
  rd_o        <= rd;
  instr_o     <= instr_pulse(7 downto 0);
  instr_rep_o <= instr_last(7 downto 0);
  hvclass_o   <= hvclass;
  rsize_o     <= rsize;
  wsize_o     <= wsize;
  irq_o        <= (st_done and control(CONTROL_IRQ_EN_DONE_BIT)) or
                  (st_error and control(CONTROL_IRQ_EN_ERROR_BIT));
  soft_reset_o <= soft_reset;

  assert C_S_AXI_ADDR_WIDTH >= REGMAP_DECODE_BITS
    report "hdc_axil_regs: the AXI address must have at least REGMAP_DECODE_BITS bits"
    severity failure;

end architecture;
