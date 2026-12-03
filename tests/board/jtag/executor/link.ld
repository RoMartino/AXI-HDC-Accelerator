/* SPDX-License-Identifier: Apache-2.0
 * Copyright (c) 2025-2026 Rocco Martino
 *
 * The executor lives in the low on-chip memory (OCM, 192 KiB at 0x00000000
 * after the BootROM). DDR is left to the mailbox, the program, the results
 * and the DMA buffers (see executor.h and hdcjtag/board.py).
 */
ENTRY(_start)

MEMORY
{
  ocm (rwx) : ORIGIN = 0x00000000, LENGTH = 0x30000
}

SECTIONS
{
  .text : {
    KEEP(*(.vectors))
    *(.text .text.*)
    *(.rodata .rodata.*)
  } > ocm

  .data : { *(.data .data.*) } > ocm

  .bss (NOLOAD) : {
    . = ALIGN(4);
    _bss_start = .;
    *(.bss .bss.* COMMON)
    . = ALIGN(4);
    _bss_end = .;
  } > ocm

  .stack (NOLOAD) : {
    . = ALIGN(16);
    . += 0x4000;
    _svc_stack_top = .;
    . += 0x1000;
    _exc_stack_top = .;
  } > ocm

  /DISCARD/ : { *(.note.gnu.build-id) *(.ARM.exidx*) *(.ARM.attributes) *(.comment) }
}
