<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2025-2026 Rocco Martino -->
<!-- GENERATED FILE - DO NOT EDIT. Source: scripts/tests/data/mini_regmap.yaml. -->
# Register map

AXI4-Lite register map of the AXI-HDC-Accelerator, hardware version 1.2.3.

This page is generated from `scripts/tests/data/mini_regmap.yaml` by `scripts/gen_regmap.py`, which also writes
`rtl/hdc_regmap_pkg.vhd` (VHDL), `sw/include/hdc/regmap.hpp` (C++) and
`python/hdcref/regmap.py` (Python). Edit the YAML and run `python3 scripts/gen_regmap.py`;
`python3 scripts/gen_regmap.py --check` fails when a generated file is out of date.

## Contents

* [Summary](#summary)
* [Access types](#access-types)
* [A note](#a-note)
* [Registers](#registers)
* [Enumerations](#enumerations)
* [Generics](#generics)
* [Changes from v1](#changes-from-v1)

## Summary

| Offset | Name | Access | Reset | Since | Description |
|---|---|---|---|---|---|
| `0x00` | [SIZE](#0x00-size) | RW | `0x00000040` | v1 | Size in bytes. |
| `0x04` | [ADDR](#0x04-addr) | RW | `0x00000000` | v1 | Address. |
| `0x08` | [CMD](#0x08-cmd) | CMD | `0x00000000` | v1 | Command. |
| `0x0C` | [OLDREG](#0x0c-oldreg-reserved) (reserved) | - | `0x00000000` | v1 | Reserved. |
| `0x10` | [VERSION](#0x10-version) | RO | `0x00010203` | v2 | Version. |
| `0x14` | [STATE](#0x14-state) | RO/W1C/W1P | `0x00000000 + generics` | v2 | State and errors. |
| `0x18` | *reserved* | - | `0x00000000` | - | Reserved. |
| `0x1C` | [SCRATCH](#0x1c-scratch) | RW | `0x0000CAFE` | v1 | Scratch. |

Offsets `0x10`-`0x18` were free in v1; every register added in v2 is there.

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

## A note

First paragraph with `code`.

* a list item

## Registers

### 0x00 SIZE

Size in bytes.

```text
  31    16   15  0
+----------+-------+
| reserved | bytes |
+----------+-------+
```

| Bits | Field | Access | Reset | Soft reset | Description |
|---|---|---|---|---|---|
| 15:0 | `bytes` | RW | 0x0040 | keep | Bytes. |

Other bits are reserved: they read 0 and writes to them are ignored.

### 0x04 ADDR

Address.

```text
  31    2   1      0
+---------+----------+
| address | reserved |
+---------+----------+
```

| Bits | Field | Access | Reset | Soft reset | Description |
|---|---|---|---|---|---|
| 31:2 | `address` | RW | 0x00000000 | keep | Word address. |

Other bits are reserved: they read 0 and writes to them are ignored.

*v1:* Was wider.

### 0x08 CMD

Command.

```text
  31     4   3 0
+----------+-----+
| reserved |  op |
+----------+-----+
```

| Bits | Field | Access | Reset | Soft reset | Description |
|---|---|---|---|---|---|
| 3:0 | `op` | CMD | 0 | clear | Operation to start. Values: [op](#enumeration-op). |

Other bits are reserved: they read 0 and writes to them are ignored.

### 0x0C OLDREG (reserved)

Reserved.

Reads 0, a write answers SLVERR.

*v1:* Unused scratch register.

### 0x10 VERSION

Version.

```text
  31    24   23 16   15  8   7   0
+----------+-------+-------+-------+
| reserved | major | minor | patch |
+----------+-------+-------+-------+
```

| Bits | Field | Access | Reset | Soft reset | Description |
|---|---|---|---|---|---|
| 7:0 | `patch` | RO | 0x03 | - | Patch. Constant. |
| 15:8 | `minor` | RO | 0x02 | - | Minor. Constant. |
| 23:16 | `major` | RO | 0x01 | - | Major. Constant. |

Other bits are reserved: they read 0 and writes to them are ignored.

### 0x14 STATE

State and errors.

```text
   31    30    28   27 24   23    16   15 8   7      3   2     1      0
+------+----------+-------+----------+------+----------+----+------+------+
| fast | reserved | lanes | reserved | code | reserved | go | fail | busy |
+------+----------+-------+----------+------+----------+----+------+------+
```

| Bits | Field | Access | Reset | Soft reset | Description |
|---|---|---|---|---|---|
| 0 | `busy` | RO | 0 | clear | Busy. |
| 1 | `fail` | W1C | 0 | clear | An error happened. |
| 2 | `go` | W1P | 0 | - | Starts something. |
| 15:8 | `code` | RO | 0x00 | clear | Error code. Values: [err](#enumeration-err). |
| 27:24 | `lanes` | RO | `LANES` | - | Lanes. |
| 31 | `fast` | RO | `FAST` | - | Fast path. |

Other bits are reserved: they read 0 and writes to them are ignored.

### 0x18 reserved

Unused words: read 0, a write answers SLVERR.

### 0x1C SCRATCH

Scratch.

```text
  31  0
+-------+
| value |
+-------+
```

| Bits | Field | Access | Reset | Soft reset | Description |
|---|---|---|---|---|---|
| 31:0 | `value` | RW | 0x0000CAFE | keep | Any value. |

## Enumerations

### Enumeration op

4 bits, used by CMD.op. Operations.

| Value | Bit | Name | v1 name | Registers read (role) | Description |
|---|---|---|---|---|---|
| `0x01` | 0 | `ADD` | `OPADD` | SIZE (size), ADDR (src_hv) | Adds. Second sentence. |
| `0x04` | 2 | `COPY` |  | ADDR (dst_buffer) | Copies. |

### Enumeration err

8 bits, used by STATE.code. Error codes.

Order of the checks: `BAD_OP`, `BAD_SIZE`.

| Value | Name | Status | Operands reported | Description |
|---|---|---|---|---|
| `0x00` | `NONE` | active |  | No error. |
| `0x07` | `OLD` | retired |  | Old code. |
| `0x10` | `BAD_OP` | active | CMD | Unknown operation. |
| `0x11` | `BAD_SIZE` | active | SIZE, ADDR | Size out of range. |

### Enumeration which

3 bits. Operand index.

| Value | Name | Description |
|---|---|---|
| `0x00` | `SIZE` | SIZE. |
| `0x01` | `ADDR` | ADDR. |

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
| `LANES` | natural | 15 | STATE.lanes | Number of lanes. |
| `FAST` | boolean | - | STATE.fast | The fast path is built. |

## Changes from v1

| Offset | Register | v1 |
|---|---|---|
| `0x04` | ADDR | Was wider. |
| `0x0C` | OLDREG | Unused scratch register. |
| `0x10`-`0x14` | VERSION, STATE | added in v2, in words that v1 did not use |
