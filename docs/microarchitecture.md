<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2025-2026 Rocco Martino -->
# Microarchitecture

> **Since v2.0.0** the v1 RTL `hdl/` that sections 3, 4 and 6 describe and map is no longer in the
> tree: it is at the tag `v1.0.0`. The v2 RTL is `rtl/`.

**Status: P3 done (3 December 2026), review fixes 7 December 2026; P4.2 in progress (section
11 lists the fixes so far, each with what it changed in the structure and the timing).** Up to
P3 `rtl/` was the restructured RTL: one entity per file (section 2.2), with exactly the
behaviour of the v1 RTL in `hdl/`, cycle by cycle, defects included (section 6). This page describes v1 as measured in simulation (section 3), where every
piece of v1 went (section 4), the interface of the functional units (section 5), how the
restructuring was done and checked (sections 6 and 7), and the timing work ahead (section 8).
P4 corrects the defects; from then on the page becomes the reference for the v2 timing: cycles
per instruction, order of scratchpad accesses and which units switch in each phase.

Contents:

1. [Terms](#1-terms)
2. [Block diagrams](#2-block-diagrams)
3. [v1 cycle by cycle](#3-v1-cycle-by-cycle)
4. [Old to new map](#4-old-to-new-map)
5. [Uniform interface of the functional units](#5-uniform-interface-of-the-functional-units)
6. [What "same behaviour" means in P3](#6-what-same-behaviour-means-in-p3)
7. [Incremental integration, as done](#7-incremental-integration-as-done)
8. [Timing: paths that will limit 100 MHz and where the pipeline stages go](#8-timing-paths-that-will-limit-100-mhz-and-where-the-pipeline-stages-go)
9. [Risks](#9-risks)
10. [Open points for P4](#10-open-points-for-p4)
11. [P4.2: the fixes, one by one](#11-p42-the-fixes-one-by-one)
12. [Cycles per instruction after P4.2 (measured)](#12-cycles-per-instruction-after-p42-measured)
13. [P10: the timing changes for 100 MHz](#13-p10-the-timing-changes-for-100-mhz)

## 1. Terms

| Term | Meaning |
|---|---|
| lane | one 32-bit column of the datapath. There are `SIMD` lanes. |
| row | `SIMD` lanes side by side: `32·SIMD` bits, `4·SIMD` bytes. The scratchpad reads or writes one row per port per cycle. |
| bank | one scratchpad memory, selected by `address >> ADDR_WIDTH`. There are `SPM_NUM` = 4 banks (A, B, C, D) of `2^ADDR_WIDTH` bytes each. In v1 source code a "bank" is one lane of one scratchpad (`gen_banks`); this page always says *lane* for that. |
| HVSIZE | vector size in bytes, `D/8`. |
| R | rows per hypervector, `HVSIZE / (4·SIMD)`. |
| Rc | rows of a counter block, `R·CB` (each counter is `CB` = `COUNTER_BITS` bits wide). |
| C | number of classes of a SEARCH (`HVCLASS / HVSIZE`). |
| B | beats (rows) of a MEMLD/MEMSTR transfer. |
| t0, t1, ... | clock cycles of the accelerator clock. **t0 is the issue cycle**: the cycle in which the one-cycle opcode pulse `AXI_HDC_INSTR` (written through AXI4-Lite at offset 0x14) is high. |
| INIT, EXEC | the two states of the v1 core FSM (`state_HDC`; the third encoding `HDC_HALT_HART` is never used). |

## 2. Block diagrams

### 2.1 v1 (`hdl/`), as it is

The arrows marked *live* are wires from the AXI register file that the core reads **while an
instruction runs** (audit A.1). Everything inside `HDC_HW_Accelerator_v1_0_S00_AXI` shares one
clock `clk_i` (`axis_clk`) and the asynchronous reset `rst_ni` (the GPIO of the V9 design); the
register file uses `s00_axi_aclk` and `s00_axi_aresetn`.

```
 HDC_HW_Accelerator_v1_0_wrapper (ports: clk_i, rst_ni, s00_axi_*, s_axis_*, m_axis_*, busy/done)
 └─ HDC_HW_Accelerator (HDC_HW_Accelerator_v1_0.vhd)
    ├─ HDC_HW_Accelerator_v1_0_S00_AXI ("S00", 1304 lines)
    │   ├─ HDCU_axi_regs ............ AXI4-Lite slave + 32 registers (INSTR pulse, INSTR "replicate")
    │   │        │ live: HVSIZE RS1 RS2 RD INSTR INSTR_replicate HVCLASS RSIZE WSIZE INTERRUPT
    │   │        ▼
    │   ├─ (S00 processes) .......... bank decode of RS1/RS2/RD, MEMLD/MEMSTR command, done FSM,
    │   │                             "Marco P" retiming registers of SIM/SEARCH, perf counters
    │   ├─ HDCU_exception_ctrl ...... comb: INIT = checks + next state; EXEC = read requests,
    │   │                             write enables (hdc_we_word), write-back decision per opcode
    │   ├─ HDCU_exec_unit ........... regs: address pointers RS1/RS2/RD_lat, byte counters
    │   │                             HVSIZE_READ/WRITE, AMSIZE, class_index, latched opcode
    │   ├─ HDCU_pipeline_ctrl ....... regs: state, FU enables, stage_1/2/3 enables, grant delay
    │   ├─ HDCU_mapping ............. comb: SPM read data → FU operands (π for BUNDLE),
    │   │                             FU results → write data
    │   └─ FUs: binding, bundling, clipping, similarity, search   (PERM has no unit)
    └─ SPM_Interface (HDC_Scratchpad_Memory_Interface.vhd)
        ├─ DMA write engine (MEMLD) ◄── s_axis (tdata 32·SIMD)
        ├─ DMA read engine  (MEMSTR) ──► m_axis (tdata 32·SIMD)
        ├─ port arbitration: core > stream, 2 read ports + 1 write port per bank
        ├─ read data register hdc_sc_data_read (2 × 32·SIMD)
        └─ Scratchpad_memory: SPM_NUM × SIMD simple dual-port RAMs, 32 bits × 2^AW/(4·SIMD)
```

Data path of one compute row in v1 (two read ports, one write port):

```
 RS1_lat ─┐                     ┌─ BRAM (bank of RS1) ─┐   ┌──────────────┐
          ├─ exception_ctrl ────┤                      ├──►│ read register│──► mapping ──► FU ──┐
 RS2_lat ─┘  (address mux)      └─ BRAM (bank of RS2) ─┘   │ 2 × 32·SIMD  │    (π, gating)      │
                                                           └──────────────┘                     │
 RD_lat ──► exception_ctrl (we mask from HVSIZE_WRITE) ──► BRAM (bank of RD) ◄── mapping ◄──────┘
```

### 2.2 v2 structure (spec §6), as built in P3

Every box is one entity in one file under `rtl/`. P3 kept the v1 port names on `hdc_accel_top`
and the two clock ports (see §6 and §10); P4.2.9 moved to one clock and the v2 port names
(§11.9). Widths: `ROW = 32·SIMD`, `AW = ADDR_WIDTH`.

```
 hdc_accel_top  (v1 wrapper ports in P3)
 ├─ axi/hdc_axil_regs ............ AXI4-Lite, register file, perf counter read-back
 │      │ operands (P3: still live wires, as v1)   ▲ perf counters, (P4: STATUS, EXC_CODE ...)
 │      ▼                                          │
 └─ core/hdc_core ─────────────────────────────────┘
     ├─ core/hdc_issue ........ bank decode, per-opcode checks, INIT/EXEC FSM, busy, FU enables,
     │                          latched opcode, done FSM, MEMLD/MEMSTR command
     ├─ core/hdc_sequencer .... address pointers and byte counters, read requests and port
     │                          steering, read-valid pipeline (stage_1), write mask, write-back
     │                          mux, PERM (no FU), halt/recover (P3 only)
     ├─ fu/hdc_fu_bind      ┐
     ├─ fu/hdc_fu_bundle    │   uniform interface (§5): a_i, b_i (ROW) in, result_o (ROW) out,
     ├─ fu/hdc_fu_clip      │   valid_i/valid_o; each FU owns its operand gating, its stage_2/3
     ├─ fu/hdc_fu_sim  ─────┤   timing and everything specific to its operation (π lives in
     ├─ fu/hdc_fu_search ◄──┘   hdc_fu_bundle). SEARCH = hdc_fu_sim chained into hdc_fu_search.
     ├─ mem/hdc_spm ........... SPM_NUM × hdc_spm_bank, port arbitration (core > stream),
     │   └─ mem/hdc_spm_bank    read data register; one bank = SIMD lane RAMs of 32 × 2^AW/(4·SIMD)
     ├─ mem/hdc_stream_if ..... MEMLD/MEMSTR engines, s_axis/m_axis (ROW wide)
     └─ perf counters ......... generate block (PERFORMANCE_COUNTER)
```

Main signals between the core entities (P3 widths, identical to v1):

| From → to | Signal | Width |
|---|---|---|
| issue → sequencer | state (INIT/EXEC), latched opcode, per-bank selects of RS1/RS2/RD | 2, 8, 3 × SPM_NUM |
| issue → FUs | `en_i` per FU (v1 `<op>_en`) | 1 each |
| sequencer → spm | read request per bank, port steering, 2 read addresses, write enable per bank, lane write mask, write address, write data | SPM_NUM, 2·SPM_NUM, 2 × AW, SPM_NUM, SIMD, AW, ROW |
| spm → sequencer, FUs | read register (port 0 = RS1, port 1 = RS2), read grant, write grant | 2 × ROW, 1, 1 |
| sequencer → FUs | `valid_i` (v1 stage_1), `sel_i` (operand gate), v1 compatibility tags (§5.3) | 1 each |
| FUs → sequencer | `result_o`, `valid_o` | ROW, 1 |
| issue → stream_if | transfer command: start, direction, bank, address, size | 1, 1, SPM_NUM, AW, AW |
| stream_if ↔ spm | stream read/write port of one bank: address, data, enables, grant | AW, ROW, 1 |

## 3. v1 cycle by cycle

### 3.1 How these tables were obtained

* Read from the source (line references in §4), then **checked in simulation** on `hdl/` with
  GHDL 4.1 and the P2 cocotb bench (`V1SafeProtocol`), 3 December 2026. A throwaway tracer
  printed the internal control signals of S00 at every rising edge for one instruction of each
  kind, at SIMD 4, CB 4, ADDR_WIDTH 16, D 384 (R = 3, Rc = 12, C = 3 for SEARCH, k = 1 for
  PERM). The tables below give the general form; the trace values are in brackets.
* The general formulas agree with the cycle counts P2 measured on all 15 configurations of its
  matrix (SIMD 4/8/16/32 × CB 4/8/16, AW 16 and 20; `build/sim/cycles_v1.json` of P2).
  P2 counts the cycles in EXEC with `busy_hdc_o` high, so its numbers are one less than the
  "busy" column of §3.9, which also counts the issue cycle t0.
* All tables assume the conditions in which v1 works (P2 `V1SafeProtocol`): operands written
  before the opcode, no register write while busy, a GPIO reset after every transfer, legal
  operands, whole rows.

### 3.2 What every compute instruction does

* **Before t0 (INIT, every cycle).** `HDCU_exec_unit` re-latches the operands from the live
  registers in every INIT cycle, not only at issue: opcode → `AXI_HDC_INSTR_replicate_lat`,
  `RS1/RS2/RD → *_lat`, the byte counters `HVSIZE_READ`/`HVSIZE_WRITE` from HVSIZE, and for PERM
  `RD_lat = RD + k·row` with `k` = the RS2 value latched one cycle earlier. The condition that
  guards this process (`exec_ctrl.vhd:171-174`) is always true.
* **t0, issue (INIT).** The opcode pulse is high. `HDCU_exception_ctrl` checks the live
  registers in one combinational cycle (`exception_ctrl.vhd:145-217`): if they pass,
  `nextstate = EXEC`. `busy_hdc_o` is high in t0 whatever the result (`:219`). The pipeline
  controller arms the FU of the opcode (`<op>_en`, visible from t1). On an exception the core
  stays in INIT with busy high and re-checks the live registers every cycle, until a reset
  (audit A.3).
* **Read phase (EXEC).** While `HVSIZE_READ > 0` the core requests one row per port per cycle;
  each read decrements `HVSIZE_READ` by `4·SIMD` and advances the pointers.
* **Read latency = 2.** Address in cycle t → RAM output in t+1 → read register
  `hdc_sc_data_read` in t+2. The pipeline controller rebuilds this as
  `stage_1 = (grant delayed by 2) and <op>_en`. So **row j read in t(j+1) reaches the FU in
  t(j+3)**.
* **Write phase.** A write happens when `wb_ready` is high (`<op>_stage_2`, or the halt
  "recover" path). Every write decrements `HVSIZE_WRITE` by `4·SIMD` (or to 0). The lane write
  mask `hdc_we_word` comes from `HVSIZE_WRITE` and the write address
  (`exception_ctrl.vhd:230-247`): all lanes for whole rows, one lane for the 4-byte results of
  SIM and SEARCH (lane = `(RD mod row)/4`).
* **End.** When `HVSIZE_WRITE = 0` and no read is left, `busy` falls and the next cycle is INIT.

### 3.3 BIND (`rd = rs1 XOR rs2`)

| Cycle | Event | Trace (R = 3) |
|---|---|---|
| t0 | issue | t0 |
| t1 … tR | read row j = t−1 of RS1 (port 0) and RS2 (port 1) | t1–t3 |
| t3 … tR+2 | `bind_stage_1`: the FU registers the XOR of row t−3 | t3–t5 |
| t4 … tR+3 | `bind_stage_2` → write row t−4 at RD, all lanes | t4–t6 |
| tR+4 | `HVSIZE_WRITE = 0`: busy low, still EXEC | t7 |
| tR+5 | INIT, next issue possible | t8 |

### 3.4 SIM (`rd[0] = Σ popcount(rs1 XOR rs2)`)

SIM goes through the extra "Marco P" registers of S00 (`S00_AXI.vhd:1002-1056`): the FU sees
its operands and its enables one cycle late.

| Cycle | Event | Trace |
|---|---|---|
| t0 | issue, `HVSIZE_WRITE = 4` | t0 |
| t1 … tR | read row t−1 of RS1 and RS2 | t1–t3 |
| t3 … tR+2 | `sim_stage_1` (row reaches the read register) | t3–t5 |
| t4 … tR+3 | FU (delayed by one register) adds `popcount(lane XOR)` to each lane accumulator | t4–t6 |
| tR+3 | `sim_stage_2` (stage_1 of the last row, gated by `HVSIZE_READ_lat = 0`) | t6 |
| tR+4 | total = Σ lanes, combinational (`accumulate_sim`) | t7 |
| tR+5 | total registered; `sim_stage_2_reg_2` → write 1 word at RD | t8 |
| tR+6 | busy low | t9 |
| tR+7 | INIT | t10 |

### 3.5 PERM (`rd.row[(r + k) mod R] = rs1.row[r]`, here k = RS2 = 1)

There is no FU: the read register is written back as it is.

| Cycle | Event | Trace |
|---|---|---|
| t0 | issue: `RD_lat = RD + k·row`, `HVSIZE_WRITE = HVSIZE − row` | RD_lat = RD + 0x10 |
| t1 … tR | read row t−1 of RS1 | t1–t3 |
| t3 … tR+2 | `perm_stage_1` → write the read register (row t−3) at `RD_lat`; `RD_lat` += row, back to RD after the write of row R−k−1 (test `HVSIZE_READ_lat = k·row` with the **live** RS2) | rows 0,1,2 → RD+0x10, +0x20, +0x00 at t3, t4, t5 |
| tR+2 | `HVSIZE_WRITE` already 0: busy is **low while the last row is written** | t5 |
| tR+3 | INIT | t6 |

The rotation direction is the one P1 and P2 recorded: row r goes to row (r + k) mod R.

### 3.6 BUNDLE (`rd.c = rs1.c + rs2`, counters on port 0, hypervector on port 1)

Each hypervector row feeds CB counter rows, so RS2 stays on the same row for CB reads. The
pointer advances when the FU's step counter `bundle_processed_bytes` equals CB−3 (it lags the
reads by 3 cycles; this is why v1 needs CB ≥ 3). The FU applies π to the hypervector row
(`mappings.vhd:177-185`): the CB groups of `32/CB` bits of every word are taken in reverse order.

| Cycle | Event | Trace (Rc = 12) |
|---|---|---|
| t0 | issue, `HVSIZE_READ = HVSIZE_WRITE = HVSIZE·CB` | 0xC0 |
| t1 … tRc | read counter row t−1 (RS1) and hypervector row ⌊(t−1)/CB⌋ (RS2) | RS2 = +0x00 for t1–t4, +0x10 for t5–t8, +0x20 for t9–t12 |
| t3 … tRc+2 | `bundle_stage_1`: each counter + its (π-permuted) bit, registered | t3–t14 |
| t4 … tRc+3 | `bundle_stage_2` → write counter row t−4 at RD | t4–t15 |
| tRc+4 | busy low | t16 |
| tRc+5 | INIT | t17 |

### 3.7 CLIP (`rd[i] = counter[i] > ⌊N/2⌋`, N = **live** RS2)

| Cycle | Event | Trace |
|---|---|---|
| t0 | issue, `HVSIZE_READ = HVSIZE·CB`, `HVSIZE_WRITE = HVSIZE` | 0xC0, 0x30 |
| t1 … tRc | read counter row t−1 (RS1) | t1–t12 |
| t3 … tRc+2 | `clip_stage_1`: compare every counter of the row, shift the `SIMD·32/CB` result bits into the output register; step counter 0 … CB−1 | t3–t14 |
| t(CB+3), t(2CB+3), …, t(Rc+3) | `clip_stage_2` (step = CB−1) → write one hypervector row | t7, t11, t15 |
| tRc+4 | busy low | t16 |
| tRc+5 | INIT | t17 |

### 3.8 SEARCH (`rd[0]` = index of the first nearest class)

SEARCH uses the similarity unit for the distances and the search unit for the minimum. The
query (RS1) is read again for every class: its pointer is rewound to the head when `AMSIZE`
(bytes left in the current class) says the class is over. The class memory (RS2) is read in
order.

| Cycle | Event | Trace (R = 3, C = 3) |
|---|---|---|
| t0 | issue, `HVSIZE_READ = HVCLASS`, `AMSIZE = HVSIZE`, `HVSIZE_WRITE = 4` | 0x90, 0x30 |
| t1 … tRC | read query row (t−1) mod R and class row t−1 | RS1 = 0,1,2,0,1,2,0,1,2 |
| t3 … tRC+2 | sim and search stage_1 | t3–t11 |
| t4 … tRC+3 | similarity FU accumulates; after the last row of a class it clears the lane accumulators (`AMSIZE_READ_lat = 0`) | |
| t(R(m+1)+4) | distance of class m complete (combinational) | t7, t10, t13 |
| t(R(m+1)+5) | search FU compares it with the best so far, strict `<` | t8, t11, t14 |
| tRC+6 | write the best index, 1 word at RD (`as_stage_3_en_reg_3`) | t15 |
| tRC+7 | busy low | t16 |
| tRC+8 | INIT | t17 |

`as_stage_3_en` is high for two cycles (t12–t13 in the trace); the second write is stopped only
because `HVSIZE_WRITE` is already 0.

### 3.9 Summary of the compute instructions

| Op | Rows read (port 0 + port 1) | Rows written | busy high (incl. t0) | P2 `busy_cycles` | Next issue at |
|---|---|---|---|---|---|
| BIND | R + R | R | R + 4 | R + 3 | tR+5 |
| SIM | R + R | 1 word | R + 6 | R + 5 | tR+7 |
| PERM | R | R | R + 2 (last write after busy falls) | R + 1 | tR+3 |
| BUNDLE | Rc + Rc (each hypervector row read CB times) | Rc | Rc + 4 | Rc + 3 | tRc+5 |
| CLIP | Rc | R | Rc + 4 | Rc + 3 | tRc+5 |
| SEARCH | RC + RC (query read C times) | 1 word | RC + 7 | RC + 6 | tRC+8 |

Throughput is one row per cycle on each read port; there is never a stall on the core side in
the working conditions.

### 3.10 MEMLD and MEMSTR

Transfers run in `SPM_Interface`, **in the background**: the core itself is busy only in t0
(issue, with checks against the leftover RS2, RD and HVSIZE, audit A.3) and goes back to INIT in
t2. The only sign of a running transfer is `load_store_busy_o`, which V9 does not connect.

| Cycle | MEMLD (B beats, data already in the FIFO, packet ends with TLAST) | MEMSTR (B beats, `m_axis_tready` high) |
|---|---|---|
| t0 | pulse: the engine latches bank (live decode of RS1), address, size. TREADY can already be high for the **previous** transfer's bank (A.4); after a GPIO reset it is low | pulse: the engine latches bank, address, size |
| t1 | first beat written at RS1 | read of row 0 issued |
| t1 … tB | one beat per cycle; the counter counts TVALID, not handshakes (A.4) | t2 … tB+1: beat t−2 on `m_axis`, the next row is read ahead regardless of TREADY (A.5); TLAST on tB+1 |
| after | TLAST at tB stops the engine at tB+1 **without clearing the beat counter**: a later load of the same size ends at once unless a reset comes first (board-lab finding) | tB+2: counter = size, TVALID low; tB+3: idle |

### 3.11 What switches in each phase (for the power-analysis study)

| Phase | Active |
|---|---|
| INIT, idle | the exec process reloads its pointers and counters from the registers every cycle (logic switches only when a register changes); RAM read addresses are 0 |
| t0 | AXI register file, exception adders and comparators (combinational on live registers) |
| reads | read ports of the source banks (1 for CLIP, PERM; 2 otherwise), read register, the active FU. FU operands of the other FUs are forced to 0 by `HDCU_mapping`. During SIM, the search pipeline enables also toggle (`as_stage_1_en` is built from `sim_en`), but the search unit does not update |
| writes | write port of the RD bank, the write mask logic |
| transfers | the stream engine and the selected bank only; can overlap with a compute instruction (core priority) |

### 3.12 v1 behaviours a faithful port must keep

These are visible in the traces or the code and are not obvious from the audit. P3 must
reproduce them (§6); P4 removes them.

1. Operands are re-latched in every INIT cycle; RS2 for PERM is taken one cycle before t0.
2. During EXEC, these values are read **live** from the register file:
   * the opcode `AXI_HDC_INSTR_replicate`: every EXEC decision of `exec_ctrl.vhd` (`:295-378`),
     the PERM branches (`exception_ctrl.vhd:409`, `mappings.vhd:121, 213`) and the bank decode
     guard (`S00_AXI.vhd:510, 537`);
   * `AXI_RS1/RS2/RD` through the bank decode, which is registered every cycle and re-latched
     into the core every EXEC cycle (`exec_ctrl.vhd:284-286`); the read requests use the decode
     directly (`exception_ctrl.vhd:268, 307, 343, 386, 425, 467`);
   * `AXI_RS2` for the PERM wrap test (`exec_ctrl.vhd:297`) and as the CLIP threshold
     (`mappings.vhd:209`); `AXI_RD` for the PERM wrap (`exec_ctrl.vhd:298`);
   * `AXI_HVSIZE` in the SEARCH pointer and counter updates (`exec_ctrl.vhd:326-388`) and the
     partial-row mask (`mappings.vhd:197-200`).
3. PERM writes its last row in the cycle after busy has fallen.
4. The search state (best distance 8192, best index, class counter) is reset only by `rst_ni`
   (A.2); the bundle step counter too (A.6).
5. Halt/recover (`exception_ctrl.vhd:223-228`, `exec_ctrl.vhd:282-290`,
   `mappings.vhd:134-139`) is **not** fully dead, unlike the audit says: `halt_hdc` rises when a
   write is due and RD decodes to no bank. RD is re-decoded from the live registers every EXEC
   cycle, so software can reach it by writing INSTR = 0 or a MEMLD/MEMSTR opcode, or an RD
   outside the four banks, while an instruction runs. In the working conditions it never fires.
   The halt logic inside `SPM_Interface` (`:207-209`) is dead (grant = OR of the write enables).
6. The core does not wait for transfers, and a compute instruction has priority over a running
   transfer on the same bank (the stream beat is counted but not written, A.4).

## 4. Old to new map

Line numbers refer to `hdl/` at v1.0.0. "P3" means where the code goes in the faithful port;
the last column says what P4 does to it. Declarations, generics and component boilerplate are
not listed.

### 4.1 `HDC_HW_Accelerator_v1_0_wrapper.vhd` and `HDC_HW_Accelerator_v1_0.vhd`

| Lines | Content | P3 entity | P4 |
|---|---|---|---|
| wrapper 7-78 | external ports and generics | `hdc_accel_top` (same names) | rename ports, one clock (4.2.9) |
| wrapper 82-184 | component + instance | removed (direct instantiation) | |
| v1_0 97-99 | SIMD_BITS, SIMD_WIDTH, SIMD_RD_BYTES | `hdc_pkg` functions/constants | |
| v1_0 278-362 | S00 instance | `hdc_accel_top` (regs) + `hdc_core` | |
| v1_0 364-414 | SPM_Interface instance | `hdc_core` (spm + stream_if) | |

### 4.2 `HDC_HW_Accelerator_v1_0_S00_AXI.vhd`

| Lines | Content | P3 entity | P4 |
|---|---|---|---|
| 151-152 | COUNTERS_NUMBER, SPM_STRT_ADDR | `hdc_pkg` | |
| 391-393 | debug ports (`rst_status`, `busy_hdc_o`) | `hdc_core` (busy); `rst_status` dropped (open in v1) | |
| 395-478 | register file instance | `hdc_accel_top` | |
| 484-495 | commented-out test logic | deleted | |
| 505-528 | `Spm_Addr_Mapping`: comb bank decode of live RS1/RS2/RD | `hdc_issue` | decode the captured operands (4.2.1) |
| 530-547 | `Spm_Addr_Mapping_Synch`: registered decode | `hdc_issue` | |
| 549-579 | MEMLD/MEMSTR command from live RS1/RSIZE/WSIZE, `DMA_start` | `hdc_issue` | transfers become busy instructions (4.2.5) |
| 590 | `busy_hdc <= busy_hdc_internal` | `hdc_issue` | STATUS.busy |
| 593-629 | done/interrupt FSM (`AXI_INTERRUPT(1)` clears) | `hdc_issue` | STATUS.done, IRQ (4.2.8) |
| 640-705 | exec unit instance | `hdc_sequencer` | |
| 708-803 | exception controller instance | `hdc_issue` + `hdc_sequencer` | |
| 815-873 | pipeline controller instance | `hdc_issue` + `hdc_sequencer` + FUs | |
| 885-931 | mapping instance | FUs + `hdc_sequencer` | |
| 936-1000 | binding, bundling, clipping instances | `hdc_fu_bind/bundle/clip` | |
| 1002-1056 | "Marco P" registers: `hdcu_in_sim_operands_reg`, `sim_*_reg` | `hdc_fu_sim` (input stage) | |
| 1002-1056 | same process: `as_*_reg*`, `AMSIZE_READ_lat_reg*`, `class_index_reg*` | `hdc_fu_search` (alignment stage) | |
| 1002-1056 | `hamming_distance_wire_reg`: the same register as the SIM result register | `hdc_fu_search` reads `hdc_fu_sim.result_o` | |
| 1060-1104 | similarity, search instances | `hdc_fu_sim`, `hdc_fu_search` | |
| 1126-1302 | performance counters (generate) | `hdc_core` (generate block) | counters per op type (4.2.9) |

### 4.3 `Controllers/axi_regs.vhd` → `hdc_axil_regs` (whole file)

| Lines | Content | P4 |
|---|---|---|
| 177-179 | read-only SIMD, SPM_NUM | CONFIG/ID registers (4.1) |
| 196-244, 247 | AW/W handshake, write enable | |
| 250-489 | register writes; `r_AXI_HDC_INSTR` cleared every cycle (pulse, 255) and copied to `r_AXI_HDC_INSTR_replicate` (334); 258-266 unused write detector | regmap.yaml (4.1), write-while-busy rejected (4.2.1) |
| 492-507 | B channel (BRESP always OKAY) | responses (4.2.8) |
| 510-543 | AR/R channel (ARREADY ignores RVALID, A.8) | fixed (4.2.8) |
| 546-602 | read mux and data register | generated decode |
| 608-628 | perf counter copy | |

### 4.4 `Controllers/exec_ctrl.vhd` → `hdc_sequencer` (all but one line)

| Lines | Content | P3 entity |
|---|---|---|
| 125-128 | `first_perm_*` outputs forced to 0 | dropped (constant, unused downstream) |
| 168 | `HVSIZE_READ_lat` | `hdc_sequencer` |
| 171-174 | guard condition (always true) | dropped: a tautology, removing it is exact |
| 178 | opcode latch `AXI_HDC_INSTR_replicate_lat` | `hdc_issue` |
| 191-195 | `RD_lat` at INIT, PERM offset `RD + row·RS2_lat` | `hdc_sequencer` |
| 197-199, 284-286 | bank selects latched in INIT and **re-latched every EXEC cycle** | `hdc_sequencer` (inputs from `hdc_issue`) |
| 201-215 | `HVSIZE_WRITE` and `AMSIZE` per opcode at INIT | `hdc_sequencer` |
| 217-264 | INIT branch "with grant" | dropped: unreachable, the grant is 0 in INIT because read requests exist only in EXEC (`exception_ctrl.vhd:221-489`) |
| 265-279 | INIT branch without grant: pointers, `HVSIZE_READ`, `head_ptr` | `hdc_sequencer` |
| 282, 288-290 | recover state, halt data save | `hdc_sequencer` |
| 294-310 | write side: `RD_lat` += row, PERM wrap, `HVSIZE_WRITE` | `hdc_sequencer` |
| 312-320, 352-359 | `class_index` updates | `hdc_sequencer` |
| 322-350 | read pointers: search rewind, bundle RS2 step (needs the bundle FU step count) | `hdc_sequencer` |
| 362-389 | `AMSIZE_READ_lat`, `HVSIZE_READ`/`AMSIZE` decrements | `hdc_sequencer` |

### 4.5 `Controllers/exception_ctrl.vhd`

| Lines | Content | P3 entity | P4 |
|---|---|---|---|
| 139 | enable: pulse or `busy_lat` | `hdc_issue` | |
| 143-219 | INIT: footprint adds (145-147), check ladder (149-217), `busy := 1` (219) | `hdc_issue` | per-opcode checks, error state (4.2.3-4) |
| 221-228 | EXEC: halt / recover | `hdc_sequencer` | removed (4.2.10) |
| 230-247 | lane write mask `hdc_we_word` | `hdc_sequencer` | registered full/one-lane mask (§8) |
| 250-287 | BUNDLE: read request, write decision, next state | `hdc_sequencer` | |
| 290-322 | CLIP | `hdc_sequencer` | |
| 325-362 | BIND | `hdc_sequencer` | |
| 366-404 | SIM | `hdc_sequencer` | |
| 408-443 | PERM (uses the live opcode and `HVSIZE_READ_lat`) | `hdc_sequencer` | |
| 447-489 | SEARCH | `hdc_sequencer` | |
| 497 | `busy_hdc_internal` | `hdc_issue` (INIT part) + `hdc_sequencer` ("more work" in EXEC) | |

### 4.6 `Controllers/pipeline_ctrl.vhd`

| Lines | Content | P3 entity |
|---|---|---|
| 167 | grant delay `hdc_data_gnt_i_lat` | `hdc_sequencer` |
| 169, 172, 175, 183, 191, 194 | `<op>_stage_1 = gnt_lat and <op>_en` | `hdc_sequencer` (becomes each FU's `valid_i`) |
| 170, 173 | bundle/bind `stage_2` | `hdc_fu_bundle`, `hdc_fu_bind` (`valid_o`) |
| 177-181 | sim `stage_2` gated by `HVSIZE_READ_lat = 0` | `hdc_fu_sim` |
| 185-189 | clip `stage_2` gated by the clip step count | `hdc_fu_clip` |
| 192 | perm `stage_2` | `hdc_sequencer` |
| 195-201 | search `stage_2`, `stage_3` gated by `HVSIZE_READ_lat = 0` | `hdc_fu_search` |
| 203-206 | halt latch, state register, busy latches | `hdc_sequencer` (halt), `hdc_issue` (state, busy) |
| 213-280 | FU enables: armed from the opcode pulse in INIT, auto-cleared when not busy; guard 254-256 is a tautology | `hdc_issue` |

### 4.7 `Controllers/mappings.vhd`

| Lines | Content | P3 entity |
|---|---|---|
| 95-128 | write data mux by latched opcode (PERM by live opcode) | `hdc_sequencer` (the selection) |
| 111, 115-118, 126-127 | placing the SIM distance and the SEARCH index in word 0, copying the CLIP lanes | the FUs (`result_o` is already in its final form) |
| 134-139 | halt hand-off of the write data | `hdc_sequencer` |
| 170 + 177-185 | BUNDLE operands, **π** | `hdc_fu_bundle` |
| 188-191 | BIND operands | `hdc_fu_bind` |
| 194-204 | SIM/SEARCH operands, partial-row mask with live HVSIZE | `hdc_fu_sim` |
| 207-210 | CLIP operands, threshold = live RS2 | `hdc_fu_clip` |
| 213-219 | PERM operand (`v_perm1` is unused downstream) | `hdc_sequencer` |

Operand gating (zero unless the core is in EXEC and the latched opcode is the FU's own) is the
same rule for every FU; in P3 each FU applies it to its own inputs (`sel_i`, §5).

### 4.8 Functional units

| File (lines) | P3 entity | Moves in with it |
|---|---|---|
| `binding_unit.vhd` (39-57) | `hdc_fu_bind` | mappings 188-191, pipeline 173 |
| `bundling_unit.vhd` (56-124) | `hdc_fu_bundle` | mappings 177-185, pipeline 170 |
| `clipping_unit.vhd` (74-137) | `hdc_fu_clip` | mappings 207-210 and 115-118, pipeline 185-189 |
| `similarity_unit.vhd` (62-130) | `hdc_fu_sim` | mappings 194-204 and 111, pipeline 177-181, S00 1002-1056 (sim part) |
| `search_unit.vhd` (47-66) | `hdc_fu_search` | pipeline 195-201, S00 1002-1056 (search part), mappings 125-127 |

### 4.9 Scratchpad and stream

| File (lines) | Content | P3 entity |
|---|---|---|
| `HDC_Scratchpad_Memory.vhd` 38-62 | one RAM per lane, write first, read port always enabled | `hdc_spm_bank` (one bank = SIMD lanes) |
| `SPM_Interface` 203-209 | local halt (always 0) | dropped: grant = OR of write enables (`:380`), the condition can never hold |
| 211-213 | read data register | `hdc_spm` |
| 215-221 | `dsp_sc_read_addr_lat` (only read by commented code) | dropped |
| 225-227, 378-380, 386-439 (core part), 443-449 | previous-reader registers, grants, read address mux, read data steering, core write port | `hdc_spm` |
| 233-269, 360-366, 428-439 (tvalid/tdata), 482-487 | MEMSTR engine, `m_axis` | `hdc_stream_if` |
| 277-308, 369-375, 450-470 | MEMLD engine, `s_axis_tready`, stream write | `hdc_stream_if` |
| 171 | `load_store_busy` | `hdc_stream_if` |
| 499-535 | commented-out rotation network | deleted |

### 4.10 `Packages/HDC_PKG.vhd` → `hdc_pkg`

During P3 `hdc_pkg` is a **superset** of `HDC_PKG` (types `array_2d…`, opcode bit positions,
exception codes, `popcount`, `log2`), because the legacy copies still `use work.HDC_PKG.all` and
VHDL names are case-insensitive (§7). Unused types are pruned at the end of P3.

## 5. Uniform interface of the functional units

### 5.1 Ports

All FUs have the same generics and the same port list. An FU that does not need an input
leaves it unconnected inside; the core ties unused inputs to `'0'`.

```vhdl
entity hdc_fu_<op> is
  generic (
    SIMD         : positive;   -- lanes per row (power of two, 1 to 32)
    COUNTER_BITS : positive    -- CB, bits per bundle counter (BUNDLE, CLIP only)
  );
  port (
    clk_i    : in  std_logic;
    rst_ni   : in  std_logic;                                -- P3: asynchronous, as v1
    -- control from hdc_issue / hdc_sequencer
    start_i  : in  std_logic;                                -- issue pulse: clear per-instruction state
    en_i     : in  std_logic;                                -- FU armed for this instruction (v1 <op>_en)
    sel_i    : in  std_logic;                                -- operand gate (v1 mapping: EXEC and own opcode)
    valid_i  : in  std_logic;                                -- a_i/b_i carry a row now (v1 <op>_stage_1)
    last_i   : in  std_logic;                                -- this row closes a group (vector, class)
    scalar_i : in  std_logic_vector(31 downto 0);            -- N (CLIP), class index (SEARCH)
    a_i      : in  std_logic_vector(32*SIMD-1 downto 0);     -- read port 0 (RS1)
    b_i      : in  std_logic_vector(32*SIMD-1 downto 0);     -- read port 1 (RS2)
    -- results to hdc_sequencer
    result_o : out std_logic_vector(32*SIMD-1 downto 0);
    valid_o  : out std_logic;                                -- write result_o now
    done_o   : out std_logic                                 -- qualifies valid_o: last result
  );
end entity;
```

Compared with the list in the plan (`start_i, a_i, b_i, valid_i, result_o, valid_o, done_o`)
three inputs are added, each for a reason v1 already has: `en_i` (v1 arms an FU separately from
the row strobe), `sel_i` (operand gating keeps idle FUs from switching, which matters for the
power study, §3.11) and `scalar_i`/`last_i` (CLIP needs N; SIM, SEARCH and CLIP need to know
where a group ends).

### 5.2 Use per FU and widths

| FU | a_i | b_i | scalar_i | rows in → out | Result | Latency in v1 (valid_i of the last row → valid_o) | State kept across instructions in v1 |
|---|---|---|---|---|---|---|---|
| bind | rs1 row | rs2 row | — | 1 → 1 | XOR row | 1 | none |
| bundle | counter row (CB-bit fields) | hypervector row | — | 1 → 1; the same b_i row serves CB counter rows | counter row | 1 | step counter (A.6) |
| clip | counter row | — | N (CB bits used, `⌊N/2⌋` truncated, A.10) | CB → 1 | hypervector row (`32·SIMD/CB` bits per counter row) | 1 after the CB-th row | none |
| sim | rs1 row | rs2 row | — | R → 1 word | distance in word 0 | 3 (input register, accumulate, lane sum + register) | none |
| search | distance from `hdc_fu_sim.result_o` (word 0), with its tags | — | class index (tag from sim) | C distances → 1 word | best index in word 0 | 1 after the compare (4 after the class's last row reaches sim) | best distance, best index (A.2) |

Width formulas (generics: SIMD, CB, AW = ADDR_WIDTH):

| Quantity | Formula | Zybo (SIMD 16, CB 16, AW 16) |
|---|---|---|
| row | `32·SIMD` bits | 512 |
| counters per row | `32·SIMD/CB` | 32 |
| clip output bits per counter row | `32·SIMD/CB` | 32 |
| bundle/clip step counter | `ceil(log2(CB))` bits | 4 |
| rows per bank | `2^AW/(4·SIMD)` | 1024 |
| max distance (v2 option) | `D ≤ 8·2^AW` → `AW+4` bits; lane accumulator `AW+4−log2(SIMD)` bits | 20, 16 (v1 uses 32 and 32) |
| class index (v2 option) | `AW − log2(4·SIMD)` bits (the class count C needs one more) | 10 (v1 uses a 32-bit integer) |

In P3 every internal width stays as in v1 (32-bit counters and integers). Narrowing a counter
that v1 never resets would change behaviour once it wraps (risk 5 in §9), so it waits for P4.

### 5.3 Compatibility ports in P3 only

To be cycle-exact with v1, some FUs need signals that v2 will not have. They have names that
start with `v1_`, so that P4 can delete them one by one. All of them are gone after P4.2
(the last two, `v1_stall_i` and `v1_replay_i`, in P4.2.10; `make -C sim structure` checks that
no `v1_` identifier is left in `rtl/`):

| Port | FUs | v1 signal | Removed in |
|---|---|---|---|
| `v1_stall_i`, `v1_replay_i` | all | `halt_hdc_lat`, `recover_state_wires` | P4.2.10 (the halt path becomes unreachable after P4.2.1) |
| `v1_rd_done_i` | sim | `HVSIZE_READ_lat = 0`, which gates the final strobe; search gets the same flag as a tag from sim (`dist_last_o`) | P4: replaced by `last_i` carried with the row |
| `v1_class_end_i` | sim | `AMSIZE_READ_lat = 0` (end of a SEARCH class); sim forwards it to search as the tag `dist_end_o` | P4: `last_i` |
| `v1_last_s2_o` → `v1_last_s2_i` | sim → search | the `dist_last` tag one stage earlier: v1 steps the class counter from it | P4.2.2, with `v1_class_step_o` |
| `v1_search_i` | sim | latched opcode is SEARCH (clears the lane sums at each class end) | P4 |
| `v1_hvsize_i` | sim | live HVSIZE, for the partial-row mask of SEARCH | P4.2.4 (whole rows only) |
| `v1_phase_o` | bundle | `bundle_processed_bytes`: the sequencer steps RS2 when it equals CB−3 | P4.2.4 (`start_i` clears it, the sequencer counts rows) |
| `v1_class_step_o` | search | `as_stage_3_en_reg`: the sequencer uses it to count classes | P4.2.2 |

**SIM to SEARCH (review I3).** `hdc_fu_search` sees nothing of the sequencer: it takes the
distance (`hdc_fu_sim.result_o`) and the tags sim carries with it through its three stages,
`dist_valid_o` (a row reached the distance), `dist_end_o` (that row closed a class),
`dist_index_o` (its class index) and `dist_last_o` (all rows of the instruction read). In v1
the search unit read delayed copies of the sequencer counters instead; the tags are those
copies, register for register, so the timing is unchanged (checked by the lockstep harness,
which compares every search register). In P4 the tags become the `last_i` and `scalar_i` of a
row stream.

The read latency of the scratchpad (request to read register, 2 cycles) is the constant
`SPM_READ_LATENCY` of `hdc_pkg`; the grant delay and the read strobes of the sequencer and the
step of the bundle RS2 pointer derive from it. Changing it changes the timing of v1, so in P3
it only names the number.

`start_i` exists from P3 on but FUs ignore it where v1 keeps state; P4.2.2 (search) and P4.2.4
(bundle phase) connect it. `scalar_i` is permanent, but in P3 the core wires the CLIP threshold
to the live RS2 register, as v1 does; P4.2.1 wires it to the operand captured at issue.
`done_o` is driven only by SIM and SEARCH (one result per instruction); BIND, BUNDLE and CLIP
drive it once the last-row tag exists (P4).

Two internal registers of v1 hold a 32-bit byte count that is only ever compared with zero
(the delayed copies of `AMSIZE_READ_lat` in the SIM/SEARCH path). P3 delays the result of the
comparison instead (1 bit). This is exact in hardware; the only difference is that GHDL no
longer stops when that count wraps below zero (it still stops in v1, see
docs/verification.md section 10).

### 5.4 Rules every FU follows

* All FU state is updated only when `valid_i` (or `v1_replay_i`) is high and `v1_stall_i` is low.
* `valid_o` is the only thing that makes the sequencer write. The sequencer never assumes an FU
  latency; it only counts writes. This is what lets an FU gain pipeline stages later (§8).
* No FU reads another entity's registers except through its ports (no live register reads
  inside FUs after P4).
* SEARCH does not duplicate the popcount: the core feeds `hdc_fu_sim.result_o` into
  `hdc_fu_search.a_i`, as v1 feeds the similarity distance into the search unit, and SEARCH
  depends only on the outputs of SIM (distance, valid and the tags above).

## 6. What "same behaviour" means in P3

The plan (3.3) asks that the P2 characterisation passes identically on `rtl/` and that the P2
bug tests (`test_bug_*`, strict expected failures) still fail. Many of those tests check an
**exact signature** of the bug (for example A.2: the second search must return exactly the old
best index; N1, N3: errors caused by stale delayed byte counters). Only a port that keeps every
v1 register and its next-state function keeps all those signatures, so P3 is a **faithful,
cycle-exact port** (decided with the orchestrator, 3 December 2026).

Each v1 register maps to one register of a new entity, with the same next-state function. The
only changes are exact by construction:

* removed: two always-true conditions, one branch that cannot be reached (the INIT branch "with
  grant" of `exec_ctrl`: the grant is zero in INIT), the local "halt" of `SPM_Interface` (its
  condition cannot hold), the always-zero lane offsets of the commented-out rotation network,
  signals that drive nothing, and duplicate registers with the same input (busy, the SIM and
  SEARCH read strobe);
* one address per scratchpad bank instead of one per lane (v1 drove the same address on every
  lane of a bank);
* the delayed copies of a 32-bit byte count that is only compared with zero carry the
  comparison (1 bit) instead (section 5.3);
* the v1 combinational process that read back its own outputs (`exception_ctrl`) is computed
  in the order it settles to.

Evidence (3 December 2026, extended 7 December 2026 after the review; numbers in the P3
report):

1. **Lockstep simulation** (`sim/lockstep/hdc_lockstep.vhd`, `RTL=lockstep`): `hdl/`, compiled
   into library `hdc_v1`, and `rtl/` run side by side; at every rising edge of either clock a
   checker compares, through VHDL-2008 external names, every output of the two tops, the write
   port of every lane RAM, the read side (read address of every lane RAM, which port reads each
   bank, the read data registers) and the internal state register by register, following the
   map of section 4 (including the computed exception code). Since both scratchpads start at
   zero, equal write ports mean equal scratchpad contents at all times. The harness outputs are
   those of v1, so every P2 test runs on it unchanged. A self-test injects a fault into `rtl/`
   only and requires the checker to see it. The gate checks that `hdl/` is identical to the
   tag `v1.0.0`.
2. **Register fuzzer** on the harness (`sim/lockstep/test_lockstep_fuzz.py`), with its own
   AXI4-Lite driver: random register writes at random times, also during execution, address
   and data skewed, partial strobes, BREADY and RREADY held low, a read address while a
   response waits; multi-bit opcodes with legal operands, SEARCH with tied classes, addresses
   with high bits set, transfers with wrong packet lengths, bubbles and backpressure, a
   transfer and an instruction on one bank, resets during an instruction, AXI resets, a
   different AXI clock, runs with `PERFORMANCE_COUNTER=false`. v1 is the reference, so no model
   is needed. A batch of 50 seeds × 2000 actions on the two gate configurations must see each of
   31 coverage items (including the v1 halt/recover logic, also during SEARCH). Limits: docs/verification.md
   section 10.1.
3. **Mutation test** (`sim/lockstep/mutate.py`): 14 mutations of `rtl/` (the nine of the review,
   among them the BIND/BUNDLE priority, the A.8 and AS3 fixes, a bank check on 8 bits only;
   three on the code moved in the review fixes; and, from the second review, the search compare
   without the replay after a halt or one cycle early) are each caught by the lockstep harness.
4. **The P2 suites on `rtl/`** (`RTL=v2`) in all 15 configurations: smoke, characterisation,
   golden vectors, bug reproductions (same strict expected failures), and the unit tests of the
   new functional units against `hdcref` (`sim/unit/v2/`).
5. **GHDL `-Wall`** without warnings (`make -C sim lint`) and **out-of-context synthesis** within
   5 % of `hdl/` (P3 report).

## 7. Incremental integration, as done

The approach was "strangler fig": start from a copy of v1 that already passed everything, then
move the code out of the copy into the new entities a block at a time, with a gate after every
step: lockstep self-test, then fuzzer, characterisation and bug reproductions on the harness, at
SIMD 4/CB 4 and SIMD 16/CB 16 (`make -C sim -j3 gate`, about 8 minutes).

| Step | Commit subject (branch `wip/p3-rtl`) | What moved |
|---|---|---|
| 0 | rtl: start the P3 restructuring with a lockstep harness | `rtl/hdc_pkg.vhd` (superset of `HDC_PKG`), verbatim copies of v1 in `rtl/legacy/`, `hdc_accel_top` with the v1 wrapper ports, `RTL=v2`/`RTL=lockstep`, harness, fuzzer |
| 1 | rtl: scratchpad and stream engines as separate entities | `mem/hdc_spm_bank`, `mem/hdc_spm`, `mem/hdc_stream_if` replace `SPM_Interface` and `Scratchpad_memory` |
| 2 | rtl: register file as its own entity | `axi/hdc_axil_regs` replaces `HDCU_axi_regs` |
| 3 | rtl: functional units with a uniform interface | the five `fu/` entities replace the v1 units, their operand mapping, their stage logic and the retiming registers; the legacy controllers still drive them |
| 4 | rtl: issue stage, sequencer and core replace the v1 controllers | `core/hdc_issue`, `core/hdc_sequencer`, `core/hdc_core`; `rtl/legacy/` deleted |

Two deviations from the plan of the draft, both to avoid throwaway code: the five FUs moved in
one step (each one also has its own unit test), and issue, sequencer and core moved together,
because the one combinational process of `exception_ctrl` feeds all three and any in-between
state would have needed temporary glue. The lockstep checker pointed to the first differing
cycle and signal, which made a larger step safe; in the event, step 4 matched v1 on its first
run.

The review of P3 led to four more commits, each passed through the same gate: SEARCH driven
only by the outputs of SIM, with the tags of section 5.3, and the constant `SPM_READ_LATENCY`;
the harness extended to the internal state and the read side; the fuzzer with its own AXI
driver, coverage and the mutation test; the minor fixes (`hdc_pkg` without the unused v1
types, comments, the commit in the synthesis summary).

## 8. Timing: paths that will limit 100 MHz and where the pipeline stages go

### 8.1 What the v1 implementation shows

From the P5 build of v1 (`hdl/`, SIMD 16, CB 16, AW 16, Zybo, FCLK0 = 11.0 ns): WNS +0.066 ns,
LUT 28 251, FF 26 049, BRAM 111.5 for the whole system. At 100 MHz (10.0 ns) the worst paths must
lose about 1.1 ns each. The ten worst setup paths fall in three groups; the recovery check of the
reset is a fourth:

| # | Path | Data path | Cause in the RTL |
|---|---|---|---|
| a | `HVSIZE_WRITE_r` → lane RAM write enable (`ENARDEN`), 6 of the 10 worst paths (slack 0.066-0.121 ns) | 10.2-10.3 ns, 10-14 levels (5-8 CARRY4), 65-70 % routing | `hdc_we_word`: 32-bit compares and subtractions on the byte counter plus a lane index computed from the write address (`exception_ctrl.vhd:230-247`), ANDed with the bank select, then fan-out to 64 RAMs |
| b | `r_AXI_HDC_INSTR_replicate` → bundle counters, 3 of 10 | 10.6 ns, 11-12 levels incl. MUXF7 | live register → opcode compare → operand mux → dynamic bit select `bundle_offset(i)+k` on a 32-bit integer (synthesised as a wide mux) → counter increment |
| c | AXI-Stream FIFO → lane RAM data input, 1 of 10 (more just below) | 10.2-10.4 ns, 1 LUT, 92 % routing | `s_axis_tdata` goes unregistered to every lane RAM of every bank across the die |
| d | GPIO `rst_ni` → asynchronous clear (recovery) | 9.0 ns, 93 % routing, net fan-out 1029 | every core register has an asynchronous reset; slack 1.14 ns at 11 ns, about 0.14 ns at 10 ns |

The popcount and the lane sum do not appear among the ten worst paths at 11 ns (the "Marco P"
registers put them in separate cycles). Their slack is not in the report; P3.4 will measure it.
They grow with SIMD and are the next limit once a-d are fixed.

### 8.2 Other candidates found in the RTL

| # | Path | Cause |
|---|---|---|
| e | lane sum of SIM/SEARCH | `accumulate_sim` adds the SIMD lane totals in a **linear chain** of 32-bit adders in one cycle (15 adders at SIMD 16, 31 at SIMD 32) |
| f | popcount + lane accumulator | `popcount` in `HDC_PKG` is written as 32 chained conditional increments, followed by a 32-bit add in the same cycle |
| g | search compare | 32-bit integer compare and index mux, plus a 32-bit zero test of the delayed `AMSIZE` |
| h | issue checks | three 33-bit add-and-compare (`address + HVSIZE − 1`), bank compares, same-bank compare, all combinational in t0 on live registers, into next state and FU enables |
| i | sequencer counters | 32-bit byte counters and their compares with `4·SIMD`; PERM wrap compares `HVSIZE_READ_lat` with `row·RS2` (live); the search rewind needs three 32-bit compares |
| j | read path to `m_axis` | RAM output (no output register) → bank mux → `m_axis_tdata` without a register → FIFO in the block design |
| k | write data | FU result → write data mux by opcode → 64 RAMs |

### 8.3 Pipeline insertion points

```
  issue        sequencer           scratchpad read          FU                    write
 ┌──────┐ PI ┌─────────────┐ PA ┌─────────────────┐ PR ┌───────────────────┐ PF ┌─────────┐ PW ┌───────┐
 │decode│──▶─│row counters │──▶─│ RAM (+ out reg) │──▶─│ gating, operation, │─▶──│ wb mux, │──▶─│ RAM   │
 │checks│    │tag pipeline │    │ bank mux        │    │ trees (PF stages)  │    │ we mask │    │ write │
 └──────┘    └─────────────┘    └─────────────────┘    └───────────────────┘    └─────────┘    └───────┘
                     stream_if: PS registers on s_axis and m_axis (skid buffers)
```

| Point | What is registered | Fixes | Cost |
|---|---|---|---|
| PI | issue in two steps: capture operands, then check and start (check results registered) | h, and the live-register part of b | +1 cycle per instruction |
| PA | read address and bank select registered at the sequencer output; row counters in rows (width `AW − log2(4·SIMD)`), end values computed at issue | i | none if the address is precomputed one cycle ahead |
| PR | optional RAM output register (`DO_REG`), generic `READ_LATENCY` 2 → 3 | j and read data routing | +1 cycle per instruction |
| PF | inside the FUs: popcount as a LUT tree, then a register; lane sum as an adder tree (log2(SIMD) levels) with a register every 2-3 levels; register between sum and compare (exists) | e, f, g; bundle: phase counter of `log2(CB)` bits and an explicit CB:1 mux instead of the integer bit select (b) | +1-3 cycles per SIM/SEARCH class; none for BIND/BUNDLE/CLIP |
| PW | lane write mask, write address and write data registered one cycle before the RAM, replicated per bank if needed. In v2 the mask is only "all lanes" or "one lane" (HVSIZE is a whole number of rows), known from the row tag, so no byte-counter arithmetic is left on this path | a, k | +1 cycle per instruction |
| PS | registers (skid buffers) on `s_axis` and `m_axis` in `hdc_stream_if`, which P4.2.5 adds anyway for A.4/A.5 | c, j | +1-2 cycles per transfer |
| PX | reset synchroniser; reset only the control registers, not the datapath registers; replicate the reset register per region | d | none |

Every point adds latency per instruction, never per row: throughput stays one row per cycle. At
D = 1024, SIMD 16 (R = 2), a BIND goes from about 6 to about 9 cycles, still small next to the
dozen AXI4-Lite writes that start it.

### 8.4 Rules that make the stages cheap to add (P4 builds the sequencer this way)

1. **Control travels with data.** Each read carries a tag `{valid, last of group, last of
   instruction, group index}` through a shift register whose length is `READ_LATENCY`. FUs use
   tags, never delayed copies of byte counters (v1's `HVSIZE_READ_lat`, the three-cycle `AMSIZE`
   delays and the CB−3 trick are exactly what this rule removes).
2. **Writes are driven only by `valid_o`; completion counts writes.** An extra stage inside an
   FU only delays `valid_o`, and the sequencer needs no change.
3. **Latencies are constants in `hdc_pkg`** (functions of the generics), used only by tests and
   by this page's formulas, never by the control logic.
4. **No combinational path crosses two entity boundaries.** Entity outputs that go to the
   scratchpad or to another FU are registered, except the documented FU result → write data path,
   which PW registers.
5. **Widths come from the generics**, so a path never carries 32 bits where `AW+4` suffice.
6. **No register-file value is read after issue** (captured at PI).
7. **Hazards stay safe at any latency:** BUNDLE in place reads each counter row once before
   writing it; SIM and SEARCH write their one word after the last read; PERM in place is an
   exception in v2; the next instruction issues only when the write pipeline is empty.

P3 cannot follow rules 1, 2 and 6 yet, because v1's control is built on delayed counters and
live registers (§3.12) and P3 must stay cycle-exact. P3 prepares for them: the FU interface
already has `valid_o`, `last_i` and `start_i`, and the v1-only signals are isolated in the
`v1_*` ports (§5.3).

## 9. Risks

| # | Risk | Effect | Mitigation | Outcome in P3 |
|---|---|---|---|---|
| 1 | v1 control hidden in delayed counters (`HVSIZE_READ_lat` gating, `AMSIZE` delays, the CB−3 step of RS2, PERM wrap on live RS2) | a port that "simplifies" one of them changes cycles or results in rare cases | cycle-exact port, lockstep at every step, list in §3.12 used as a checklist | held: the lockstep never found a difference after a step was committed |
| 2 | live register reads in about ten places | the A.1 and A.7 bug signatures change if one is "fixed" early | keep them as explicit wires from the register file in P3; P4.2.1 rewires them to the captured operands | held: the live reads are wired from the register file; the A.1 and A.7 tests still reproduce |
| 3 | `hdc_pkg` and `HDC_PKG` are the same VHDL name | v1 and v2 cannot share one library in the lockstep harness | v1 in library `hdc_v1`; during P3 `hdc_pkg` is a superset of `HDC_PKG` | held: v1 in library `hdc_v1`; `rtl/hdc_pkg.vhd` was a superset until the legacy copies left |
| 4 | GHDL VPI cannot index array ports | cocotb cannot drive or watch array ports | flat ports on every entity (already a global rule); the harness compares internal arrays with external names | held: flat ports everywhere; external names work in GHDL 4.1 when declared in a process |
| 5 | v1 uses 32-bit `integer` signals (class index, step counters, DMA counters) | narrowing them changes behaviour when a never-reset counter wraps | keep 32 bits in P3; narrow in P4 after the resets are fixed | held: 32-bit integers kept |
| 6 | reset style and two clocks | a synchronous reset or one clock changes the first cycles after reset and the A.9 signature | keep asynchronous `rst_ni` and the two clock ports in P3; change in P4.2.9 | held: asynchronous reset and two clocks kept; A.9 still reproduces |
| 7 | `exception_ctrl` reads its own outputs (`wb_ready`, `hdc_sci_we`, `hdc_sc_write_addr`) in one combinational process | when split across entities the evaluation order must be made explicit, or a loop or a one-cycle shift appears | compute those signals once, in order, in the sequencer; lockstep; Vivado loop check in P3.4 | held: computed in settling order in `hdc_sequencer` |
| 8 | halt/recover reachable only through mid-instruction register writes | the port of that logic is untested by the P2 suites | the fuzzer exercises it and reports how often it fired | held: the fuzzer reaches halt about 40 cycles per run |
| 9 | P3.4 compares out-of-context synthesis, while the real margin at 90.9 MHz is 0.066 ns after implementation | a correct P3 could still miss timing in the block design by placement noise | report both the OOC numbers and one implementation run through the P5 flow (`RTL=rtl`) | open: OOC numbers in the P3 report; the implementation run is P5.5 |
| 10 | P2's bench is not yet in `v2` (it sits uncommitted in the P2 worktree) | P3.2 has no gates | P3.2 starts after P2 is merged, or P3 merges `wip/p2-cocotb` once it is committed | closed: P2 merged into `wip/p3-rtl` (245ecd4) |
| 11 | simulation time: lockstep doubles the simulated hardware | slower gates | reduced matrix per step, full matrix only at the two milestones | held: gate about 8 minutes; full matrices run once at the end |
| 12 | SIM and SEARCH share the similarity unit in v1 | splitting them into two FUs could duplicate the popcount and add area | `hdc_fu_search` consumes `hdc_fu_sim.result_o`; P3.4 checks resources | held: no extra popcount; LUTs went down |

## 10. Open points for P4

* The `v1_*` ports and the live register reads go away as P4 fixes the defects (section 5.3).
* `done_o` of BIND, BUNDLE and CLIP needs the last-row tag (P4 sequencer, section 8.4).
* `hdc_accel_top` keeps the v1 wrapper ports and the two clocks until P4.2.9 (done: §11.9).
* The exception code (`exc_code_o` of `hdc_issue`) is computed but not stored, as in v1. The
  first P3 report assumed it could not be checked against v1; since the review fixes the
  lockstep harness compares it with the v1 value at every cycle. P4.2.3 stores it in
  `EXC_CODE` and tests it from scratch (the stored register and its read-out are new).
* The SEARCH with classes shorter than a row stops GHDL in v1; its bug test stays skipped on
  `rtl/` in P3, because the reference cannot be simulated there. In P4.2.4 the code that
  handles partial rows in SEARCH (the partial-row mask of `hdc_fu_sim`, `v1_hvsize_i`, and the
  byte-count arithmetic of the sequencer for them) is **removed**, not corrected: a SEARCH with
  a partial row becomes an exception.
* Deferred to P4.2.9 (no change in P3, where every v1 value had to stay): assertions on the
  generics (SIMD a power of two from 4 to 32, CB dividing 32, SPM_NUM at most 4, rows per bank
  at least 1) and names for the magic constants that remain (the initial best distance 8192 of
  SEARCH, the 32-bit widths of section 5.2, the AXI address bits). Done: the assertions in
  §11.9; the 8192 went with the SEARCH rewrite (P4.2.2), the AXI address bits with P4.2.8.
* `RTL=v2` in `sim/` selects `rtl/` (the name P2 gave it); the FPGA flow of P5 calls the same
  sources `RTL=rtl`. One name should be chosen when P4 touches both.
* The lockstep harness (`sim/lockstep/`) is not in the final layout of the plan (K1). Proposal:
  it stays, with `RTL=v1`, `RTL=lockstep` and the fuzzer, while `hdl/` stays; it is used cycle
  by cycle up to the first P4.2 commit, then in the mode "end of instruction, results only"
  (docs/verification.md section 10.4) up to the removal of π (P4.2.6); after that it has no
  reference and is not run; it is deleted with `hdl/` in P9.3.
* The out-of-context synthesis does not see the block design; one implementation run through the
  P5 flow on `rtl/` remains to be done (P5.5). Since P4.2.9 the top has one clock
  (`s00_axi_aclk`, no `clk_i`) and the outputs `irq_o`, `busy_o`: `fpga/zybo-z7-20/bd.tcl`,
  which still requires `clk_i` and uses `done_hdc_o` as the interrupt, is adapted in P5.5
  (noted in docs/hardware-build.md).

## 11. P4.2: the fixes, one by one

Each P4.2 commit fixes one defect of the audit (list and order in the P4.2 report). This section
says, per fix, what changed in the structure and in the timing; the sections above describe the
v1 behaviour that P3 ported. Order of the commits: P4.2.1, P4.2.3, P4.2.4, P4.2.2, then P4.2.5 to
P4.2.10 (the reason is in the P4.2 report).

### 11.1 P4.2.1: operands captured at issue, STATUS, instructions rejected while busy

```
 hdc_axil_regs ── HVSIZE RS1 RS2 RD HVCLASS (registers) ─────────────┐
   │  INSTR write: running? ── yes ──> STATUS.rejected (sticky)       │ live
   │                └─ no ───> instr pulse + INSTR read value         ▼
   │                                                     hdc_issue: view = INIT ? live : captured
   │  STATUS.busy  <── status_busy (busy or EXEC)           │ capture at accept (INIT -> EXEC)
   │  STATUS.done  <── done_set (status_busy falls)         ▼
   └──────────────────────────────────────────────── sequencer, FUs, decode see only the view
```

* **Capture.** `hdc_issue` loads HVSIZE, RS1, RS2, RD, HVCLASS and the opcode into capture
  registers in the cycle it accepts an instruction (INIT with the next state EXEC). From the
  next cycle to the end of the instruction every consumer (bank decode, sequencer, the CLIP
  threshold, the SIM partial-row mask) sees the captured copies; in INIT it sees the registers,
  as v1 (that keeps every v1 behaviour that depends on what the idle core loads, for example N1
  and N3, until their own fix).
* **Banks of the issue cycle.** The sequencer latches the banks of RS1, RS2, RD from the
  combinational decode of the issue cycle instead of the decode registered one cycle earlier;
  the READ_SAME_SCRATCHPAD check uses the same decode. Before, the first instruction after an AXI
  reset (the registered decode still zero) read its first row from no bank (AS2) and skipped the
  READ_SAME check.
* **STATUS.** `busy` = the core busy of v1 or the state EXEC (it also covers the last write of a
  PERM, which v1 makes after its busy has fallen); `done` is set when it falls and shows in the
  same cycle, so a read never sees `busy` = 0 and `done` = 0 for an instruction that ended;
  `rejected` is set by an INSTR write while an accepted instruction runs (EXEC). The flags are
  sticky and W1C, a set in the cycle of the clearing write wins (unit test
  `sim/unit/v2/test_regs_v2.py`). The v1 done flag of `hdc_issue` (cleared by INTERRUPT bit 1)
  is gone: `done_hdc_o` is STATUS.done until P4.2.8 adds the interrupt enables.
* **Register map.** `hdc_axil_regs` now decodes the map of `rtl/regmap.yaml` through the
  generated `hdc_regmap_pkg`: ID, VERSION, CONFIG, STATUS, CONTROL (enable bits stored), INSTR
  reads the last accepted opcode; HVTYPE, HDC_REQ, INTERRUPT and 0x70-0x78 are reserved (read 0,
  writes ignored); EXC_CODE, EXC_INFO, SEARCH_DIST and SEARCH_IDX read 0 until P4.2.3 and
  P4.2.2. The AXI channels are still those of v1 (A.8, fixed in P4.2.8).
* **The A.3 waiting state is not "running".** When a check fails, v1 keeps the core in INIT with
  busy high and re-checks the registers in every cycle (A.3, N5). An INSTR write in that state is
  accepted and replaces the waiting instruction, as in v1: rejection applies to accepted
  instructions only. P4.2.3 removes the waiting state.
* **Timing.** No change to the cycles of any instruction; the halt/recover path of v1 (§3.12
  point 5) needs RD rewritten during an instruction and can no longer fire (removed in P4.2.10).

### 11.2 P4.2.3: exceptions per opcode, error end state, EXC_CODE and EXC_INFO

```
 INSTR write ── running? ── yes ──> rejected
                 └─ no ── one of the 8 opcodes? ── no ──> ILLEGAL_INSTRUCTION (regs), INSTR kept
                                └─ yes ──> pulse ──> hdc_issue checks (t0, combinational):
     size (HVSIZE | WSIZE | RSIZE) -> address banks (RS1, RS2, RD) -> footprints in the bank
     -> ILLEGAL_OPERAND (SEARCH HVCLASS = 0) -> READ_SAME (two sources) -> WRITE_SAME (aliases)
                 pass ──> accept: capture, arm the FU (or start the transfer), EXEC
                 fail ──> exc_set + code + operand: STATUS.error, EXC_CODE, EXC_INFO; INIT
```

* **Roles of the operands.** The checks look only at the operands the opcode uses (the `uses`
  of `rtl/regmap.yaml`): MEMLD and MEMSTR check WSIZE/RSIZE and RS1 (v1 checked them against the
  leftover RS2, RD and HVSIZE); CLIP's N and PERM's k are scalars, not addresses (v1 checked N
  as an address in bank 0); SIM and SEARCH write 4 bytes at RD (v1 checked `RD + HVSIZE - 1`).
  Footprints: HVSIZE, `HVSIZE * COUNTER_BITS` for counter blocks, HVCLASS for the classes of
  SEARCH (bytes until P4.2.2), 4 for a SIM/SEARCH result, WSIZE/RSIZE for a transfer; computed
  on 40 bits, so a product never wraps; a footprint ending exactly at the end of the bank is
  legal.
* **Aliasing.** RD may equal the base address of a source where the ISA allows it (BIND either
  source, BUNDLE RS1, SIM and SEARCH either source); any other overlap of the RD footprint with a
  source footprint raises WRITE_SAME_SCRATCHPAD. The same rules are in `python/hdcref/isa.py`.
* **End state.** A failed check raises the exception in the pulse cycle (busy high for that
  cycle only) and leaves the core in INIT: v1 kept busy high and re-checked the registers in
  every cycle, so the instruction either hung (A.3) or ran later with other operands (N5). The FU
  is armed and a transfer is started only for an accepted instruction.
* **Where the exception is kept.** `hdc_axil_regs`: STATUS.error (sticky, W1C) and EXC_CODE,
  EXC_INFO, which keep the first exception until error is cleared, are cleared with it, and are
  overwritten by an exception that comes in the cycle of the clearing write (the flag then stays
  1): EXC_CODE != 0 if and only if error = 1. ILLEGAL_INSTRUCTION is raised by the register file
  itself: an INSTR value that is not one of the eight opcodes never reaches the core.
* **STATUS.done** is now set in the last EXEC cycle (the transition to INIT), while busy is still
  high; the next cycle shows busy = 0 and done = 1.
* **Timing.** Accepted instructions: unchanged. An exception takes one cycle (the issue cycle).
  The checks are one combinational cycle on the registers (path *h* of section 8.2, now larger:
  40-bit footprints, overlap compares); the synthesis at the end of P4.2 says whether it needs
  the issue register PI of section 8.3.

### 11.3 P4.2.4: whole rows, row-aligned addresses, whole-bank footprints, PERM k mod R

* **Checks.** ILLEGAL_VECTOR_SIZE also for a size that is not a whole number of rows or is
  larger than a bank; ILLEGAL_ADDRESS also for an offset not aligned to the row (every address
  operand, also the 4-byte result of SIM and SEARCH). From here every vector is a whole number of
  rows, so the partial-row logic of v1 is gone: the lane mask of SEARCH in `hdc_fu_sim`
  (`v1_hvsize_i`) and the partial-row pointer and counter arithmetic of SEARCH in the
  sequencer. A SEARCH with classes shorter than a row, which stopped GHDL in v1, is now an
  exception.
* **Whole-bank footprints (N4).** The sequencer compared only the low ADDR_WIDTH bits of its
  byte counters with zero, so a block of exactly 2^AW bytes (counters of a BUNDLE/CLIP, the
  classes of a SEARCH, or HVSIZE = 2^AW) looked empty: nothing was written, and CLIP/SEARCH then
  waited for ever. The counters are compared on their full width (they hold at most 2^AW).
* **BUNDLE step.** The FU step counter (which slice of the hypervector row a counter row adds)
  restarts at 0 with every instruction (`start_i` = the accept pulse; v1 cleared it only with
  the reset, A.6). The sequencer counts the counter rows it reads to advance RS2 after CB rows,
  instead of watching the FU step counter three cycles late (the "CB - 3" rule of section 3.6,
  and the `v1_phase_o` port, are gone).
* **PERM.**
  ```
   source row r (read in order 0 .. R-1)  ──►  destination row (r + k') mod R,  k' = k mod R
   write pointer: RD + k'·row, then +row; after the last row of RD back to RD (row counter)
  ```
  k' = k when k < R (decided in the issue cycle). Otherwise k mod R is computed first by a
  restoring division, one bit of k per cycle: 32 cycles plus one, in EXEC with busy high and
  no read. Then the rows are read and written as for k < R. The write count is now R (v1 counted
  R - 1 and wrote the last row after busy had fallen, which with R = 1 meant writing nothing,
  AS1); the instruction ends after the R-th write.
* **Timing.** PERM: the last write is now inside busy, and k >= R adds the 33 cycles of the
  division. The other instructions: unchanged. (The measured cycles of every instruction after
  P4.2 are in section 12.)

### 11.4 P4.2.2: SEARCH and SIM state per instruction, rows and classes counted

```
 sequencer (SIM, SEARCH)                         read data + tags (SPM_READ_LATENCY later)
   s_row 0..R-1, s_class 0..C-1  ── read ──►  rdata0/1, valid, last, final, class index
   RS1: query row s_row (back to RS1 after the last row of a class)       │
   RS2: class rows in order                                                ▼
                                       hdc_fu_sim  S1 ─► S2 lane sums ─► S3 distance + tags
                                         sums restart after "last" and at start_i
                                                                           │
                                       hdc_fu_search: at "last": dist < best ? update (strict)
                                         at "final": write the index one cycle later
                                         start_i: best = all ones, index 0
```

* **Counting.** The sequencer counts the rows of the current class (R = HVSIZE / row) and the
  classes (C = HVCLASS for SEARCH, 1 for SIM) instead of decrementing byte counts and rebuilding
  the class boundaries from delayed copies of them (v1 `AMSIZE_READ`, `AMSIZE_READ_lat`,
  `HVSIZE_READ_lat` and its two special cases for two-row classes). Those delayed copies were
  loaded in every idle cycle from whatever instruction came before: after a SEARCH, a BUNDLE or
  a CLIP they held stale values and the first class of the next SEARCH was scored against a
  misaligned query (N1, N3); with one row per class the class index never advanced (N2).
* **Tags with the row.** Every SIM/SEARCH read carries, delayed exactly like its data, the tags
  `last` (it closes a vector or class), `final` (the last row of the instruction) and the class
  index; `hdc_fu_sim` carries them through its three stages, `hdc_fu_search` uses only them
  (the `v1_rd_done_i`, `v1_class_end_i`, `v1_search_i`, `v1_last_s2_*` and `v1_class_step_o`
  ports are gone).
* **State per instruction.** The accept pulse (`start_i`) resets the best distance to all ones
  and the best index to 0 (v1: 8192 and the previous index, kept until a reset: A.2, also wrong
  for D > 8192) and clears the lane sums. A pause between rows no longer clears them (AS3).
* **HVCLASS** is the number of classes (v1: their bytes). The footprint check multiplies it by
  HVSIZE (HVCLASS above the rows of a bank is an overflow without multiplying).
* **SEARCH_DIST, SEARCH_IDX.** `hdc_fu_search` outputs its best distance and index; the register
  file stores them when the SEARCH writes its result (a SEARCH that raises does not run, so it
  changes neither).
* **Timing.** SIM and SEARCH read R x C rows back to back, as before; SEARCH writes its result
  one cycle after the compare of the last class (v1 raised a two-cycle write pulse and relied
  on the byte counter to drop the second one).

### 11.5 P4.2.5: transfers as instructions, handshakes, output FIFO, TLAST

```
 MEMLD   s_axis ──(TVALID & TREADY)──► [data, address, enable registers] ──► bank write port
                  TREADY = this transfer is running (registered)
                  ends at the first of: last declared beat, TLAST  (mismatch -> TLAST_MISMATCH)

 MEMSTR  bank read port ──(1 cycle RAM)──► 3-entry FIFO ──► m_axis (TVALID, TDATA, TLAST
                  a row is read only if the FIFO has room for it      from registers)
                  ends when the last beat is taken
```

* **Instructions.** An accepted MEMLD/MEMSTR keeps the core in EXEC (busy) until its stream
  engine is done, then ends with done, or with error TLAST_MISMATCH (EXC_INFO: MEMLD, WSIZE) for
  a MEMLD whose packet did not end on its last declared beat. An INSTR write meanwhile is
  rejected; a compute instruction and a transfer never overlap, so the core and the stream never
  meet on a bank (v1 gave the core priority and dropped the stream beat, A.4).
* **MEMLD.** TREADY comes from the registered state of the running transfer (v1 used the bank
  of the previous transfer in the start cycle: the first beat went to the previous bank, A.4);
  beats are counted on TVALID and TREADY (v1: TVALID alone); counters restart at every start
  (v1 kept the beat counter after an early TLAST, so the next load of the same size ended at
  once). Every accepted beat is registered and written in the next cycle, so the stream data
  never drive the lane RAMs combinationally (timing path *c* of section 8.1). A load waits for
  its data with busy high: a MEMLD issued before its DMA starts is no longer lost.
* **MEMSTR.** Rows are read ahead into a three-entry FIFO, and a row is read only when the FIFO
  has room for it, counting the read still in flight: with TREADY always high it streams one
  beat per cycle, and under backpressure TDATA/TLAST stay stable while TVALID is high (v1 read
  one row ahead whatever TREADY did and lost rows, A.5). TVALID, TDATA, TLAST come from the FIFO
  registers (path *j*).
* **Sizes** are passed on AW + 1 bits: a transfer of a whole bank is legal.
* **Timing.** MEMLD: one beat per cycle while TVALID is high, the instruction ends one cycle
  after the last beat (its registered write). MEMSTR: the first beat is valid in t3 (t0 is the
  issue cycle: read in t1, RAM output in t2, FIFO register in t3), then one per cycle while
  TREADY is high.

### 11.6 P4.2.6: natural counter layout (pi removed)

```
 hypervector row (SIMD words)        counter rows (CB per hypervector row), CN = 32/CB counters/word
 word i, bits CN*k .. CN*k+CN-1  ──►  step p: counter k of lane i  <-  bit p*CN*SIMD + CN*i + k
 v1: the CB groups of CN bits of every word reversed first (pi): CLIP(BUNDLE(0, x), 1) = pi(x)
```

* `hdc_fu_bundle` adds bit `p*CN*SIMD + CN*i + k` of the hypervector row to counter k of lane i
  in step p, without the reversal: counter `j` of the block is dimension `j` (the layout of
  design section 4), which is the order in which `hdc_fu_clip` already read them. pi made the
  prototypes and the queries of a classifier live in two different bit orders (classification
  at chance level, audit B.C1).
* From here `hdcref` is used with the v2 layout everywhere (`LAYOUT=v2` for `RTL=v2`). The
  results-only harness has no reference left (v1 keeps the pi layout) and is retired (its
  targets run at commit `c03edc1`).
* **Timing.** Unchanged (the reversal was wiring).

### 11.7 P4.2.7: STATUS.overflow, the CLIP threshold

* **Overflow.** `hdc_fu_bundle` marks the rows in which a counter at all ones adds a 1 (it wraps
  to 0, the defined result modulo 2^CB) and raises `overflow_o` with that row's result; the
  register file sets the sticky STATUS.overflow (W1C, set wins over clear). v1 wrapped silently
  (A.10), so a class with too many samples became a wrong prototype without a trace.
* **CLIP threshold.** N >= 2^CB raises ILLEGAL_OPERAND (operand RS2) at issue: N does not fit a
  counter, so the majority of N vectors is not defined on CB-bit counters. `hdc_fu_clip` now
  compares each counter with floor(N/2) on all its bits (v1 truncated floor(N/2) to CB bits, so
  N = 2^(CB+1) + 4 clipped with threshold 2); with the check it only ever sees N < 2^CB, but the
  unit is exact on its own.
* With this fix every check of `python/hdcref/isa.py` is in the RTL: `test_contract_random_
  exceptions` compares random operands of every opcode with it (200 cases per run).
* **Timing.** Unchanged.

### 11.8 P4.2.8: the AXI4-Lite slave, the interrupt, the soft reset

* **Decode and responses.** `hdc_axil_regs` decodes the low 12 address bits (the 4 KiB segment;
  `C_S00_AXI_ADDR_WIDTH` = 12, at least `REGMAP_DECODE_BITS`). v1 decoded 7 bits, so 0x80 was an
  alias of 0x00. A write answers SLVERR and changes nothing when the word has no writable
  field, when WSTRB is not `0b1111` (a partial INSTR write issues nothing) or at 0x80 and
  above; a read at 0x80 and above answers SLVERR with data 0. v1 answered OKAY to everything and
  merged byte strobes.
* **ARREADY.** A read address is accepted only while no read response is waiting (RVALID = 0):
  v1 accepted a second address while RVALID was high and RREADY low and lost one response
  (audit A.8).
* **Interrupt.** `done_hdc_o` (renamed `irq_o` in P4.2.9) = (STATUS.done and irq_en_done) or
  (STATUS.error and irq_en_error), a level that W1C drops. v1 raised it on every completion,
  whatever bit 0 of its INTERRUPT register said.
* **Soft reset.** A write of 1 to CONTROL.soft_reset clears, in the cycle of the write, the
  fields regmap.yaml marks "clear" (INSTR, STATUS flags, EXC_*, SEARCH_*; a set in that cycle
  loses) and raises `soft_reset_o` for one cycle, which resets the core like `rst_ni`: the
  running instruction stops where it is (the rows it wrote stay written), a MEMLD drops TREADY,
  a MEMSTR drops TVALID in the middle of the packet without TLAST (the DMA must be reset too, as
  regmap.yaml says for TLAST_MISMATCH). Operands, CONTROL, TEST and the scratchpad are kept.
  `perf_clear_o` (CONTROL.perf_clear) is wired in P4.2.9 with the counters.
* **Timing.** One more comparator on the read address (12 bits) and the RVALID gate on ARREADY.

### 11.9 P4.2.9: one clock, reset synchronisers, generic checks, performance counters

* **Ports of `hdc_accel_top`** (the FPGA flow follows in P5.5: `bd.tcl` still expects `clk_i`
  and `done_hdc_o`, see section 10). One clock, `s00_axi_aclk`, for the register file, the core and
  the stream engines (v1 also had `clk_i`, with no synchronisation between the two: audit A.9;
  with the AXI clock three times faster the one-cycle opcode pulse was missed). Outputs
  `irq_o` (was `done_hdc_o`), `busy_o` (was `busy_hdc_o`, now STATUS.busy, which also covers the
  last write of a PERM) and `load_store_busy_o`. The AXI4-Lite and AXI4-Stream names are those
  of v1 (`s00_axi_*`, `s_axis_*`, `m_axis_*`), so that the IP packager infers the interfaces.
* **Resets.** `s00_axi_aresetn` resets everything (v1: the register file only, so a PS reset
  left the datapath as it was); `rst_ni` (the GPIO of the Zybo design) resets the core and the
  stream engines and keeps the register file and the performance counters. Each is asserted at
  once and released two cycles after its input rises (a two-stage synchroniser per reset); the
  core reset flop also takes the soft reset, so a soft reset resets the core in the cycle after
  the CONTROL write, and the register file ignores the core's status pulses until then. An
  INSTR written while the core is held in reset (`rst_ni` low, the cycles of its release, the
  cycle after a soft reset) is rejected (STATUS.rejected): its pulse would be lost in the reset
  core, and an instruction that is not accepted must not leave software waiting for a done or
  an error (review of P4.2).

```
 s00_axi_aresetn ──►[sync]──────────────────────────► register file (sync. reset)
        │
        └──AND──►[sync]──►[ff: and not soft_reset]──► core, stream engines (async. reset)
 rst_ni ──┘                         ▲
                   CONTROL.soft_reset (one cycle)
```

* **Generic checks** (`assert ... severity failure`, at time 0): SIMD a power of two from 1 to
  32; COUNTER_BITS 4, 8, 16 or 32 (32 accepted by P4.3, after its two defects were fixed and the
  matrix passed: docs/verification.md section 14); SPM_NUM from 2 to
  32; `ADDR_WIDTH >= log2(4·SIMD) + log2(COUNTER_BITS)` (a bank holds the counters of one
  hypervector row) and `ADDR_WIDTH + log2(SPM_NUM) <= 32`; `2·ADDR_WIDTH - log2(4·SIMD) <= 37`
  (added after the review: the operand checks add a bank offset and the SEARCH footprint
  HVCLASS·HVSIZE, below 2^(2·AW - log2(4·SIMD) + 2), in 40 bits; AW <= 19 at SIMD 1, AW <= 21
  at SIMD 16); 32-bit AXI4-Lite data and at least 12 address bits (with another width the
  register file is not elaborated, so the simulation reaches the assertion and stops with its
  message instead of a vector-length error).
  `make -C sim generics` runs every illegal case and two legal ones.
* **Performance counters** (regmap.yaml PERF_*), in `hdc_axil_regs`: every cycle with
  STATUS.busy = 1 adds one to the counter of the type of the last accepted opcode (the
  instruction that runs, those ending with an exception included; MEMLD and MEMSTR have no
  counter), modulo 2^32. Cleared by `s00_axi_aresetn` and CONTROL.perf_clear only (rst_ni and a
  soft reset keep them). v1 kept, per type, the cycles its functional unit was enabled during
  the last instruction (and the counters lived in the core clock domain).
* **Timing.** Six 32-bit incrementers moved from the core to the register file; three reset
  flops. No change on the datapath.

### 11.10 P4.2.10: dead code removed

Removed only after the regression showed it unreachable or equivalent: before the removal, the
suites (contract, bugs, BSC, golden, char, smoke at SIMD 4/CB 4 and SIMD 16/CB 16) ran with
temporary assertions, severity failure, that (a) the halt/recover path never fires, (b) the v1
guard "opcode pulse or busy in the previous cycle" is true in every EXEC cycle, (c) the write
data gated by "write strobe or busy in the previous cycle" equal the data gated by EXEC alone.
None fired. Then:

* `hdc_sequencer`: the halt/recover path of v1 (a write due while RD decodes to no bank; RD is
  checked at issue since P4.2.3 and captured since P4.2.1), with `recover_state`, the saved
  write data, `halt`/`halt_lat` and the outputs `stall_o`, `replay_o`; the operand gate of the
  FUs and the write-data mux are gated by EXEC alone.
* `hdc_issue`: `busy_lat` (the EXEC branch no longer needs it, `exec_o` = EXEC).
* the five FUs: the inputs `v1_stall_i`, `v1_replay_i` (a step is `en_i and valid_i`).
* `hdc_pkg`: the v1 exception constants (`*_EXCEPT_CODE`, replaced by `hdc_regmap_pkg` in
  P4.2.3), the unused state `HDC_HALT_HART` and `HDC_UNIT_INSTR_SET_SIZE`.
* `hdc_axil_regs`: the byte-strobe merge (a write with WSTRB /= 0b1111 has no effect since
  P4.2.8).
* `make -C sim structure` (`sim/scripts/check_structure.py`): one unit per file named as the
  file, SPDX header, and none of the identifiers above (nor the 8192 of v1 SEARCH) in the code.
* **Timing.** Unchanged, cycle for cycle (same simulated times in every suite).

### 11.11 Timing closure after P4.2

The out-of-context synthesis at the Zybo configuration (SIMD 16, CB 16, AW 16, 11 ns) of the RTL
after P4.2.10 failed timing: WNS -5.878 ns, 4325 failing endpoints. The path: the operand
checks of P4.2.3/P4.2.4/P4.2.7 computed in the pulse cycle from the registers (HVCLASS·HVSIZE in
a DSP, 40-bit sums and compares, the priority chain), then the accept signal and its fanout
(operand capture, FU starts, stream command, EXC_CODE in the register file): 16.6 ns, 24 logic
levels. Two changes, both exact (same results and same cycles in every suite):

* **Checks computed ahead.** `hdc_issue` computes the outcome of the checks for each of the
  eight opcodes in a two-stage pipeline fed by the operand registers (stage 1: the operands and
  the footprint of the SEARCH classes; stage 2: code and operand per opcode) and the opcode
  pulse only selects one. The outcome used in t0 comes from the registers of t0-2: exact because
  the AXI4-Lite slave stores at most one write every three cycles (AWREADY is not raised again
  before the write response, `aw_en`), so no operand changes in the cycle before the INSTR
  write. The condition, stated in `hdc_axil_regs` (aw_channel), is exactly that: no operand
  register written in the cycle immediately before the INSTR write. Two assertions
  (simulation only) check it, in the register file at every INSTR write and in `hdc_issue` at
  every pulse; `test_regs_write_spacing` measures the spacing of back-to-back writes (3 cycles)
  and fails if the channel is changed to accept them faster.

```
 registers ─►[stage 1: operands, HVCLASS·HVSIZE]─►[stage 2: check(op) for op = 0..7]─► chk(0..7)
                                                                                         │
 INSTR pulse (one-hot) ─────────────────────────────────────────────── select ──► code ─┴─► accept / exception
```

* **BUNDLE wrap detection** (`hdc_fu_bundle`, P4.2.7): computed on the operands before the
  operand gate and gated once at the end (a step only happens with the gate open), which takes
  the gate off the path from the opcode register to `overflow_r`.

Result (same flow, commit in the P4.2 report): WNS +1.290 ns (P3: +1.394 ns, v1: +1.281 ns),
LUT 14 630, FF 9 106, BRAM 64, DSP 1. The worst path is now the write enable of the scratchpad
from the sequencer byte counter, as in P3.

## 12. Cycles per instruction after P4.2 (measured)

STATUS.busy cycles of every compute instruction (the cycles with `busy_o` high, the issue
cycle t0 included; they are also what PERF_* adds per instruction), measured by the
characterisation suite (`make -C sim char RTL=v2`, `build/sim/cycles/char_v2_*.json`) on the
final P4.2 RTL. R = rows of the vector (`HVSIZE / (4·SIMD)`), CB = COUNTER_BITS, C = classes
(HVCLASS). Points are the distinct R (distinct (R, C) pairs for SEARCH) the suite measured.
Every measured point lies on the formula, at both configurations:

| Instruction | Busy cycles | SIMD 4 / CB 4: points, range | SIMD 16 / CB 16: points, range |
|---|---|---|---|
| BIND | R + 5 | 34, R = 1..128 | 10, R = 1..32 |
| BUNDLE | R·CB + 5 | 34, R·CB = 4..512 | 9, R·CB = 16..256 |
| CLIP | R·CB + 5 | 33, R·CB = 4..512 | 9, R·CB = 16..256 |
| PERM, k < R | R + 4 | 32, R = 2..128 | 9, R = 2..32 |
| PERM, k >= R | R + 4 + 33 (the division of section 11.3) | `test_cycles` (P4.3) | `test_cycles` (P4.3) |
| SIM | R + 7 | 34, R = 1..128 | 10, R = 1..32 |
| SEARCH | R·C + 8 | 102 (R, C) pairs, R·C = 2..390 | 49 (R, C) pairs, R·C = 2..112 |
| an instruction that raises at issue | 1 (t0) | contract suite | contract suite |

One row is read per cycle (BUNDLE and CLIP read CB counter rows per hypervector row); the
constant is the issue cycle, the read latency (2), the FU stages and the last write. SIM and
SEARCH write one word after the three stages of `hdc_fu_sim` (and the compare stage of
`hdc_fu_search`). MEMLD and MEMSTR last one cycle per beat when the stream never stalls, plus
the start and the last write (MEMLD) or the FIFO fill (MEMSTR); they are not in the table
because their time depends on the stream.

**Checked on every configuration (P4.3).** The formulas live in one place,
`sim/cocotb/hdc_tb/cycles.py`, and two checks use them on every configuration of the matrix
(docs/verification.md section 14):

* `make -C sim cycles RTL=v2` (`sim/top/test_cycles.py`) measures the busy cycles and the
  increment of the performance counter of each compute instruction for R from 1 up to a whole
  bank (a whole bank of counter rows for BUNDLE and CLIP, R·C = a whole bank for SEARCH), PERM
  with k = 0, R − 1, R, R + 1, multiples of R and 2^32 − 1, operands in random banks and rows, and
  an instruction that raises at issue (1 cycle; a value of INSTR that is not an opcode raises
  ILLEGAL_INSTRUCTION in the register file and takes 0 cycles). Both must equal the formula.
* `make -C sim char RTL=v2` ends with `sim/scripts/check_cycles.py`: every (operation, D)
  point the characterisation measured over its random cases (random data, banks, rows,
  aliases, PERM k >= R included on v2) must take exactly the cycles of the formula — one value
  per point, so the timing does not depend on the data.

**P10 (100 MHz) changed no cycle count**: every formula above holds unchanged (section 13).

## 13. P10: the timing changes for 100 MHz

Target: the Zybo build (FCLK0 = IO PLL / 10 = 100 MHz, `make -C fpga/zybo-z7-20 all RTL=rtl
FCLK0_MHZ=100`) meets timing at SIMD 4, 8 and 16 with margin, with the same results and the
same cycles. Every change below is exact: it computes the same values in the same cycles in
every state the design can reach. Where that depends on the reachable states, the condition is
asserted in simulation (named in the last column); the lane-sum tree and the BUNDLE multiplexer
are identities (the same function for every input) and the replicated selects a synthesis
attribute, so they need none. The v2 suites (BSC algebra, Iris, cycles, contract,
characterisation, golden, bugs, registers, units) passed after each one at
SIMD 4 / CB 4 and SIMD 16 / CB 16. Slacks below are those of the first 100 MHz build of the
P5.5 RTL at SIMD 16 (`make paths`), unless said otherwise.

Exact at the pins, not in the switching: TDATA while TVALID is low, the read data registers
during a core reset, the cycle in which the units restart (t1 instead of t0), the end flags and
the replicated registers make the design switch differently from the P5.5 RTL, cycle by cycle,
with the same outputs. A power or leakage model built on the earlier RTL must be rebuilt on
this one.

| Change | Path it shortens (before) | How | Why it is exact |
|---|---|---|---|
| MEMLD beat registers (`hdc_stream_if`) | issue check → accept → 512 enables of the beat register (+0.47 ns) | the beat data and address load on `writing AND TVALID`, without the start term | a transfer starts only while none runs (`writing` = 0) |
| MEMSTR ring (`hdc_stream_if`) | issue check → accept → enables of the 3 × 513-bit output FIFO; TREADY → its multiplexers (worst path at 90.909 MHz) | the FIFO is a ring: an entry is written only at the write pointer by the row that arrives, TREADY moves a read pointer; TDATA = entry at the read pointer | same FIFO order and count; asserted: no start while a MEMSTR holds rows. TDATA while TVALID is low may show another stale entry |
| Lane sum tree (`hdc_fu_sim`) | `lanes_total` → `distance_r`: SIMD − 1 chained adders (+0.27 ns) | balanced tree, log2(SIMD) adder levels | the same sum modulo 2^32 |
| BUNDLE bit multiplexer (`hdc_fu_bundle`) | opcode → gate → bit select by an integer offset → counter adders | CB:1 multiplexer driven by the step counter | the offset was always CN·i + CN·SIMD·phase |
| Lane write mask register (`hdc_sequencer`) | `HVSIZE_WRITE` → write enable of the lane RAMs, 12–15 levels (+0.043 ns) | mask set in INIT: all lanes, or the lane of RD for SIM/SEARCH | HVSIZE is whole rows and addresses are row-aligned since P4.2.4 (`check_writes`) |
| End flags (`hdc_sequencer`) | `s_classes` → SEARCH read address (+0.040 ns, worst path), `HVSIZE_READ` → read address (worst at SIMD 4) | `rd_more`, `wr_more`, classes left, last row, last class as registers updated with the counters | `check_flags`: each flag equals its compare in every cycle |
| Latched opcode in EXEC (`hdc_sequencer`) | captured opcode → operand view multiplexer → PERM write enable (+0.060 ns) | EXEC reads `opcode_i` (a register) | the two opcodes are equal in EXEC (`check_flags`) |
| PERM pointer ahead (`hdc_sequencer`) | `HVSIZE` → k < R compare → `AXI_RD_lat` in the issue cycle, 12 levels (+0.051 ns) | `perm_ahead` registers k < R and RD + k rows every cycle | in t0 they hold the operands of t0 − 1, the same values: the rule of section 11.11 (no operand written in the cycle before INSTR) and INIT in t0 − 1 (`check_perm_ahead`: in t1 the values of t0 against the captured operands) |
| Read data registers (`hdc_spm`) | core reset → clock enable of 2 × 32·SIMD read data registers (+0.29 ns) | no reset, no enable | they load zeros while the core is in reset; nothing reads them before the next row (`check_core`: every row a unit or PERM takes was read from a bank) |
| Delayed unit restart (`hdc_core`) | accept → SIM lane sums, BUNDLE step counter, SEARCH best (+0.43 ns) | the units restart in t1 (`fu_start`) | the first row reaches a unit in t0 + 3; asserted: no row strobe in t0, t1 |
| Operand gates (`hdc_sequencer`) | state AND opcode → operand gates of 2 × 32·SIMD bits → units | the gates are the arming registers of `hdc_issue` | a unit is armed exactly in the EXEC cycles of its opcode (`check_gates`) |
| Operand-check stages (`hdc_issue`) | stage-1 registers → offset + footprint sums → compares → `chk` (10–15 levels, +0.109 ns in one build) | stage 1 also registers every operand end, offset + footprint; stage 2 only compares (the SEARCH classes keep their sum) | the same values from the same registers in the same cycles (stage-1 assertion of `hdc_issue`: every end is offset + footprint of the stage-1 operands; and a temporary comparison with the previous function, commit `8d50922`) |
| CLIP threshold operand (`hdc_core`, `hdc_issue`) | RS2 of the register file → operand view → CLIP comparators (+0.39 ns, worst accelerator path of two builds) | CLIP reads the capture register of RS2 | the unit's gate is closed in INIT, and in EXEC the view is the capture (`check_core`: armed ⇒ view = capture; contract test `test_contract_clip_n_captured` rewrites RS2 during a CLIP) |
| Distance width (`hdc_fu_sim`, generic `DIST_BITS`) | 32-bit lane sums and adder tree (13–16 levels) | lane sums and tree on `ADDR_WIDTH + 4` bits, distance zero-extended | a distance within one bank is at most `8 · 2^ADDR_WIDTH` (`check_widths`; BSC test `test_bsc_sim_whole_bank_extremes`) |
| Replicated selects (`hdc_spm`, `hdc_issue`) | one copy of a bank select (previous reader) with 128 loads across the die → read data register (8.6 ns net, +0.25 ns at SIMD 8) | `max_fanout` 32 on the previous-reader registers, 64 on the arming registers | a synthesis attribute: no logic change |

What is left of section 8: the read data path (lane RAM → bank multiplexer → read data
register, one LUT but routed across the die) is the limit of the read side; past the replicated
selects it could only be shortened with the RAM output register (`DO_REG`, read latency 2 → 3:
one more cycle per instruction, PR of section 8.3), which P10 does not do. The precomputed operand checks
(15 levels) and the AXI4-Lite paths from the PS7 keep more than 0.3 ns at 100 MHz.
