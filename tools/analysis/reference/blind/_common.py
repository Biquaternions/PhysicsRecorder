"""Shared plumbing of the blind formulas: draws, direction, packaging of the output."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Tuple

from ..types import DrawQueue, HitInputs, HitOutput, require_draw
from ..wire import s12_encode


def passes(draw, name: str, resistance: float) -> bool:
    if resistance != resistance:
        return False
    if resistance <= 0.0:
        return True
    if resistance >= 1.0:
        return False
    return require_draw(draw, name, resistance) >= resistance


@dataclass(frozen=True)
class Ctx:
    ux: float          # unit vector attacker -> victim in X/Z
    uz: float
    dist: float        # horizontal distance
    yawx: float        # look direction of the attacker's yaw, (-sin, cos), doubles
    yawz: float
    i: int             # knockback level + 1 if sprinting
    saved: Tuple[float, float, float]
    velocity_changed: bool
    base_applied: bool


def prepare(hit: HitInputs) -> Ctx:
    resistance = float(hit.knockback_resistance)
    i = int(hit.knockback_level) + (1 if hit.attacker_sprinting else 0)
    velocity_changed = passes(hit.velocity_changed_draw, "velocity_changed_draw", resistance)
    dx = float(hit.victim_x) - float(hit.attacker_x)
    dz = float(hit.victim_z) - float(hit.attacker_z)
    draws = DrawQueue(hit.degenerate_draws)
    while dx * dx + dz * dz < 1.0E-4:
        dx = (draws.next() - draws.next()) * 0.01
        dz = (draws.next() - draws.next()) * 0.01
    dist = math.sqrt(dx * dx + dz * dz)
    base_applied = passes(hit.knockback_draw, "knockback_draw", resistance)
    rad = math.radians(float(hit.attacker_yaw))
    return Ctx(dx / dist, dz / dist, dist, -math.sin(rad), math.cos(rad), i,
               (float(hit.victim_motion_x), float(hit.victim_motion_y), float(hit.victim_motion_z)),
               velocity_changed, base_applied)


def finish(ctx: Ctx, v: Tuple[float, float, float], multiplier: float, sprint_cleared: bool,
           extra_applied: bool) -> HitOutput:
    return HitOutput(
        velocity=v,
        s12=s12_encode(*v),
        packet_sent=ctx.velocity_changed,
        victim_motion_after=ctx.saved if ctx.velocity_changed else v,
        attacker_motion_multiplier=multiplier,
        attacker_sprint_cleared=sprint_cleared,
        base_applied=ctx.base_applied,
        extra_applied=extra_applied,
        lp_vec3=None,
    )
