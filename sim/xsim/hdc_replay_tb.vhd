-- SPDX-License-Identifier: Apache-2.0
-- Copyright (c) 2025-2026 Rocco Martino
--
-- Replay of a pin trace recorded by the cocotb test bench (sim/cocotb/hdc_tb/trace.py, P4.4).
--
-- cocotb does not run on the Vivado simulator, so the top-level suites are recorded on GHDL
-- (make -C sim xsim-traces) and replayed here, on xsim, against rtl/ or against the post-synthesis
-- functional netlist. Every "I" line of the trace sets the clock and then, one delta cycle later
-- (as cocotb does after a clock edge), the other inputs at its time;
-- every "O" line (a falling clock edge) is checked 1 ns later against the outputs of the design
-- under test. The data fields AXI marks as not valid are masked (BRESP while BVALID is low,
-- RDATA/RRESP while RVALID is low, TDATA/TLAST while TVALID is low); an expected field that is
-- not all 0/1 is not compared, nor are the outputs before the first rising clock edge under the
-- AXI reset (power-up values, which simulators treat differently). The run ends with
--   "REPLAY PASS: <lines> lines, <checks> output checks"   or   "REPLAY FAIL: <n> mismatches".
-- The design under test is the entity hdc_replay_dut (hdc_replay_dut_rtl.vhd or
-- hdc_replay_dut_netlist.vhd, whichever is compiled).

library ieee;
use ieee.std_logic_1164.all;
use std.textio.all;

entity hdc_replay_tb is
  generic (
    SIMD                : natural := 16;
    COUNTER_BITS        : natural := 16;
    ADDR_WIDTH          : natural := 16;
    SPM_NUM             : natural := 4;
    PERFORMANCE_COUNTER : boolean := true;
    TRACE               : string  := "trace.txt";
    MAX_REPORTS         : natural := 20
  );
end entity;

architecture sim of hdc_replay_tb is

  constant DW : natural := 32 * SIMD;

  -- the clock starts at 1, as cocotb's Clock drives it at time 0: no rising edge at time 0
  signal aclk                                    : std_logic := '1';
  signal aresetn, rst_n                          : std_logic := '0';
  signal irq, busy, ls_busy                      : std_logic;
  signal s_tdata                                 : std_logic_vector(DW-1 downto 0) := (others => '0');
  signal s_tvalid, s_tlast, m_tready             : std_logic := '0';
  signal s_tready, m_tvalid, m_tlast             : std_logic;
  signal m_tdata                                 : std_logic_vector(DW-1 downto 0);
  signal awaddr, araddr                          : std_logic_vector(11 downto 0) := (others => '0');
  signal awprot, arprot                          : std_logic_vector(2 downto 0) := (others => '0');
  signal awvalid, wvalid, bready, arvalid, rready : std_logic := '0';
  signal wdata                                   : std_logic_vector(31 downto 0) := (others => '0');
  signal wstrb                                   : std_logic_vector(3 downto 0) := (others => '0');
  signal awready, wready, bvalid, arready, rvalid : std_logic;
  signal bresp, rresp                            : std_logic_vector(1 downto 0);
  signal rdata                                   : std_logic_vector(31 downto 0);

  function is01(v : std_logic_vector) return boolean is
  begin
    for i in v'range loop
      if v(i) /= '0' and v(i) /= '1' then
        return false;
      end if;
    end loop;
    return true;
  end function;

begin

  dut : entity work.hdc_replay_dut
    generic map (SIMD => SIMD, COUNTER_BITS => COUNTER_BITS, ADDR_WIDTH => ADDR_WIDTH,
                 SPM_NUM => SPM_NUM, PERFORMANCE_COUNTER => PERFORMANCE_COUNTER)
    port map (
      s00_axi_aclk => aclk, s00_axi_aresetn => aresetn, rst_ni => rst_n,
      irq_o => irq, busy_o => busy, load_store_busy_o => ls_busy,
      s_axis_tdata => s_tdata, s_axis_tvalid => s_tvalid, s_axis_tready => s_tready,
      s_axis_tlast => s_tlast,
      m_axis_tdata => m_tdata, m_axis_tvalid => m_tvalid, m_axis_tready => m_tready,
      m_axis_tlast => m_tlast,
      s00_axi_awaddr => awaddr, s00_axi_awprot => awprot, s00_axi_awvalid => awvalid,
      s00_axi_awready => awready, s00_axi_wdata => wdata, s00_axi_wstrb => wstrb,
      s00_axi_wvalid => wvalid, s00_axi_wready => wready, s00_axi_bresp => bresp,
      s00_axi_bvalid => bvalid, s00_axi_bready => bready, s00_axi_araddr => araddr,
      s00_axi_arprot => arprot, s00_axi_arvalid => arvalid, s00_axi_arready => arready,
      s00_axi_rdata => rdata, s00_axi_rresp => rresp, s00_axi_rvalid => rvalid,
      s00_axi_rready => rready);

  replay : process
    file f            : text open read_mode is TRACE;
    variable l        : line;
    variable kind     : character;
    variable t        : integer;
    variable at       : time;
    variable lineno   : natural := 0;
    variable checks   : natural := 0;
    variable errors   : natural := 0;
    variable reset_seen : boolean := false;   -- a rising edge with s00_axi_aresetn = 0 applied
    variable skipped  : natural := 0;
    -- inputs of an I line
    variable i_clk, i_rst, i_aresetn, i_tvalid, i_tlast, i_tready : std_logic;
    variable i_awaddr, i_araddr : std_logic_vector(11 downto 0);
    variable i_awprot, i_arprot : std_logic_vector(2 downto 0);
    variable i_awvalid, i_wvalid, i_bready, i_arvalid, i_rready : std_logic;
    variable i_wdata  : std_logic_vector(31 downto 0);
    variable i_wstrb  : std_logic_vector(3 downto 0);
    variable i_tdata  : std_logic_vector(DW-1 downto 0);
    -- expected outputs of an O line
    variable o_irq, o_busy, o_lsbusy, o_stready, o_mtvalid, o_mtlast : std_logic;
    variable o_awready, o_wready, o_bvalid, o_arready, o_rvalid : std_logic;
    variable o_bresp, o_rresp : std_logic_vector(1 downto 0);
    variable o_rdata  : std_logic_vector(31 downto 0);
    variable o_tdata  : std_logic_vector(DW-1 downto 0);

    procedure check(name : string; got, want : std_logic_vector) is
    begin
      checks := checks + 1;
      if is01(want) and got /= want then
        errors := errors + 1;
        if errors <= MAX_REPORTS then
          report "MISMATCH line " & integer'image(lineno) & " t=" & time'image(now) & " " &
                 name & ": got " & to_string(got) & ", expected " & to_string(want)
            severity error;
        end if;
      end if;
    end procedure;

    procedure check1(name : string; got, want : std_logic) is
      variable g, w : std_logic_vector(0 downto 0);
    begin
      g(0) := got;
      w(0) := want;
      check(name, g, w);
    end procedure;

  begin
    while not endfile(f) loop
      readline(f, l);
      lineno := lineno + 1;
      next when l'length = 0;
      next when l(l'low) = '#';
      read(l, kind);
      read(l, t);
      at := t * 100 ps;
      assert at >= now
        report "trace line " & integer'image(lineno) & " goes back in time" severity failure;
      wait for at - now;
      if kind = 'I' then
        read(l, i_clk); read(l, i_rst); read(l, i_aresetn); read(l, i_tvalid);
        read(l, i_tlast); read(l, i_tready); read(l, i_awaddr); read(l, i_awprot);
        read(l, i_awvalid); read(l, i_wdata); read(l, i_wstrb); read(l, i_wvalid);
        read(l, i_bready); read(l, i_araddr); read(l, i_arprot); read(l, i_arvalid);
        read(l, i_rready); read(l, i_tdata);
        -- cocotb applies the writes of a coroutine woken by a clock edge after the design
        -- has sampled that edge: the clock first, the other inputs one delta cycle later
        if i_clk /= aclk then
          if i_clk = '1' and aresetn = '0' then
            reset_seen := true;
          end if;
          aclk <= i_clk;
          wait for 0 ns;
        end if;
        rst_n <= i_rst; aresetn <= i_aresetn; s_tvalid <= i_tvalid;
        s_tlast <= i_tlast; m_tready <= i_tready; awaddr <= i_awaddr; awprot <= i_awprot;
        awvalid <= i_awvalid; wdata <= i_wdata; wstrb <= i_wstrb; wvalid <= i_wvalid;
        bready <= i_bready; araddr <= i_araddr; arprot <= i_arprot; arvalid <= i_arvalid;
        rready <= i_rready; s_tdata <= i_tdata;
      elsif kind = 'O' then
        read(l, o_irq); read(l, o_busy); read(l, o_lsbusy); read(l, o_stready);
        read(l, o_mtvalid); read(l, o_mtlast); read(l, o_awready); read(l, o_wready);
        read(l, o_bresp); read(l, o_bvalid); read(l, o_arready); read(l, o_rdata);
        read(l, o_rresp); read(l, o_rvalid); read(l, o_tdata);
        wait for 1 ns;
        if not reset_seen then
          -- before the first clock edge under the AXI reset the outputs come from power-up
          -- values only (simulators differ on metavalues): nothing to compare yet
          skipped := skipped + 1;
          next;
        end if;
        check1("irq_o", irq, o_irq);
        check1("busy_o", busy, o_busy);
        check1("load_store_busy_o", ls_busy, o_lsbusy);
        check1("s_axis_tready", s_tready, o_stready);
        check1("m_axis_tvalid", m_tvalid, o_mtvalid);
        check1("s00_axi_awready", awready, o_awready);
        check1("s00_axi_wready", wready, o_wready);
        check1("s00_axi_bvalid", bvalid, o_bvalid);
        check1("s00_axi_arready", arready, o_arready);
        check1("s00_axi_rvalid", rvalid, o_rvalid);
        if o_bvalid = '1' then
          check("s00_axi_bresp", bresp, o_bresp);
        end if;
        if o_rvalid = '1' then
          check("s00_axi_rdata", rdata, o_rdata);
          check("s00_axi_rresp", rresp, o_rresp);
        end if;
        if o_mtvalid = '1' then
          check("m_axis_tdata", m_tdata, o_tdata);
          check1("m_axis_tlast", m_tlast, o_mtlast);
        end if;
      else
        report "trace line " & integer'image(lineno) & ": unknown kind " & kind severity failure;
      end if;
    end loop;
    if errors = 0 and checks > 0 then
      report "REPLAY PASS: " & integer'image(lineno) & " lines, " & integer'image(checks) &
             " output checks (" & integer'image(skipped) & " falling edges before the first " &
             "reset not compared)" severity note;
    else
      report "REPLAY FAIL: " & integer'image(errors) & " mismatches in " &
             integer'image(checks) & " output checks" severity failure;
    end if;
    std.env.finish;
    wait;
  end process;

end architecture;
