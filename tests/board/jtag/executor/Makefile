# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
#
# Builds build/executor.elf with the bare-metal toolchain shipped with Vitis.
# XILINX_VITIS defaults to the value in scripts/board/board.env(.local) or
# the environment.

XILINX_VITIS ?= $(shell . ../../../../scripts/board/board.env 2>/dev/null; \
                  [ -f ../../../../scripts/board/board.env.local ] && . ../../../../scripts/board/board.env.local; \
                  echo $$XILINX_VITIS)
CROSS ?= $(XILINX_VITIS)/gnu/aarch32/lin/gcc-arm-none-eabi/bin/arm-none-eabi-
CC := $(CROSS)gcc
OBJDUMP := $(CROSS)objdump
SIZE := $(CROSS)size

CFLAGS := -marm -mcpu=cortex-a9 -mfloat-abi=soft -mno-unaligned-access \
          -ffreestanding -fno-builtin -nostdlib -O2 -g -Wall -Wextra -Werror \
          -std=c99
LDFLAGS := -T link.ld -nostdlib -Wl,--build-id=none -Wl,--gc-sections -Wl,-Map=build/executor.map

all: build/executor.elf

build/executor.elf: start.S executor.c executor.h link.ld Makefile
	@mkdir -p build
	$(CC) $(CFLAGS) $(LDFLAGS) -o $@ start.S executor.c -lgcc
	$(SIZE) $@

disasm: build/executor.elf
	$(OBJDUMP) -d $< | less

clean:
	rm -rf build

.PHONY: all clean disasm
