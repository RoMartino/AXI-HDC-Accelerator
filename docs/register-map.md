<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2025-2026 Rocco Martino -->
<!-- GENERATED FILE - DO NOT EDIT. Source: rtl/regmap.yaml. -->
# Register map

AXI4-Lite register map of the AXI-HDC-Accelerator, hardware version 2.0.0.

This page is generated from `rtl/regmap.yaml` by `scripts/gen_regmap.py`, which also writes
`rtl/hdc_regmap_pkg.vhd` (VHDL), `sw/include/hdc/regmap.hpp` (C++) and
`python/hdcref/regmap.py` (Python). Edit the YAML and run `python3 scripts/gen_regmap.py`;
`python3 scripts/gen_regmap.py --check` fails when a generated file is out of date.

## Contents

* [Summary](#summary)
* [Access types](#access-types)
* [Bus interface](#bus-interface)
* [Issuing an instruction](#issuing-an-instruction)
* [Exceptions](#exceptions)
* [Recovery and diagnostics](#recovery-and-diagnostics)
* [Interrupt](#interrupt)
* [Reset](#reset)
* [Identifying the hardware](#identifying-the-hardware)
* [Registers](#registers)
* [Enumerations](#enumerations)
* [Generics](#generics)
* [Changes from v1](#changes-from-v1)

## Summary

| Offset | Name | Access | Reset | Since | Description |
|---|---|---|---|---|---|
| `0x00` | [HVSIZE](#0x00-hvsize) | RW | `0x00000000` | v1 | Size of one hypervector in bytes (D/8) for BIND, BUNDLE, CLIP, PERM, SIM and SEARCH. |
| `0x04` | [HVTYPE](#0x04-hvtype-reserved) (reserved) | - | `0x00000000` | v1 | Reserved. |
| `0x08` | [RS1](#0x08-rs1) | RW | `0x00000000` | v1 | First source operand: byte address in the scratchpad (bank = address >> ADDR_WIDTH, offset = the low ADDR_WIDTH bits). |
| `0x0C` | [RS2](#0x0c-rs2) | RW | `0x00000000` | v1 | Second source operand: a byte address (BIND, BUNDLE, SIM; SEARCH: first of the HVCLASS classes) or a scalar: N, the number of accumulated hypervectors, for CLIP; k, the rotation in rows, for PERM (any value, taken modulo the number of rows). |
| `0x10` | [RD](#0x10-rd) | RW | `0x00000000` | v1 | Destination operand, a byte address in the scratchpad. |
| `0x14` | [INSTR](#0x14-instr) | CMD | `0x00000000` | v1 | Writing a value issues an instruction. |
| `0x18` | [HVCLASS](#0x18-hvclass) | RW | `0x00000000` | v1 | Number of classes of SEARCH: HVCLASS consecutive hypervectors of HVSIZE bytes starting at RS2. |
| `0x1C` | [HDC_REQ](#0x1c-hdc_req-reserved) (reserved) | - | `0x00000000` | v1 | Reserved. |
| `0x20` | [RSIZE](#0x20-rsize) | RW | `0x00000000` | v1 | Number of bytes MEMSTR reads from the scratchpad and sends on the output stream. |
| `0x24` | [WSIZE](#0x24-wsize) | RW | `0x00000000` | v1 | Number of bytes MEMLD takes from the input stream and writes to the scratchpad. |
| `0x28` | [INTERRUPT](#0x28-interrupt-reserved) (reserved) | - | `0x00000000` | v1 | Reserved; replaced by STATUS (write 1 to clear) and CONTROL (interrupt enables). |
| `0x2C` | [SIMD](#0x2c-simd) | RO | `SIMD` | v1 | Value of the SIMD generic (also in CONFIG.simd). |
| `0x30` | [SPM_NUM](#0x30-spm_num) | RO | `SPM_NUM` | v1 | Value of the SPM_NUM generic (also in CONFIG.spm_num). |
| `0x34` | [PERF_BUNDLE](#0x34-perf_bundle) | RO | `0x00000000` | v1 | Performance counter: clock cycles with STATUS.busy = 1 spent on instructions of this type (including those that end with an exception) since the last reset or CONTROL.perf_clear, modulo 2^32. |
| `0x38` | [PERF_BIND](#0x38-perf_bind) | RO | `0x00000000` | v1 | Performance counter: clock cycles with STATUS.busy = 1 spent on instructions of this type (including those that end with an exception) since the last reset or CONTROL.perf_clear, modulo 2^32. |
| `0x3C` | [PERF_SIM](#0x3c-perf_sim) | RO | `0x00000000` | v1 | Performance counter: clock cycles with STATUS.busy = 1 spent on instructions of this type (including those that end with an exception) since the last reset or CONTROL.perf_clear, modulo 2^32. |
| `0x40` | [PERF_CLIP](#0x40-perf_clip) | RO | `0x00000000` | v1 | Performance counter: clock cycles with STATUS.busy = 1 spent on instructions of this type (including those that end with an exception) since the last reset or CONTROL.perf_clear, modulo 2^32. |
| `0x44` | [PERF_PERM](#0x44-perf_perm) | RO | `0x00000000` | v1 | Performance counter: clock cycles with STATUS.busy = 1 spent on instructions of this type (including those that end with an exception) since the last reset or CONTROL.perf_clear, modulo 2^32. |
| `0x48` | [PERF_SEARCH](#0x48-perf_search) | RO | `0x00000000` | v1 | Performance counter: clock cycles with STATUS.busy = 1 spent on instructions of this type (including those that end with an exception) since the last reset or CONTROL.perf_clear, modulo 2^32. |
| `0x4C` | [ID](#0x4c-id) | RO | `0x48444341` | v2 | Identification: reads 0x48444341 ("HDCA"). |
| `0x50` | [VERSION](#0x50-version) | RO | `0x00020000` | v2 | Hardware version (semantic versioning). |
| `0x54` | [CONFIG](#0x54-config) | RO | `generics` | v2 | Values of the generics the accelerator was built with. |
| `0x58` | [STATUS](#0x58-status) | RO/W1C | `0x00000000` | v2 | State of the core. |
| `0x5C` | [CONTROL](#0x5c-control) | W1P/RW | `0x00000000` | v2 | Soft reset, interrupt enables and clear of the performance counters. |
| `0x60` | [EXC_CODE](#0x60-exc_code) | RO | `0x00000000` | v2 | Code of the first exception raised since STATUS.error was last cleared; 0 (NONE) while STATUS.error = 0. |
| `0x64` | [SEARCH_DIST](#0x64-search_dist) | RO | `0x00000000` | v2 | Minimum Hamming distance found by the last SEARCH that completed. |
| `0x68` | [SEARCH_IDX](#0x68-search_idx) | RO | `0x00000000` | v2 | Index of the class found by the last SEARCH that completed (the same value it wrote at RD). |
| `0x6C` | [EXC_INFO](#0x6c-exc_info) | RO | `0x00000000` | v2 | Which instruction and which operand raised the exception reported in EXC_CODE; captured and cleared together with EXC_CODE, 0 while STATUS.error = 0. |
| `0x70` | *reserved* | - | `0x00000000` | - | Reserved. |
| `0x74` | *reserved* | - | `0x00000000` | - | Reserved. |
| `0x78` | *reserved* | - | `0x00000000` | - | Reserved. |
| `0x7C` | [TEST](#0x7c-test) | RW | `0x00000000` | v1 | Scratch register for bus tests; no effect on the accelerator. |

Offsets `0x4C`-`0x78` were free in v1; every register added in v2 is there.

## Access types

| Type | Meaning |
|---|---|
| RW | read/write storage |
| RO | read only |
| W1C | sticky flag set by the hardware; writing 1 clears it, writing 0 has no effect |
| W1P | writing 1 starts an action; reads 0 |
| CMD | writing issues an instruction (see INSTR); reading returns the last accepted value |

The **Soft reset** column says what a soft reset (`CONTROL.soft_reset`) does to a field:
*clear* sets it to its reset value, *keep* leaves it unchanged, `-` means that the field is
a constant, reports a generic or always reads 0.

## Bus interface

AXI4-Lite slave, 32-bit data. The slave decodes the low 12 address bits, a 4 KiB window
(the address segment of the accelerator in the Zybo Z7-20 design starts at `0x40000000`);
the registers are the 32 words at offsets `0x00`-`0x7C`. Address bits 1..0 are ignored.

* Every read at `0x00`-`0x7C` answers OKAY; reserved words and reserved bits read 0.
* A write answers SLVERR and changes nothing when its offset is `0x80` or above, when the
  word has no writable field (reserved words and read-only registers), or when WSTRB is not
  `0b1111` (only 32-bit writes are supported).
* A read at `0x80` or above answers SLVERR with data 0.
* Writes to read-only or reserved bits of a writable register are ignored.

Outside the 4 KiB segment no slave answers: the interconnect returns DECERR.

On the Zynq PS an error response (SLVERR or DECERR) becomes an external abort: SIGBUS for
a Linux process (it is asynchronous for writes, so it may arrive a few instructions after
the store), a data abort bare metal. Through a `/dev/mem` mapping, a byte or 16-bit store
(a `uint8_t` or `uint16_t` pointer, `devmem <address> 8` or `16`) is a write with partial
WSTRB and therefore aborts; byte and 16-bit loads are answered OKAY with the bytes of the
32-bit word. The library only makes 32-bit accesses to the registers and never writes a
read-only or reserved word; the board tests make such accesses on purpose to check the
decoder. Reading the identification registers never writes, so software can probe an
unknown bitstream safely.

## Issuing an instruction

One instruction runs at a time. The driver sequence is:

1. wait until `STATUS.busy` = 0;
2. clear the flags it is going to test, by writing `0x1E` to `STATUS`;
3. write the operand registers the opcode uses (only those that changed);
4. write the opcode to `INSTR`;
5. read `STATUS` until `busy` = 0: `done` = 1 means success, `error` = 1 an exception;
   `overflow` reports a counter wrap of a BUNDLE;
6. on `error`, read `EXC_CODE` and `EXC_INFO` **before** writing 1 to `STATUS.error`:
   clearing the flag clears them (normative; a driver that clears first reads `NONE`).

Ordering guarantee: a read of `STATUS` whose address handshake comes after the write
response of `INSTR` sees either `busy` = 1 or the outcome of that instruction (`done` or
`error`), even for an instruction that lasts one cycle. The same holds for `CONTROL.soft_reset`:
the next read sees `busy` = 0 and the flags cleared.

Every accepted instruction ends with exactly one of `done` or `error`. A write to `INSTR`
while `busy` = 1, or while the core is held in reset (`rst_ni` low, the two cycles of its
release, the cycle after a soft reset), sets `rejected` and is otherwise ignored: the
instruction is not accepted; a correct driver never does it.

## Exceptions

The operand checks run when the instruction is accepted, in the order of the
`exc_code` priority list; the first failing check sets `STATUS.error`, `EXC_CODE` and
`EXC_INFO`, and the core is idle again (`busy` = 0) without any reset. The instruction does
not touch the scratchpad and is discarded: it never runs later, even when the operand
registers become legal. `EXC_CODE` and `EXC_INFO` keep the first exception until software
clears `STATUS.error`, which clears them too; an exception while `error` is already 1 is
discarded (it does not overwrite them). If an exception comes in the same cycle as the
write that clears `error`, the flag stays 1 and `EXC_CODE`/`EXC_INFO` describe the new
exception, so `EXC_CODE` != 0 if and only if `error` = 1 at every cycle. An illegal `INSTR`
value reports `EXC_INFO.opcode` = 0 and leaves the read value of `INSTR` unchanged.

## Recovery and diagnostics

* An instruction that stays busy much longer than its cycle count (the formulas will be in
  `docs/microarchitecture.md`, added with the v2 RTL) is recovered by writing 1 to
  `CONTROL.soft_reset`; the core needs no other reset. `INSTR` (read) tells which
  instruction was running and the performance counter of its type tells for how long.
* A MEMLD waits for its data: if the DMA was never started it stays busy until a soft reset.
* A soft reset in the middle of a transfer, or a MEMLD that ends with `TLAST_MISMATCH` on a
  longer packet, leaves the stream path (DMA, AXI-Stream FIFOs) in the middle of a packet:
  the next MEMLD would take the leftover beats. The driver then also resets the stream path
  (AXI-Stream FIFOs and DMA), as `docs/software.md` will describe (added with the C++
  library).
* `SEARCH_DIST` and `SEARCH_IDX` make the result of a SEARCH checkable without reading the
  scratchpad.

## Interrupt

The interrupt output is a level, high while
(`STATUS.done` and `CONTROL.irq_en_done`) or (`STATUS.error` and `CONTROL.irq_en_error`);
the enable bits sit at the same positions as the flags in `STATUS`. Clearing the flag or the
enable lowers it. In the Zybo Z7-20 design it is connected to `IRQ_F2P[2]`.

## Reset

The hardware reset sets every field to the value of its Reset column. A soft reset
(`CONTROL.soft_reset`) sets the fields marked "clear" in the Soft reset column to their
reset value and keeps the others; it also aborts the running instruction.

## Identifying the hardware

Software recognises a v2 accelerator by reading, without writing anything: `ID` =
`0x48444341`, `VERSION.major` = 2, a plausible `CONFIG` and `CONFIG.simd` equal to the
`SIMD` register. On v1 hardware (V9 bitstream) the words `0x4C`-`0x78` are scratch
registers that read 0 after reset, while `SIMD` and `SPM_NUM` read their generics.

## Registers

### 0x00 HVSIZE

Size of one hypervector in bytes (D/8) for BIND, BUNDLE, CLIP, PERM, SIM and SEARCH. Legal values are positive multiples of the row (4*SIMD bytes) up to the bank size; a BUNDLE or CLIP counter block takes HVSIZE*COUNTER_BITS bytes.

```text
  31  0
+-------+
| bytes |
+-------+
```

| Bits | Field | Access | Reset | Soft reset | Description |
|---|---|---|---|---|---|
| 31:0 | `bytes` | RW | 0x00000000 | keep | Hypervector size in bytes. |

*v1:* Same meaning; v1 accepted any multiple of 4 bytes and computed wrong results for partial rows.

### 0x04 HVTYPE (reserved)

Reserved.

Reads 0, a write answers SLVERR.

*v1:* A read/write register that no logic used: `hdl/Controllers/axi_regs.vhd` stored it and drove `AXI_HVTYPE`, which `hdl/HDC_HW_Accelerator_v1_0_S00_AXI.vhd` left unconnected. The v1 library never wrote it.

### 0x08 RS1

First source operand: byte address in the scratchpad (bank = address >> ADDR_WIDTH, offset = the low ADDR_WIDTH bits). Also the scratchpad address of MEMLD and MEMSTR.

```text
  31    0
+---------+
| address |
+---------+
```

| Bits | Field | Access | Reset | Soft reset | Description |
|---|---|---|---|---|---|
| 31:0 | `address` | RW | 0x00000000 | keep | Byte address; the offset must be a multiple of the row. |

### 0x0C RS2

Second source operand: a byte address (BIND, BUNDLE, SIM; SEARCH: first of the HVCLASS classes) or a scalar: N, the number of accumulated hypervectors, for CLIP; k, the rotation in rows, for PERM (any value, taken modulo the number of rows).

```text
  31  0
+-------+
| value |
+-------+
```

| Bits | Field | Access | Reset | Soft reset | Description |
|---|---|---|---|---|---|
| 31:0 | `value` | RW | 0x00000000 | keep | Byte address or scalar operand. |

### 0x10 RD

Destination operand, a byte address in the scratchpad.

```text
  31    0
+---------+
| address |
+---------+
```

| Bits | Field | Access | Reset | Soft reset | Description |
|---|---|---|---|---|---|
| 31:0 | `address` | RW | 0x00000000 | keep | Byte address; the offset must be a multiple of the row. |

### 0x14 INSTR

Writing a value issues an instruction. If the core is busy the write is rejected: STATUS.rejected is set and nothing else changes (the instruction never runs, neither now nor later). Otherwise the instruction is accepted: the core captures HVSIZE, RS1, RS2, RD, HVCLASS, RSIZE and WSIZE (later writes to them do not affect it), checks the operands and either runs it (STATUS.busy until STATUS.done) or raises an exception (STATUS.error, EXC_CODE, EXC_INFO) and stays idle. Reading returns the last accepted opcode: a write that is rejected or that raises ILLEGAL_INSTRUCTION does not change it.

```text
  31   0
+--------+
| opcode |
+--------+
```

| Bits | Field | Access | Reset | Soft reset | Description |
|---|---|---|---|---|---|
| 31:0 | `opcode` | CMD | 0x00000000 | clear | Opcode to issue; reads the last accepted opcode, always one of the eight or 0 (after reset). Values: [opcode](#enumeration-opcode). |

*v1:* v1 read back a one-cycle pulse (always 0), lost an instruction written while busy, read the operand registers while running, and ran an instruction that had failed a check as soon as the registers became legal.

### 0x18 HVCLASS

Number of classes of SEARCH: HVCLASS consecutive hypervectors of HVSIZE bytes starting at RS2.

```text
  31  0
+-------+
| count |
+-------+
```

| Bits | Field | Access | Reset | Soft reset | Description |
|---|---|---|---|---|---|
| 31:0 | `count` | RW | 0x00000000 | keep | Number of classes, at least 1. |

*v1:* v1 took the size of the class block in bytes (number of classes times HVSIZE); v2 takes the number of classes.

### 0x1C HDC_REQ (reserved)

Reserved.

Reads 0, a write answers SLVERR.

*v1:* A read/write register routed to the `AXI_HDC_REQ` port of `hdl/Controllers/exception_ctrl.vhd`, which never read it. The v1 library never wrote it.

### 0x20 RSIZE

Number of bytes MEMSTR reads from the scratchpad and sends on the output stream. A positive multiple of the row.

```text
  31  0
+-------+
| bytes |
+-------+
```

| Bits | Field | Access | Reset | Soft reset | Description |
|---|---|---|---|---|---|
| 31:0 | `bytes` | RW | 0x00000000 | keep | Bytes to send. |

### 0x24 WSIZE

Number of bytes MEMLD takes from the input stream and writes to the scratchpad. A positive multiple of the row.

```text
  31  0
+-------+
| bytes |
+-------+
```

| Bits | Field | Access | Reset | Soft reset | Description |
|---|---|---|---|---|---|
| 31:0 | `bytes` | RW | 0x00000000 | keep | Bytes to receive. |

### 0x28 INTERRUPT (reserved)

Reserved; replaced by STATUS (write 1 to clear) and CONTROL (interrupt enables).

Reads 0, a write answers SLVERR.

*v1:* Bit 1 cleared the done state that drove the `done_hdc_o` port (left unconnected in the V9 design); bit 0, documented as interrupt enable, had no effect. The v1 library wrote 2 then 1 after every instruction.

### 0x2C SIMD

Value of the SIMD generic (also in CONFIG.simd).

```text
  31  0
+-------+
| value |
+-------+
```

| Bits | Field | Access | Reset | Soft reset | Description |
|---|---|---|---|---|---|
| 31:0 | `value` | RO | `SIMD` | - | Row width in 32-bit words. |

### 0x30 SPM_NUM

Value of the SPM_NUM generic (also in CONFIG.spm_num).

```text
  31  0
+-------+
| value |
+-------+
```

| Bits | Field | Access | Reset | Soft reset | Description |
|---|---|---|---|---|---|
| 31:0 | `value` | RO | `SPM_NUM` | - | Number of scratchpad banks. |

### 0x34 PERF_BUNDLE

Performance counter: clock cycles with STATUS.busy = 1 spent on instructions of this type (including those that end with an exception) since the last reset or CONTROL.perf_clear, modulo 2^32. Not cleared by a soft reset. Reads 0 when CONFIG.perf_counters is 0.

```text
  31   0
+--------+
| cycles |
+--------+
```

| Bits | Field | Access | Reset | Soft reset | Description |
|---|---|---|---|---|---|
| 31:0 | `cycles` | RO | 0x00000000 | keep | Busy cycles, modulo 2^32. |

*v1:* v1 held the cycles the functional unit was enabled during the last instruction of this type.

### 0x38 PERF_BIND

Performance counter: clock cycles with STATUS.busy = 1 spent on instructions of this type (including those that end with an exception) since the last reset or CONTROL.perf_clear, modulo 2^32. Not cleared by a soft reset. Reads 0 when CONFIG.perf_counters is 0.

```text
  31   0
+--------+
| cycles |
+--------+
```

| Bits | Field | Access | Reset | Soft reset | Description |
|---|---|---|---|---|---|
| 31:0 | `cycles` | RO | 0x00000000 | keep | Busy cycles, modulo 2^32. |

*v1:* v1 held the cycles the functional unit was enabled during the last instruction of this type.

### 0x3C PERF_SIM

Performance counter: clock cycles with STATUS.busy = 1 spent on instructions of this type (including those that end with an exception) since the last reset or CONTROL.perf_clear, modulo 2^32. Not cleared by a soft reset. Reads 0 when CONFIG.perf_counters is 0.

```text
  31   0
+--------+
| cycles |
+--------+
```

| Bits | Field | Access | Reset | Soft reset | Description |
|---|---|---|---|---|---|
| 31:0 | `cycles` | RO | 0x00000000 | keep | Busy cycles, modulo 2^32. |

*v1:* v1 held the cycles the functional unit was enabled during the last instruction of this type.

### 0x40 PERF_CLIP

Performance counter: clock cycles with STATUS.busy = 1 spent on instructions of this type (including those that end with an exception) since the last reset or CONTROL.perf_clear, modulo 2^32. Not cleared by a soft reset. Reads 0 when CONFIG.perf_counters is 0.

```text
  31   0
+--------+
| cycles |
+--------+
```

| Bits | Field | Access | Reset | Soft reset | Description |
|---|---|---|---|---|---|
| 31:0 | `cycles` | RO | 0x00000000 | keep | Busy cycles, modulo 2^32. |

*v1:* v1 held the cycles the functional unit was enabled during the last instruction of this type.

### 0x44 PERF_PERM

Performance counter: clock cycles with STATUS.busy = 1 spent on instructions of this type (including those that end with an exception) since the last reset or CONTROL.perf_clear, modulo 2^32. Not cleared by a soft reset. Reads 0 when CONFIG.perf_counters is 0.

```text
  31   0
+--------+
| cycles |
+--------+
```

| Bits | Field | Access | Reset | Soft reset | Description |
|---|---|---|---|---|---|
| 31:0 | `cycles` | RO | 0x00000000 | keep | Busy cycles, modulo 2^32. |

*v1:* v1 held the cycles the functional unit was enabled during the last instruction of this type.

### 0x48 PERF_SEARCH

Performance counter: clock cycles with STATUS.busy = 1 spent on instructions of this type (including those that end with an exception) since the last reset or CONTROL.perf_clear, modulo 2^32. Not cleared by a soft reset. Reads 0 when CONFIG.perf_counters is 0.

```text
  31   0
+--------+
| cycles |
+--------+
```

| Bits | Field | Access | Reset | Soft reset | Description |
|---|---|---|---|---|---|
| 31:0 | `cycles` | RO | 0x00000000 | keep | Busy cycles, modulo 2^32. |

*v1:* Called PERF_AS in the v1 driver; v1 held the cycles the functional unit was enabled during the last SEARCH.

### 0x4C ID

Identification: reads 0x48444341 ("HDCA"). On v1 hardware this word is a scratch register that reads 0 after reset.

```text
  31  0
+-------+
| magic |
+-------+
```

| Bits | Field | Access | Reset | Soft reset | Description |
|---|---|---|---|---|---|
| 31:0 | `magic` | RO | 0x48444341 | - | Magic number "HDCA". Constant. |

### 0x50 VERSION

Hardware version (semantic versioning).

```text
  31    24   23 16   15  8   7   0
+----------+-------+-------+-------+
| reserved | major | minor | patch |
+----------+-------+-------+-------+
```

| Bits | Field | Access | Reset | Soft reset | Description |
|---|---|---|---|---|---|
| 7:0 | `patch` | RO | 0x00 | - | Patch version. Constant. |
| 15:8 | `minor` | RO | 0x00 | - | Minor version. Constant. |
| 23:16 | `major` | RO | 0x02 | - | Major version; software rejects a major it does not know. Constant. |

Other bits are reserved: they read 0 and writes to them are ignored.

### 0x54 CONFIG

Values of the generics the accelerator was built with.

```text
        31           30      29      24   23        16   15    8   7  0
+---------------+----------+------------+--------------+---------+------+
| perf_counters | reserved | addr_width | counter_bits | spm_num | simd |
+---------------+----------+------------+--------------+---------+------+
```

| Bits | Field | Access | Reset | Soft reset | Description |
|---|---|---|---|---|---|
| 7:0 | `simd` | RO | `SIMD` | - | SIMD, row width in 32-bit words (equal to the SIMD register). |
| 15:8 | `spm_num` | RO | `SPM_NUM` | - | SPM_NUM, number of banks (equal to the SPM_NUM register). |
| 23:16 | `counter_bits` | RO | `COUNTER_BITS` | - | COUNTER_BITS, bits per BUNDLE/CLIP counter. |
| 29:24 | `addr_width` | RO | `ADDR_WIDTH` | - | ADDR_WIDTH, a bank holds 2^ADDR_WIDTH bytes. |
| 31 | `perf_counters` | RO | `PERF_COUNTERS` | - | 1 if the PERF_* counters are implemented. |

Other bits are reserved: they read 0 and writes to them are ignored.

### 0x58 STATUS

State of the core. busy is live; the other bits are sticky flags: set by the hardware, cleared only by writing 1 to them (writing back the value read clears exactly the flags seen), by a soft reset or by the hardware reset. Issuing an instruction does not clear them. When the hardware sets a flag in the same cycle as a write clears it, the flag stays set (for error, EXC_CODE and EXC_INFO then describe the new exception).

```text
  31     5      4          3         2      1      0
+----------+----------+----------+-------+------+------+
| reserved | rejected | overflow | error | done | busy |
+----------+----------+----------+-------+------+------+
```

| Bits | Field | Access | Reset | Soft reset | Description |
|---|---|---|---|---|---|
| 0 | `busy` | RO | 0 | clear | 1 from the acceptance of an instruction until it ends (done or error). A MEMLD stays busy while it waits for stream data, a MEMSTR while the stream applies backpressure. |
| 1 | `done` | W1C | 0 | clear | An instruction completed without exception. |
| 2 | `error` | W1C | 0 | clear | An instruction raised an exception (EXC_CODE, EXC_INFO). The instruction had no effect (except a MEMLD ended by TLAST_MISMATCH, which wrote the beats it received) and is discarded: it never runs later. The core is idle and accepts the next instruction without a reset. Read EXC_CODE and EXC_INFO before clearing this flag: clearing it clears them too. While it is 1, a further exception is not recorded in EXC_CODE and EXC_INFO (they keep the first one). |
| 3 | `overflow` | W1C | 0 | clear | A BUNDLE wrapped at least one counter (the wrap modulo 2^COUNTER_BITS is the defined result). |
| 4 | `rejected` | W1C | 0 | clear | INSTR was written while busy, or while the core was held in reset (rst_ni low, the two cycles of its release, the cycle after a soft reset). That write was discarded and the instruction not accepted (no done or error follows); a running instruction is not affected. |

Other bits are reserved: they read 0 and writes to them are ignored.

### 0x5C CONTROL

Soft reset, interrupt enables and clear of the performance counters.

```text
  31     4       3             2              1            0
+----------+------------+--------------+-------------+------------+
| reserved | perf_clear | irq_en_error | irq_en_done | soft_reset |
+----------+------------+--------------+-------------+------------+
```

| Bits | Field | Access | Reset | Soft reset | Description |
|---|---|---|---|---|---|
| 0 | `soft_reset` | W1P | 0 | - | Writing 1 resets the core: it aborts the running instruction, including a MEMLD or MEMSTR in the middle of a packet, and clears the fields marked "clear" in the soft reset column. Operand registers, CONTROL, TEST, the performance counters and the scratchpad keep their contents. Reads 0. |
| 1 | `irq_en_done` | RW | 0 | keep | The interrupt output is high while STATUS.done = 1. |
| 2 | `irq_en_error` | RW | 0 | keep | The interrupt output is high while STATUS.error = 1. |
| 3 | `perf_clear` | W1P | 0 | - | Writing 1 clears the PERF_* counters. Reads 0. |

Other bits are reserved: they read 0 and writes to them are ignored.

### 0x60 EXC_CODE

Code of the first exception raised since STATUS.error was last cleared; 0 (NONE) while STATUS.error = 0. Captured when STATUS.error goes from 0 to 1, or when an exception comes in the same cycle as the write that clears STATUS.error (the flag then stays 1 and EXC_CODE and EXC_INFO describe the new exception); an exception while STATUS.error is already 1 is not recorded. Invariant: EXC_CODE != 0 if and only if STATUS.error = 1. Software reads EXC_CODE and EXC_INFO before it clears STATUS.error.

```text
  31    16   15 0
+----------+------+
| reserved | code |
+----------+------+
```

| Bits | Field | Access | Reset | Soft reset | Description |
|---|---|---|---|---|---|
| 15:0 | `code` | RO | 0x0000 | clear | Exception code. Values: [exc_code](#enumeration-exc_code). |

Other bits are reserved: they read 0 and writes to them are ignored.

*v1:* v1 computed a code but no register exposed it. Its checks ran in the order ILLEGAL_VECTOR_SIZE, ILLEGAL_ADDRESS, READ_SAME_SCRATCHPAD, scratchpad overflow; v2 checks SCRATCHPAD_OVERFLOW before READ_SAME_SCRATCHPAD and adds ILLEGAL_INSTRUCTION first and ILLEGAL_OPERAND after the overflow (see the exc_code priority).

### 0x64 SEARCH_DIST

Minimum Hamming distance found by the last SEARCH that completed. Written with SEARCH_IDX when the SEARCH ends with done; unchanged by a SEARCH that raises an exception.

```text
  31     0
+----------+
| distance |
+----------+
```

| Bits | Field | Access | Reset | Soft reset | Description |
|---|---|---|---|---|---|
| 31:0 | `distance` | RO | 0x00000000 | clear | Distance in bits. |

### 0x68 SEARCH_IDX

Index of the class found by the last SEARCH that completed (the same value it wrote at RD).

```text
  31  0
+-------+
| index |
+-------+
```

| Bits | Field | Access | Reset | Soft reset | Description |
|---|---|---|---|---|---|
| 31:0 | `index` | RO | 0x00000000 | clear | Class index, 0 for the class at RS2. |

### 0x6C EXC_INFO

Which instruction and which operand raised the exception reported in EXC_CODE; captured and cleared together with EXC_CODE, 0 while STATUS.error = 0.

```text
  31    12   11    8   7    0
+----------+---------+--------+
| reserved | operand | opcode |
+----------+---------+--------+
```

| Bits | Field | Access | Reset | Soft reset | Description |
|---|---|---|---|---|---|
| 7:0 | `opcode` | RO | 0x00 | clear | Opcode of the instruction; 0 for ILLEGAL_INSTRUCTION (an illegal value is never shown as an opcode). Values: [opcode](#enumeration-opcode). |
| 11:8 | `operand` | RO | 0 | clear | Operand whose check failed, as the word index of its register. Values: [exc_operand](#enumeration-exc_operand). |

Other bits are reserved: they read 0 and writes to them are ignored.

### 0x70-0x78 reserved

Unused words: read 0, a write answers SLVERR.

### 0x7C TEST

Scratch register for bus tests; no effect on the accelerator.

```text
  31  0
+-------+
| value |
+-------+
```

| Bits | Field | Access | Reset | Soft reset | Description |
|---|---|---|---|---|---|
| 31:0 | `value` | RW | 0x00000000 | keep | Any value. |

## Enumerations

### Enumeration opcode

8 bits, used by INSTR.opcode, EXC_INFO.opcode. Values written to INSTR. Every opcode is a single bit; any other value raises ILLEGAL_INSTRUCTION. `uses` lists the registers the instruction reads (captured when it is accepted) and the role of each one: RS2 is an address for BIND, BUNDLE, SIM and SEARCH and a scalar for CLIP and PERM.

| Value | Bit | Name | v1 name | Registers read (role) | Description |
|---|---|---|---|---|---|
| `0x01` | 0 | `BIND` | `HVBIND` | HVSIZE (size), RS1 (src_hv), RS2 (src_hv), RD (dst_hv) | Hypervector RD = RS1 XOR RS2, dimension by dimension. |
| `0x02` | 1 | `BUNDLE` | `HVBUNDLE` | HVSIZE (size), RS1 (src_counters), RS2 (src_hv), RD (dst_counters) | Counter block RD = counter block RS1 + hypervector RS2: every counter adds its bit, modulo 2^COUNTER_BITS; a counter that wraps sets STATUS.overflow. |
| `0x04` | 2 | `CLIP` | `HVCLIP` | HVSIZE (size), RS1 (src_counters), RS2 (scalar), RD (dst_hv) | Hypervector RD: bit i is 1 if and only if counter i of the block RS1 is greater than floor(N/2), with N = RS2 (number of accumulated hypervectors). N must be smaller than 2^COUNTER_BITS. |
| `0x08` | 3 | `PERM` | `HVPERM` | HVSIZE (size), RS1 (src_hv), RS2 (scalar), RD (dst_hv) | Hypervector RD = RS1 rotated by k = RS2 whole rows (4*SIMD bytes), k taken modulo the number of rows. |
| `0x10` | 4 | `SIM` | `HVSIM` | HVSIZE (size), RS1 (src_hv), RS2 (src_hv), RD (dst_word) | One 32-bit word at RD = Hamming distance between the hypervectors RS1 and RS2; the rest of the row at RD is not written. |
| `0x20` | 5 | `SEARCH` | `HVSEARCH` | HVSIZE (size), HVCLASS (count), RS1 (src_hv), RS2 (src_classes), RD (dst_word) | Among HVCLASS consecutive hypervectors starting at RS2, the first one at minimum Hamming distance from RS1: its index is written as one 32-bit word at RD and in SEARCH_IDX, the distance in SEARCH_DIST. |
| `0x40` | 6 | `MEMLD` | `HVMEMLD` | WSIZE (size), RS1 (dst_buffer) | Writes WSIZE bytes taken from the input AXI-Stream to the scratchpad at RS1. |
| `0x80` | 7 | `MEMSTR` | `HVMEMSTR` | RSIZE (size), RS1 (src_buffer) | Sends RSIZE bytes read from the scratchpad at RS1 on the output AXI-Stream, with TLAST on the last beat. |

### Enumeration exc_code

16 bits, used by EXC_CODE.code. Exception codes read in EXC_CODE. The checks run when an instruction is accepted, in the order of `priority` (operands in the order RS1, RS2, RD); the first failing check gives the code. TLAST_MISMATCH is raised at the end of a MEMLD. Retired codes were defined by v1 and are never raised by v2; their values are not reused.

Order of the checks: `ILLEGAL_INSTRUCTION`, `ILLEGAL_VECTOR_SIZE`, `ILLEGAL_ADDRESS`, `SCRATCHPAD_OVERFLOW`, `ILLEGAL_OPERAND`, `READ_SAME_SCRATCHPAD`, `WRITE_SAME_SCRATCHPAD`.

| Value | Name | v1 name | Status | Operands reported | Description |
|---|---|---|---|---|---|
| `0x0000` | `NONE` |  | active |  | No exception since STATUS.error was last cleared. |
| `0x0002` | `ILLEGAL_INSTRUCTION` | `ILLEGAL_INSN` | active | INSTR | The value written to INSTR is not one of the eight opcodes (zero, more than one bit set, or a bit above bit 7). EXC_INFO.opcode reads 0 and INSTR keeps its previous value, so no register ever shows an illegal value as an opcode. Defined but never raised by v1. |
| `0x0004` | `LOAD_MISALIGNED` |  | retired |  | Defined by v1 (copied from a RISC-V core), never raised by v1 or v2. |
| `0x0005` | `LOAD_ERROR` |  | retired |  | Defined by v1 (copied from a RISC-V core), never raised by v1 or v2. |
| `0x0006` | `STORE_MISALIGNED` |  | retired |  | Defined by v1 (copied from a RISC-V core), never raised by v1 or v2. |
| `0x0007` | `STORE_ERROR` |  | retired |  | Defined by v1 (copied from a RISC-V core), never raised by v1 or v2. |
| `0x000B` | `ECALL` |  | retired |  | Defined by v1 (copied from a RISC-V core), never raised by v1 or v2. |
| `0x0100` | `ILLEGAL_VECTOR_SIZE` |  | active | HVSIZE, WSIZE, RSIZE | The size operand is zero, not a multiple of the row (4*SIMD bytes) or larger than a bank (2^ADDR_WIDTH bytes): HVSIZE for BIND, BUNDLE, CLIP, PERM, SIM and SEARCH, WSIZE for MEMLD, RSIZE for MEMSTR. v1 checked only that HVSIZE was a multiple of 4. |
| `0x0101` | `ILLEGAL_ADDRESS` |  | active | RS1, RS2, RD | An address operand selects a bank that does not exist (address >> ADDR_WIDTH >= SPM_NUM) or its offset in the bank is not a multiple of the row. v1 checked only the bank. |
| `0x0102` | `SCRATCHPAD_OVERFLOW` |  | active | RS1, RS2, RD | The footprint of an operand goes beyond the end of its bank. Footprints: HVSIZE bytes for a hypervector, HVSIZE*COUNTER_BITS bytes for a counter block (BUNDLE RS1 and RD, CLIP RS1), HVCLASS*HVSIZE bytes for the classes of SEARCH (RS2), 4 bytes for the result of SIM and SEARCH, WSIZE or RSIZE bytes for MEMLD and MEMSTR (RS1). A footprint that ends exactly at the end of the bank is legal. Footprints are compared without wrap-around: HVSIZE*COUNTER_BITS and HVCLASS*HVSIZE can exceed 32 bits (up to 64), and a product that does not fit 32 bits is an overflow, never a small number. |
| `0x0103` | `READ_SAME_SCRATCHPAD` | `READ_SAME_SCARTCHPAD` | active | RS2 | The two sources of BIND, BUNDLE, SIM or SEARCH are in the same bank (a bank has one read port). |
| `0x0104` | `WRITE_SAME_SCRATCHPAD` | `WRITE_SAME_SCARTCHPAD` | active | RD | The footprint of RD overlaps a source in a way that is not allowed. Exact aliasing (same base address) is allowed only for BIND (RD = RS1 or RD = RS2), BUNDLE (RD = RS1, accumulation in place), SIM and SEARCH (RD = the base address of a source). Any other overlap, PERM in place and CLIP with RD inside the counters raise it. RD in the same bank as a source without overlap is allowed. Defined but never raised by v1. |
| `0x0105` | `ILLEGAL_OPERAND` |  | active | RS2, HVCLASS | A scalar operand is out of range: CLIP with N = RS2 >= 2^COUNTER_BITS (v1 truncated the threshold), SEARCH with HVCLASS = 0. |
| `0x0106` | `TLAST_MISMATCH` |  | active | WSIZE | MEMLD: TLAST of the input stream did not come with the last beat declared by WSIZE. MEMLD stops at the first of the two (the beats received are written) and ends with STATUS.error. With a shorter packet the instruction does not wait for more data. With a longer one the beats after WSIZE stay in the input stream, where the next MEMLD would take them: recover by resetting the stream path (AXI-Stream FIFO and DMA), not only the core. |
| `0x0110` | `SPM_A_OVERFLOW_RS1` |  | retired |  | v1 overflow code for RS1 (in v1 raised for every bank >= 1). v2 uses SCRATCHPAD_OVERFLOW. |
| `0x0111` | `SPM_A_OVERFLOW_RS2` |  | retired |  | v1 overflow code for RS2 (in v1 raised for every bank >= 1). v2 uses SCRATCHPAD_OVERFLOW. |
| `0x0112` | `SPM_A_OVERFLOW_RD` |  | retired |  | v1 overflow code for RD (in v1 raised for every bank >= 1). v2 uses SCRATCHPAD_OVERFLOW. |
| `0x0120` | `SPM_B_OVERFLOW_RS1` |  | retired |  | Defined by v1, never raised (inverted bank ladder). v2 uses SCRATCHPAD_OVERFLOW. |
| `0x0121` | `SPM_B_OVERFLOW_RS2` |  | retired |  | Defined by v1, never raised (inverted bank ladder). v2 uses SCRATCHPAD_OVERFLOW. |
| `0x0122` | `SPM_B_OVERFLOW_RD` |  | retired |  | Defined by v1, never raised (inverted bank ladder). v2 uses SCRATCHPAD_OVERFLOW. |
| `0x0130` | `SPM_C_OVERFLOW_RS1` |  | retired |  | Defined by v1, never raised (inverted bank ladder). v2 uses SCRATCHPAD_OVERFLOW. |
| `0x0131` | `SPM_C_OVERFLOW_RS2` |  | retired |  | Defined by v1, never raised (inverted bank ladder). v2 uses SCRATCHPAD_OVERFLOW. |
| `0x0132` | `SPM_C_OVERFLOW_RD` |  | retired |  | Defined by v1, never raised (inverted bank ladder). v2 uses SCRATCHPAD_OVERFLOW. |
| `0x0140` | `SPM_D_OVERFLOW_RS1` |  | retired |  | Defined by v1, never raised (inverted bank ladder). v2 uses SCRATCHPAD_OVERFLOW. |
| `0x0141` | `SPM_D_OVERFLOW_RS2` |  | retired |  | Defined by v1, never raised (inverted bank ladder). v2 uses SCRATCHPAD_OVERFLOW. |
| `0x0142` | `SPM_D_OVERFLOW_RD` |  | retired |  | Defined by v1, never raised (inverted bank ladder). v2 uses SCRATCHPAD_OVERFLOW. |

### Enumeration exc_operand

4 bits, used by EXC_INFO.operand. Operand that failed the check, read in EXC_INFO.operand: the word index (offset / 4) of the register that holds it. READ_SAME_SCRATCHPAD reports RS2, WRITE_SAME_SCRATCHPAD reports RD.

| Value | Name | Description |
|---|---|---|
| `0x00` | `HVSIZE` | HVSIZE (offset 0x00). |
| `0x02` | `RS1` | RS1 (offset 0x08). |
| `0x03` | `RS2` | RS2 (offset 0x0C). |
| `0x04` | `RD` | RD (offset 0x10). |
| `0x05` | `INSTR` | INSTR (offset 0x14). |
| `0x06` | `HVCLASS` | HVCLASS (offset 0x18). |
| `0x08` | `RSIZE` | RSIZE (offset 0x20). |
| `0x09` | `WSIZE` | WSIZE (offset 0x24). |

### Operand roles

| Role | Meaning |
|---|---|
| `size` | byte count of the operation (HVSIZE, or WSIZE/RSIZE for MEMLD/MEMSTR) |
| `count` | number of classes (HVCLASS) |
| `scalar` | integer operand, not an address (RS2: N for CLIP, k for PERM) |
| `src_hv` | address of a source hypervector; footprint HVSIZE |
| `src_counters` | address of a source counter block; footprint HVSIZE*COUNTER_BITS |
| `src_classes` | address of HVCLASS consecutive source hypervectors; footprint HVCLASS*HVSIZE |
| `src_buffer` | address of the bytes MEMSTR reads; footprint RSIZE |
| `dst_hv` | address of the destination hypervector; footprint HVSIZE |
| `dst_counters` | address of the destination counter block; footprint HVSIZE*COUNTER_BITS |
| `dst_word` | address of a 32-bit result (row aligned); footprint 4 |
| `dst_buffer` | address of the bytes MEMLD writes; footprint WSIZE |

## Generics

The read-only fields below report generics of the RTL. Max is the largest value the IP packaging accepts; the fields are wide enough to hold it. The configurations actually supported are checked by the RTL.

| Generic | Type | Max | Fields | Description |
|---|---|---|---|---|
| `SIMD` | natural | 32 | SIMD.value, CONFIG.simd | Row width of the scratchpad in 32-bit words (lanes); a row is 4*SIMD bytes. |
| `SPM_NUM` | natural | 32 | SPM_NUM.value, CONFIG.spm_num | Number of scratchpad banks. |
| `COUNTER_BITS` | natural | 32 | CONFIG.counter_bits | Bits of each BUNDLE/CLIP counter. |
| `ADDR_WIDTH` | natural | 32 | CONFIG.addr_width | Byte-address bits of a bank; a bank holds 2^ADDR_WIDTH bytes. |
| `PERF_COUNTERS` | boolean | - | CONFIG.perf_counters | The performance counters (PERF_*) are implemented. |

## Changes from v1

| Offset | Register | v1 |
|---|---|---|
| `0x00` | HVSIZE | Same meaning; v1 accepted any multiple of 4 bytes and computed wrong results for partial rows. |
| `0x04` | HVTYPE | A read/write register that no logic used: `hdl/Controllers/axi_regs.vhd` stored it and drove `AXI_HVTYPE`, which `hdl/HDC_HW_Accelerator_v1_0_S00_AXI.vhd` left unconnected. The v1 library never wrote it. |
| `0x14` | INSTR | v1 read back a one-cycle pulse (always 0), lost an instruction written while busy, read the operand registers while running, and ran an instruction that had failed a check as soon as the registers became legal. |
| `0x18` | HVCLASS | v1 took the size of the class block in bytes (number of classes times HVSIZE); v2 takes the number of classes. |
| `0x1C` | HDC_REQ | A read/write register routed to the `AXI_HDC_REQ` port of `hdl/Controllers/exception_ctrl.vhd`, which never read it. The v1 library never wrote it. |
| `0x28` | INTERRUPT | Bit 1 cleared the done state that drove the `done_hdc_o` port (left unconnected in the V9 design); bit 0, documented as interrupt enable, had no effect. The v1 library wrote 2 then 1 after every instruction. |
| `0x34` | PERF_BUNDLE | v1 held the cycles the functional unit was enabled during the last instruction of this type. |
| `0x38` | PERF_BIND | v1 held the cycles the functional unit was enabled during the last instruction of this type. |
| `0x3C` | PERF_SIM | v1 held the cycles the functional unit was enabled during the last instruction of this type. |
| `0x40` | PERF_CLIP | v1 held the cycles the functional unit was enabled during the last instruction of this type. |
| `0x44` | PERF_PERM | v1 held the cycles the functional unit was enabled during the last instruction of this type. |
| `0x48` | PERF_SEARCH | Called PERF_AS in the v1 driver; v1 held the cycles the functional unit was enabled during the last SEARCH. |
| `0x60` | EXC_CODE | v1 computed a code but no register exposed it. Its checks ran in the order ILLEGAL_VECTOR_SIZE, ILLEGAL_ADDRESS, READ_SAME_SCRATCHPAD, scratchpad overflow; v2 checks SCRATCHPAD_OVERFLOW before READ_SAME_SCRATCHPAD and adds ILLEGAL_INSTRUCTION first and ILLEGAL_OPERAND after the overflow (see the exc_code priority). |
| `0x4C`-`0x6C` | ID, VERSION, CONFIG, STATUS, CONTROL, EXC_CODE, SEARCH_DIST, SEARCH_IDX, EXC_INFO | added in v2, in words that v1 did not use |
