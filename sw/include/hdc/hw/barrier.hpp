// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
/// @file
/// Memory barriers used around DMA transfers (plan D10).
#ifndef HDC_HW_BARRIER_HPP
#define HDC_HW_BARRIER_HPP

namespace hdc::hw {

/// Orders earlier stores before later memory accesses: "dsb st" on ARM, a release fence elsewhere.
void barrier_store() noexcept;
/// Full barrier: "dsb sy" on ARM, a sequentially consistent fence elsewhere.
void barrier_full() noexcept;

}  // namespace hdc::hw

#endif
