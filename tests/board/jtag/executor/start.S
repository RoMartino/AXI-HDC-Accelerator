/* SPDX-License-Identifier: Apache-2.0
 * Copyright (c) 2025-2026 Rocco Martino
 *
 * Start-up of the bare-metal board executor (Zynq-7000, Cortex-A9 core 0).
 *
 * The debugger (xsdb) loads the ELF into the on-chip memory (OCM, mapped at
 * 0x00000000 after the BootROM) and sets the PC to _start for every batch.
 * Every batch starts from a known state:
 *   - SVC mode, IRQ/FIQ masked;
 *   - MMU off, data cache off (so every data access is Strongly-ordered and
 *     uncached: DMA buffers are coherent without any maintenance), alignment
 *     checking off, low vectors at 0x00000000;
 *   - instruction cache and branch prediction on (code is read-only);
 *   - L1 caches, branch predictor and TLBs invalidated.
 * Exceptions (an AXI error answered with SLVERR/DECERR raises a data abort)
 * are recorded in the mailbox by exc_record() and end the batch.
 * At the end of a batch the core parks in a WFE loop; the host sees the end in
 * the mailbox (it reads DDR through the debug port while the core runs) and
 * halts the core before the next batch. (A BKPT is not used: with no
 * breakpoint planted, hw_server does not report the halt it causes.)
 */
	.syntax unified
	.arm

	.section .vectors, "ax"
	.global _vectors
_vectors:
	b	_start			/* 0x00 reset */
	b	undef_entry		/* 0x04 undefined instruction */
	b	svc_entry		/* 0x08 supervisor call */
	b	pabt_entry		/* 0x0C prefetch abort */
	b	dabt_entry		/* 0x10 data abort */
	b	rsvd_entry		/* 0x14 reserved */
	b	irq_entry		/* 0x18 IRQ */
	b	fiq_entry		/* 0x1C FIQ */

	.text
	.global _start
_start:
	cpsid	if
	cps	#0x13			/* SVC */

	/* SCTLR: M=0 (MMU), A=0 (alignment), C=0 (D-cache), Z=0, I=0, V=0 */
	mrc	p15, 0, r0, c1, c0, 0
	bic	r0, r0, #(1 << 0)
	bic	r0, r0, #(1 << 1)
	bic	r0, r0, #(1 << 2)
	bic	r0, r0, #(1 << 11)
	bic	r0, r0, #(1 << 12)
	bic	r0, r0, #(1 << 13)
	mcr	p15, 0, r0, c1, c0, 0
	isb

	mov	r0, #0
	mcr	p15, 0, r0, c12, c0, 0	/* VBAR = 0 */
	mcr	p15, 0, r0, c7, c5, 0	/* ICIALLU */
	mcr	p15, 0, r0, c7, c5, 6	/* BPIALL */
	mcr	p15, 0, r0, c8, c7, 0	/* TLBIALL */
	dsb
	isb

	/* Invalidate the L1 data cache by set/way (32 KiB, 4 ways, 32 B lines:
	 * 256 sets). With the cache off nothing in it is used, but stale lines
	 * left by the BootROM must never be written back later. */
	mov	r1, #0			/* way */
1:	mov	r2, #0			/* set */
2:	lsl	r3, r1, #30
	orr	r3, r3, r2, lsl #5
	mcr	p15, 0, r3, c7, c6, 2	/* DCISW */
	add	r2, r2, #1
	cmp	r2, #256
	blt	2b
	add	r1, r1, #1
	cmp	r1, #4
	blt	1b
	dsb
	isb

	/* Stacks: abort and undefined modes share the exception stack. */
	cps	#0x17			/* ABT */
	ldr	sp, =_exc_stack_top
	cps	#0x1B			/* UND */
	ldr	sp, =_exc_stack_top
	cps	#0x12			/* IRQ */
	ldr	sp, =_exc_stack_top
	cps	#0x11			/* FIQ */
	ldr	sp, =_exc_stack_top
	cps	#0x13			/* SVC */
	ldr	sp, =_svc_stack_top

	/* Zero .bss */
	ldr	r0, =_bss_start
	ldr	r1, =_bss_end
	mov	r2, #0
3:	cmp	r0, r1
	strlo	r2, [r0], #4
	blo	3b

	/* I-cache and branch prediction on */
	mrc	p15, 0, r0, c1, c0, 0
	orr	r0, r0, #(1 << 12)
	orr	r0, r0, #(1 << 11)
	mcr	p15, 0, r0, c1, c0, 0
	isb

	bl	executor_main
	dsb
	.global executor_done
executor_done:
4:	wfe
	b	4b

/* Exception entries: record (type, return address, SPSR) and stop. */
	.macro	EXC_ENTRY name, type, adjust
\name:
	sub	r1, lr, #\adjust
	mov	r0, #\type
	mrs	r2, spsr
	bl	exc_record
	dsb
5:	wfe
	b	5b
	.endm

	EXC_ENTRY undef_entry, 1, 4
	EXC_ENTRY svc_entry, 2, 4
	EXC_ENTRY pabt_entry, 3, 4
	EXC_ENTRY dabt_entry, 4, 8
	EXC_ENTRY rsvd_entry, 5, 0
	EXC_ENTRY irq_entry, 6, 4
	EXC_ENTRY fiq_entry, 7, 4
