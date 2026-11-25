// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
#include "diags.hpp"

namespace v1diag {

std::string yesno(bool b) { return b ? "yes" : "no"; }

Words zeros(size_t n) { return Words(n, 0u); }

Words fill_pattern(size_t n, uint32_t base) {
  Words w(n);
  for (size_t i = 0; i < n; ++i) w[i] = base ^ static_cast<uint32_t>(i * 0x01000193u);
  return w;
}

bool words_equal(const Words& a, size_t a_off, const Words& b, size_t b_off, size_t n) {
  if (a_off + n > a.size() || b_off + n > b.size()) return false;
  for (size_t i = 0; i < n; ++i)
    if (a[a_off + i] != b[b_off + i]) return false;
  return true;
}

}  // namespace v1diag
