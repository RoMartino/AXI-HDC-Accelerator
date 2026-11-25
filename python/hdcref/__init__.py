# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Bit-exact reference model of the AXI-HDC-Accelerator (ISA v2).

``hdcref`` is the executable specification of the accelerator: the RTL (cocotb tests), the C++
library and the research code are all checked against it, directly or through the golden vectors
exported by :mod:`hdcref.vectors`.

Representation (contract K2)
----------------------------
* A hypervector (HV) of ``d`` dimensions is a ``numpy.ndarray`` with ``dtype=uint32`` and shape
  ``(d // 32,)``. Bit ``j`` of word ``w`` is dimension ``32 * w + j`` (word 0 first, LSB first),
  i.e. the little-endian scratchpad image of the vector.
* A counter block with ``cb`` bits per counter is a ``uint32`` array of shape ``(d * cb // 32,)``.
  Its layout is ``"v2"`` (natural, normative) or ``"v1"`` (the bit-group reversal of the v1 RTL,
  for characterisation only). See :mod:`hdcref.ops`.

Modules: :mod:`hdcref.ops` (operations), :mod:`hdcref.rng` (specified PRNG),
:mod:`hdcref.encoder` and :mod:`hdcref.classifier` (record encoding, single-pass training,
prediction), :mod:`hdcref.vectors` (``hdcvec`` golden-vector format and exporter).
"""

__version__ = "2.0.0.dev0"
