"""Blind formula 08. Definition: see ANSWERS.md."""

from __future__ import annotations

from types import MappingProxyType
from typing import Mapping

from ..types import HitInputs, HitOutput
from ._common import finish, prepare
from ... import javamath as _jm

NAME = "blind_08"
SOURCE = "blind set"
import math
# Combined horizontal vector c = residual/2 + h*u + i*eh*yawdir with length s. Output length
# S*tanh((s/S)**pw) along c. Vertical: raw = motY/2 + v + (ev if extra); y = Y*tanh(raw/Y),
# then divided by (1 + g*so^2) where so is the output horizontal length.
DEFAULTS: Mapping[str, object] = MappingProxyType(dict(
    h=0.45, eh=0.4, S=0.8, pw=1.3, v=0.4, ev=0.1, Y=0.5, g=0.3, mult=0.6))


def apply(hit: HitInputs, params: Mapping[str, object] = DEFAULTS) -> HitOutput:
    p = params
    c = prepare(hit)
    mx, my, mz = c.saved
    extra = c.i > 0
    cx = mx / 2.0 if c.base_applied else mx
    cz = mz / 2.0 if c.base_applied else mz
    raw = my / 2.0 if c.base_applied else my
    if c.base_applied:
        cx += c.ux * p["h"]
        cz += c.uz * p["h"]
        raw += p["v"]
    mult = 1.0
    if extra:
        cx += c.yawx * c.i * p["eh"]
        cz += c.yawz * c.i * p["eh"]
        raw += p["ev"]
        mult = p["mult"]
    s = math.sqrt(cx * cx + cz * cz)
    if s > 0.0:
        so = p["S"] * math.tanh((s / p["S"]) ** p["pw"])
        x, z = cx / s * so, cz / s * so
    else:
        so, x, z = 0.0, 0.0, 0.0
    y = p["Y"] * math.tanh(raw / p["Y"]) / (1.0 + p["g"] * so * so)
    return finish(c, (x, y, z), mult, extra, extra)


def server_yaw(client_yaw: float) -> float:
    """The server's stored yaw: the 1.8.8 rule, ``yaw % 360.0F``."""
    return float(_jm.legacy_server_yaw(client_yaw))
