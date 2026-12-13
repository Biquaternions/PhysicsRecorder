"""Synthetic hits for testing the fit code against the reference formulas (PLAN.md 16.1).

This module covers the "oracle" level only: plausible server-side hit states are drawn at random
and a reference formula is applied to them, so a fit can be tested without pairing, without a
shadow model and without a network. The two-client simulation of level 2 is not here.

    hits = sample_hits(1000, seed=1)                          # list of SampledHit
    table = oracle_table("spigot_1_8_8", None, 1000, seed=1)  # dict of numpy arrays

The sampler uses only ``random.Random(seed).random()`` and a fixed number of draws per hit, so a
seed gives the same hits on every Python version, and hit number i keeps its positions, yaw,
sprint flag and enchantment level when only the regime settings of the configuration change.

Residual motion regimes (the victim's server-side motion before the hit, PLAN.md 2.5). They
follow what a 1.8.8 server does to a player's motion on each movement packet
(EntityLiving.m / g(float, float) / bF with zero input):

    ground        standing on the ground: (0, -0.0784000015258789, 0); on-ground flag set
    jump          k movement packets after a jump without the sprint flag: vertical only
    sprint_jump   the same with the horizontal 0.2 impulse of a sprint jump along the victim's yaw
    fall          k movement packets after walking off an edge (starts from the ground value)
    residual      k movement packets after a knockback the server did not restore (fishing rod,
                  projectile): a vanilla base knockback from a random direction, decaying in the air
    zero          (0, 0, 0) with the on-ground flag set: what a server that keeps no residual
                  motion holds. Not part of the default mix.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from types import ModuleType
from typing import Callable, Dict, List, Mapping, Optional, Sequence, Tuple, Union

import numpy as np

from . import javamath as jm
from .javamath import f32, widen
from .reference import REFERENCES
from .reference.types import HitInputs, HitOutput

REGIMES = ("ground", "jump", "sprint_jump", "fall", "residual", "zero")
DEFAULT_REGIMES = ("ground", "jump", "sprint_jump", "fall", "residual")

# Constants of the 1.8.8 per-packet player physics, as the doubles the server computes with.
GRAVITY = 0.08                       # motY -= 0.08D
VERTICAL_DRAG = 0.9800000190734863   # motY *= 0.9800000190734863D
AIR_FRICTION = widen(f32(0.91))      # motX *= (double) 0.91F
JUMP_VELOCITY = widen(f32(0.42))     # motY = (double) 0.42F
NEGLIGIBLE = 0.005                   # if (Math.abs(motX) < 0.005D) motX = 0.0D
GROUND_MOTION_Y = (0.0 - GRAVITY) * VERTICAL_DRAG   # -0.0784000015258789


@dataclass(frozen=True)
class SamplerConfig:
    """What the sampler draws. Every range is inclusive of its lower bound."""

    # Residual motion regimes to draw from, and their relative weights (uniform if None).
    regimes: Tuple[str, ...] = DEFAULT_REGIMES
    regime_weights: Optional[Tuple[float, ...]] = None
    # Horizontal distance attacker-victim in blocks, at a uniform bearing.
    distance: Tuple[float, float] = (1.5, 3.5)
    # Victim Y minus attacker Y.
    height_offset: Tuple[float, float] = (-1.5, 1.5)
    # The attacker's yaw is the yaw that faces the victim plus a uniform error of +-this many
    # degrees, plus a whole number of turns in [-yaw_turns, yaw_turns] (a 1.8 client's yaw is
    # not wrapped), and is then passed through ``server_yaw``.
    yaw_spread: float = 25.0
    yaw_turns: int = 2
    # Probability that the attacker's server-side sprint flag is set.
    sprint_probability: float = 0.5
    # Knockback enchantment levels and their relative weights (uniform if None).
    knockback_levels: Tuple[int, ...] = (0, 1, 2)
    knockback_level_weights: Optional[Tuple[float, ...]] = None
    # Movement packets since the jump / the edge / the unrestored knockback: uniform integers.
    jump_packets: Tuple[int, int] = (0, 11)
    fall_packets: Tuple[int, int] = (1, 30)
    residual_packets: Tuple[int, int] = (1, 10)
    # Knockback resistance values and their relative weights. With a non-zero resistance the
    # two draws of HitInputs are filled with uniform values.
    resistances: Tuple[float, ...] = (0.0,)
    resistance_weights: Optional[Tuple[float, ...]] = None
    # World coordinates of the attacker: X and Z uniform in +-this, Y uniform in [4, 200).
    world_extent: float = 500.0

    def __post_init__(self) -> None:
        for regime in self.regimes:
            if regime not in REGIMES:
                raise ValueError("unknown regime %r (known: %s)" % (regime, ", ".join(REGIMES)))
        if not self.regimes:
            raise ValueError("at least one regime is required")
        for values, weights, name in (
            (self.regimes, self.regime_weights, "regime_weights"),
            (self.knockback_levels, self.knockback_level_weights, "knockback_level_weights"),
            (self.resistances, self.resistance_weights, "resistance_weights"),
        ):
            if weights is not None and (len(weights) != len(values) or min(weights) < 0 or sum(weights) <= 0):
                raise ValueError("%s does not match its values" % name)


@dataclass(frozen=True)
class SampledHit:
    hit: HitInputs
    regime: str
    # Movement packets since the event that defines the regime (0 for ground and zero).
    packets: int


class _Rng:
    """All randomness goes through random(): reproducible on every Python version."""

    def __init__(self, seed: int) -> None:
        self._random = random.Random(seed)

    def uniform(self, low: float, high: float) -> float:
        return low + (high - low) * self._random.random()

    def unit(self) -> float:
        return self._random.random()

    def integer(self, low: int, high: int) -> int:
        """Uniform integer in [low, high]."""
        return _scale_integer(self._random.random(), low, high)

    def chance(self, probability: float) -> bool:
        return self._random.random() < probability

    def choice(self, values: Sequence, weights: Optional[Sequence[float]]):
        if weights is None:
            return values[self.integer(0, len(values) - 1)]
        target = self._random.random() * sum(weights)
        running = 0.0
        for value, weight in zip(values, weights):
            running += weight
            if target < running:
                return value
        return values[-1]


def _scale_integer(unit: float, low: int, high: int) -> int:
    return low + min(int(unit * (high - low + 1)), high - low)


def _air_packet(motion: Tuple[float, float, float]) -> Tuple[float, float, float]:
    """One movement packet of an airborne player with no input (EntityLiving.m and g)."""
    x, y, z = motion
    if abs(x) < NEGLIGIBLE:
        x = 0.0
    if abs(y) < NEGLIGIBLE:
        y = 0.0
    if abs(z) < NEGLIGIBLE:
        z = 0.0
    y -= GRAVITY
    y *= VERTICAL_DRAG
    x *= AIR_FRICTION
    z *= AIR_FRICTION
    return (x, y, z)


def _facing_yaw(dx: float, dz: float) -> float:
    """The yaw in degrees whose look direction (-sin, cos) points along (dx, dz)."""
    return math.degrees(math.atan2(-dx, dz))


def residual_motion(regime: str, packets: int, yaw: float = 0.0,
                    knockback_bearing: float = 0.0) -> Tuple[Tuple[float, float, float], bool]:
    """The victim's motion and on-ground flag for a regime, deterministically.

    ``yaw`` is the victim's server-side yaw (sprint_jump only); ``knockback_bearing`` is the
    direction in radians the earlier knockback pushed the victim in (residual only).
    """
    if regime == "ground":
        return (0.0, GROUND_MOTION_Y, 0.0), True
    if regime == "zero":
        return (0.0, 0.0, 0.0), True
    if regime in ("jump", "sprint_jump"):
        # EntityLiving.bF(): motY = (double) 0.42F; with the sprint flag
        # motX -= (double) (sin(yaw * 0.017453292F) * 0.2F); motZ += (double) (cos(...) * 0.2F)
        motion = (0.0, JUMP_VELOCITY, 0.0)
        if regime == "sprint_jump":
            angle = f32(yaw) * jm.LEGACY_JUMP_DEG_TO_RAD_F
            motion = (
                0.0 - widen(jm.legacy_sin(angle) * f32(0.2)),
                JUMP_VELOCITY,
                0.0 + widen(jm.legacy_cos(angle) * f32(0.2)),
            )
    elif regime == "fall":
        motion = (0.0, GROUND_MOTION_Y, 0.0)
        packets = packets - 1  # the ground value already contains one packet of gravity
    elif regime == "residual":
        # A vanilla base knockback on a standing victim that the server did not take back.
        base = widen(f32(0.4))
        motion = (
            math.cos(knockback_bearing) * base,
            min(GROUND_MOTION_Y / 2.0 + base, 0.4000000059604645),
            math.sin(knockback_bearing) * base,
        )
    else:
        raise ValueError("unknown regime %r" % regime)
    for _ in range(max(packets, 0)):
        motion = _air_packet(motion)
    return motion, False


def sample_hits(n: int, seed: int, config: Optional[SamplerConfig] = None,
                server_yaw: Optional[Callable[[float], float]] = None) -> List[SampledHit]:
    """Draws ``n`` plausible hits. ``server_yaw`` turns a client yaw into the yaw the server
    holds; the default is the 1.8.8 rule (``yaw % 360.0F``)."""
    if config is None:
        config = SamplerConfig()
    if server_yaw is None:
        server_yaw = REFERENCES["spigot_1_8_8"].server_yaw
    rng = _Rng(seed)
    hits: List[SampledHit] = []
    for _ in range(n):
        attacker_x = rng.uniform(-config.world_extent, config.world_extent)
        attacker_y = rng.uniform(4.0, 200.0)
        attacker_z = rng.uniform(-config.world_extent, config.world_extent)
        distance = rng.uniform(config.distance[0], config.distance[1])
        bearing = rng.uniform(0.0, 2.0 * math.pi)
        victim_x = attacker_x + math.cos(bearing) * distance
        victim_y = attacker_y + rng.uniform(config.height_offset[0], config.height_offset[1])
        victim_z = attacker_z + math.sin(bearing) * distance

        facing = _facing_yaw(victim_x - attacker_x, victim_z - attacker_z)
        client_yaw = (facing + rng.uniform(-config.yaw_spread, config.yaw_spread)
                      + 360.0 * rng.integer(-config.yaw_turns, config.yaw_turns))
        attacker_yaw = float(f32(server_yaw(float(f32(client_yaw)))))

        sprinting = rng.chance(config.sprint_probability)
        level = rng.choice(config.knockback_levels, config.knockback_level_weights)

        # Every draw below is made for every hit, whether its regime uses it or not, so that
        # the number of draws per hit is constant.
        regime = rng.choice(config.regimes, config.regime_weights)
        victim_yaw = float(f32(rng.uniform(-180.0, 180.0)))
        knockback_bearing = rng.uniform(0.0, 2.0 * math.pi)
        packets_unit = rng.unit()
        if regime in ("jump", "sprint_jump"):
            packets = _scale_integer(packets_unit, config.jump_packets[0], config.jump_packets[1])
        elif regime == "fall":
            packets = _scale_integer(packets_unit, config.fall_packets[0], config.fall_packets[1])
        elif regime == "residual":
            packets = _scale_integer(packets_unit, config.residual_packets[0], config.residual_packets[1])
        else:
            packets = 0
        motion, on_ground = residual_motion(regime, packets, victim_yaw, knockback_bearing)

        resistance = float(rng.choice(config.resistances, config.resistance_weights))
        first_draw = rng.unit()
        second_draw = rng.unit()
        velocity_changed_draw = knockback_draw = None
        if resistance > 0.0:
            velocity_changed_draw = first_draw
            knockback_draw = second_draw

        hits.append(SampledHit(
            hit=HitInputs(
                attacker_x=attacker_x, attacker_y=attacker_y, attacker_z=attacker_z,
                attacker_yaw=attacker_yaw,
                attacker_sprinting=sprinting,
                knockback_level=int(level),
                victim_x=victim_x, victim_y=victim_y, victim_z=victim_z,
                victim_motion_x=motion[0], victim_motion_y=motion[1], victim_motion_z=motion[2],
                victim_on_ground=on_ground,
                knockback_resistance=resistance,
                velocity_changed_draw=velocity_changed_draw,
                knockback_draw=knockback_draw,
            ),
            regime=regime,
            packets=packets,
        ))
    return hits


def _resolve(reference: Union[str, ModuleType]) -> ModuleType:
    if isinstance(reference, str):
        try:
            return REFERENCES[reference]
        except KeyError:
            raise ValueError("unknown reference %r (known: %s)" % (reference, ", ".join(REFERENCES))) from None
    return reference


def oracle_pairs(reference: Union[str, ModuleType], params: Optional[Mapping[str, object]], n: int, seed: int,
                 config: Optional[SamplerConfig] = None) -> List[Tuple[SampledHit, HitOutput]]:
    """``n`` sampled hits and what ``reference`` (a module of analysis.reference, or its name)
    does with each. ``params=None`` means the reference's DEFAULTS."""
    module = _resolve(reference)
    if params is None:
        params = module.DEFAULTS
    samples = sample_hits(n, seed, config, server_yaw=module.server_yaw)
    return [(sample, module.apply(sample.hit, params)) for sample in samples]


def oracle_table(reference: Union[str, ModuleType], params: Optional[Mapping[str, object]], n: int, seed: int,
                 config: Optional[SamplerConfig] = None) -> Dict[str, np.ndarray]:
    """The oracle hit table of ``n`` hits as a dict of equally long numpy arrays, one per column.

    Inputs (float64 unless noted):
        attacker_x, attacker_y, attacker_z, attacker_yaw (the float32 value the server holds),
        attacker_sprinting (bool), knockback_level (int64),
        victim_x, victim_y, victim_z, victim_motion_x, victim_motion_y, victim_motion_z,
        victim_on_ground (bool), knockback_resistance,
        velocity_changed_draw, knockback_draw (NaN where HitInputs has None),
        regime (str), packets (int64)
    Outputs:
        velocity_x, velocity_y, velocity_z (float64: the server's doubles)
        s12_x, s12_y, s12_z (int64: the 1.8 packet integers for that velocity)
        packet_sent, base_applied, extra_applied, attacker_sprint_cleared (bool)
        victim_motion_after_x, victim_motion_after_y, victim_motion_after_z,
        attacker_motion_multiplier
        lp_scale, lp_x, lp_y, lp_z (int64, Selenium references only: LpVec3 of the velocity)

    ``table["velocity_x"]`` and the like are the regression targets before quantization,
    ``table["s12_x"]`` after it; a design matrix is ``numpy.column_stack`` of input columns.
    """
    pairs = oracle_pairs(reference, params, n, seed, config)

    def column(getter, dtype) -> np.ndarray:
        return np.array([getter(sample, out) for sample, out in pairs], dtype=dtype)

    def optional(value: Optional[float]) -> float:
        return math.nan if value is None else value

    table: Dict[str, np.ndarray] = {}
    for name in ("attacker_x", "attacker_y", "attacker_z", "attacker_yaw", "victim_x", "victim_y", "victim_z",
                 "victim_motion_x", "victim_motion_y", "victim_motion_z", "knockback_resistance"):
        table[name] = column(lambda s, o, name=name: getattr(s.hit, name), np.float64)
    table["attacker_sprinting"] = column(lambda s, o: s.hit.attacker_sprinting, np.bool_)
    table["knockback_level"] = column(lambda s, o: s.hit.knockback_level, np.int64)
    table["victim_on_ground"] = column(lambda s, o: s.hit.victim_on_ground, np.bool_)
    table["velocity_changed_draw"] = column(lambda s, o: optional(s.hit.velocity_changed_draw), np.float64)
    table["knockback_draw"] = column(lambda s, o: optional(s.hit.knockback_draw), np.float64)
    table["regime"] = np.array([sample.regime for sample, _ in pairs], dtype=str)
    table["packets"] = column(lambda s, o: s.packets, np.int64)

    for index, axis in enumerate("xyz"):
        table["velocity_" + axis] = column(lambda s, o, i=index: o.velocity[i], np.float64)
        table["s12_" + axis] = column(lambda s, o, i=index: o.s12[i], np.int64)
        table["victim_motion_after_" + axis] = column(lambda s, o, i=index: o.victim_motion_after[i], np.float64)
    table["packet_sent"] = column(lambda s, o: o.packet_sent, np.bool_)
    table["base_applied"] = column(lambda s, o: o.base_applied, np.bool_)
    table["extra_applied"] = column(lambda s, o: o.extra_applied, np.bool_)
    table["attacker_sprint_cleared"] = column(lambda s, o: o.attacker_sprint_cleared, np.bool_)
    table["attacker_motion_multiplier"] = column(lambda s, o: o.attacker_motion_multiplier, np.float64)
    if pairs and pairs[0][1].lp_vec3 is not None:
        for index, name in enumerate(("lp_scale", "lp_x", "lp_y", "lp_z")):
            table[name] = column(lambda s, o, i=index: o.lp_vec3[i], np.int64)
    return table


# Level 2 (PLAN.md 16.1): synthetic paired recordings.
from .synth_pair import PairSimConfig, SimResult, simulate_pair  # noqa: E402

__all__ = [
    "REGIMES", "DEFAULT_REGIMES", "SamplerConfig", "SampledHit", "residual_motion",
    "sample_hits", "oracle_pairs", "oracle_table", "PairSimConfig", "SimResult", "simulate_pair",
]
