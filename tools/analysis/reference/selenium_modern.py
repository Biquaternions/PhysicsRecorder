"""Reference: Selenium's ModernKnockbackFormula (the knockback of current Minecraft, configurable).

Not a member of the vanilla 1.8 family: the resistance scales the power instead of being a
chance (no draw), the vertical velocity changes only while the victim is on the ground, and the
extra knockback is a second run of the same computation on the already knocked-back velocity
(direction (sin yaw, -cos yaw), so the base part is divided by the friction twice). The extra
step bypasses the knockback events. Packet, timing and yaw handling are those of the other
Selenium formulas (selenium_legacy.DIFFERENCES_FROM_SPIGOT_1_8_8, last items).
"""

from __future__ import annotations

import math
from types import MappingProxyType
from typing import Mapping, Tuple

import numpy as np

from .. import javamath as jm
from ..javamath import f32, widen
from . import _selenium
from .types import HitInputs, HitOutput, Vec3

NAME = "selenium_modern"

SOURCE = (
    "Selenium (Minecraft 26.4), selenium-server:",
    "com.moonlightpowered.selenium.combat.knockback.ModernKnockbackFormula.calculate / applyExtra / computeVelocity",
    "com.moonlightpowered.selenium.combat.knockback.KnockbackHelper.base / extra / calculate / applyExtra",
    "com.moonlightpowered.selenium.combat.BuiltinCombatProfiles.MODERN (DEFAULTS)",
    "minecraft-patches 0002: Player.attack, Player.selenium$causeExtraKnockback, "
    "LivingEntity.hurtServer, dealDefaultKnockback, selenium$knockback, getKnockback",
    "paper-patches: CraftEventFactory.selenium$callEntityKnockbackEvent",
    "net.minecraft.util.Mth.sin/cos (26.4), net.minecraft.world.phys.Vec3.normalize/scale, Entity.setDeltaMovement",
)

# KnockbackAttributes and the profile rules of BuiltinCombatProfiles.MODERN. The profile is built
# on LEGACY, so resetsSprint and attackerSlowdown are inherited from it.
DEFAULTS: Mapping[str, object] = MappingProxyType({
    "horizontal": 0.4,
    "vertical": 0.4,
    "verticalLimit": 0.4,
    "horizontalFriction": 2.0,
    "verticalFriction": 2.0,
    "extraHorizontal": 1.0,
    "extraVertical": 1.0,
    "resetsSprint": True,
    "attackerSlowdown": 0.6,
    "sprintExtraPower": 0.5,
    "enchantmentFriction": 2.0,
})

server_yaw = _selenium.server_yaw

# Vec3.normalize compares the length with the float literal 1.0E-5F.
_NORMALIZE_EPSILON = widen(f32(1.0E-5))


def compute_velocity(hit: HitInputs, params: Mapping[str, object], delta: Vec3, horizontal_power: float,
                     vertical_power: float, direction_x: float, direction_z: float) -> Vec3:
    """ModernKnockbackFormula.computeVelocity"""
    # new Vec3(directionX, 0.0, directionZ).normalize().scale(horizontalPower)
    dist = math.sqrt(direction_x * direction_x + 0.0 * 0.0 + direction_z * direction_z)
    if dist < _NORMALIZE_EPSILON:
        vector_x = 0.0 * horizontal_power
        vector_z = 0.0 * horizontal_power
    else:
        vector_x = jm.ddiv(direction_x, dist) * horizontal_power
        vector_z = jm.ddiv(direction_z, dist) * horizontal_power

    horizontal_friction = float(params["horizontalFriction"])
    x = jm.ddiv(delta[0], horizontal_friction) - vector_x
    if hit.victim_on_ground:
        y = jm.java_min(float(params["verticalLimit"]),
                        jm.ddiv(delta[1], float(params["verticalFriction"])) + vertical_power)
    else:
        y = delta[1]
    z = jm.ddiv(delta[2], horizontal_friction) - vector_z
    return (x, y, z)


def calculate(hit: HitInputs, params: Mapping[str, object], delta: Vec3, horizontal_power: float,
              vertical_power: float, direction_x: float, direction_z: float) -> Tuple[Vec3, bool]:
    """ModernKnockbackFormula.calculate"""
    resistance = 1.0 - float(hit.knockback_resistance)
    velocity = compute_velocity(hit, params, delta, horizontal_power * resistance,
                                vertical_power * resistance, direction_x, direction_z)
    return velocity, True


def apply_extra(hit: HitInputs, params: Mapping[str, object], delta: Vec3, horizontal_power: float,
                vertical_power: float, yaw: np.float32) -> Vec3:
    """ModernKnockbackFormula.applyExtra (the victim is a LivingEntity)"""
    angle = _selenium.yaw_radians(yaw)
    direction_x = widen(jm.modern_sin(angle))
    direction_z = widen(-jm.modern_cos(angle))
    resistance = 1.0 - float(hit.knockback_resistance)
    velocity = compute_velocity(hit, params, delta, horizontal_power * resistance,
                                vertical_power * resistance, direction_x, direction_z)
    # livingVictim.setDeltaMovement(...): no knockback event on this path.
    return _selenium.set_delta_movement(delta, velocity)


def apply(hit: HitInputs, params: Mapping[str, object] = DEFAULTS) -> HitOutput:
    _selenium.check_params(NAME, params, DEFAULTS)
    return _selenium.melee_hit(hit, params, calculate, apply_extra)


__all__ = ["NAME", "SOURCE", "DEFAULTS", "apply", "server_yaw"]
