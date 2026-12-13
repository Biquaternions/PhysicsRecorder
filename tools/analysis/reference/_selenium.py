"""The part of Selenium's melee path that is the same for all of its knockback formulas.

Mirrors, in order (Selenium on Minecraft 26.4; "patch 0002" is
selenium-server/minecraft-patches/features/0002-Configurable-Combat-Profiles.patch):

* ``Player.attack`` from ``Vec3 oldMovement = entity.getDeltaMovement()`` on (patch 0002);
* ``LivingEntity.hurtServer`` for an accepted hit: ``markHurt()`` then ``dealDefaultKnockback``;
* ``LivingEntity.selenium$knockback`` (random direction loop, formula, knockback events);
* ``CraftEventFactory.selenium$callEntityKnockbackEvent`` (paper-patches): the velocity is turned
  into a difference, into a sum and into a difference again before it is applied;
* ``LivingEntity.getKnockback`` and ``KnockbackHelper.extra`` (extra power);
* ``Player.selenium$causeExtraKnockback`` (extra knockback, attacker slowdown, sprint reset,
  velocity packet, restoring the victim's motion).

The formula classes themselves are in selenium_legacy, selenium_detailed and selenium_modern.
The sources were read in a tree rebuilt from the 26.4 Paper/Pufferfish base plus every Selenium
patch of references/Selenium (minecraft-patches/sources and features 0001-0009, paper-patches).

How the velocity reaches a 1.8 client
-------------------------------------
Player.selenium$causeExtraKnockback sends ``new ClientboundSetEntityMotionPacket(entity)`` to the
victim's connection right away (while the attack packet is handled, as 1.8.8 does), then clears
syncVelocity and restores the victim's motion. The packet carries the victim's deltaMovement as
an LpVec3 (net.minecraft.network.LpVec3.write; ``wire.lp_vec3_pack``): a zero byte if
max(|x|, |y|, |z|) < 3.051944088384301E-5, otherwise scale = ceil(max |component|) and each
component as round((v / scale * 0.5 + 0.5) * 32766) in 15 bits. There is no +-3.9 clamp.
A 1.8 client behind ViaVersion + ViaBackwards + ViaRewind gets an S12 made by ViaBackwards
1.21.9->1.21.7 (EntityPacketRewriter1_21_9, SET_ENTITY_MOTION): LowPrecisionVectorType.read
decodes the LpVec3 exactly as LpVec3.read, then VelocityUtil.toLegacyVelocity writes
``(short) max(-32768, min(32767, Math.round(v * 8000)))`` per component (rounding since
ViaBackwards 5.10.0, commit 33d3b1db; older releases truncated with ``(long) (v * 8000)``).
The older protocol steps pass the three shorts through unchanged (ViaRewind 1.9->1.8 only holds
them back for not-yet-spawned potion entities). ``wire.via_backwards_s12`` is that chain.

After the hit the victim's needsSync flag is still set (selenium$knockback and
selenium$causeExtraKnockback set it, nothing clears it). At the next entity-tracker pass
(ServerEntity.sendChanges, moved to the end of the tick by patch 0007) the server therefore sends
a ClientboundSetEntityMotionPacket with the victim's motion at that time (normally the restored
pre-hit motion) to every other player tracking the victim, the attacker included, unless it is
within 1E-7 (squared distance) of the last motion sent for it. The victim does not get this
second packet. 1.8.8 sends nothing of the kind (players are tracked without velocity updates).
"""

from __future__ import annotations

from typing import Callable, Mapping, Tuple

import numpy as np

from .. import javamath as jm
from ..javamath import f32, widen
from .types import DrawQueue, HitInputs, HitOutput, Vec3
from .wire import lp_vec3_pack, s12_encode

# Parameter names are the accessors of KnockbackAttributes / DetailedKnockbackAttributes and of
# KnockbackProfile. In a profile file (configuration/profile/CombatProfileConfiguration) the
# attributes are the fields of KnockbackConfiguration and the rules those of its nested class
# Knockback, where resetsSprint is called resetSprint (written through Configurate's default
# object mapper).
# Rules of a knockback profile (KnockbackProfile: resetsSprint, attackerSlowdown,
# sprintExtraPower, enchantmentFriction) with the values of BuiltinCombatProfiles.LEGACY.
LEGACY_RULES = {
    "resetsSprint": True,
    "attackerSlowdown": 0.6,
    "sprintExtraPower": 1.0,
    "enchantmentFriction": 1.0,
}

# calculate(hit, params, delta, horizontal_power, vertical_power, direction_x, direction_z)
#   -> (velocity, base_applied)
Calculate = Callable[[HitInputs, Mapping[str, object], Vec3, float, float, float, float], Tuple[Vec3, bool]]
# apply_extra(hit, params, delta, horizontal_power, vertical_power, yaw) -> velocity
ApplyExtra = Callable[[HitInputs, Mapping[str, object], Vec3, float, float, np.float32], Vec3]


def server_yaw(client_yaw: float) -> float:
    """The yaw the server holds for a yaw received in a movement packet (wrapped to [-180, 180))."""
    return float(jm.modern_server_yaw(client_yaw))


def check_params(name: str, params: Mapping[str, object], defaults: Mapping[str, object]) -> None:
    if set(params) != set(defaults):
        missing = sorted(set(defaults) - set(params))
        unknown = sorted(set(params) - set(defaults))
        raise ValueError("%s parameters: missing %r, unknown %r" % (name, missing, unknown))


def vec_finite(vec: Vec3) -> bool:
    """Vec3.isFinite"""
    return jm.is_finite(vec[0]) and jm.is_finite(vec[1]) and jm.is_finite(vec[2])


def set_delta_movement(current: Vec3, new: Vec3) -> Vec3:
    """Entity.setDeltaMovement: a non-finite vector is ignored."""
    return new if vec_finite(new) else current


def add_delta_movement(current: Vec3, momentum: Vec3) -> Vec3:
    """Entity.addDeltaMovement: ignored if the momentum, or the sum, is not finite."""
    if not vec_finite(momentum):
        return current
    return set_delta_movement(
        current, (current[0] + momentum[0], current[1] + momentum[1], current[2] + momentum[2])
    )


def yaw_radians(yaw: np.float32) -> float:
    """``attacker.getYRot() * Mth.DEG_TO_RAD``: a float product, widened for Mth.sin(double)."""
    with np.errstate(over="ignore", invalid="ignore"):
        return widen(yaw * jm.MODERN_DEG_TO_RAD)


def extra_power(hit: HitInputs, params: Mapping[str, object]) -> np.float32:
    """``this.getKnockback(entity, damageSource) + selenium$sprint`` of Player.attack (a float)."""
    with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
        # LivingEntity.getKnockback: (float) ATTACK_KNOCKBACK, the Knockback enchantment's
        # AddValue(LevelBasedValue.perLevel(1.0F)), then the division by enchantmentFriction.
        knockback = f32(hit.attack_knockback)
        friction = f32(params["enchantmentFriction"])
        level = int(hit.knockback_level)
        if level > 0:
            knockback = knockback + (f32(1.0) + f32(1.0) * f32(level - 1))
        knockback = knockback / friction
        # Player.attack: knockbackAttack = isSprinting() && fullStrengthAttack; the attack
        # strength scale is always 1.0F (patch 0005), so only the sprint flag matters.
        sprint = f32(params["sprintExtraPower"]) if hit.attacker_sprinting else f32(0.0)
        return knockback + sprint


def melee_hit(hit: HitInputs, params: Mapping[str, object], calculate: Calculate, apply_extra: ApplyExtra) -> HitOutput:
    yaw = f32(hit.attacker_yaw)

    # Player.attack: Vec3 oldMovement = entity.getDeltaMovement();
    old_movement: Vec3 = (float(hit.victim_motion_x), float(hit.victim_motion_y), float(hit.victim_motion_z))
    delta = old_movement

    # LivingEntity.hurtServer: markHurt() sets syncVelocity = true unconditionally (26.4 has no
    # resistance draw there), then dealDefaultKnockback:
    #   xd = source.getSourcePosition().x() - this.getX(); zd likewise (the attacker's position)
    xd = float(hit.attacker_x) - float(hit.victim_x)
    zd = float(hit.attacker_z) - float(hit.victim_z)
    if abs(xd) > 200 or abs(zd) > 200:
        # Paper replaces such a direction with Math.random() values; outside melee range.
        raise ValueError("attacker and victim are more than 200 blocks apart")
    # KnockbackHelper.base: (attributes.horizontal(), attributes.vertical()) as doubles
    base_horizontal = float(params["horizontal"])
    base_vertical = float(params["vertical"])

    # LivingEntity.selenium$knockback
    draws = DrawQueue(hit.degenerate_draws)
    while xd * xd + zd * zd < 1.0E-4:
        xd = (draws.next() - draws.next()) * 0.01
        zd = (draws.next() - draws.next()) * 0.01
    original = delta
    velocity, base_applied = calculate(hit, params, delta, base_horizontal, base_vertical, xd, zd)
    # Vec3 knockback = selenium$velocity.subtract(selenium$originalVelocity);
    knockback = (velocity[0] - original[0], velocity[1] - original[1], velocity[2] - original[2])
    # CraftEventFactory.selenium$callEntityKnockbackEvent:
    #   legacyFinalKnockback = currentVelocity.clone().add(apiKnockback)
    legacy_final = (original[0] + knockback[0], original[1] + knockback[1], original[2] + knockback[2])
    #   apiKnockback = legacyEvent.getFinalKnockback().subtract(currentVelocity)
    api_knockback = (legacy_final[0] - original[0], legacy_final[1] - original[1], legacy_final[2] - original[2])
    # this.setDeltaMovement(selenium$originalVelocity.add(event.getKnockback()...))
    # These four steps are not the identity in floating point: the result can differ from
    # ``velocity`` in the last bits.
    delta = set_delta_movement(
        delta, (original[0] + api_knockback[0], original[1] + api_knockback[1], original[2] + api_knockback[2])
    )

    # Player.attack: KnockbackHelper.extra(this, source, getKnockback() + selenium$sprint)
    power = widen(extra_power(hit, params))
    extra_horizontal = power * float(params["extraHorizontal"])
    extra_vertical = power * float(params["extraVertical"])
    # this.selenium$causeExtraKnockback(entity, (float) extra.horizontal(), (float) extra.vertical(), ...)
    amount_horizontal = f32(extra_horizontal)
    amount_vertical = f32(extra_vertical)

    # Player.selenium$causeExtraKnockback
    extra_applied = bool(amount_horizontal > f32(0.0) or amount_vertical > f32(0.0))
    attacker_multiplier = 1.0
    sprint_cleared = False
    if extra_applied:
        # KnockbackHelper.applyExtra: the context carries the float amounts widened to double.
        delta = apply_extra(hit, params, delta, widen(amount_horizontal), widen(amount_vertical), yaw)
        # this.setDeltaMovement(this.getDeltaMovement().multiply(slowdown, 1.0, slowdown));
        attacker_multiplier = float(params["attackerSlowdown"])
        # if (profile.knockback().resetsSprint()) this.setSprinting(false);
        sprint_cleared = bool(params["resetsSprint"])

    # if (entity ... instanceof ServerPlayer && entity.syncVelocity) {
    #     connection.send(new ClientboundSetEntityMotionPacket(entity)); syncVelocity = false;
    #     entity.setDeltaMovement(oldMovement); }
    sent = delta
    after = set_delta_movement(delta, old_movement)

    return HitOutput(
        velocity=sent,
        s12=s12_encode(sent[0], sent[1], sent[2]),
        packet_sent=True,
        victim_motion_after=after,
        attacker_motion_multiplier=attacker_multiplier,
        attacker_sprint_cleared=sprint_cleared,
        base_applied=base_applied,
        extra_applied=extra_applied,
        lp_vec3=lp_vec3_pack(sent[0], sent[1], sent[2]),
    )
