/* SPDX-License-Identifier: Apache-2.0
 * Copyright (c) 2025-2026 Rocco Martino
 *
 * Bare-metal program interpreter for board tests over JTAG (see executor.h).
 * Freestanding: no C library, no interrupts, caches as set by start.S.
 */
#include <stdint.h>

#include "executor.h"

#define GT_BASE 0xF8F00200u /* Cortex-A9 MPCore global timer */
#define GT_LO 0u
#define GT_HI 1u
#define GT_CTRL 2u

typedef volatile uint32_t* reg_t;

static inline reg_t R(uint32_t addr) { return (reg_t)(uintptr_t)addr; }

static volatile uint32_t g_pc;  /* program word index of the current op */
static uint32_t g_seq_kind[SEQ_MAX], g_seq_addr[SEQ_MAX], g_seq_val[SEQ_MAX];
static uint32_t g_seq_out[SEQ_MAX];

/* The compiler may emit calls to these for loops and struct copies. */
void* memset(void* dst, int c, unsigned n) {
  unsigned char* d = (unsigned char*)dst;
  while (n--) *d++ = (unsigned char)c;
  return dst;
}
void* memcpy(void* dst, const void* src, unsigned n) {
  unsigned char* d = (unsigned char*)dst;
  const unsigned char* s = (const unsigned char*)src;
  while (n--) *d++ = *s++;
  return dst;
}

static uint64_t gt_now(void) {
  reg_t gt = R(GT_BASE);
  uint32_t hi, lo, hi2;
  do {
    hi = gt[GT_HI];
    lo = gt[GT_LO];
    hi2 = gt[GT_HI];
  } while (hi != hi2);
  return ((uint64_t)hi << 32) | lo;
}

static uint64_t g_q16;  /* ticks per microsecond, Q16.16 */

static uint64_t us_to_ticks(uint32_t us) { return ((uint64_t)us * g_q16) >> 16; }

static void delay_ticks(uint64_t ticks) {
  uint64_t t0 = gt_now();
  while (gt_now() - t0 < ticks) {
  }
}

/* One LDM / STM of n (2, 4, 8) consecutive words: the core issues a single
 * multi-beat AXI burst to Strongly-ordered memory. */
static void ldm_burst(uint32_t addr, uint32_t n, uint32_t* v) {
  register uint32_t r0 __asm__("r0") = addr;
  if (n == 2u) {
    register uint32_t a1 __asm__("r1"), a2 __asm__("r2");
    __asm__ volatile("ldm %2, {%0, %1}" : "=r"(a1), "=r"(a2) : "r"(r0) : "memory");
    v[0] = a1; v[1] = a2;
  } else if (n == 4u) {
    register uint32_t a1 __asm__("r1"), a2 __asm__("r2"), a3 __asm__("r3"), a4 __asm__("r4");
    __asm__ volatile("ldm %4, {%0, %1, %2, %3}"
                     : "=r"(a1), "=r"(a2), "=r"(a3), "=r"(a4) : "r"(r0) : "memory");
    v[0] = a1; v[1] = a2; v[2] = a3; v[3] = a4;
  } else {
    register uint32_t a1 __asm__("r1"), a2 __asm__("r2"), a3 __asm__("r3"), a4 __asm__("r4");
    register uint32_t a5 __asm__("r5"), a6 __asm__("r6"), a7 __asm__("r7"), a8 __asm__("r8");
    __asm__ volatile("ldm %8, {%0, %1, %2, %3, %4, %5, %6, %7}"
                     : "=r"(a1), "=r"(a2), "=r"(a3), "=r"(a4), "=r"(a5), "=r"(a6), "=r"(a7),
                       "=r"(a8)
                     : "r"(r0) : "memory");
    v[0] = a1; v[1] = a2; v[2] = a3; v[3] = a4; v[4] = a5; v[5] = a6; v[6] = a7; v[7] = a8;
  }
}

static void stm_burst(uint32_t addr, uint32_t n, const uint32_t* v) {
  register uint32_t r0 __asm__("r0") = addr;
  register uint32_t a1 __asm__("r1") = v[0], a2 __asm__("r2") = v[1];
  if (n == 2u) {
    __asm__ volatile("stm %0, {%1, %2}" : : "r"(r0), "r"(a1), "r"(a2) : "memory");
  } else if (n == 4u) {
    register uint32_t a3 __asm__("r3") = v[2], a4 __asm__("r4") = v[3];
    __asm__ volatile("stm %0, {%1, %2, %3, %4}" : : "r"(r0), "r"(a1), "r"(a2), "r"(a3), "r"(a4)
                     : "memory");
  } else {
    register uint32_t a3 __asm__("r3") = v[2], a4 __asm__("r4") = v[3];
    register uint32_t a5 __asm__("r5") = v[4], a6 __asm__("r6") = v[5];
    register uint32_t a7 __asm__("r7") = v[6], a8 __asm__("r8") = v[7];
    __asm__ volatile("stm %0, {%1, %2, %3, %4, %5, %6, %7, %8}"
                     : : "r"(r0), "r"(a1), "r"(a2), "r"(a3), "r"(a4), "r"(a5), "r"(a6), "r"(a7),
                       "r"(a8)
                     : "memory");
  }
}

/* Called from the exception entries in start.S. */
void exc_record(uint32_t type, uint32_t addr, uint32_t spsr) {
  reg_t mb = R(MBOX_ADDR);
  uint32_t dfsr, dfar, ifsr;
  __asm__ volatile("mrc p15, 0, %0, c5, c0, 0" : "=r"(dfsr));
  __asm__ volatile("mrc p15, 0, %0, c6, c0, 0" : "=r"(dfar));
  __asm__ volatile("mrc p15, 0, %0, c5, c0, 1" : "=r"(ifsr));
  mb[MB_EXC_TYPE] = type;
  mb[MB_EXC_ADDR] = addr;
  mb[MB_EXC_SPSR] = spsr;
  mb[MB_EXC_DFSR] = dfsr;
  mb[MB_EXC_DFAR] = dfar;
  mb[MB_EXC_IFSR] = ifsr;
  mb[MB_FAIL_PC] = g_pc;
  mb[MB_STATUS] = ST_EXCEPTION;
  mb[MB_SEQ_OUT] = mb[MB_SEQ];
  mb[MB_MAGIC_OUT] = MAGIC_OUT;
}

static void finish(reg_t mb, uint32_t status, uint32_t pc, uint32_t nres, uint32_t ops,
                   uint32_t timeouts, uint64_t t0) {
  uint64_t t1 = gt_now();
  mb[MB_STATUS] = status;
  mb[MB_FAIL_PC] = pc;
  mb[MB_RES_WORDS] = nres;
  mb[MB_OPS_DONE] = ops;
  mb[MB_POLL_TIMEOUTS] = timeouts;
  mb[MB_T_START_LO] = (uint32_t)t0;
  mb[MB_T_START_HI] = (uint32_t)(t0 >> 32);
  mb[MB_T_END_LO] = (uint32_t)t1;
  mb[MB_T_END_HI] = (uint32_t)(t1 >> 32);
  mb[MB_SEQ_OUT] = mb[MB_SEQ];
  mb[MB_MAGIC_OUT] = MAGIC_OUT;
}

/* Number of argument words that follow the header of each op (OP_SEQ and
 * OP_WRBLK have a variable part handled in place). */
static int fixed_args(uint32_t op) {
  switch (op) {
    case OP_END: return 0;
    case OP_WR: return 2;
    case OP_RD: return 1;
    case OP_POLL: return 4;
    case OP_DELAY_US: return 1;
    case OP_TS: return 0;
    case OP_MARK: return 1;
    case OP_SEQ: return 1;
    case OP_RDBLK: return 2;
    case OP_FILL: return 4;
    case OP_COPY: return 3;
    case OP_DELAY_TICKS: return 1;
    case OP_WRBLK: return 2;
    case OP_LDM: return 1;
    case OP_STM: return 1;
    case OP_WRN: return 2;
    default: return -1;
  }
}

void executor_main(void) {
  reg_t mb = R(MBOX_ADDR);
  /* Enable the global timer (prescaler 0) if the BootROM/ps7_init did not. */
  reg_t gt = R(GT_BASE);
  if ((gt[GT_CTRL] & 1u) == 0) gt[GT_CTRL] = 1u;

  mb[MB_MAGIC_OUT] = 0;
  mb[MB_VERSION] = EXEC_VERSION;
  mb[MB_EXC_TYPE] = 0;
  g_pc = 0;
  uint64_t t0 = gt_now();
  if (mb[MB_MAGIC_IN] != MAGIC_IN || (mb[MB_PROG_ADDR] & 3u) || (mb[MB_RES_ADDR] & 3u)) {
    finish(mb, ST_BAD_MAILBOX, 0, 0, 0, 0, t0);
    return;
  }
  const reg_t prog = R(mb[MB_PROG_ADDR]);
  const uint32_t nwords = mb[MB_PROG_WORDS];
  const reg_t res = R(mb[MB_RES_ADDR]);
  const uint32_t res_max = mb[MB_RES_MAX];
  const uint32_t flags = mb[MB_FLAGS];
  g_q16 = mb[MB_TIMER_Q16];

  uint32_t pc = 0, nres = 0, ops = 0, timeouts = 0;

#define NEED_RES(n)                                              \
  do {                                                           \
    if (nres + (uint32_t)(n) > res_max) {                        \
      finish(mb, ST_RES_OVERFLOW, pc, nres, ops, timeouts, t0);  \
      return;                                                    \
    }                                                            \
  } while (0)
#define PUT(v) (res[nres++] = (v))

  while (pc < nwords) {
    g_pc = pc;
    const uint32_t hdr = prog[pc];
    const uint32_t op = hdr & 0xFFu, sub = (hdr >> 8) & 0xFFu;
    const int na = fixed_args(op);
    if (na < 0) {
      finish(mb, ST_BAD_OPCODE, pc, nres, ops, timeouts, t0);
      return;
    }
    if (pc + 1u + (uint32_t)na > nwords) {
      finish(mb, ST_BAD_PROGRAM, pc, nres, ops, timeouts, t0);
      return;
    }
    const reg_t a = prog + pc + 1;
    uint32_t next = pc + 1u + (uint32_t)na;
    switch (op) {
      case OP_END:
        finish(mb, ST_OK, pc, nres, ops + 1u, timeouts, t0);
        return;
      case OP_WR:
        *R(a[0]) = a[1];
        break;
      case OP_RD:
        NEED_RES(1);
        PUT(*R(a[0]));
        break;
      case OP_POLL: {
        NEED_RES(3);
        const reg_t p = R(a[0]);
        const uint32_t mask = a[1], value = a[2];
        const uint64_t limit = us_to_ticks(a[3]);
        const uint64_t ts = gt_now();
        uint64_t el;
        uint32_t v;
        int ok;
        for (;;) {
          v = *p;
          el = gt_now() - ts;
          ok = sub ? ((v & mask) != value) : ((v & mask) == value);
          if (ok || el > limit) break;
        }
        if (!ok) {
          /* The deadline passed after a read that did not match. If the core was stopped
           * between that read and the clock read (the debugger reads memory through the
           * core while it runs: about 1.8 ms each time), the read is stale: judge the
           * timeout on a read taken after the deadline. */
          v = *p;
          ok = sub ? ((v & mask) != value) : ((v & mask) == value);
        }
        PUT(v);
        PUT(el > 0xFFFFFFFFull ? 0xFFFFFFFFu : (uint32_t)el);
        PUT(ok ? 1u : 0u);
        if (!ok) {
          ++timeouts;
          if (flags & FLAG_ABORT_ON_TIMEOUT) {
            finish(mb, ST_POLL_TIMEOUT, pc, nres, ops, timeouts, t0);
            return;
          }
        }
        break;
      }
      case OP_DELAY_US:
        delay_ticks(us_to_ticks(a[0]));
        break;
      case OP_TS: {
        NEED_RES(2);
        uint64_t t = gt_now();
        PUT((uint32_t)t);
        PUT((uint32_t)(t >> 32));
        break;
      }
      case OP_MARK:
        NEED_RES(1);
        PUT(a[0]);
        break;
      case OP_SEQ: {
        const uint32_t n = a[0];
        if (n > SEQ_MAX || pc + 2u + 3u * n > nwords) {
          finish(mb, ST_BAD_PROGRAM, pc, nres, ops, timeouts, t0);
          return;
        }
        uint32_t nout = 0;
        for (uint32_t i = 0; i < n; ++i) {
          g_seq_kind[i] = a[1 + 3 * i];
          g_seq_addr[i] = a[2 + 3 * i];
          g_seq_val[i] = a[3 + 3 * i];
          if (g_seq_kind[i] != 0u) ++nout;
        }
        NEED_RES(nout);
        uint32_t k = 0;
        for (uint32_t i = 0; i < n; ++i) {
          const uint32_t kind = g_seq_kind[i];
          if (kind == 0u) {
            *R(g_seq_addr[i]) = g_seq_val[i];
          } else if (kind == 1u) {
            g_seq_out[k++] = *R(g_seq_addr[i]);
          } else {
            g_seq_out[k++] = R(GT_BASE)[GT_LO];
          }
        }
        for (uint32_t i = 0; i < k; ++i) PUT(g_seq_out[i]);
        next = pc + 2u + 3u * n;
        break;
      }
      case OP_RDBLK: {
        const uint32_t n = a[1];
        NEED_RES(n);
        for (uint32_t i = 0; i < n; ++i) PUT(*R(a[0] + 4u * i));
        break;
      }
      case OP_FILL: {
        const reg_t d = R(a[0]);
        const uint32_t n = a[1], v = a[2], step = a[3];
        for (uint32_t i = 0; i < n; ++i) d[i] = v + i * step;
        break;
      }
      case OP_COPY: {
        const reg_t s = R(a[0]), d = R(a[1]);
        const uint32_t n = a[2];
        for (uint32_t i = 0; i < n; ++i) d[i] = s[i];
        break;
      }
      case OP_DELAY_TICKS:
        delay_ticks(a[0]);
        break;
      case OP_WRBLK: {
        const uint32_t n = a[1];
        if (pc + 3u + n > nwords) {
          finish(mb, ST_BAD_PROGRAM, pc, nres, ops, timeouts, t0);
          return;
        }
        const reg_t d = R(a[0]);
        for (uint32_t i = 0; i < n; ++i) d[i] = a[2 + i];
        next = pc + 3u + n;
        break;
      }
      case OP_LDM: {
        uint32_t v[8];
        const uint32_t addr = a[0];
        if (sub != 2u && sub != 4u && sub != 8u) {
          finish(mb, ST_BAD_PROGRAM, pc, nres, ops, timeouts, t0);
          return;
        }
        NEED_RES(sub);
        ldm_burst(addr, sub, v);
        for (uint32_t i = 0; i < sub; ++i) PUT(v[i]);
        break;
      }
      case OP_STM: {
        uint32_t v[8];
        if ((sub != 2u && sub != 4u && sub != 8u) || pc + 2u + sub > nwords) {
          finish(mb, ST_BAD_PROGRAM, pc, nres, ops, timeouts, t0);
          return;
        }
        for (uint32_t i = 0; i < sub; ++i) v[i] = a[1 + i];
        stm_burst(a[0], sub, v);
        next = pc + 2u + sub;
        break;
      }
      case OP_WRN:
        if (sub == 1u) {
          *(volatile uint8_t*)(uintptr_t)a[0] = (uint8_t)a[1];
        } else if (sub == 2u) {
          *(volatile uint16_t*)(uintptr_t)a[0] = (uint16_t)a[1];
        } else {
          finish(mb, ST_BAD_PROGRAM, pc, nres, ops, timeouts, t0);
          return;
        }
        break;
      default:
        finish(mb, ST_BAD_OPCODE, pc, nres, ops, timeouts, t0);
        return;
    }
    ++ops;
    pc = next;
  }
  finish(mb, ST_OK, pc, nres, ops, timeouts, t0);
}
