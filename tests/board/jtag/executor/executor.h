/* SPDX-License-Identifier: Apache-2.0
 * Copyright (c) 2025-2026 Rocco Martino
 *
 * Contract between the bare-metal executor and the host (hdcjtag/program.py).
 * Any change here must be mirrored there and EXEC_VERSION incremented.
 *
 * The host writes a program (32-bit little-endian words) and the mailbox
 * input fields into DDR, sets the PC of core 0 to _start and resumes it. The
 * executor runs the program, appends the values it reads to the result area,
 * fills the mailbox output fields and stops on a BKPT instruction.
 *
 * The executor knows nothing about the accelerator: a program is a list of
 * register writes, reads, polls with timeout and delays at physical addresses,
 * so the same binary serves the V9 bitstream and v2.
 */
#ifndef HDC_EXECUTOR_H
#define HDC_EXECUTOR_H

#define EXEC_VERSION 4u

#define MBOX_ADDR 0x00100000u /* mailbox, 256 bytes, in DDR */

/* mailbox words: inputs (host) */
#define MB_MAGIC_IN 0        /* MAGIC_IN */
#define MB_SEQ 1             /* batch number, echoed */
#define MB_PROG_ADDR 2       /* program start (word aligned) */
#define MB_PROG_WORDS 3      /* program length in words */
#define MB_RES_ADDR 4        /* result area start */
#define MB_RES_MAX 5         /* result area size in words */
#define MB_FLAGS 6           /* FLAG_* */
#define MB_TIMER_Q16 7       /* global-timer ticks per microsecond, Q16.16 */
/* mailbox words: outputs (executor) */
#define MB_MAGIC_OUT 8       /* MAGIC_OUT once the batch has ended */
#define MB_SEQ_OUT 9         /* copy of MB_SEQ */
#define MB_STATUS 10         /* ST_* */
#define MB_FAIL_PC 11        /* program word index of the op that failed */
#define MB_RES_WORDS 12      /* result words written */
#define MB_POLL_TIMEOUTS 13  /* number of polls that timed out */
#define MB_EXC_TYPE 14       /* exception: 1 undef 2 svc 3 pabt 4 dabt 5 rsvd 6 irq 7 fiq */
#define MB_EXC_ADDR 15       /* exception: address of the faulting instruction */
#define MB_EXC_SPSR 16
#define MB_EXC_DFSR 17
#define MB_EXC_DFAR 18
#define MB_EXC_IFSR 19
#define MB_T_START_LO 20     /* global timer at program start */
#define MB_T_START_HI 21
#define MB_T_END_LO 22       /* global timer at program end */
#define MB_T_END_HI 23
#define MB_VERSION 24        /* EXEC_VERSION */
#define MB_OPS_DONE 25       /* number of ops executed */
#define MB_WORDS 32

#define MAGIC_IN 0x48444358u  /* "HDCX" */
#define MAGIC_OUT 0x58444F4Bu /* "XDOK" */

#define FLAG_ABORT_ON_TIMEOUT 1u /* a POLL timeout ends the program */

#define ST_OK 0u
#define ST_POLL_TIMEOUT 1u  /* with FLAG_ABORT_ON_TIMEOUT */
#define ST_BAD_OPCODE 2u
#define ST_RES_OVERFLOW 3u
#define ST_EXCEPTION 4u     /* see MB_EXC_* */
#define ST_BAD_MAILBOX 5u
#define ST_BAD_PROGRAM 6u   /* an op runs past the end of the program */

/* Opcodes: header word = opcode | (sub << 8). Arguments follow. Results are
 * appended to the result area in program order. */
#define OP_END 0x00u      /* stop */
#define OP_WR 0x01u       /* addr val */
#define OP_RD 0x02u       /* addr                     -> val */
#define OP_POLL 0x03u     /* addr mask value timeout_us -> last_val ticks ok
                           * sub 0: until (rd & mask) == value
                           * sub 1: until (rd & mask) != value
                           * a timeout is judged on one more read after the deadline */
#define OP_DELAY_US 0x04u /* us */
#define OP_TS 0x05u       /*                          -> lo hi */
#define OP_MARK 0x06u     /* id                       -> id */
#define OP_SEQ 0x07u      /* n, then n x (kind addr val), executed back to back
                           * from on-chip memory; kind 0 write, 1 read (-> val),
                           * 2 timestamp (-> lo). Results after the sequence. */
#define OP_RDBLK 0x08u    /* addr n                   -> n vals (addr += 4) */
#define OP_FILL 0x09u     /* dst n value step: dst[i] = value + i * step */
#define OP_COPY 0x0Au     /* src dst n (words) */
#define OP_DELAY_TICKS 0x0Bu /* ticks */
#define OP_WRBLK 0x0Cu    /* addr n, then n vals (addr += 4) */
#define OP_LDM 0x0Du      /* addr; sub = 2, 4 or 8: one LDM of sub words -> sub vals
                           * (a multi-beat read burst on the AXI port) */
#define OP_STM 0x0Eu      /* addr; sub = 2, 4 or 8, then sub vals: one STM */
#define OP_WRN 0x0Fu      /* addr val; sub = 1 (STRB) or 2 (STRH): a store narrower than a
                           * word (WSTRB not 0b1111 on the AXI port) of the low bits of val */

#define SEQ_MAX 256u

#endif
