"""Input and output types shared by every reference knockback formula."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Tuple

Vec3 = Tuple[float, float, float]


@dataclass(frozen=True)
class HitInputs:
    """Server-side state when the server processes one accepted melee hit by a player on a player.

    "Accepted" means the hit is outside the victim's invulnerability window and is not blocked or
    cancelled, so the server runs its full knockback path. Every value is the server's own copy,
    not what either client believes.
    """

    # Attacker position (the server's entity position). The formulas use X and Z only.
    attacker_x: float
    attacker_y: float
    attacker_z: float
    # Attacker yaw in degrees as the server holds it: a float32 value. The server does not store
    # the client's yaw unchanged; each reference module has ``server_yaw(client_yaw)``.
    attacker_yaw: float
    # The attacker's sprint flag on the server (set and cleared by C0B, and cleared by the server
    # after a hit with extra knockback).
    attacker_sprinting: bool
    # Level of the Knockback enchantment on the attacker's held item.
    knockback_level: int
    # Victim position. The formulas use X and Z only.
    victim_x: float
    victim_y: float
    victim_z: float
    # Victim's server-side motion before the hit (motX/motY/motZ, deltaMovement).
    victim_motion_x: float
    victim_motion_y: float
    victim_motion_z: float
    # Victim's server-side on-ground flag.
    victim_on_ground: bool
    # Victim's generic.knockbackResistance attribute value.
    knockback_resistance: float = 0.0
    # Uniform draws in [0, 1) (Random.nextDouble() of the victim) that the server compares with
    # the resistance. 1.8.8 makes two independent comparisons, Selenium one. A draw is needed
    # only when the resistance is strictly between 0 and 1 (otherwise the outcome is certain);
    # a missing draw that is needed is an error.
    #   velocity_changed_draw: EntityLiving.ac() of 1.8.8, ``velocityChanged = draw >= resistance``
    #       (decides whether EntityHuman.attack sends a velocity packet and restores the motion).
    #       No Selenium formula has this draw.
    #   knockback_draw: EntityLiving.a(Entity, float, double, double) of 1.8.8, base knockback
    #       only if ``draw >= resistance``; LegacyKnockbackFormula/DetailedKnockbackFormula.calculate
    #       of Selenium, base knockback suppressed if ``draw < clamp(resistance, 0, 1)``.
    #       1.8.8 draws velocity_changed_draw first. ModernKnockbackFormula has no draw.
    velocity_changed_draw: Optional[float] = None
    knockback_draw: Optional[float] = None
    # Uniform draws used when attacker and victim are closer than 0.01 blocks in X/Z and the
    # server picks a random direction. Consumed four per attempt, in the order the server draws
    # them (x: first minus second, z: third minus fourth), until the direction is long enough.
    # If the draws run out, apply() raises DrawsExhausted. On 1.8.8 these are Math.random()
    # values; on Selenium they come from the victim's random source, before knockback_draw.
    degenerate_draws: Tuple[float, ...] = ()
    # Selenium only: the attacker's Attributes.ATTACK_KNOCKBACK value (0 for a player unless
    # something modifies it). 1.8.8 has no such attribute and ignores this field.
    attack_knockback: float = 0.0

    @property
    def victim_motion(self) -> Vec3:
        return (self.victim_motion_x, self.victim_motion_y, self.victim_motion_z)


@dataclass(frozen=True)
class HitOutput:
    """What the server does with one accepted hit."""

    # The victim's motion at the moment the velocity packet is built (also filled in when no
    # packet is sent: it is then the motion the victim keeps).
    velocity: Vec3
    # The three integers of a 1.8 S12 packet for ``velocity`` (PacketPlayOutEntityVelocity:
    # clamp to +-3.9, multiply by 8000, truncate toward zero). Filled in even when no packet is
    # sent, and for Selenium, whose server sends something else (see ``lp_vec3``).
    s12: Tuple[int, int, int]
    # Whether the server sends a velocity packet to the victim while it handles this hit
    # (EntityHuman.attack / Player.attack). Nothing else is sent to the victim for it.
    packet_sent: bool
    # The victim's server-side motion after the hit. When a packet is sent, the server restores
    # the motion it saved before the hit; when none is sent, the knockback stays in the motion.
    victim_motion_after: Vec3
    # Factor applied to the attacker's server-side motion X and Z (1.0 when not slowed down).
    attacker_motion_multiplier: float
    # Whether the server calls setSprinting(false) on the attacker, i.e. its server-side sprint
    # flag is false after the hit (it may have been false already).
    attacker_sprint_cleared: bool
    # Whether the base knockback was applied (False when the resistance suppressed it).
    base_applied: bool
    # Whether the extra (sprint / Knockback enchantment) knockback was applied.
    extra_applied: bool
    # Selenium only: how ``velocity`` is quantized in the server's own
    # ClientboundSetEntityMotionPacket (net.minecraft.network.LpVec3.write) as
    # (scale, x, y, z): three 15-bit values relative to an integer scale; (0, 0, 0, 0) is the
    # single zero byte the server writes for a negligible vector. None for 1.8.8.
    lp_vec3: Optional[Tuple[int, int, int, int]] = None


class DrawsExhausted(ValueError):
    """The hit needs more random draws than HitInputs supplies."""


class DrawQueue:
    """Hands out HitInputs.degenerate_draws in order."""

    __slots__ = ("_draws", "_next")

    def __init__(self, draws: Tuple[float, ...]) -> None:
        self._draws = tuple(draws)
        self._next = 0

    def next(self) -> float:
        if self._next >= len(self._draws):
            raise DrawsExhausted(
                "attacker and victim are closer than 0.01 blocks in X/Z, so the server picks a "
                "random direction: HitInputs.degenerate_draws must supply four draws per attempt "
                "(%d given, more needed)" % len(self._draws)
            )
        value = self._draws[self._next]
        self._next += 1
        return float(value)

    @property
    def consumed(self) -> int:
        return self._next


def require_draw(value: Optional[float], name: str, resistance: float) -> float:
    """The draw ``name`` of a hit whose outcome depends on it (0 < resistance < 1)."""
    if value is None:
        raise ValueError(
            "knockback_resistance is %r, so the server's draw decides the outcome: "
            "HitInputs.%s is required" % (resistance, name)
        )
    value = float(value)
    if not 0.0 <= value < 1.0:
        raise ValueError("HitInputs.%s must be in [0, 1) like Random.nextDouble(), got %r" % (name, value))
    return value
