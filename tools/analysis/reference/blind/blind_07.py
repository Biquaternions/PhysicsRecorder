"""Blind formula 07. Definition: see ANSWERS.md."""

from __future__ import annotations

from types import MappingProxyType
from typing import Mapping

from ..types import HitInputs, HitOutput
from ._common import finish, prepare
from ... import javamath as _jm

NAME = "blind_07"
SOURCE = "blind set"
import math
# Vanilla-shaped horizontal vector (residual/2 + h*u + i*eh*yawdir), then its length is forced into
# [smin, smax] keeping its direction (direction u if the vector is zero). Vertical: vanilla with cap,
# plus ev if extra, then clamped to [ymin, ymax].
DEFAULTS: Mapping[str, object] = MappingProxyType(dict(
    h=0.4, v=0.4, cap=0.4, eh=0.5, ev=0.1, smin=0.25, smax=0.9, ymin=0.2, ymax=0.42, mult=0.6))


def apply(hit: HitInputs, params: Mapping[str, object] = DEFAULTS) -> HitOutput:
    p = params
    c = prepare(hit)
    x, y, z = c.saved
    if c.base_applied:
        x = x / 2.0 + c.ux * p["h"]
        y = y / 2.0 + p["v"]
        z = z / 2.0 + c.uz * p["h"]
        if y > p["cap"]:
            y = p["cap"]
    extra = c.i > 0
    mult = 1.0
    if extra:
        x += c.yawx * c.i * p["eh"]
        y += p["ev"]
        z += c.yawz * c.i * p["eh"]
        mult = p["mult"]
    s = math.sqrt(x * x + z * z)
    if s > p["smax"]:
        f = p["smax"] / s
        x, z = x * f, z * f
    elif s < p["smin"]:
        if s > 0.0:
            f = p["smin"] / s
            x, z = x * f, z * f
        else:
            x, z = c.ux * p["smin"], c.uz * p["smin"]
    y = min(max(y, p["ymin"]), p["ymax"])
    return finish(c, (x, y, z), mult, extra, extra)


def server_yaw(client_yaw: float) -> float:
    """The server's stored yaw: the 1.8.8 rule, ``yaw % 360.0F``."""
    return float(_jm.legacy_server_yaw(client_yaw))
