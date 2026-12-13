"""Reference: Selenium's LegacyKnockbackFormula (its re-implementation of 1.8 knockback).

With DEFAULTS it is meant to reproduce Spigot 1.8.8, and it does so only approximately: see
DIFFERENCES_FROM_SPIGOT_1_8_8. On 20000 synth hits (default regimes, no enchantment) the 1.8
encoding of the computed velocity (``HitOutput.s12``) differs from spigot_1_8_8's by one unit on
a horizontal axis for 0.02 % of non-sprint hits and 22 % of sprint hits (the sine lookup); the
S12 a 1.8 client receives through ViaBackwards (``wire.via_backwards_s12(out.lp_vec3)``)
differs on about 80 % of hits, by up to 2 units (rounding instead of truncation).
"""

from __future__ import annotations

import math
from types import MappingProxyType
from typing import Mapping, Tuple

import numpy as np

from .. import javamath as jm
from ..javamath import widen
from . import _selenium
from .types import HitInputs, HitOutput, Vec3, require_draw

NAME = "selenium_legacy"

SOURCE = (
    "Selenium (Minecraft 26.4), selenium-server:",
    "com.moonlightpowered.selenium.combat.knockback.LegacyKnockbackFormula.calculate / applyExtra",
    "com.moonlightpowered.selenium.combat.knockback.KnockbackHelper.base / extra / calculate / applyExtra",
    "com.moonlightpowered.selenium.combat.BuiltinCombatProfiles.LEGACY (DEFAULTS)",
    "minecraft-patches 0002: Player.attack, Player.selenium$causeExtraKnockback, "
    "LivingEntity.hurtServer, dealDefaultKnockback, selenium$knockback, getKnockback",
    "paper-patches: CraftEventFactory.selenium$callEntityKnockbackEvent",
    "net.minecraft.util.Mth.sin/cos (26.4), net.minecraft.world.phys.Vec3, Entity.setDeltaMovement",
)

# KnockbackAttributes (the "knockback" section of a profile file) and the profile rules, with the
# values of BuiltinCombatProfiles.LEGACY.
DEFAULTS: Mapping[str, object] = MappingProxyType({
    "horizontal": 0.4,
    "vertical": 0.4,
    "verticalLimit": 0.4000000059604645,
    "horizontalFriction": 2.0,
    "verticalFriction": 2.0,
    "extraHorizontal": 0.5,
    "extraVertical": 0.1,
    **_selenium.LEGACY_RULES,
})

DIFFERENCES_FROM_SPIGOT_1_8_8 = (
    # arithmetic, with the LEGACY defaults
    "base power is the double 0.4 (KnockbackAttributes.horizontal/vertical), not 0.4F widened "
    "(0.4000000059604645), horizontally and vertically; the vertical limit is the same double",
    "the length of the attacker-victim offset is Math.sqrt in double, not MathHelper.sqrt rounded to float",
    "the base knockback passes through the knockback events as o + ((o + (v - o)) - o), which is "
    "not always v (e.g. -0.35 becomes -0.3500000000000001)",
    "yaw is converted with one float product yaw * (float)(Math.PI / 180.0) (Mth.DEG_TO_RAD) instead of "
    "yaw * 3.1415927F / 180.0F; the two differ in the last bit for some yaws",
    "Mth.sin/cos of 26.4: another table ((float) Math.sin(i / 10430.378350470453), with exact 0, 1, 0, -1 "
    "at the quadrant indices), index rounded to nearest in double instead of truncated in float, and odd/"
    "even symmetry for negative angles; the index differs by one for about half the angles",
    "the extra horizontal part is (double) float-sine times the double power, not the float product "
    "sin * (float) i * 0.5F widened",
    "the extra power is the float level + sprintExtraPower (+ ATTACK_KNOCKBACK attribute) / "
    "enchantmentFriction; with defaults this is i of 1.8.8",
    # inputs and randomness
    "one resistance draw instead of two (in the formula: draw < clamp(resistance, 0, 1) suppresses the base "
    "part); markHurt() always marks the victim, so a velocity packet is always sent and the motion always "
    "restored. 1.8.8 decides packet and restore with a separate draw (EntityLiving.ac)",
    "the random direction for attacker and victim closer than 0.01 blocks comes from the victim's "
    "RandomSource (drawn before the resistance draw); 1.8.8 uses Math.random()",
    "the server holds the yaw as wrapDegrees(yaw) % 360 in [-180, 180), not yaw % 360 in (-360, 360)",
    # encoding and timing
    "the packet is ClientboundSetEntityMotionPacket with an LpVec3, not three shorts (int) (clamp(v, 3.9) * 8000); "
    "there is no 3.9 clamp. Through ViaBackwards a 1.8 client gets round(decoded * 8000) clamped to the short "
    "range: rounding instead of truncation, plus the LpVec3 error (up to ceil(max|v|) / 32766)",
    "the victim stays marked needsSync: at the next tracker pass the attacker and other trackers (not the "
    "victim) get a second motion packet with the victim's then current (restored) motion",
    # same as 1.8.8 with defaults
    "same as 1.8.8 with defaults: extra vertical 0.1 independent of the power, vertical limit applied before "
    "the extra part, attacker X/Z motion * 0.6 and setSprinting(false) only when there is extra power, "
    "velocity packet sent and motion restored inside the attack handling",
)

server_yaw = _selenium.server_yaw


def suppressed_by_resistance(hit: HitInputs) -> bool:
    """``victim.getRandom().nextDouble() < Math.clamp(resistance, 0.0, 1.0)``"""
    chance = jm.java_clamp(float(hit.knockback_resistance), 0.0, 1.0)
    if not chance > 0.0:
        return False  # no draw in [0, 1) is below zero (or below NaN)
    if chance >= 1.0:
        return True   # every draw in [0, 1) is below one
    return require_draw(hit.knockback_draw, "knockback_draw", hit.knockback_resistance) < chance


def calculate(hit: HitInputs, params: Mapping[str, object], delta: Vec3, horizontal_power: float,
              vertical_power: float, direction_x: float, direction_z: float) -> Tuple[Vec3, bool]:
    """LegacyKnockbackFormula.calculate"""
    if suppressed_by_resistance(hit):
        return delta, False

    magnitude = math.sqrt(direction_x * direction_x + direction_z * direction_z)

    horizontal_friction = float(params["horizontalFriction"])
    vertical_friction = float(params["verticalFriction"])
    # deltaMovement.divide(hF, vF, hF).add(-(x / magnitude * power), verticalPower, -(z / magnitude * power))
    x = jm.ddiv(delta[0], horizontal_friction) + -(jm.ddiv(direction_x, magnitude) * horizontal_power)
    y = jm.ddiv(delta[1], vertical_friction) + vertical_power
    z = jm.ddiv(delta[2], horizontal_friction) + -(jm.ddiv(direction_z, magnitude) * horizontal_power)
    vertical_limit = float(params["verticalLimit"])
    if y > vertical_limit:
        y = vertical_limit
    return (x, y, z), True


def apply_extra(hit: HitInputs, params: Mapping[str, object], delta: Vec3, horizontal_power: float,
                vertical_power: float, yaw: np.float32) -> Vec3:
    """LegacyKnockbackFormula.applyExtra"""
    angle = _selenium.yaw_radians(yaw)
    # The sine is a float, the power a double: the product is a double. The vertical part is
    # attributes.extraVertical(), not the vertical power of the context.
    motion = (
        -(widen(jm.modern_sin(angle)) * horizontal_power),
        float(params["extraVertical"]),
        widen(jm.modern_cos(angle)) * horizontal_power,
    )
    return _selenium.add_delta_movement(delta, motion)


def apply(hit: HitInputs, params: Mapping[str, object] = DEFAULTS) -> HitOutput:
    _selenium.check_params(NAME, params, DEFAULTS)
    return _selenium.melee_hit(hit, params, calculate, apply_extra)


__all__ = ["NAME", "SOURCE", "DEFAULTS", "DIFFERENCES_FROM_SPIGOT_1_8_8", "apply", "server_yaw"]
