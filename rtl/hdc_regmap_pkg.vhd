-- SPDX-License-Identifier: Apache-2.0
-- Copyright (c) 2025-2026 Rocco Martino
--
-- GENERATED FILE - DO NOT EDIT. Source: rtl/regmap.yaml.
-- Written by scripts/gen_regmap.py: change the YAML and run
-- `python3 scripts/gen_regmap.py`; `--check` verifies this file.
--
-- AXI4-Lite register map of the AXI-HDC-Accelerator, hardware version 2.0.0.
-- Documentation: docs/register-map.md. Naming: REG_<REGISTER>_OFFSET (byte offset),
-- REG_<REGISTER>_INDEX (word index), REG_<REGISTER>_RESET and the masks of the access
-- types; <REGISTER>_<FIELD>_LSB/_MSB/_WIDTH (and _BIT for one-bit fields, _VALUE for
-- constants); <ENUMERATION>_<VALUE> (and _BIT for one-hot values).

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

package hdc_regmap_pkg is

  -- Map
  constant REGMAP_VERSION_MAJOR : natural := 2;
  constant REGMAP_VERSION_MINOR : natural := 0;
  constant REGMAP_VERSION_PATCH : natural := 0;
  constant REGMAP_DATA_BITS : natural := 32;
  -- Bytes of the map: the registers are the words at offsets 0 .. REGMAP_MAP_BYTES - 4.
  constant REGMAP_MAP_BYTES : natural := 128;
  constant REGMAP_NUM_WORDS : natural := 32;
  -- Address bits the slave decodes; offsets from REGMAP_MAP_BYTES up answer SLVERR.
  constant REGMAP_DECODE_BITS : natural := 12;
  -- Window of the registers added in v2 (free in v1).
  constant REGMAP_NEW_FIRST_OFFSET : natural := 16#4C#;
  constant REGMAP_NEW_LAST_OFFSET : natural := 16#78#;

  -- Enumeration opcode (8 bits)
  -- Values written to INSTR. Every opcode is a single bit; any other value raises
  -- ILLEGAL_INSTRUCTION. `uses` lists the registers the instruction reads (captured when it is
  -- accepted) and the role of each one: RS2 is an address for BIND, BUNDLE, SIM and SEARCH and a
  -- scalar for CLIP and PERM.
  constant OPCODE_WIDTH : natural := 8;
  -- Hypervector RD = RS1 XOR RS2, dimension by dimension.
  constant OPCODE_BIND : std_logic_vector(7 downto 0) := x"01";
  constant OPCODE_BIND_BIT : natural := 0;
  -- Counter block RD = counter block RS1 + hypervector RS2: every counter adds its bit, modulo
  -- 2^COUNTER_BITS; a counter that wraps sets STATUS.overflow.
  constant OPCODE_BUNDLE : std_logic_vector(7 downto 0) := x"02";
  constant OPCODE_BUNDLE_BIT : natural := 1;
  -- Hypervector RD: bit i is 1 if and only if counter i of the block RS1 is greater than
  -- floor(N/2), with N = RS2 (number of accumulated hypervectors).
  constant OPCODE_CLIP : std_logic_vector(7 downto 0) := x"04";
  constant OPCODE_CLIP_BIT : natural := 2;
  -- Hypervector RD = RS1 rotated by k = RS2 whole rows (4*SIMD bytes), k taken modulo the number of
  -- rows.
  constant OPCODE_PERM : std_logic_vector(7 downto 0) := x"08";
  constant OPCODE_PERM_BIT : natural := 3;
  -- One 32-bit word at RD = Hamming distance between the hypervectors RS1 and RS2; the rest of the
  -- row at RD is not written.
  constant OPCODE_SIM : std_logic_vector(7 downto 0) := x"10";
  constant OPCODE_SIM_BIT : natural := 4;
  -- Among HVCLASS consecutive hypervectors starting at RS2, the first one at minimum Hamming
  -- distance from RS1: its index is written as one 32-bit word at RD and in SEARCH_IDX, the
  -- distance in SEARCH_DIST.
  constant OPCODE_SEARCH : std_logic_vector(7 downto 0) := x"20";
  constant OPCODE_SEARCH_BIT : natural := 5;
  -- Writes WSIZE bytes taken from the input AXI-Stream to the scratchpad at RS1.
  constant OPCODE_MEMLD : std_logic_vector(7 downto 0) := x"40";
  constant OPCODE_MEMLD_BIT : natural := 6;
  -- Sends RSIZE bytes read from the scratchpad at RS1 on the output AXI-Stream, with TLAST on the
  -- last beat.
  constant OPCODE_MEMSTR : std_logic_vector(7 downto 0) := x"80";
  constant OPCODE_MEMSTR_BIT : natural := 7;

  -- Enumeration exc_code (16 bits)
  -- Exception codes read in EXC_CODE. The checks run when an instruction is accepted, in the order
  -- of `priority` (operands in the order RS1, RS2, RD); the first failing check gives the code.
  -- TLAST_MISMATCH is raised at the end of a MEMLD. Retired codes were defined by v1 and are never
  -- raised by v2; their values are not reused.
  constant EXC_CODE_WIDTH : natural := 16;
  -- No exception since STATUS.error was last cleared.
  constant EXC_CODE_NONE : std_logic_vector(15 downto 0) := x"0000";
  -- The value written to INSTR is not one of the eight opcodes (zero, more than one bit set, or a
  -- bit above bit 7).
  constant EXC_CODE_ILLEGAL_INSTRUCTION : std_logic_vector(15 downto 0) := x"0002";
  -- The size operand is zero, not a multiple of the row (4*SIMD bytes) or larger than a bank
  -- (2^ADDR_WIDTH bytes): HVSIZE for BIND, BUNDLE, CLIP, PERM, SIM and SEARCH, WSIZE for MEMLD,
  -- RSIZE for MEMSTR.
  constant EXC_CODE_ILLEGAL_VECTOR_SIZE : std_logic_vector(15 downto 0) := x"0100";
  -- An address operand selects a bank that does not exist (address >> ADDR_WIDTH >= SPM_NUM) or its
  -- offset in the bank is not a multiple of the row.
  constant EXC_CODE_ILLEGAL_ADDRESS : std_logic_vector(15 downto 0) := x"0101";
  -- The footprint of an operand goes beyond the end of its bank.
  constant EXC_CODE_SCRATCHPAD_OVERFLOW : std_logic_vector(15 downto 0) := x"0102";
  -- The two sources of BIND, BUNDLE, SIM or SEARCH are in the same bank (a bank has one read port).
  constant EXC_CODE_READ_SAME_SCRATCHPAD : std_logic_vector(15 downto 0) := x"0103";
  -- The footprint of RD overlaps a source in a way that is not allowed.
  constant EXC_CODE_WRITE_SAME_SCRATCHPAD : std_logic_vector(15 downto 0) := x"0104";
  -- A scalar operand is out of range: CLIP with N = RS2 >= 2^COUNTER_BITS (v1 truncated the
  -- threshold), SEARCH with HVCLASS = 0.
  constant EXC_CODE_ILLEGAL_OPERAND : std_logic_vector(15 downto 0) := x"0105";
  -- MEMLD: TLAST of the input stream did not come with the last beat declared by WSIZE.
  constant EXC_CODE_TLAST_MISMATCH : std_logic_vector(15 downto 0) := x"0106";
  -- Retired values (defined by v1, never raised by v2, not reused): LOAD_MISALIGNED 0x004,
  -- LOAD_ERROR 0x005, STORE_MISALIGNED 0x006, STORE_ERROR 0x007, ECALL 0x00B, SPM_A_OVERFLOW_RS1
  -- 0x110, SPM_A_OVERFLOW_RS2 0x111, SPM_A_OVERFLOW_RD 0x112, SPM_B_OVERFLOW_RS1 0x120,
  -- SPM_B_OVERFLOW_RS2 0x121, SPM_B_OVERFLOW_RD 0x122, SPM_C_OVERFLOW_RS1 0x130, SPM_C_OVERFLOW_RS2
  -- 0x131, SPM_C_OVERFLOW_RD 0x132, SPM_D_OVERFLOW_RS1 0x140, SPM_D_OVERFLOW_RS2 0x141,
  -- SPM_D_OVERFLOW_RD 0x142.

  -- Enumeration exc_operand (4 bits)
  -- Operand that failed the check, read in EXC_INFO.operand: the word index (offset / 4) of the
  -- register that holds it. READ_SAME_SCRATCHPAD reports RS2, WRITE_SAME_SCRATCHPAD reports RD.
  constant EXC_OPERAND_WIDTH : natural := 4;
  -- HVSIZE (offset 0x00).
  constant EXC_OPERAND_HVSIZE : std_logic_vector(3 downto 0) := x"0";
  -- RS1 (offset 0x08).
  constant EXC_OPERAND_RS1 : std_logic_vector(3 downto 0) := x"2";
  -- RS2 (offset 0x0C).
  constant EXC_OPERAND_RS2 : std_logic_vector(3 downto 0) := x"3";
  -- RD (offset 0x10).
  constant EXC_OPERAND_RD : std_logic_vector(3 downto 0) := x"4";
  -- INSTR (offset 0x14).
  constant EXC_OPERAND_INSTR : std_logic_vector(3 downto 0) := x"5";
  -- HVCLASS (offset 0x18).
  constant EXC_OPERAND_HVCLASS : std_logic_vector(3 downto 0) := x"6";
  -- RSIZE (offset 0x20).
  constant EXC_OPERAND_RSIZE : std_logic_vector(3 downto 0) := x"8";
  -- WSIZE (offset 0x24).
  constant EXC_OPERAND_WSIZE : std_logic_vector(3 downto 0) := x"9";

  -- 0x00 HVSIZE (v1)
  -- Size of one hypervector in bytes (D/8) for BIND, BUNDLE, CLIP, PERM, SIM and SEARCH. Legal
  -- values are positive multiples of the row (4*SIMD bytes) up to the bank size; a BUNDLE or CLIP
  -- counter block takes HVSIZE*COUNTER_BITS bytes.
  constant REG_HVSIZE_OFFSET : natural := 16#00#;
  constant REG_HVSIZE_INDEX : natural := 0;
  constant REG_HVSIZE_RESET : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_HVSIZE_GENERIC_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_HVSIZE_RW_MASK : std_logic_vector(31 downto 0) := x"FFFFFFFF";
  constant REG_HVSIZE_RO_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_HVSIZE_W1C_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_HVSIZE_W1P_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_HVSIZE_CMD_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_HVSIZE_SOFT_RESET_MASK : std_logic_vector(31 downto 0) := x"00000000";
  -- bytes [31:0] rw: Hypervector size in bytes.
  constant HVSIZE_BYTES_LSB : natural := 0;
  constant HVSIZE_BYTES_MSB : natural := 31;
  constant HVSIZE_BYTES_WIDTH : natural := 32;

  -- 0x08 RS1 (v1)
  -- First source operand: byte address in the scratchpad (bank = address >> ADDR_WIDTH, offset =
  -- the low ADDR_WIDTH bits). Also the scratchpad address of MEMLD and MEMSTR.
  constant REG_RS1_OFFSET : natural := 16#08#;
  constant REG_RS1_INDEX : natural := 2;
  constant REG_RS1_RESET : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_RS1_GENERIC_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_RS1_RW_MASK : std_logic_vector(31 downto 0) := x"FFFFFFFF";
  constant REG_RS1_RO_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_RS1_W1C_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_RS1_W1P_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_RS1_CMD_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_RS1_SOFT_RESET_MASK : std_logic_vector(31 downto 0) := x"00000000";
  -- address [31:0] rw: Byte address; the offset must be a multiple of the row.
  constant RS1_ADDRESS_LSB : natural := 0;
  constant RS1_ADDRESS_MSB : natural := 31;
  constant RS1_ADDRESS_WIDTH : natural := 32;

  -- 0x0C RS2 (v1)
  -- Second source operand: a byte address (BIND, BUNDLE, SIM; SEARCH: first of the HVCLASS classes)
  -- or a scalar: N, the number of accumulated hypervectors, for CLIP; k, the rotation in rows, for
  -- PERM (any value, taken modulo the number of rows).
  constant REG_RS2_OFFSET : natural := 16#0C#;
  constant REG_RS2_INDEX : natural := 3;
  constant REG_RS2_RESET : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_RS2_GENERIC_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_RS2_RW_MASK : std_logic_vector(31 downto 0) := x"FFFFFFFF";
  constant REG_RS2_RO_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_RS2_W1C_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_RS2_W1P_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_RS2_CMD_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_RS2_SOFT_RESET_MASK : std_logic_vector(31 downto 0) := x"00000000";
  -- value [31:0] rw: Byte address or scalar operand.
  constant RS2_VALUE_LSB : natural := 0;
  constant RS2_VALUE_MSB : natural := 31;
  constant RS2_VALUE_WIDTH : natural := 32;

  -- 0x10 RD (v1)
  -- Destination operand, a byte address in the scratchpad.
  constant REG_RD_OFFSET : natural := 16#10#;
  constant REG_RD_INDEX : natural := 4;
  constant REG_RD_RESET : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_RD_GENERIC_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_RD_RW_MASK : std_logic_vector(31 downto 0) := x"FFFFFFFF";
  constant REG_RD_RO_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_RD_W1C_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_RD_W1P_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_RD_CMD_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_RD_SOFT_RESET_MASK : std_logic_vector(31 downto 0) := x"00000000";
  -- address [31:0] rw: Byte address; the offset must be a multiple of the row.
  constant RD_ADDRESS_LSB : natural := 0;
  constant RD_ADDRESS_MSB : natural := 31;
  constant RD_ADDRESS_WIDTH : natural := 32;

  -- 0x14 INSTR (v1)
  -- Writing a value issues an instruction. If the core is busy the write is rejected:
  -- STATUS.rejected is set and nothing else changes (the instruction never runs, neither now nor
  -- later). Otherwise the instruction is accepted: the core captures HVSIZE, RS1, RS2, RD, HVCLASS,
  -- RSIZE and WSIZE (later writes to them do not affect it), checks the operands and either runs it
  -- (STATUS.busy until STATUS.done) or raises an exception (STATUS.error, EXC_CODE, EXC_INFO) and
  -- stays idle. Reading returns the last accepted opcode: a write that is rejected or that raises
  -- ILLEGAL_INSTRUCTION does not change it.
  constant REG_INSTR_OFFSET : natural := 16#14#;
  constant REG_INSTR_INDEX : natural := 5;
  constant REG_INSTR_RESET : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_INSTR_GENERIC_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_INSTR_RW_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_INSTR_RO_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_INSTR_W1C_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_INSTR_W1P_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_INSTR_CMD_MASK : std_logic_vector(31 downto 0) := x"FFFFFFFF";
  constant REG_INSTR_SOFT_RESET_MASK : std_logic_vector(31 downto 0) := x"FFFFFFFF";
  -- opcode [31:0] cmd: Opcode to issue; reads the last accepted opcode, always one of the eight or
  -- 0 (after reset).
  constant INSTR_OPCODE_LSB : natural := 0;
  constant INSTR_OPCODE_MSB : natural := 31;
  constant INSTR_OPCODE_WIDTH : natural := 32;

  -- 0x18 HVCLASS (v1)
  -- Number of classes of SEARCH: HVCLASS consecutive hypervectors of HVSIZE bytes starting at RS2.
  constant REG_HVCLASS_OFFSET : natural := 16#18#;
  constant REG_HVCLASS_INDEX : natural := 6;
  constant REG_HVCLASS_RESET : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_HVCLASS_GENERIC_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_HVCLASS_RW_MASK : std_logic_vector(31 downto 0) := x"FFFFFFFF";
  constant REG_HVCLASS_RO_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_HVCLASS_W1C_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_HVCLASS_W1P_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_HVCLASS_CMD_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_HVCLASS_SOFT_RESET_MASK : std_logic_vector(31 downto 0) := x"00000000";
  -- count [31:0] rw: Number of classes, at least 1.
  constant HVCLASS_COUNT_LSB : natural := 0;
  constant HVCLASS_COUNT_MSB : natural := 31;
  constant HVCLASS_COUNT_WIDTH : natural := 32;

  -- 0x20 RSIZE (v1)
  -- Number of bytes MEMSTR reads from the scratchpad and sends on the output stream. A positive
  -- multiple of the row.
  constant REG_RSIZE_OFFSET : natural := 16#20#;
  constant REG_RSIZE_INDEX : natural := 8;
  constant REG_RSIZE_RESET : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_RSIZE_GENERIC_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_RSIZE_RW_MASK : std_logic_vector(31 downto 0) := x"FFFFFFFF";
  constant REG_RSIZE_RO_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_RSIZE_W1C_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_RSIZE_W1P_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_RSIZE_CMD_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_RSIZE_SOFT_RESET_MASK : std_logic_vector(31 downto 0) := x"00000000";
  -- bytes [31:0] rw: Bytes to send.
  constant RSIZE_BYTES_LSB : natural := 0;
  constant RSIZE_BYTES_MSB : natural := 31;
  constant RSIZE_BYTES_WIDTH : natural := 32;

  -- 0x24 WSIZE (v1)
  -- Number of bytes MEMLD takes from the input stream and writes to the scratchpad. A positive
  -- multiple of the row.
  constant REG_WSIZE_OFFSET : natural := 16#24#;
  constant REG_WSIZE_INDEX : natural := 9;
  constant REG_WSIZE_RESET : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_WSIZE_GENERIC_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_WSIZE_RW_MASK : std_logic_vector(31 downto 0) := x"FFFFFFFF";
  constant REG_WSIZE_RO_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_WSIZE_W1C_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_WSIZE_W1P_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_WSIZE_CMD_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_WSIZE_SOFT_RESET_MASK : std_logic_vector(31 downto 0) := x"00000000";
  -- bytes [31:0] rw: Bytes to receive.
  constant WSIZE_BYTES_LSB : natural := 0;
  constant WSIZE_BYTES_MSB : natural := 31;
  constant WSIZE_BYTES_WIDTH : natural := 32;

  -- 0x2C SIMD (v1)
  -- Value of the SIMD generic (also in CONFIG.simd).
  constant REG_SIMD_OFFSET : natural := 16#2C#;
  constant REG_SIMD_INDEX : natural := 11;
  constant REG_SIMD_RESET : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_SIMD_GENERIC_MASK : std_logic_vector(31 downto 0) := x"FFFFFFFF";
  constant REG_SIMD_RW_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_SIMD_RO_MASK : std_logic_vector(31 downto 0) := x"FFFFFFFF";
  constant REG_SIMD_W1C_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_SIMD_W1P_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_SIMD_CMD_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_SIMD_SOFT_RESET_MASK : std_logic_vector(31 downto 0) := x"00000000";
  -- value [31:0] ro: Row width in 32-bit words.
  constant SIMD_VALUE_LSB : natural := 0;
  constant SIMD_VALUE_MSB : natural := 31;
  constant SIMD_VALUE_WIDTH : natural := 32;

  -- 0x30 SPM_NUM (v1)
  -- Value of the SPM_NUM generic (also in CONFIG.spm_num).
  constant REG_SPM_NUM_OFFSET : natural := 16#30#;
  constant REG_SPM_NUM_INDEX : natural := 12;
  constant REG_SPM_NUM_RESET : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_SPM_NUM_GENERIC_MASK : std_logic_vector(31 downto 0) := x"FFFFFFFF";
  constant REG_SPM_NUM_RW_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_SPM_NUM_RO_MASK : std_logic_vector(31 downto 0) := x"FFFFFFFF";
  constant REG_SPM_NUM_W1C_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_SPM_NUM_W1P_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_SPM_NUM_CMD_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_SPM_NUM_SOFT_RESET_MASK : std_logic_vector(31 downto 0) := x"00000000";
  -- value [31:0] ro: Number of scratchpad banks.
  constant SPM_NUM_VALUE_LSB : natural := 0;
  constant SPM_NUM_VALUE_MSB : natural := 31;
  constant SPM_NUM_VALUE_WIDTH : natural := 32;

  -- 0x34 PERF_BUNDLE (v1)
  -- Performance counter: clock cycles with STATUS.busy = 1 spent on instructions of this type
  -- (including those that end with an exception) since the last reset or CONTROL.perf_clear, modulo
  -- 2^32. Not cleared by a soft reset. Reads 0 when CONFIG.perf_counters is 0.
  constant REG_PERF_BUNDLE_OFFSET : natural := 16#34#;
  constant REG_PERF_BUNDLE_INDEX : natural := 13;
  constant REG_PERF_BUNDLE_RESET : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_PERF_BUNDLE_GENERIC_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_PERF_BUNDLE_RW_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_PERF_BUNDLE_RO_MASK : std_logic_vector(31 downto 0) := x"FFFFFFFF";
  constant REG_PERF_BUNDLE_W1C_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_PERF_BUNDLE_W1P_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_PERF_BUNDLE_CMD_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_PERF_BUNDLE_SOFT_RESET_MASK : std_logic_vector(31 downto 0) := x"00000000";
  -- cycles [31:0] ro: Busy cycles, modulo 2^32.
  constant PERF_BUNDLE_CYCLES_LSB : natural := 0;
  constant PERF_BUNDLE_CYCLES_MSB : natural := 31;
  constant PERF_BUNDLE_CYCLES_WIDTH : natural := 32;

  -- 0x38 PERF_BIND (v1)
  -- Performance counter: clock cycles with STATUS.busy = 1 spent on instructions of this type
  -- (including those that end with an exception) since the last reset or CONTROL.perf_clear, modulo
  -- 2^32. Not cleared by a soft reset. Reads 0 when CONFIG.perf_counters is 0.
  constant REG_PERF_BIND_OFFSET : natural := 16#38#;
  constant REG_PERF_BIND_INDEX : natural := 14;
  constant REG_PERF_BIND_RESET : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_PERF_BIND_GENERIC_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_PERF_BIND_RW_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_PERF_BIND_RO_MASK : std_logic_vector(31 downto 0) := x"FFFFFFFF";
  constant REG_PERF_BIND_W1C_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_PERF_BIND_W1P_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_PERF_BIND_CMD_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_PERF_BIND_SOFT_RESET_MASK : std_logic_vector(31 downto 0) := x"00000000";
  -- cycles [31:0] ro: Busy cycles, modulo 2^32.
  constant PERF_BIND_CYCLES_LSB : natural := 0;
  constant PERF_BIND_CYCLES_MSB : natural := 31;
  constant PERF_BIND_CYCLES_WIDTH : natural := 32;

  -- 0x3C PERF_SIM (v1)
  -- Performance counter: clock cycles with STATUS.busy = 1 spent on instructions of this type
  -- (including those that end with an exception) since the last reset or CONTROL.perf_clear, modulo
  -- 2^32. Not cleared by a soft reset. Reads 0 when CONFIG.perf_counters is 0.
  constant REG_PERF_SIM_OFFSET : natural := 16#3C#;
  constant REG_PERF_SIM_INDEX : natural := 15;
  constant REG_PERF_SIM_RESET : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_PERF_SIM_GENERIC_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_PERF_SIM_RW_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_PERF_SIM_RO_MASK : std_logic_vector(31 downto 0) := x"FFFFFFFF";
  constant REG_PERF_SIM_W1C_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_PERF_SIM_W1P_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_PERF_SIM_CMD_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_PERF_SIM_SOFT_RESET_MASK : std_logic_vector(31 downto 0) := x"00000000";
  -- cycles [31:0] ro: Busy cycles, modulo 2^32.
  constant PERF_SIM_CYCLES_LSB : natural := 0;
  constant PERF_SIM_CYCLES_MSB : natural := 31;
  constant PERF_SIM_CYCLES_WIDTH : natural := 32;

  -- 0x40 PERF_CLIP (v1)
  -- Performance counter: clock cycles with STATUS.busy = 1 spent on instructions of this type
  -- (including those that end with an exception) since the last reset or CONTROL.perf_clear, modulo
  -- 2^32. Not cleared by a soft reset. Reads 0 when CONFIG.perf_counters is 0.
  constant REG_PERF_CLIP_OFFSET : natural := 16#40#;
  constant REG_PERF_CLIP_INDEX : natural := 16;
  constant REG_PERF_CLIP_RESET : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_PERF_CLIP_GENERIC_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_PERF_CLIP_RW_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_PERF_CLIP_RO_MASK : std_logic_vector(31 downto 0) := x"FFFFFFFF";
  constant REG_PERF_CLIP_W1C_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_PERF_CLIP_W1P_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_PERF_CLIP_CMD_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_PERF_CLIP_SOFT_RESET_MASK : std_logic_vector(31 downto 0) := x"00000000";
  -- cycles [31:0] ro: Busy cycles, modulo 2^32.
  constant PERF_CLIP_CYCLES_LSB : natural := 0;
  constant PERF_CLIP_CYCLES_MSB : natural := 31;
  constant PERF_CLIP_CYCLES_WIDTH : natural := 32;

  -- 0x44 PERF_PERM (v1)
  -- Performance counter: clock cycles with STATUS.busy = 1 spent on instructions of this type
  -- (including those that end with an exception) since the last reset or CONTROL.perf_clear, modulo
  -- 2^32. Not cleared by a soft reset. Reads 0 when CONFIG.perf_counters is 0.
  constant REG_PERF_PERM_OFFSET : natural := 16#44#;
  constant REG_PERF_PERM_INDEX : natural := 17;
  constant REG_PERF_PERM_RESET : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_PERF_PERM_GENERIC_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_PERF_PERM_RW_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_PERF_PERM_RO_MASK : std_logic_vector(31 downto 0) := x"FFFFFFFF";
  constant REG_PERF_PERM_W1C_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_PERF_PERM_W1P_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_PERF_PERM_CMD_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_PERF_PERM_SOFT_RESET_MASK : std_logic_vector(31 downto 0) := x"00000000";
  -- cycles [31:0] ro: Busy cycles, modulo 2^32.
  constant PERF_PERM_CYCLES_LSB : natural := 0;
  constant PERF_PERM_CYCLES_MSB : natural := 31;
  constant PERF_PERM_CYCLES_WIDTH : natural := 32;

  -- 0x48 PERF_SEARCH (v1)
  -- Performance counter: clock cycles with STATUS.busy = 1 spent on instructions of this type
  -- (including those that end with an exception) since the last reset or CONTROL.perf_clear, modulo
  -- 2^32. Not cleared by a soft reset. Reads 0 when CONFIG.perf_counters is 0.
  constant REG_PERF_SEARCH_OFFSET : natural := 16#48#;
  constant REG_PERF_SEARCH_INDEX : natural := 18;
  constant REG_PERF_SEARCH_RESET : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_PERF_SEARCH_GENERIC_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_PERF_SEARCH_RW_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_PERF_SEARCH_RO_MASK : std_logic_vector(31 downto 0) := x"FFFFFFFF";
  constant REG_PERF_SEARCH_W1C_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_PERF_SEARCH_W1P_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_PERF_SEARCH_CMD_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_PERF_SEARCH_SOFT_RESET_MASK : std_logic_vector(31 downto 0) := x"00000000";
  -- cycles [31:0] ro: Busy cycles, modulo 2^32.
  constant PERF_SEARCH_CYCLES_LSB : natural := 0;
  constant PERF_SEARCH_CYCLES_MSB : natural := 31;
  constant PERF_SEARCH_CYCLES_WIDTH : natural := 32;

  -- 0x4C ID (v2)
  -- Identification: reads 0x48444341 ("HDCA"). On v1 hardware this word is a scratch register that
  -- reads 0 after reset.
  constant REG_ID_OFFSET : natural := 16#4C#;
  constant REG_ID_INDEX : natural := 19;
  constant REG_ID_RESET : std_logic_vector(31 downto 0) := x"48444341";
  constant REG_ID_GENERIC_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_ID_RW_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_ID_RO_MASK : std_logic_vector(31 downto 0) := x"FFFFFFFF";
  constant REG_ID_W1C_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_ID_W1P_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_ID_CMD_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_ID_SOFT_RESET_MASK : std_logic_vector(31 downto 0) := x"00000000";
  -- magic [31:0] ro: Magic number "HDCA".
  constant ID_MAGIC_LSB : natural := 0;
  constant ID_MAGIC_MSB : natural := 31;
  constant ID_MAGIC_WIDTH : natural := 32;
  constant ID_MAGIC_VALUE : std_logic_vector(31 downto 0) := x"48444341";

  -- 0x50 VERSION (v2)
  -- Hardware version (semantic versioning).
  constant REG_VERSION_OFFSET : natural := 16#50#;
  constant REG_VERSION_INDEX : natural := 20;
  constant REG_VERSION_RESET : std_logic_vector(31 downto 0) := x"00020000";
  constant REG_VERSION_GENERIC_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_VERSION_RW_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_VERSION_RO_MASK : std_logic_vector(31 downto 0) := x"00FFFFFF";
  constant REG_VERSION_W1C_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_VERSION_W1P_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_VERSION_CMD_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_VERSION_SOFT_RESET_MASK : std_logic_vector(31 downto 0) := x"00000000";
  -- patch [7:0] ro: Patch version.
  constant VERSION_PATCH_LSB : natural := 0;
  constant VERSION_PATCH_MSB : natural := 7;
  constant VERSION_PATCH_WIDTH : natural := 8;
  constant VERSION_PATCH_VALUE : std_logic_vector(7 downto 0) := x"00";
  -- minor [15:8] ro: Minor version.
  constant VERSION_MINOR_LSB : natural := 8;
  constant VERSION_MINOR_MSB : natural := 15;
  constant VERSION_MINOR_WIDTH : natural := 8;
  constant VERSION_MINOR_VALUE : std_logic_vector(7 downto 0) := x"00";
  -- major [23:16] ro: Major version; software rejects a major it does not know.
  constant VERSION_MAJOR_LSB : natural := 16;
  constant VERSION_MAJOR_MSB : natural := 23;
  constant VERSION_MAJOR_WIDTH : natural := 8;
  constant VERSION_MAJOR_VALUE : std_logic_vector(7 downto 0) := x"02";

  -- 0x54 CONFIG (v2)
  -- Values of the generics the accelerator was built with.
  constant REG_CONFIG_OFFSET : natural := 16#54#;
  constant REG_CONFIG_INDEX : natural := 21;
  constant REG_CONFIG_RESET : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_CONFIG_GENERIC_MASK : std_logic_vector(31 downto 0) := x"BFFFFFFF";
  constant REG_CONFIG_RW_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_CONFIG_RO_MASK : std_logic_vector(31 downto 0) := x"BFFFFFFF";
  constant REG_CONFIG_W1C_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_CONFIG_W1P_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_CONFIG_CMD_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_CONFIG_SOFT_RESET_MASK : std_logic_vector(31 downto 0) := x"00000000";
  -- simd [7:0] ro: SIMD, row width in 32-bit words (equal to the SIMD register).
  constant CONFIG_SIMD_LSB : natural := 0;
  constant CONFIG_SIMD_MSB : natural := 7;
  constant CONFIG_SIMD_WIDTH : natural := 8;
  -- spm_num [15:8] ro: SPM_NUM, number of banks (equal to the SPM_NUM register).
  constant CONFIG_SPM_NUM_LSB : natural := 8;
  constant CONFIG_SPM_NUM_MSB : natural := 15;
  constant CONFIG_SPM_NUM_WIDTH : natural := 8;
  -- counter_bits [23:16] ro: COUNTER_BITS, bits per BUNDLE/CLIP counter.
  constant CONFIG_COUNTER_BITS_LSB : natural := 16;
  constant CONFIG_COUNTER_BITS_MSB : natural := 23;
  constant CONFIG_COUNTER_BITS_WIDTH : natural := 8;
  -- addr_width [29:24] ro: ADDR_WIDTH, a bank holds 2^ADDR_WIDTH bytes.
  constant CONFIG_ADDR_WIDTH_LSB : natural := 24;
  constant CONFIG_ADDR_WIDTH_MSB : natural := 29;
  constant CONFIG_ADDR_WIDTH_WIDTH : natural := 6;
  -- perf_counters [31] ro: 1 if the PERF_* counters are implemented.
  constant CONFIG_PERF_COUNTERS_LSB : natural := 31;
  constant CONFIG_PERF_COUNTERS_MSB : natural := 31;
  constant CONFIG_PERF_COUNTERS_WIDTH : natural := 1;
  constant CONFIG_PERF_COUNTERS_BIT : natural := 31;

  -- 0x58 STATUS (v2)
  -- State of the core. busy is live; the other bits are sticky flags: set by the hardware, cleared
  -- only by writing 1 to them (writing back the value read clears exactly the flags seen), by a
  -- soft reset or by the hardware reset. Issuing an instruction does not clear them. When the
  -- hardware sets a flag in the same cycle as a write clears it, the flag stays set (for error,
  -- EXC_CODE and EXC_INFO then describe the new exception).
  constant REG_STATUS_OFFSET : natural := 16#58#;
  constant REG_STATUS_INDEX : natural := 22;
  constant REG_STATUS_RESET : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_STATUS_GENERIC_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_STATUS_RW_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_STATUS_RO_MASK : std_logic_vector(31 downto 0) := x"00000001";
  constant REG_STATUS_W1C_MASK : std_logic_vector(31 downto 0) := x"0000001E";
  constant REG_STATUS_W1P_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_STATUS_CMD_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_STATUS_SOFT_RESET_MASK : std_logic_vector(31 downto 0) := x"0000001F";
  -- busy [0] ro: 1 from the acceptance of an instruction until it ends (done or error).
  constant STATUS_BUSY_LSB : natural := 0;
  constant STATUS_BUSY_MSB : natural := 0;
  constant STATUS_BUSY_WIDTH : natural := 1;
  constant STATUS_BUSY_BIT : natural := 0;
  -- done [1] w1c: An instruction completed without exception.
  constant STATUS_DONE_LSB : natural := 1;
  constant STATUS_DONE_MSB : natural := 1;
  constant STATUS_DONE_WIDTH : natural := 1;
  constant STATUS_DONE_BIT : natural := 1;
  -- error [2] w1c: An instruction raised an exception (EXC_CODE, EXC_INFO).
  constant STATUS_ERROR_LSB : natural := 2;
  constant STATUS_ERROR_MSB : natural := 2;
  constant STATUS_ERROR_WIDTH : natural := 1;
  constant STATUS_ERROR_BIT : natural := 2;
  -- overflow [3] w1c: A BUNDLE wrapped at least one counter (the wrap modulo 2^COUNTER_BITS is the
  -- defined result).
  constant STATUS_OVERFLOW_LSB : natural := 3;
  constant STATUS_OVERFLOW_MSB : natural := 3;
  constant STATUS_OVERFLOW_WIDTH : natural := 1;
  constant STATUS_OVERFLOW_BIT : natural := 3;
  -- rejected [4] w1c: INSTR was written while busy, or while the core was held in reset (rst_ni
  -- low, the two cycles of its release, the cycle after a soft reset).
  constant STATUS_REJECTED_LSB : natural := 4;
  constant STATUS_REJECTED_MSB : natural := 4;
  constant STATUS_REJECTED_WIDTH : natural := 1;
  constant STATUS_REJECTED_BIT : natural := 4;

  -- 0x5C CONTROL (v2)
  -- Soft reset, interrupt enables and clear of the performance counters.
  constant REG_CONTROL_OFFSET : natural := 16#5C#;
  constant REG_CONTROL_INDEX : natural := 23;
  constant REG_CONTROL_RESET : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_CONTROL_GENERIC_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_CONTROL_RW_MASK : std_logic_vector(31 downto 0) := x"00000006";
  constant REG_CONTROL_RO_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_CONTROL_W1C_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_CONTROL_W1P_MASK : std_logic_vector(31 downto 0) := x"00000009";
  constant REG_CONTROL_CMD_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_CONTROL_SOFT_RESET_MASK : std_logic_vector(31 downto 0) := x"00000000";
  -- soft_reset [0] w1p: Writing 1 resets the core: it aborts the running instruction, including a
  -- MEMLD or MEMSTR in the middle of a packet, and clears the fields marked "clear" in the soft
  -- reset column.
  constant CONTROL_SOFT_RESET_LSB : natural := 0;
  constant CONTROL_SOFT_RESET_MSB : natural := 0;
  constant CONTROL_SOFT_RESET_WIDTH : natural := 1;
  constant CONTROL_SOFT_RESET_BIT : natural := 0;
  -- irq_en_done [1] rw: The interrupt output is high while STATUS.done = 1.
  constant CONTROL_IRQ_EN_DONE_LSB : natural := 1;
  constant CONTROL_IRQ_EN_DONE_MSB : natural := 1;
  constant CONTROL_IRQ_EN_DONE_WIDTH : natural := 1;
  constant CONTROL_IRQ_EN_DONE_BIT : natural := 1;
  -- irq_en_error [2] rw: The interrupt output is high while STATUS.error = 1.
  constant CONTROL_IRQ_EN_ERROR_LSB : natural := 2;
  constant CONTROL_IRQ_EN_ERROR_MSB : natural := 2;
  constant CONTROL_IRQ_EN_ERROR_WIDTH : natural := 1;
  constant CONTROL_IRQ_EN_ERROR_BIT : natural := 2;
  -- perf_clear [3] w1p: Writing 1 clears the PERF_* counters.
  constant CONTROL_PERF_CLEAR_LSB : natural := 3;
  constant CONTROL_PERF_CLEAR_MSB : natural := 3;
  constant CONTROL_PERF_CLEAR_WIDTH : natural := 1;
  constant CONTROL_PERF_CLEAR_BIT : natural := 3;

  -- 0x60 EXC_CODE (v2)
  -- Code of the first exception raised since STATUS.error was last cleared; 0 (NONE) while
  -- STATUS.error = 0. Captured when STATUS.error goes from 0 to 1, or when an exception comes in
  -- the same cycle as the write that clears STATUS.error (the flag then stays 1 and EXC_CODE and
  -- EXC_INFO describe the new exception); an exception while STATUS.error is already 1 is not
  -- recorded. Invariant: EXC_CODE != 0 if and only if STATUS.error = 1. Software reads EXC_CODE and
  -- EXC_INFO before it clears STATUS.error.
  constant REG_EXC_CODE_OFFSET : natural := 16#60#;
  constant REG_EXC_CODE_INDEX : natural := 24;
  constant REG_EXC_CODE_RESET : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_EXC_CODE_GENERIC_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_EXC_CODE_RW_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_EXC_CODE_RO_MASK : std_logic_vector(31 downto 0) := x"0000FFFF";
  constant REG_EXC_CODE_W1C_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_EXC_CODE_W1P_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_EXC_CODE_CMD_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_EXC_CODE_SOFT_RESET_MASK : std_logic_vector(31 downto 0) := x"0000FFFF";
  -- code [15:0] ro: Exception code.
  constant EXC_CODE_CODE_LSB : natural := 0;
  constant EXC_CODE_CODE_MSB : natural := 15;
  constant EXC_CODE_CODE_WIDTH : natural := 16;

  -- 0x64 SEARCH_DIST (v2)
  -- Minimum Hamming distance found by the last SEARCH that completed. Written with SEARCH_IDX when
  -- the SEARCH ends with done; unchanged by a SEARCH that raises an exception.
  constant REG_SEARCH_DIST_OFFSET : natural := 16#64#;
  constant REG_SEARCH_DIST_INDEX : natural := 25;
  constant REG_SEARCH_DIST_RESET : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_SEARCH_DIST_GENERIC_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_SEARCH_DIST_RW_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_SEARCH_DIST_RO_MASK : std_logic_vector(31 downto 0) := x"FFFFFFFF";
  constant REG_SEARCH_DIST_W1C_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_SEARCH_DIST_W1P_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_SEARCH_DIST_CMD_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_SEARCH_DIST_SOFT_RESET_MASK : std_logic_vector(31 downto 0) := x"FFFFFFFF";
  -- distance [31:0] ro: Distance in bits.
  constant SEARCH_DIST_DISTANCE_LSB : natural := 0;
  constant SEARCH_DIST_DISTANCE_MSB : natural := 31;
  constant SEARCH_DIST_DISTANCE_WIDTH : natural := 32;

  -- 0x68 SEARCH_IDX (v2)
  -- Index of the class found by the last SEARCH that completed (the same value it wrote at RD).
  constant REG_SEARCH_IDX_OFFSET : natural := 16#68#;
  constant REG_SEARCH_IDX_INDEX : natural := 26;
  constant REG_SEARCH_IDX_RESET : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_SEARCH_IDX_GENERIC_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_SEARCH_IDX_RW_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_SEARCH_IDX_RO_MASK : std_logic_vector(31 downto 0) := x"FFFFFFFF";
  constant REG_SEARCH_IDX_W1C_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_SEARCH_IDX_W1P_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_SEARCH_IDX_CMD_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_SEARCH_IDX_SOFT_RESET_MASK : std_logic_vector(31 downto 0) := x"FFFFFFFF";
  -- index [31:0] ro: Class index, 0 for the class at RS2.
  constant SEARCH_IDX_INDEX_LSB : natural := 0;
  constant SEARCH_IDX_INDEX_MSB : natural := 31;
  constant SEARCH_IDX_INDEX_WIDTH : natural := 32;

  -- 0x6C EXC_INFO (v2)
  -- Which instruction and which operand raised the exception reported in EXC_CODE; captured and
  -- cleared together with EXC_CODE, 0 while STATUS.error = 0.
  constant REG_EXC_INFO_OFFSET : natural := 16#6C#;
  constant REG_EXC_INFO_INDEX : natural := 27;
  constant REG_EXC_INFO_RESET : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_EXC_INFO_GENERIC_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_EXC_INFO_RW_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_EXC_INFO_RO_MASK : std_logic_vector(31 downto 0) := x"00000FFF";
  constant REG_EXC_INFO_W1C_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_EXC_INFO_W1P_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_EXC_INFO_CMD_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_EXC_INFO_SOFT_RESET_MASK : std_logic_vector(31 downto 0) := x"00000FFF";
  -- opcode [7:0] ro: Opcode of the instruction; 0 for ILLEGAL_INSTRUCTION (an illegal value is
  -- never shown as an opcode).
  constant EXC_INFO_OPCODE_LSB : natural := 0;
  constant EXC_INFO_OPCODE_MSB : natural := 7;
  constant EXC_INFO_OPCODE_WIDTH : natural := 8;
  -- operand [11:8] ro: Operand whose check failed, as the word index of its register.
  constant EXC_INFO_OPERAND_LSB : natural := 8;
  constant EXC_INFO_OPERAND_MSB : natural := 11;
  constant EXC_INFO_OPERAND_WIDTH : natural := 4;

  -- 0x7C TEST (v1)
  -- Scratch register for bus tests; no effect on the accelerator.
  constant REG_TEST_OFFSET : natural := 16#7C#;
  constant REG_TEST_INDEX : natural := 31;
  constant REG_TEST_RESET : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_TEST_GENERIC_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_TEST_RW_MASK : std_logic_vector(31 downto 0) := x"FFFFFFFF";
  constant REG_TEST_RO_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_TEST_W1C_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_TEST_W1P_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_TEST_CMD_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_TEST_SOFT_RESET_MASK : std_logic_vector(31 downto 0) := x"00000000";
  -- value [31:0] rw: Any value.
  constant TEST_VALUE_LSB : natural := 0;
  constant TEST_VALUE_MSB : natural := 31;
  constant TEST_VALUE_WIDTH : natural := 32;

  -- SIMD word for the given generic values (failure if a value does not fit its field).
  function pack_simd(
    simd : natural
  ) return std_logic_vector;

  -- SPM_NUM word for the given generic values (failure if a value does not fit its field).
  function pack_spm_num(
    spm_num : natural
  ) return std_logic_vector;

  -- CONFIG word for the given generic values (failure if a value does not fit its field).
  function pack_config(
    simd          : natural;
    spm_num       : natural;
    counter_bits  : natural;
    addr_width    : natural;
    perf_counters : boolean
  ) return std_logic_vector;

end package hdc_regmap_pkg;

package body hdc_regmap_pkg is

  function pack_simd(
    simd : natural
  ) return std_logic_vector is
    variable word : std_logic_vector(31 downto 0) := REG_SIMD_RESET;
  begin
    word(SIMD_VALUE_MSB downto SIMD_VALUE_LSB) :=
      std_logic_vector(to_unsigned(simd, SIMD_VALUE_WIDTH));
    return word;
  end function;

  function pack_spm_num(
    spm_num : natural
  ) return std_logic_vector is
    variable word : std_logic_vector(31 downto 0) := REG_SPM_NUM_RESET;
  begin
    word(SPM_NUM_VALUE_MSB downto SPM_NUM_VALUE_LSB) :=
      std_logic_vector(to_unsigned(spm_num, SPM_NUM_VALUE_WIDTH));
    return word;
  end function;

  function pack_config(
    simd          : natural;
    spm_num       : natural;
    counter_bits  : natural;
    addr_width    : natural;
    perf_counters : boolean
  ) return std_logic_vector is
    variable word : std_logic_vector(31 downto 0) := REG_CONFIG_RESET;
  begin
    assert simd < 2**CONFIG_SIMD_WIDTH
      report "pack_config: simd does not fit CONFIG.simd" severity failure;
    word(CONFIG_SIMD_MSB downto CONFIG_SIMD_LSB) :=
      std_logic_vector(to_unsigned(simd, CONFIG_SIMD_WIDTH));
    assert spm_num < 2**CONFIG_SPM_NUM_WIDTH
      report "pack_config: spm_num does not fit CONFIG.spm_num" severity failure;
    word(CONFIG_SPM_NUM_MSB downto CONFIG_SPM_NUM_LSB) :=
      std_logic_vector(to_unsigned(spm_num, CONFIG_SPM_NUM_WIDTH));
    assert counter_bits < 2**CONFIG_COUNTER_BITS_WIDTH
      report "pack_config: counter_bits does not fit CONFIG.counter_bits" severity failure;
    word(CONFIG_COUNTER_BITS_MSB downto CONFIG_COUNTER_BITS_LSB) :=
      std_logic_vector(to_unsigned(counter_bits, CONFIG_COUNTER_BITS_WIDTH));
    assert addr_width < 2**CONFIG_ADDR_WIDTH_WIDTH
      report "pack_config: addr_width does not fit CONFIG.addr_width" severity failure;
    word(CONFIG_ADDR_WIDTH_MSB downto CONFIG_ADDR_WIDTH_LSB) :=
      std_logic_vector(to_unsigned(addr_width, CONFIG_ADDR_WIDTH_WIDTH));
    if perf_counters then
      word(CONFIG_PERF_COUNTERS_BIT) := '1';
    end if;
    return word;
  end function;

end package body hdc_regmap_pkg;
