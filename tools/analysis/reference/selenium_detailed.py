"""Reference: Selenium's DetailedKnockbackFormula.

LegacyKnockbackFormula with four multipliers: the base power is scaled while the victim is on
the ground (victim.onGround() on the server), the extra power while the attacker is sprinting
(attacker.isSprinting(), read before the sprint reset). With DEFAULTS it equals selenium_legacy;
its differences from 1.8.8 are those of selenium_legacy.DIFFERENCES_FROM_SPIGOT_1_8_8.
"""

from __future__ import annotations

import math
from types import MappingProxyType
from typing import Mapping, Tuple

import numpy as np

from .. import javamath as jm
from ..javamath import widen
from . import _selenium
from .selenium_legacy import suppressed_by_resistance
from .types import HitInputs, HitOutput, Vec3

NAME = "selenium_detailed"

SOURCE = (
    "Selenium (Minecraft 26.4), selenium-server:",
    "com.moonlightpowered.selenium.combat.knockback.DetailedKnockbackFormula.calculate / applyExtra",
    "com.moonlightpowered.selenium.combat.knockback.KnockbackHelper.base / extra / calculate / applyExtra",
    "com.moonlightpowered.selenium.combat.BuiltinCombatProfiles.DETAILED (DEFAULTS)",
    "minecraft-patches 0002: Player.attack, Player.selenium$causeExtraKnockback, "
    "LivingEntity.hurtServer, dealDefaultKnockback, selenium$knockback, getKnockback",
    "paper-patches: CraftEventFactory.selenium$callEntityKnockbackEvent",
    "net.minecraft.util.Mth.sin/cos (26.4), net.minecraft.world.phys.Vec3, Entity.setDeltaMovement",
)

# DetailedKnockbackAttributes and the profile rules, with the values of
# BuiltinCombatProfiles.DETAILED (which make it equal to selenium_legacy).
DEFAULTS: Mapping[str, object] = MappingProxyType({
    "horizontal": 0.4,
    "vertical": 0.4,
    "verticalLimit": 0.4000000059604645,
    "horizontalFriction": 2.0,
    "verticalFriction": 2.0,
    "extraHorizontal": 0.5,
    "extraVertical": 0.1,
    "groundHorizontal": 1.0,
    "groundVertical": 1.0,
    "sprintHorizontal": 1.0,
    "sprintVertical": 1.0,
    **_selenium.LEGACY_RULES,
})

server_yaw = _selenium.server_yaw


def calculate(hit: HitInputs, params: Mapping[str, object], delta: Vec3, horizontal_power: float,
              vertical_power: float, direction_x: float, direction_z: float) -> Tuple[Vec3, bool]:
    """DetailedKnockbackFormula.calculate"""
    if suppressed_by_resistance(hit):
        return delta, False

    magnitude = math.sqrt(direction_x * direction_x + direction_z * direction_z)
    if magnitude < 1.0E-5:
        return delta, False

    on_ground = bool(hit.victim_on_ground)
    horizontal_power = horizontal_power * (float(params["groundHorizontal"]) if on_ground else 1.0)
    vertical_power = vertical_power * (float(params["groundVertical"]) if on_ground else 1.0)

    horizontal_friction = float(params["horizontalFriction"])
    vertical_friction = float(params["verticalFriction"])
    x = jm.ddiv(delta[0], horizontal_friction) + -(jm.ddiv(direction_x, magnitude) * horizontal_power)
    y = jm.ddiv(delta[1], vertical_friction) + vertical_power
    z = jm.ddiv(delta[2], horizontal_friction) + -(jm.ddiv(direction_z, magnitude) * horizontal_power)
    vertical_limit = float(params["verticalLimit"])
    if y > vertical_limit:
        y = vertical_limit
    return (x, y, z), True


def apply_extra(hit: HitInputs, params: Mapping[str, object], delta: Vec3, horizontal_power: float,
                vertical_power: float, yaw: np.float32) -> Vec3:
    """DetailedKnockbackFormula.applyExtra"""
    # attacker.isSprinting(): the sprint flag is cleared only after the extra knockback.
    sprinting = bool(hit.attacker_sprinting)
    horizontal_power = horizontal_power * (float(params["sprintHorizontal"]) if sprinting else 1.0)
    vertical = float(params["extraVertical"]) * (float(params["sprintVertical"]) if sprinting else 1.0)

    angle = _selenium.yaw_radians(yaw)
    motion = (
        -(widen(jm.modern_sin(angle)) * horizontal_power),
        vertical,
        widen(jm.modern_cos(angle)) * horizontal_power,
    )
    return _selenium.add_delta_movement(delta, motion)


def apply(hit: HitInputs, params: Mapping[str, object] = DEFAULTS) -> HitOutput:
    _selenium.check_params(NAME, params, DEFAULTS)
    return _selenium.melee_hit(hit, params, calculate, apply_extra)


__all__ = ["NAME", "SOURCE", "DEFAULTS", "apply", "server_yaw"]
