"""Blind formula 03. Definition: see ANSWERS.md."""

from __future__ import annotations

from types import MappingProxyType
from typing import Mapping

from ..types import HitInputs, HitOutput
from ._common import finish, prepare
from ... import javamath as _jm

NAME = "blind_03"
SOURCE = "blind set"
# Ground: vanilla shape (halve residual, add impulse, cap). Air: smaller horizontal impulse and a
# flat vertical value that ignores the residual. The extra vertical bonus only exists on the ground.
DEFAULTS: Mapping[str, object] = MappingProxyType(dict(
    gh=0.42, gv=0.38, gcap=0.4, ah=0.30, av=0.32, eh=0.5, ev=0.1, mult=0.6))


def apply(hit: HitInputs, params: Mapping[str, object] = DEFAULTS) -> HitOutput:
    p = params
    c = prepare(hit)
    ground = bool(hit.victim_on_ground)
    x, y, z = c.saved
    if c.base_applied:
        if ground:
            x = x / 2.0 + c.ux * p["gh"]
            y = y / 2.0 + p["gv"]
            z = z / 2.0 + c.uz * p["gh"]
            if y > p["gcap"]:
                y = p["gcap"]
        else:
            x = x / 2.0 + c.ux * p["ah"]
            y = p["av"]
            z = z / 2.0 + c.uz * p["ah"]
    extra = c.i > 0
    mult = 1.0
    if extra:
        x += c.yawx * c.i * p["eh"]
        if ground:
            y += p["ev"]
        z += c.yawz * c.i * p["eh"]
        mult = p["mult"]
    return finish(c, (x, y, z), mult, extra, extra)


def server_yaw(client_yaw: float) -> float:
    """The server's stored yaw: the 1.8.8 rule, ``yaw % 360.0F``."""
    return float(_jm.legacy_server_yaw(client_yaw))
