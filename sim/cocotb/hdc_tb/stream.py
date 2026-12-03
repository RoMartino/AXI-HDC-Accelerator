# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""AXI4-Stream side of the test bench: the PS->PL FIFO (source) and the PL->PS FIFO (sink).

The accelerator streams one scratchpad row per beat: ``SIMD`` 32-bit words, word 0 in the low
bits of TDATA. The test bench uses the cocotbext-axi source and sink with 32-bit "byte" lanes,
so a frame is simply the list of the words of the transfer.

The deployed V9 system has a 1024-entry AXI-Stream FIFO on each side (1024 x SIMD*4 bytes,
64 KiB at SIMD = 16) and an AXI DMA whose length register is 16 bits (at most 65535 bytes per
transfer). Neither FIFO is cleared by the accelerator reset (GPIO, ``rst_ni``): the source is
therefore created without a reset, and beats the accelerator does not consume stay queued for
the next load, exactly as on the board.

Stimulus options (contract K5):

* ``valid_gaps``: probability that the source holds TVALID low in a cycle (bubbles);
* ``backpressure``: probability that the sink holds TREADY low in a cycle;
* ``seed``: seed of the generators of both.
"""

from __future__ import annotations

import logging
import random
from typing import Iterator, List, Optional, Sequence

import numpy as np
from cocotb.triggers import with_timeout
from cocotbext.axi import AxiStreamBus, AxiStreamFrame, AxiStreamSink, AxiStreamSource

FIFO_DEPTH_BEATS = 1024
"""Depth of each V9 AXI-Stream FIFO in beats (``design_1.hwh`` of the V9 XSA)."""

DMA_MAX_BYTES = 65535
"""Largest AXI DMA transfer of the V9 system (16-bit length register)."""


def _bernoulli(rng: random.Random, p: float) -> Iterator[bool]:
    while True:
        yield rng.random() < p


class StreamPort:
    """Source (``s_axis``, loads) and sink (``m_axis``, stores) of one accelerator instance."""

    def __init__(self, dut, clock, simd: int, *, valid_gaps: float = 0.0,
                 backpressure: float = 0.0, seed: int = 0,
                 in_prefix: str = "s_axis", out_prefix: str = "m_axis") -> None:
        self.simd = simd
        self.rng = random.Random(seed)
        # 32-bit lanes: a frame is a list of words. No reset: the V9 FIFOs survive rst_ni.
        self.source = AxiStreamSource(AxiStreamBus.from_prefix(dut, in_prefix), clock,
                                      byte_size=32)
        self.sink = AxiStreamSink(AxiStreamBus.from_prefix(dut, out_prefix), clock,
                                  byte_size=32)
        for port in (self.source, self.sink):
            port.log.setLevel(logging.WARNING)   # one INFO line per frame otherwise
        self.valid_gaps = 0.0
        self.backpressure = 0.0
        self.set_valid_gaps(valid_gaps)
        self.set_backpressure(backpressure)

    # --- stimulus options ----------------------------------------------------------------------
    def set_valid_gaps(self, probability: float) -> None:
        """Hold TVALID low in a cycle with ``probability`` (0 disables the bubbles)."""
        self.valid_gaps = float(probability)
        if self.valid_gaps > 0:
            self.source.set_pause_generator(_bernoulli(self.rng, self.valid_gaps))
        else:
            self.source.clear_pause_generator()
            self.source.pause = False

    def set_backpressure(self, probability: float) -> None:
        """Hold TREADY low in a cycle with ``probability`` (0: always ready, as the V9 FIFO)."""
        self.backpressure = float(probability)
        if self.backpressure > 0:
            self.sink.set_pause_generator(_bernoulli(self.rng, self.backpressure))
        else:
            self.sink.clear_pause_generator()
            self.sink.pause = False

    def hold_ready_low(self, low: bool) -> None:
        """Force TREADY low (``True``) or release it, overriding any backpressure generator."""
        self.sink.clear_pause_generator()
        self.sink.pause = bool(low)

    # --- PS -> PL (loads) ----------------------------------------------------------------------
    def push(self, words: Sequence[int]) -> None:
        """Queue one packet (TLAST on its last beat) in the PS->PL FIFO.

        ``words`` must be a whole number of beats (``SIMD`` words each).
        """
        words = [int(w) & 0xFFFFFFFF for w in np.asarray(words, dtype=np.uint64).ravel()]
        if not words or len(words) % self.simd:
            raise ValueError(f"a packet must be a positive multiple of {self.simd} words, "
                             f"got {len(words)}")
        self.source.send_nowait(AxiStreamFrame(words))

    def input_idle(self) -> bool:
        """True when every queued beat has been accepted by the accelerator."""
        return self.source.idle()

    async def wait_input_idle(self, timeout_ns: float) -> bool:
        """Wait until the PS->PL FIFO is empty; return False on timeout."""
        if self.source.idle():
            return True
        try:
            await with_timeout(self.source.wait(), timeout_ns, "ns")
        except Exception:   # cocotb.result.SimTimeoutError
            return False
        return True

    def flush_input(self) -> None:
        """Drop every queued beat (test hygiene between bug reproductions)."""
        self.source.clear()

    # --- PL -> PS (stores) ---------------------------------------------------------------------
    async def pop(self, timeout_ns: float) -> Optional[np.ndarray]:
        """Wait for one packet (up to TLAST) from the accelerator; None on timeout."""
        try:
            frame = await with_timeout(self.sink.recv(), timeout_ns, "ns")
        except Exception:   # cocotb.result.SimTimeoutError
            return None
        return np.array(frame.tdata, dtype=np.uint32)

    def pop_nowait(self) -> Optional[np.ndarray]:
        """Return one packet already received, or None."""
        if self.sink.empty():
            return None
        return np.array(self.sink.recv_nowait().tdata, dtype=np.uint32)

    def pending_output(self) -> List[np.ndarray]:
        """Drain and return every packet received but not consumed yet."""
        out = []
        while not self.sink.empty():
            out.append(np.array(self.sink.recv_nowait().tdata, dtype=np.uint32))
        return out
