// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
// One binary per diagnostic: the Makefile defines DIAG_INFO to the registry
// function of the diagnostic (e.g. -DDIAG_INFO=diag_b_pi).
#include "diags.hpp"

#ifndef DIAG_INFO
#error "DIAG_INFO must be defined (see Makefile)"
#endif

int main(int argc, char** argv) { return v1diag::diag_main(v1diag::DIAG_INFO(), argc, argv); }
