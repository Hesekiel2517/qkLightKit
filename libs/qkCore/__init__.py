# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""qkCore: pure maths shared by the qk kits (no lx / modo imports).

vec, quat, easing   copied from qkCamera Kit 1.3.0 (the Camera Kit moves to
                    qkCore in a later step)
photometry          EV, mired, Kelvin, beam/field profile, smart dolly
placement           click -> light position (reflect/illum/rim/orbit), camera pin
lobe                canvas lobe maths + lat-long HDR bake (numpy)
"""

__version__ = "0.55.1"
