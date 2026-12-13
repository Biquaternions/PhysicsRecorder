"""Reference: vanilla knockback of a player's melee hit on a player, Spigot 1.8.8.

The baseline of PLAN.md section 2.5. The arithmetic follows the server statement by statement;
see SOURCE for the methods mirrored.

Read from the decompiled 1.8.8 server (mc-dev, Spigot mappings) and checked against the
CraftBukkit/Spigot-patched EntityHuman, EntityLiving and Entity of Spigot 1.8.8: the patches on
this path (PlayerVelocityEvent around the velocity packet, the damage events inside
damageEntity) change nothing for an accepted hit when no plugin modifies the events.

Attacker and victim closer than 0.01 blocks in X/Z: the server draws a random direction from
Math.random(); the draws are explicit inputs (HitInputs.degenerate_draws) and apply() raises
DrawsExhausted when they are missing or too few.
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Mapping

import numpy as np

from .. import javamath as jm
from ..javamath import f32, widen
from .types import DrawQueue, HitInputs, HitOutput, require_draw
from .wire import s12_encode

NAME = "spigot_1_8_8"

SOURCE = (
    "Spigot 1.8.8, net.minecraft.server (PandaSpigot base/mc-dev/spigot and base/Paper/Spigot-Server):",
    "EntityHuman.attack(Entity)",
    "EntityLiving.damageEntity(DamageSource, float)",
    "EntityLiving.ac()",
    "EntityLiving.a(Entity, float, double, double)",
    "Entity.g(double, double, double)",
    "PacketPlayOutEntityVelocity(int, double, double, double)",
    "MathHelper.sin(float), MathHelper.cos(float), MathHelper.sqrt(double) and its static table",
    "Entity.setLocation / setYawPitch and PlayerConnection.a(PacketPlayInFlying) (server_yaw)",
)

# The vanilla formula has no configuration.
DEFAULTS: Mapping[str, object] = MappingProxyType({})

# The literals of the source as the doubles the server computes with, under the names of the
# vanilla-family model of PLAN.md section 16.4. For reading a fit, not an input of apply().
CONSTANTS: Mapping[str, float] = MappingProxyType({
    "horizontalFriction": 2.0,                 # motX /= 2.0D
    "verticalFriction": 2.0,                   # motY /= 2.0D
    "horizontal": widen(f32(0.4)),             # 0.4F widened: 0.4000000059604645
    "vertical": widen(f32(0.4)),
    "verticalLimit": 0.4000000059604645,       # written as a double literal in the source
    "extraHorizontal": 0.5,                    # 0.5F
    "extraVertical": 0.1,                      # 0.1D
    "sprintExtraPower": 1.0,                   # ++i
    "attackerSlowdown": 0.6,                   # motX *= 0.6D
    "velocityClamp": 3.9,
    "velocityScale": 8000.0,
})

_F_BASE = f32(0.4)        # float f2 = 0.4F
_F_HALF = f32(0.5)        # 0.5F


def server_yaw(client_yaw: float) -> float:
    """The yaw the server holds for a yaw received in a movement packet (``yaw % 360.0F``)."""
    return float(jm.legacy_server_yaw(client_yaw))


def _passes(draw, name: str, resistance: float) -> bool:
    """``random.nextDouble() >= resistance``; the draw is needed only when 0 < resistance < 1."""
    if resistance != resistance:
        return False
    if resistance <= 0.0:
        return True
    if resistance >= 1.0:
        return False
    return require_draw(draw, name, resistance) >= resistance


def apply(hit: HitInputs, params: Mapping[str, object] = DEFAULTS) -> HitOutput:
    if len(params) != 0:
        raise ValueError("spigot_1_8_8 has no parameters, got %r" % sorted(params))

    yaw = f32(hit.attacker_yaw)
    resistance = float(hit.knockback_resistance)

    # EntityHuman.attack: int i = b0 + EnchantmentManager.a(this); if (this.isSprinting()) ++i;
    i = 0 + int(hit.knockback_level)
    if hit.attacker_sprinting:
        i += 1

    # EntityHuman.attack: double d0 = entity.motX; d1 = entity.motY; d2 = entity.motZ;
    saved = (float(hit.victim_motion_x), float(hit.victim_motion_y), float(hit.victim_motion_z))
    mot_x, mot_y, mot_z = saved

    # EntityLiving.damageEntity -> ac(): velocityChanged = random.nextDouble() >= resistance
    velocity_changed = _passes(hit.velocity_changed_draw, "velocity_changed_draw", resistance)

    # EntityLiving.damageEntity: d0 = entity.locX - this.locX; d1 = entity.locZ - this.locZ;
    # while (d0 * d0 + d1 * d1 < 1.0E-4D) { d0 = (Math.random() - Math.random()) * 0.01D; d1 = ... }
    d0 = float(hit.attacker_x) - float(hit.victim_x)
    d1 = float(hit.attacker_z) - float(hit.victim_z)
    draws = DrawQueue(hit.degenerate_draws)
    while d0 * d0 + d1 * d1 < 1.0E-4:
        d0 = (draws.next() - draws.next()) * 0.01
        d1 = (draws.next() - draws.next()) * 0.01

    # EntityLiving.a(Entity, float, double, double)
    base_applied = _passes(hit.knockback_draw, "knockback_draw", resistance)
    if base_applied:
        f1 = jm.legacy_sqrt(d0 * d0 + d1 * d1)   # float
        f2 = _F_BASE
        mot_x /= 2.0
        mot_y /= 2.0
        mot_z /= 2.0
        # The length is a float and 0.4F is widened: both differ from the double values.
        mot_x -= jm.ddiv(d0, widen(f1)) * widen(f2)
        mot_y += widen(f2)
        mot_z -= jm.ddiv(d1, widen(f1)) * widen(f2)
        if mot_y > 0.4000000059604645:
            mot_y = 0.4000000059604645

    # EntityHuman.attack: if (i > 0) entity.g(-sin(yaw * 3.1415927F / 180.0F) * (float) i * 0.5F,
    #                                         0.1D, cos(yaw * 3.1415927F / 180.0F) * (float) i * 0.5F)
    extra_applied = i > 0
    attacker_multiplier = 1.0
    if extra_applied:
        with np.errstate(over="ignore", invalid="ignore"):
            angle = jm.legacy_deg_to_rad(yaw)
            # Everything up to the cast is float arithmetic; only the result is widened.
            extra_x = -jm.legacy_sin(angle) * f32(i) * _F_HALF
            extra_z = jm.legacy_cos(angle) * f32(i) * _F_HALF
        mot_x += widen(extra_x)
        mot_y += 0.1
        mot_z += widen(extra_z)
        # this.motX *= 0.6D; this.motZ *= 0.6D; this.setSprinting(false);
        attacker_multiplier = 0.6

    # EntityHuman.attack: if (entity instanceof EntityPlayer && entity.velocityChanged) {
    #     sendPacket(new PacketPlayOutEntityVelocity(entity)); velocityChanged = false;
    #     entity.motX = d0; entity.motY = d1; entity.motZ = d2; }
    velocity = (mot_x, mot_y, mot_z)
    after = saved if velocity_changed else velocity

    return HitOutput(
        velocity=velocity,
        s12=s12_encode(mot_x, mot_y, mot_z),
        packet_sent=velocity_changed,
        victim_motion_after=after,
        attacker_motion_multiplier=attacker_multiplier,
        attacker_sprint_cleared=extra_applied,
        base_applied=base_applied,
        extra_applied=extra_applied,
        lp_vec3=None,
    )


__all__ = ["NAME", "SOURCE", "DEFAULTS", "CONSTANTS", "apply", "server_yaw"]
