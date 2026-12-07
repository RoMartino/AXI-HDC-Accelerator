-- SPDX-License-Identifier: Apache-2.0
-- Copyright (c) 2025-2026 Rocco Martino
--
-- GENERATED FILE - DO NOT EDIT. Source: scripts/tests/data/mini_regmap.yaml.
-- Written by scripts/gen_regmap.py: change the YAML and run
-- `python3 scripts/gen_regmap.py`; `--check` verifies this file.
--
-- AXI4-Lite register map of the AXI-HDC-Accelerator, hardware version 1.2.3.
-- Documentation: docs/register-map.md. Naming: REG_<REGISTER>_OFFSET (byte offset),
-- REG_<REGISTER>_INDEX (word index), REG_<REGISTER>_RESET and the masks of the access
-- types; <REGISTER>_<FIELD>_LSB/_MSB/_WIDTH (and _BIT for one-bit fields, _VALUE for
-- constants); <ENUMERATION>_<VALUE> (and _BIT for one-hot values).

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

package hdc_regmap_pkg is

  -- Map
  constant REGMAP_VERSION_MAJOR : natural := 1;
  constant REGMAP_VERSION_MINOR : natural := 2;
  constant REGMAP_VERSION_PATCH : natural := 3;
  constant REGMAP_DATA_BITS : natural := 32;
  -- Bytes of the map: the registers are the words at offsets 0 .. REGMAP_MAP_BYTES - 4.
  constant REGMAP_MAP_BYTES : natural := 32;
  constant REGMAP_NUM_WORDS : natural := 8;
  -- Address bits the slave decodes; offsets from REGMAP_MAP_BYTES up answer SLVERR.
  constant REGMAP_DECODE_BITS : natural := 8;
  -- Window of the registers added in v2 (free in v1).
  constant REGMAP_NEW_FIRST_OFFSET : natural := 16#10#;
  constant REGMAP_NEW_LAST_OFFSET : natural := 16#18#;

  -- Enumeration op (4 bits)
  -- Operations.
  constant OP_WIDTH : natural := 4;
  -- Adds.
  constant OP_ADD : std_logic_vector(3 downto 0) := x"1";
  constant OP_ADD_BIT : natural := 0;
  -- Copies.
  constant OP_COPY : std_logic_vector(3 downto 0) := x"4";
  constant OP_COPY_BIT : natural := 2;

  -- Enumeration err (8 bits)
  -- Error codes.
  constant ERR_WIDTH : natural := 8;
  -- No error.
  constant ERR_NONE : std_logic_vector(7 downto 0) := x"00";
  -- Unknown operation.
  constant ERR_BAD_OP : std_logic_vector(7 downto 0) := x"10";
  -- Size out of range.
  constant ERR_BAD_SIZE : std_logic_vector(7 downto 0) := x"11";
  -- Retired values (defined by v1, never raised by v2, not reused): OLD 0x007.

  -- Enumeration which (3 bits)
  -- Operand index.
  constant WHICH_WIDTH : natural := 3;
  -- SIZE.
  constant WHICH_SIZE : std_logic_vector(2 downto 0) := "000";
  -- ADDR.
  constant WHICH_ADDR : std_logic_vector(2 downto 0) := "001";

  -- 0x00 SIZE (v1)
  -- Size in bytes.
  constant REG_SIZE_OFFSET : natural := 16#00#;
  constant REG_SIZE_INDEX : natural := 0;
  constant REG_SIZE_RESET : std_logic_vector(31 downto 0) := x"00000040";
  constant REG_SIZE_GENERIC_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_SIZE_RW_MASK : std_logic_vector(31 downto 0) := x"0000FFFF";
  constant REG_SIZE_RO_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_SIZE_W1C_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_SIZE_W1P_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_SIZE_CMD_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_SIZE_SOFT_RESET_MASK : std_logic_vector(31 downto 0) := x"00000000";
  -- bytes [15:0] rw: Bytes.
  constant SIZE_BYTES_LSB : natural := 0;
  constant SIZE_BYTES_MSB : natural := 15;
  constant SIZE_BYTES_WIDTH : natural := 16;

  -- 0x04 ADDR (v1)
  -- Address.
  constant REG_ADDR_OFFSET : natural := 16#04#;
  constant REG_ADDR_INDEX : natural := 1;
  constant REG_ADDR_RESET : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_ADDR_GENERIC_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_ADDR_RW_MASK : std_logic_vector(31 downto 0) := x"FFFFFFFC";
  constant REG_ADDR_RO_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_ADDR_W1C_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_ADDR_W1P_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_ADDR_CMD_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_ADDR_SOFT_RESET_MASK : std_logic_vector(31 downto 0) := x"00000000";
  -- address [31:2] rw: Word address.
  constant ADDR_ADDRESS_LSB : natural := 2;
  constant ADDR_ADDRESS_MSB : natural := 31;
  constant ADDR_ADDRESS_WIDTH : natural := 30;

  -- 0x08 CMD (v1)
  -- Command.
  constant REG_CMD_OFFSET : natural := 16#08#;
  constant REG_CMD_INDEX : natural := 2;
  constant REG_CMD_RESET : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_CMD_GENERIC_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_CMD_RW_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_CMD_RO_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_CMD_W1C_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_CMD_W1P_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_CMD_CMD_MASK : std_logic_vector(31 downto 0) := x"0000000F";
  constant REG_CMD_SOFT_RESET_MASK : std_logic_vector(31 downto 0) := x"0000000F";
  -- op [3:0] cmd: Operation to start.
  constant CMD_OP_LSB : natural := 0;
  constant CMD_OP_MSB : natural := 3;
  constant CMD_OP_WIDTH : natural := 4;

  -- 0x10 VERSION (v2)
  -- Version.
  constant REG_VERSION_OFFSET : natural := 16#10#;
  constant REG_VERSION_INDEX : natural := 4;
  constant REG_VERSION_RESET : std_logic_vector(31 downto 0) := x"00010203";
  constant REG_VERSION_GENERIC_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_VERSION_RW_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_VERSION_RO_MASK : std_logic_vector(31 downto 0) := x"00FFFFFF";
  constant REG_VERSION_W1C_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_VERSION_W1P_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_VERSION_CMD_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_VERSION_SOFT_RESET_MASK : std_logic_vector(31 downto 0) := x"00000000";
  -- patch [7:0] ro: Patch.
  constant VERSION_PATCH_LSB : natural := 0;
  constant VERSION_PATCH_MSB : natural := 7;
  constant VERSION_PATCH_WIDTH : natural := 8;
  constant VERSION_PATCH_VALUE : std_logic_vector(7 downto 0) := x"03";
  -- minor [15:8] ro: Minor.
  constant VERSION_MINOR_LSB : natural := 8;
  constant VERSION_MINOR_MSB : natural := 15;
  constant VERSION_MINOR_WIDTH : natural := 8;
  constant VERSION_MINOR_VALUE : std_logic_vector(7 downto 0) := x"02";
  -- major [23:16] ro: Major.
  constant VERSION_MAJOR_LSB : natural := 16;
  constant VERSION_MAJOR_MSB : natural := 23;
  constant VERSION_MAJOR_WIDTH : natural := 8;
  constant VERSION_MAJOR_VALUE : std_logic_vector(7 downto 0) := x"01";

  -- 0x14 STATE (v2)
  -- State and errors.
  constant REG_STATE_OFFSET : natural := 16#14#;
  constant REG_STATE_INDEX : natural := 5;
  constant REG_STATE_RESET : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_STATE_GENERIC_MASK : std_logic_vector(31 downto 0) := x"8F000000";
  constant REG_STATE_RW_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_STATE_RO_MASK : std_logic_vector(31 downto 0) := x"8F00FF01";
  constant REG_STATE_W1C_MASK : std_logic_vector(31 downto 0) := x"00000002";
  constant REG_STATE_W1P_MASK : std_logic_vector(31 downto 0) := x"00000004";
  constant REG_STATE_CMD_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_STATE_SOFT_RESET_MASK : std_logic_vector(31 downto 0) := x"0000FF03";
  -- busy [0] ro: Busy.
  constant STATE_BUSY_LSB : natural := 0;
  constant STATE_BUSY_MSB : natural := 0;
  constant STATE_BUSY_WIDTH : natural := 1;
  constant STATE_BUSY_BIT : natural := 0;
  -- fail [1] w1c: An error happened.
  constant STATE_FAIL_LSB : natural := 1;
  constant STATE_FAIL_MSB : natural := 1;
  constant STATE_FAIL_WIDTH : natural := 1;
  constant STATE_FAIL_BIT : natural := 1;
  -- go [2] w1p: Starts something.
  constant STATE_GO_LSB : natural := 2;
  constant STATE_GO_MSB : natural := 2;
  constant STATE_GO_WIDTH : natural := 1;
  constant STATE_GO_BIT : natural := 2;
  -- code [15:8] ro: Error code.
  constant STATE_CODE_LSB : natural := 8;
  constant STATE_CODE_MSB : natural := 15;
  constant STATE_CODE_WIDTH : natural := 8;
  -- lanes [27:24] ro: Lanes.
  constant STATE_LANES_LSB : natural := 24;
  constant STATE_LANES_MSB : natural := 27;
  constant STATE_LANES_WIDTH : natural := 4;
  -- fast [31] ro: Fast path.
  constant STATE_FAST_LSB : natural := 31;
  constant STATE_FAST_MSB : natural := 31;
  constant STATE_FAST_WIDTH : natural := 1;
  constant STATE_FAST_BIT : natural := 31;

  -- 0x1C SCRATCH (v1)
  -- Scratch.
  constant REG_SCRATCH_OFFSET : natural := 16#1C#;
  constant REG_SCRATCH_INDEX : natural := 7;
  constant REG_SCRATCH_RESET : std_logic_vector(31 downto 0) := x"0000CAFE";
  constant REG_SCRATCH_GENERIC_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_SCRATCH_RW_MASK : std_logic_vector(31 downto 0) := x"FFFFFFFF";
  constant REG_SCRATCH_RO_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_SCRATCH_W1C_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_SCRATCH_W1P_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_SCRATCH_CMD_MASK : std_logic_vector(31 downto 0) := x"00000000";
  constant REG_SCRATCH_SOFT_RESET_MASK : std_logic_vector(31 downto 0) := x"00000000";
  -- value [31:0] rw: Any value.
  constant SCRATCH_VALUE_LSB : natural := 0;
  constant SCRATCH_VALUE_MSB : natural := 31;
  constant SCRATCH_VALUE_WIDTH : natural := 32;

  -- STATE word for the given generic values (failure if a value does not fit its field).
  function pack_state(
    lanes : natural;
    fast  : boolean
  ) return std_logic_vector;

end package hdc_regmap_pkg;

package body hdc_regmap_pkg is

  function pack_state(
    lanes : natural;
    fast  : boolean
  ) return std_logic_vector is
    variable word : std_logic_vector(31 downto 0) := REG_STATE_RESET;
  begin
    assert lanes < 2**STATE_LANES_WIDTH
      report "pack_state: lanes does not fit STATE.lanes" severity failure;
    word(STATE_LANES_MSB downto STATE_LANES_LSB) :=
      std_logic_vector(to_unsigned(lanes, STATE_LANES_WIDTH));
    if fast then
      word(STATE_FAST_BIT) := '1';
    end if;
    return word;
  end function;

end package body hdc_regmap_pkg;
