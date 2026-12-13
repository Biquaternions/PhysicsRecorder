"""Blind formula 05. Definition: see ANSWERS.md."""

from __future__ import annotations

from types import MappingProxyType
from typing import Mapping

from ..types import HitInputs, HitOutput
from ._common import finish, prepare
from ... import javamath as _jm

NAME = "blind_05"
SOURCE = "blind set"
import math
# Base direction = normalize(w * yawdir + (1 - w) * posdir), yawdir = (-sin yaw, cos yaw),
# posdir = unit vector attacker -> victim. Otherwise vanilla-shaped with double constants.
DEFAULTS: Mapping[str, object] = MappingProxyType(dict(
    w=0.35, h=0.4, v=0.4, cap=0.4, eh=0.5, ev=0.1, mult=0.6))


def apply(hit: HitInputs, params: Mapping[str, object] = DEFAULTS) -> HitOutput:
    p = params
    c = prepare(hit)
    x, y, z = c.saved
    if c.base_applied:
        w = p["w"]
        dx = w * c.yawx + (1.0 - w) * c.ux
        dz = w * c.yawz + (1.0 - w) * c.uz
        n = math.sqrt(dx * dx + dz * dz)
        if n < 1.0e-9:
            dx, dz = c.ux, c.uz
        else:
            dx, dz = dx / n, dz / n
        x = x / 2.0 + dx * p["h"]
        y = y / 2.0 + p["v"]
        z = z / 2.0 + dz * p["h"]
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
