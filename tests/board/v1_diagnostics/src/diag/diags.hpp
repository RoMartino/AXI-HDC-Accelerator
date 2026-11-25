// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
// Registry of the V1 diagnostics. Each one is also built as its own binary
// (src/diag/main.cpp with -DDIAG_INFO=<function>).
#ifndef V1DIAG_DIAGS_HPP
#define V1DIAG_DIAGS_HPP

#include "../common/diag.hpp"

namespace v1diag {

const DiagInfo& diag_a_clock();
const DiagInfo& diag_b_pi();
const DiagInfo& diag_c_sim_rd_rs1();
const DiagInfo& diag_d_search_state();
const DiagInfo& diag_e_memld_prefill();
const DiagInfo& diag_f_memstr_backpressure();
const DiagInfo& diag_g_back_to_back();
const DiagInfo& diag_h_baseline();

// Small helpers shared by the diagnostic bodies.
std::string yesno(bool b);
Words zeros(size_t n);
Words fill_pattern(size_t n, uint32_t base);  // base ^ index, distinct words
bool words_equal(const Words& a, size_t a_off, const Words& b, size_t b_off, size_t n);

}  // namespace v1diag

#endif
