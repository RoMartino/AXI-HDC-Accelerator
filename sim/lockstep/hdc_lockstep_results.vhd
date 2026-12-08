-- SPDX-License-Identifier: Apache-2.0
-- Copyright (c) 2025-2026 Rocco Martino
--
-- Lockstep harness, mode "end of instruction, results only" (docs/verification.md section
-- 10.4): the v1 accelerator (hdl/, compiled into library hdc_v1) and rtl/ run on the same
-- AXI4-Lite and AXI-Stream traffic, but they are compared on their results only, not cycle by
-- cycle. It is the reference of the P4.2 fixes up to the removal of pi (P4.2.6): a fix that
-- changes a result under the safe conditions of the characterisation suite is a regression.
--
-- * The AXI4-Lite outputs, done_hdc_o and the stream outputs of the harness are those of v1;
--   busy_hdc_o and load_store_busy_o are the OR of the two designs, so a test bench that waits
--   for busy to fall waits for both.
-- * Input stream: v1 takes the beats from the test bench. Every beat v1 accepts (TVALID and its
--   TREADY) is pushed into a FIFO inside the harness, which feeds rtl/ with its own handshake:
--   rtl/ receives exactly the beats v1 consumed, in the same order, whenever it is ready.
-- * Output stream: both designs see the TREADY of the test bench; the beats each one sends are
--   queued and compared in order (data and TLAST).
-- * Scratchpads: every write of either side (lane RAM write ports, through external names)
--   updates a shadow copy of that side's scratchpad and marks the row dirty. When both designs
--   have been idle for IDLE_CYCLES cycles (busy and load_store_busy low on both, input FIFO
--   empty), every dirty row is compared on the two sides and the dirty list is cleared. Both
--   scratchpads start at zero, so equal rows after every check mean equal contents.
-- * The first difference is reported with bank, row, lane and time; with STOP_ON_MISMATCH the
--   simulation stops there (a red run). checked_rows_o counts the rows compared (the self-test
--   of sim/lockstep/test_lockstep_results.py requires it to grow).
-- * SELF_TEST inverts bit 0 of every beat given to rtl/: the checker must report it.
-- * HVCLASS: v1 takes the bytes of the classes of a SEARCH, rtl/ (from P4.2.2) the number of
--   classes. The harness gives rtl/ the value written divided by the HVSIZE of v1.

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use ieee.math_real.all;

library hdc_v1;

entity hdc_lockstep_results is
  generic (
    SPM_NUM              : natural := 4;
    ADDR_WIDTH           : natural := 16;
    SIMD                 : natural := 1;
    COUNTER_BITS         : natural := 4;
    PERFORMANCE_COUNTER  : boolean := true;
    C_S00_AXI_DATA_WIDTH : integer := 32;
    C_S00_AXI_ADDR_WIDTH : integer := 7;
    STOP_ON_MISMATCH     : boolean := true;
    SELF_TEST            : boolean := false;    -- invert bit 0 of every beat given to rtl/
    IDLE_CYCLES          : positive := 8        -- both idle this long: compare the dirty rows
  );
  port (
    clk_i             : in  std_logic;
    rst_ni            : in  std_logic;
    load_store_busy_o : out std_logic;
    done_hdc_o        : out std_logic;
    busy_hdc_o        : out std_logic;
    s_axis_tdata      : in  std_logic_vector((SIMD*32)-1 downto 0);
    s_axis_tvalid     : in  std_logic;
    s_axis_tready     : out std_logic;
    s_axis_tlast      : in  std_logic;
    m_axis_tdata      : out std_logic_vector((SIMD*32)-1 downto 0);
    m_axis_tvalid     : out std_logic;
    m_axis_tready     : in  std_logic;
    m_axis_tlast      : out std_logic;
    s00_axi_aclk      : in  std_logic;
    s00_axi_aresetn   : in  std_logic;
    s00_axi_awaddr    : in  std_logic_vector(C_S00_AXI_ADDR_WIDTH-1 downto 0);
    s00_axi_awprot    : in  std_logic_vector(2 downto 0);
    s00_axi_awvalid   : in  std_logic;
    s00_axi_awready   : out std_logic;
    s00_axi_wdata     : in  std_logic_vector(C_S00_AXI_DATA_WIDTH-1 downto 0);
    s00_axi_wstrb     : in  std_logic_vector((C_S00_AXI_DATA_WIDTH/8)-1 downto 0);
    s00_axi_wvalid    : in  std_logic;
    s00_axi_wready    : out std_logic;
    s00_axi_bresp     : out std_logic_vector(1 downto 0);
    s00_axi_bvalid    : out std_logic;
    s00_axi_bready    : in  std_logic;
    s00_axi_araddr    : in  std_logic_vector(C_S00_AXI_ADDR_WIDTH-1 downto 0);
    s00_axi_arprot    : in  std_logic_vector(2 downto 0);
    s00_axi_arvalid   : in  std_logic;
    s00_axi_arready   : out std_logic;
    s00_axi_rdata     : out std_logic_vector(C_S00_AXI_DATA_WIDTH-1 downto 0);
    s00_axi_rresp     : out std_logic_vector(1 downto 0);
    s00_axi_rvalid    : out std_logic;
    s00_axi_rready    : in  std_logic;
    -- checker status
    mismatch_o        : out std_logic;
    checked_rows_o    : out std_logic_vector(31 downto 0);
    stream_beats_o    : out std_logic_vector(31 downto 0)       -- output beats compared
  );
end entity;

architecture sim of hdc_lockstep_results is

  constant ROW    : natural := SIMD*32;
  constant SIMD_B : natural := integer(ceil(log2(real(SIMD))));
  constant RAM_AW : natural := ADDR_WIDTH - (SIMD_B + 2);        -- row address bits of a lane RAM
  constant ROWS   : natural := 2**RAM_AW;                         -- rows per bank
  constant LANES  : natural := SIMD*SPM_NUM;
  constant NROWS  : natural := ROWS*SPM_NUM;                      -- rows of the whole scratchpad
  constant QDEPTH : natural := 2048;                              -- stream queues (beats)

  -- outputs of the two tops (r = v1 reference, d = design under test)
  signal r_ls_busy, d_ls_busy, r_done, d_done, r_busy, d_busy : std_logic;
  signal r_s_tready, d_s_tready, r_m_tvalid, d_m_tvalid, r_m_tlast, d_m_tlast : std_logic;
  signal r_m_tdata, d_m_tdata : std_logic_vector(ROW-1 downto 0);
  signal r_awready, d_awready, r_wready, d_wready, r_bvalid, d_bvalid : std_logic;
  signal r_arready, d_arready, r_rvalid, d_rvalid : std_logic;
  signal r_bresp, d_bresp, r_rresp, d_rresp : std_logic_vector(1 downto 0);
  signal r_rdata, d_rdata : std_logic_vector(C_S00_AXI_DATA_WIDTH-1 downto 0);

  -- input stream of rtl/: the beats v1 accepted, replayed from a FIFO
  signal d_s_tvalid : std_logic := '0';
  signal d_s_tlast  : std_logic := '0';
  signal d_s_tdata  : std_logic_vector(ROW-1 downto 0) := (others => '0');
  signal in_empty   : boolean := true;

  signal d_wdata_in : std_logic_vector(C_S00_AXI_DATA_WIDTH-1 downto 0);  -- AXI data to rtl/
  signal v1_hvsize  : std_logic_vector(31 downto 0) := (others => '0');
  signal mismatch_mem, mismatch_strm : std_logic := '0';          -- one driver per checker
  signal checked_rows, stream_beats  : unsigned(31 downto 0) := (others => '0');

  type row_queue_t is array (0 to QDEPTH-1) of std_logic_vector(ROW downto 0);  -- TLAST & data

  procedure check(constant what : in string; constant ok : in boolean;
                  signal flag : inout std_logic) is
  begin
    if not ok then
      flag <= '1';
      report "LOCKSTEP (results) MISMATCH: " & what & " at " & time'image(now) severity error;
      assert not STOP_ON_MISMATCH report "lockstep: stopping at the first mismatch"
        severity failure;
    end if;
  end procedure;

begin

  u_ref : entity hdc_v1.HDC_HW_Accelerator_v1_0_wrapper
    generic map (
      SPM_NUM => SPM_NUM, ADDR_WIDTH => ADDR_WIDTH, SIMD => SIMD, COUNTER_BITS => COUNTER_BITS,
      PERFORMANCE_COUNTER => PERFORMANCE_COUNTER, C_S00_AXI_DATA_WIDTH => C_S00_AXI_DATA_WIDTH,
      C_S00_AXI_ADDR_WIDTH => C_S00_AXI_ADDR_WIDTH)
    port map (
      clk_i => clk_i, rst_ni => rst_ni, load_store_busy_o => r_ls_busy, done_hdc_o => r_done,
      busy_hdc_o => r_busy,
      s_axis_tdata => s_axis_tdata, s_axis_tvalid => s_axis_tvalid, s_axis_tready => r_s_tready,
      s_axis_tlast => s_axis_tlast,
      m_axis_tdata => r_m_tdata, m_axis_tvalid => r_m_tvalid, m_axis_tready => m_axis_tready,
      m_axis_tlast => r_m_tlast,
      s00_axi_aclk => s00_axi_aclk, s00_axi_aresetn => s00_axi_aresetn,
      s00_axi_awaddr => s00_axi_awaddr, s00_axi_awprot => s00_axi_awprot,
      s00_axi_awvalid => s00_axi_awvalid, s00_axi_awready => r_awready,
      s00_axi_wdata => s00_axi_wdata, s00_axi_wstrb => s00_axi_wstrb,
      s00_axi_wvalid => s00_axi_wvalid, s00_axi_wready => r_wready,
      s00_axi_bresp => r_bresp, s00_axi_bvalid => r_bvalid, s00_axi_bready => s00_axi_bready,
      s00_axi_araddr => s00_axi_araddr, s00_axi_arprot => s00_axi_arprot,
      s00_axi_arvalid => s00_axi_arvalid, s00_axi_arready => r_arready,
      s00_axi_rdata => r_rdata, s00_axi_rresp => r_rresp, s00_axi_rvalid => r_rvalid,
      s00_axi_rready => s00_axi_rready);

  u_dut : entity work.hdc_accel_top
    generic map (
      SPM_NUM => SPM_NUM, ADDR_WIDTH => ADDR_WIDTH, SIMD => SIMD, COUNTER_BITS => COUNTER_BITS,
      PERFORMANCE_COUNTER => PERFORMANCE_COUNTER, C_S00_AXI_DATA_WIDTH => C_S00_AXI_DATA_WIDTH,
      C_S00_AXI_ADDR_WIDTH => C_S00_AXI_ADDR_WIDTH)
    port map (
      clk_i => clk_i, rst_ni => rst_ni, load_store_busy_o => d_ls_busy, done_hdc_o => d_done,
      busy_hdc_o => d_busy,
      s_axis_tdata => d_s_tdata, s_axis_tvalid => d_s_tvalid, s_axis_tready => d_s_tready,
      s_axis_tlast => d_s_tlast,
      m_axis_tdata => d_m_tdata, m_axis_tvalid => d_m_tvalid, m_axis_tready => m_axis_tready,
      m_axis_tlast => d_m_tlast,
      s00_axi_aclk => s00_axi_aclk, s00_axi_aresetn => s00_axi_aresetn,
      s00_axi_awaddr => s00_axi_awaddr, s00_axi_awprot => s00_axi_awprot,
      s00_axi_awvalid => s00_axi_awvalid, s00_axi_awready => d_awready,
      s00_axi_wdata => d_wdata_in, s00_axi_wstrb => s00_axi_wstrb,
      s00_axi_wvalid => s00_axi_wvalid, s00_axi_wready => d_wready,
      s00_axi_bresp => d_bresp, s00_axi_bvalid => d_bvalid, s00_axi_bready => s00_axi_bready,
      s00_axi_araddr => s00_axi_araddr, s00_axi_arprot => s00_axi_arprot,
      s00_axi_arvalid => s00_axi_arvalid, s00_axi_arready => d_arready,
      s00_axi_rdata => d_rdata, s00_axi_rresp => d_rresp, s00_axi_rvalid => d_rvalid,
      s00_axi_rready => s00_axi_rready);

  -- The harness answers like v1; busy is the OR of the two designs.
  load_store_busy_o <= r_ls_busy or d_ls_busy;
  done_hdc_o        <= r_done;
  busy_hdc_o        <= r_busy or d_busy;
  s_axis_tready     <= r_s_tready;
  m_axis_tdata      <= r_m_tdata;
  m_axis_tvalid     <= r_m_tvalid;
  m_axis_tlast      <= r_m_tlast;
  s00_axi_awready   <= r_awready;
  s00_axi_wready    <= r_wready;
  s00_axi_bresp     <= r_bresp;
  s00_axi_bvalid    <= r_bvalid;
  s00_axi_arready   <= r_arready;
  s00_axi_rdata     <= r_rdata;
  s00_axi_rresp     <= r_rresp;
  s00_axi_rvalid    <= r_rvalid;
  mismatch_o        <= mismatch_mem or mismatch_strm;
  checked_rows_o    <= std_logic_vector(checked_rows);
  stream_beats_o    <= std_logic_vector(stream_beats);

  ---------------------------------------------------------------------------------------------
  -- AXI write data of rtl/: HVCLASS in classes (bytes / HVSIZE of v1), the rest unchanged.
  ---------------------------------------------------------------------------------------------
  v1_hvsize_copy : process (s00_axi_aclk)
    alias r_hvsize is <<signal .hdc_lockstep_results.u_ref.hdc_inst.HDC_HW_Accelerator_v1_0_S00_AXI_inst.AXI_HVSIZE
                        : std_logic_vector>>;
  begin
    if rising_edge(s00_axi_aclk) then
      v1_hvsize <= r_hvsize;                  -- HVSIZE is written before HVCLASS
    end if;
  end process;

  hvclass_xlate : process (all)
    constant HVCLASS_WORD : natural := 6;                         -- offset 0x18
  begin
    d_wdata_in <= s00_axi_wdata;
    if to_integer(unsigned(s00_axi_awaddr(6 downto 2))) = HVCLASS_WORD and
       unsigned(v1_hvsize) /= 0 then
      d_wdata_in <= std_logic_vector(resize(unsigned(s00_axi_wdata) / unsigned(v1_hvsize),
                                            C_S00_AXI_DATA_WIDTH));
    end if;
  end process;

  ---------------------------------------------------------------------------------------------
  -- Input stream of rtl/: FIFO of the beats v1 accepted (registered outputs).
  ---------------------------------------------------------------------------------------------
  in_fifo : process (clk_i)
    variable q          : row_queue_t;
    variable head, tail : natural range 0 to QDEPTH-1 := 0;
    variable count      : natural range 0 to QDEPTH := 0;
    variable beat       : std_logic_vector(ROW downto 0);
  begin
    if rising_edge(clk_i) then
      if d_s_tvalid = '1' and d_s_tready = '1' then                 -- rtl/ took the head
        head  := (head + 1) mod QDEPTH;
        count := count - 1;
      end if;
      if s_axis_tvalid = '1' and r_s_tready = '1' then              -- v1 took a beat
        assert count < QDEPTH report "lockstep: input FIFO overflow" severity failure;
        beat := s_axis_tlast & s_axis_tdata;
        if SELF_TEST then
          beat(0) := not beat(0);
        end if;
        q(tail) := beat;
        tail  := (tail + 1) mod QDEPTH;
        count := count + 1;
      end if;
      if count > 0 then
        d_s_tvalid <= '1';
        d_s_tdata  <= q(head)(ROW-1 downto 0);
        d_s_tlast  <= q(head)(ROW);
      else
        d_s_tvalid <= '0';
        d_s_tdata  <= (others => '0');
        d_s_tlast  <= '0';
      end if;
      in_empty <= count = 0;
    end if;
  end process;

  ---------------------------------------------------------------------------------------------
  -- Output stream: the beats of the two designs, compared in order.
  ---------------------------------------------------------------------------------------------
  out_compare : process (clk_i)
    variable qr, qd     : row_queue_t;
    variable hr, tr     : natural range 0 to QDEPTH-1 := 0;
    variable hd, td     : natural range 0 to QDEPTH-1 := 0;
    variable nr, nd     : natural range 0 to QDEPTH := 0;
  begin
    if rising_edge(clk_i) then
      if r_m_tvalid = '1' and m_axis_tready = '1' then
        assert nr < QDEPTH report "lockstep: output queue overflow (v1)" severity failure;
        qr(tr) := r_m_tlast & r_m_tdata;
        tr := (tr + 1) mod QDEPTH;
        nr := nr + 1;
      end if;
      if d_m_tvalid = '1' and m_axis_tready = '1' then
        assert nd < QDEPTH report "lockstep: output queue overflow (rtl)" severity failure;
        qd(td) := d_m_tlast & d_m_tdata;
        td := (td + 1) mod QDEPTH;
        nd := nd + 1;
      end if;
      while nr > 0 and nd > 0 loop
        check("output stream beat " & integer'image(to_integer(stream_beats)) & " (data)",
              qr(hr)(ROW-1 downto 0) = qd(hd)(ROW-1 downto 0), mismatch_strm);
        check("output stream beat " & integer'image(to_integer(stream_beats)) & " (TLAST)",
              qr(hr)(ROW) = qd(hd)(ROW), mismatch_strm);
        hr := (hr + 1) mod QDEPTH;
        hd := (hd + 1) mod QDEPTH;
        nr := nr - 1;
        nd := nd - 1;
        stream_beats <= stream_beats + 1;
      end loop;
    end if;
  end process;

  ---------------------------------------------------------------------------------------------
  -- Scratchpads: shadow copies updated by the write ports, dirty rows compared when idle.
  ---------------------------------------------------------------------------------------------
  mem_compare : process (clk_i)
    -- v1: write ports at the inputs of Scratchpad_memory (one entry per lane RAM)
    alias r_we    is <<signal .hdc_lockstep_results.u_ref.hdc_inst.SPM_Interfance_inst.sc_we_int
                       : std_logic_vector>>;
    alias r_waddr is <<signal .hdc_lockstep_results.u_ref.hdc_inst.SPM_Interfance_inst.sc_addr_wr_int
                       : hdc_v1.HDC_PKG.array_2d>>;
    alias r_wdata is <<signal .hdc_lockstep_results.u_ref.hdc_inst.SPM_Interfance_inst.sc_data_wr_int
                       : hdc_v1.HDC_PKG.array_2d>>;
    -- rtl/: the same write ports, flattened (the lanes of bank b share one address)
    alias d_we    is <<signal .hdc_lockstep_results.u_dut.u_core.u_spm.ram_we    : std_logic_vector>>;
    alias d_waddr is <<signal .hdc_lockstep_results.u_dut.u_core.u_spm.ram_waddr : std_logic_vector>>;
    alias d_wdata is <<signal .hdc_lockstep_results.u_dut.u_core.u_spm.ram_wdata : std_logic_vector>>;

    type words_t is array (0 to NROWS*SIMD-1) of std_logic_vector(31 downto 0);
    type flags_t is array (0 to NROWS-1) of boolean;
    type list_t  is array (0 to NROWS-1) of natural range 0 to NROWS-1;
    variable mem_r, mem_d : words_t := (others => (others => '0'));
    variable dirty        : flags_t := (others => false);
    variable list         : list_t;
    variable ndirty       : natural range 0 to NROWS := 0;
    variable idle_count   : natural := 0;
    variable bank, rrow, idx, nchecked : natural;

    procedure mark(constant row_index : in natural) is
    begin
      if not dirty(row_index) then
        dirty(row_index) := true;
        list(ndirty) := row_index;
        ndirty := ndirty + 1;
      end if;
    end procedure;
  begin
    if rising_edge(clk_i) then
      -- writes of this cycle (the RAMs take them at this edge)
      for l in 0 to LANES-1 loop
        bank := l / SIMD;
        if r_we(l) = '1' then
          rrow := to_integer(unsigned(r_waddr(l)));
          mem_r((bank*ROWS + rrow)*SIMD + l mod SIMD) := r_wdata(l);
          mark(bank*ROWS + rrow);
        end if;
        if d_we(l) = '1' then
          rrow := to_integer(unsigned(d_waddr((bank+1)*RAM_AW-1 downto bank*RAM_AW)));
          mem_d((bank*ROWS + rrow)*SIMD + l mod SIMD) := d_wdata((l+1)*32-1 downto l*32);
          mark(bank*ROWS + rrow);
        end if;
      end loop;
      -- idle on both sides: compare the rows written since the last check
      if r_busy = '0' and d_busy = '0' and r_ls_busy = '0' and d_ls_busy = '0' and in_empty and
         (or r_we) = '0' and (or d_we) = '0' then
        idle_count := idle_count + 1;
      else
        idle_count := 0;
      end if;
      if idle_count >= IDLE_CYCLES and ndirty > 0 then
        nchecked := 0;
        for k in 0 to NROWS-1 loop
          exit when k >= ndirty;
          idx := list(k);
          for l in 0 to SIMD-1 loop
            check("scratchpad bank " & integer'image(idx / ROWS) & " row " &
                  integer'image(idx mod ROWS) & " lane " & integer'image(l),
                  mem_r(idx*SIMD + l) = mem_d(idx*SIMD + l), mismatch_mem);
          end loop;
          dirty(idx) := false;
          nchecked := nchecked + 1;
        end loop;
        ndirty := 0;
        checked_rows <= checked_rows + nchecked;
      end if;
    end if;
  end process;

end architecture;
