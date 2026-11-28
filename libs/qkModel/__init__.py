# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""qkModel: the light data model (no lx / modo / Qt imports).

fields     field specs: defaults, coercion, clamping, problem list
light      Light and its parts (Placement, Grid, Lamp, Flag, FlagCard,
           ScrimPlane, Pin, Intent)
studio     Studio, Backdrop, Look
pose       Placement <-> world pose: orbit / target / free, aim offset,
           switching modes without a jump, aim here, slide
bounds     product centre from bounding boxes (default pivot)
channels   which values live in rig channels, which in the tag
codec      JSON envelope "QKL1" (tags, light set files)

Depends on qkCore (vec, placement). Plan: claude/qkLight_Plan.md 4.3,
4.9, 4.10.
"""

__version__ = "0.55.1"

from .fields import Issues  # noqa: F401
from .light import (AFFECTS, AREA_TYPES, MODES, TYPES, Flag, FlagCard, Grid,  # noqa: F401
                    Intent, Lamp, Light, Pin, Placement, ScrimPlane)
from .studio import Backdrop, Look, Studio  # noqa: F401

__all__ = ["Issues", "AFFECTS", "AREA_TYPES", "MODES", "TYPES", "Flag", "FlagCard", "Grid",
           "Intent", "Lamp", "Light", "Pin", "Placement", "ScrimPlane", "Backdrop", "Look", "Studio"]
