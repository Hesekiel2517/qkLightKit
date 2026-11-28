# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""qkAI -- what an AI needs on top of the kit (KI-0 since 0.43.7, claude/qkLight_KI_Konzept.md).

Pure Python (no Modo), testable with pytest:
    camdir     directions in the camera's view ("front-left, 30 deg up"),
               normalised image coordinates (0..1, origin top left)
    material   short material classes from Octane node values
    measure    test render per product part (Object ID + Position passes)

The Modo side is lxserv/studio_ai.py (describe, snapshot, motif, create,
edit); results are plain dicts (JSON).
"""

__version__ = "0.55.1"
