# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Import paths for the offline tests of the JTAG suites (no board, no Vivado)."""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
JTAG = os.path.dirname(HERE)
REPO = os.path.abspath(os.path.join(JTAG, "..", "..", ".."))
for p in (HERE, JTAG, os.path.join(REPO, "python")):
    if p not in sys.path:
        sys.path.insert(0, p)
