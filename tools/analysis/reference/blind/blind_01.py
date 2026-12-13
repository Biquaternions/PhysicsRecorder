"""Blind formula 01. Definition: see ANSWERS.md."""

from __future__ import annotations

from types import MappingProxyType
from typing import Mapping

from ..types import HitInputs, HitOutput
from ._common import finish, prepare
from ... import javamath as _jm

NAME = "blind_01"
SOURCE = "blind set"
# hf: friction of X and Z, vf: friction of Y; h/v: impulses; cap: vertical cap of the base part;
# eh/ev: extra impulse per level (horizontal along yaw, vertical).
DEFAULTS: Mapping[str, object] = MappingProxyType(dict(
    hf=1.6, vf=3.0, h=0.35, v=0.36, cap=0.38, eh=0.6, ev=0.12, mult=0.6))


def apply(hit: HitInputs, params: Mapping[str, object] = DEFAULTS) -> HitOutput:
    p = params
    c = prepare(hit)
    x, y, z = c.saved
    if c.base_applied:
        x = x / p["hf"] + c.ux * p["h"]
        y = y / p["vf"] + p["v"]
        z = z / p["hf"] + c.uz * p["h"]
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
