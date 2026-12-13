"""Blind formula 02. Definition: see ANSWERS.md."""

from __future__ import annotations

from types import MappingProxyType
from typing import Mapping

from ..types import HitInputs, HitOutput
from ._common import finish, prepare
from ... import javamath as _jm

NAME = "blind_02"
SOURCE = "blind set"
# Base horizontal impulse h is scaled by s = clamp(1 - slope * (dist - d0), smin, 1), dist = horizontal
# attacker-victim distance. Everything else is vanilla-shaped with double constants.
DEFAULTS: Mapping[str, object] = MappingProxyType(dict(
    h=0.4, v=0.4, cap=0.4, d0=2.0, slope=0.25, smin=0.4, eh=0.5, ev=0.1, mult=0.6))


def apply(hit: HitInputs, params: Mapping[str, object] = DEFAULTS) -> HitOutput:
    p = params
    c = prepare(hit)
    x, y, z = c.saved
    if c.base_applied:
        s = 1.0 - p["slope"] * (c.dist - p["d0"])
        s = min(max(s, p["smin"]), 1.0)
        x = x / 2.0 + c.ux * p["h"] * s
        y = y / 2.0 + p["v"]
        z = z / 2.0 + c.uz * p["h"] * s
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
