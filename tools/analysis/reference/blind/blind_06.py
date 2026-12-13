"""Blind formula 06. Definition: see ANSWERS.md."""

from __future__ import annotations

from types import MappingProxyType
from typing import Mapping

from ..types import HitInputs, HitOutput
from ._common import finish, prepare
from ... import javamath as _jm

NAME = "blind_06"
SOURCE = "blind set"
# The horizontal base impulse is multiplied by k = clamp(1 - a * motY_before, kmin, kmax): falling
# victims (negative motY) get more, rising victims less. X and Z friction is 2.5, Y friction 2.
DEFAULTS: Mapping[str, object] = MappingProxyType(dict(
    hf=2.5, h=0.4, a=0.6, kmin=0.6, kmax=1.5, v=0.4, cap=0.4, eh=0.5, ev=0.1, mult=0.6))


def apply(hit: HitInputs, params: Mapping[str, object] = DEFAULTS) -> HitOutput:
    p = params
    c = prepare(hit)
    x, y, z = c.saved
    if c.base_applied:
        k = 1.0 - p["a"] * y
        k = min(max(k, p["kmin"]), p["kmax"])
        x = x / p["hf"] + c.ux * p["h"] * k
        y = y / 2.0 + p["v"]
        z = z / p["hf"] + c.uz * p["h"] * k
        if y > p["cap"]:
            y = p["cap"]
    extra = c.i > 0
    mult = 1.0
    if extra:
        x += c.yawx * c.i * p["eh"]
        y += p["ev"]
        z += c.yawz * c.i * p["eh"]
        mult = p["mult"]
    return finish(c, (x, y, z), mult, extra, extra)


def server_yaw(client_yaw: float) -> float:
    """The server's stored yaw: the 1.8.8 rule, ``yaw % 360.0F``."""
    return float(_jm.legacy_server_yaw(client_yaw))
