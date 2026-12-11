#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
#
# Runs on the Zybo Z7-20 under Linux, as root: sets FCLK0, the clock of the programmable logic
# and so of the accelerator, to 100 MHz (IO PLL 1000 MHz / 10 / 1). The FSBL of the release
# BOOT.BIN starts it at 50 MHz (FPGA0_CLK_CTRL = 0x00400500); the v2 bitstreams meet timing at
# 100 MHz. Run it after every boot, before using the accelerator.
#
# Zynq-7000 SLCR: LOCK 0xF8000004, UNLOCK 0xF8000008, LOCKSTA 0xF800000C,
# FPGA0_CLK_CTRL 0xF8000170. Linux leaves the SLCR unlocked and its clock driver writes it: the
# script locks it again only if it found it locked.
set -eu
DEVMEM=${DEVMEM:-$(command -v devmem || echo /sbin/devmem)}
locked=$("$DEVMEM" 0xF800000C 32)
if [ $((locked & 1)) -ne 0 ]; then "$DEVMEM" 0xF8000008 32 0xDF0D; fi
"$DEVMEM" 0xF8000170 32 0x00100A00
if [ $((locked & 1)) -ne 0 ]; then "$DEVMEM" 0xF8000004 32 0x767B; fi
echo "FCLK0 = 100 MHz (FPGA0_CLK_CTRL=$("$DEVMEM" 0xF8000170 32))"
