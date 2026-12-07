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
prediction), :mod:`hdcref.hdcvec` (the ``hdcvec`` golden-vector format),
:mod:`hdcref.vectors` (generation, verification and ``python -m hdcref.vectors export``) and
:mod:`hdcref.regmap` (the AXI4-Lite register map, generated from ``rtl/regmap.yaml`` by
``scripts/gen_regmap.py``).

Errors
------
Every function validates its arguments and never guesses. A value of the wrong type (not an
integer, not a ``numpy.ndarray``, wrong ``dtype`` such as ``int64`` instead of ``uint32``)
raises :class:`TypeError`; a value of the right type with a wrong shape, size or range raises
:class:`ValueError`.
"""

from . import classifier, encoder, ops, regmap, rng

__version__ = "2.0.0.dev0"

# hdcref.vectors is deliberately not imported here: it is also run as "python -m hdcref.vectors"
# and importing it from the package would make runpy warn about a module imported twice.
__all__ = ["classifier", "encoder", "ops", "regmap", "rng", "__version__"]
