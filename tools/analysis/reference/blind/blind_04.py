"""Blind formula 04. Definition: see ANSWERS.md."""

from __future__ import annotations

from types import MappingProxyType
from typing import Mapping

from ..types import HitInputs, HitOutput
from ._common import finish, prepare
from ... import javamath as _jm

NAME = "blind_04"
SOURCE = "blind set"
# Residual motion is ignored entirely: the result is a function of direction and enchantment only.
# The attacker's sprint flag is always false afterwards; the slowdown applies when i > 0.
DEFAULTS: Mapping[str, object] = MappingProxyType(dict(
    h=0.52, v=0.36, eh=0.35, ev=0.08, mult=0.8))


def apply(hit: HitInputs, params: Mapping[str, object] = DEFAULTS) -> HitOutput:
    p = params
    c = prepare(hit)
    x, y, z = c.saved
    if c.base_applied:
        x = c.ux * p["h"]
        y = p["v"]
        z = c.uz * p["h"]
    extra = c.i > 0
    mult = 1.0
    if extra:
        x += c.yawx * c.i * p["eh"]
        y += p["ev"]
        z += c.yawz * c.i * p["eh"]
        mult = p["mult"]
    return finish(c, (x, y, z), mult, True, extra)


def server_yaw(client_yaw: float) -> float:
    """The server's stored yaw: the 1.8.8 rule, ``yaw % 360.0F``."""
    return float(_jm.legacy_server_yaw(client_yaw))
