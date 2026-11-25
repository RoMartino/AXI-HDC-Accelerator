// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
// Behavioural model of the V9 design, for host-side testing of the diagnostics.
//
// SIM_RTL models the behaviours read in the RTL (hdl/), cycle by cycle where it
// matters: the HVMEMLD/HVMEMSTR engines of HDC_Scratchpad_Memory_Interface.vhd
// (counter not cleared on TLAST, first-cycle handshake with the previous SPM
// select, RAM read address advancing during back-pressure), the 2-bit group
// reversal of mappings.vhd, the search state kept across instructions, the
// instruction drop while busy and the live SPM selects. SIM_IDEAL is the same
// system without those defects. Neither is a substitute for the board: they
// exist so the diagnostic logic and verdicts can be unit-tested.
#ifndef V1DIAG_SIM_HPP
#define V1DIAG_SIM_HPP

#include "platform.hpp"

namespace v1diag {

enum SimMode { SIM_RTL, SIM_IDEAL };

struct SimKnobs {
  unsigned axi_write_cycles;  // cost of one AXI-Lite write as seen by the PL
  unsigned axi_read_cycles;
  unsigned s2mm_period;       // cycles between beats accepted by S2MM
  unsigned mm2s_period;       // cycles between beats produced by MM2S
  unsigned fifo_beats;        // depth of each AXI-Stream FIFO
  // Fault injection (tests that a broken data path is never reported as a
  // confirmed accelerator bug): drop every Nth non-TLAST MM2S beat, or make
  // S2MM write zeros instead of the data.
  unsigned fault_drop_mm2s_every;
  bool fault_zero_s2mm;
  SimKnobs()
      : axi_write_cycles(20), axi_read_cycles(25), s2mm_period(8), mm2s_period(2), fifo_beats(1024),
        fault_drop_mm2s_every(0), fault_zero_s2mm(false) {}
};

Platform* open_sim_platform(SimMode mode);
Platform* open_sim_platform(SimMode mode, const SimKnobs& knobs);

}  // namespace v1diag

#endif
