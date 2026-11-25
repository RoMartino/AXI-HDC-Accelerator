// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
// Tiny assertion helpers for the host tests (no external framework).
#ifndef V1DIAG_MINITEST_HPP
#define V1DIAG_MINITEST_HPP

#include <stdio.h>

#include <string>

namespace minitest {
extern int failures;
extern int checks;
}  // namespace minitest

#define CHECK(cond)                                                              \
  do {                                                                           \
    ++minitest::checks;                                                          \
    if (!(cond)) {                                                               \
      ++minitest::failures;                                                      \
      fprintf(stderr, "%s:%d: CHECK failed: %s\n", __FILE__, __LINE__, #cond);  \
    }                                                                            \
  } while (0)

#define CHECK_EQ(a, b)                                                                              \
  do {                                                                                              \
    ++minitest::checks;                                                                             \
    if (!((a) == (b))) {                                                                            \
      ++minitest::failures;                                                                         \
      fprintf(stderr, "%s:%d: CHECK_EQ failed: %s == %s\n", __FILE__, __LINE__, #a, #b);           \
    }                                                                                               \
  } while (0)

#define MINITEST_MAIN_END(name)                                                         \
  fprintf(stderr, "%s: %d checks, %d failures\n", name, minitest::checks, minitest::failures); \
  return minitest::failures ? 1 : 0;

#endif
