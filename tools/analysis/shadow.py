"""Residual motion hypotheses: what the server holds as the victim's motion before a hit (PLAN.md 16.3).

The knockback formulas start from the victim's server-side motion ``r`` (PLAN.md 2.5). It is not
sent anywhere, so it is reconstructed offline from the victim's own outbound packets, under
several hypotheses that the fit chooses between:

``legacy``
    The 1.8.8 server's own copy of the player's motion, replayed from the victim's movement
    packets (``streams.<victim>.movement`` of pair.json) exactly as the server integrates them.
    Mirrors, per received ``C03``-``C06`` (Spigot 1.8.8 mc-dev,
    PandaSpigot/base/mc-dev/spigot/net/minecraft/server/):

    * ``PlayerConnection.a(PacketPlayInFlying)``: ``player.l()``, then ``setLocation`` with the
      packet's yaw/pitch at the old position, then ``player.bF()`` (jump) when
      ``player.onGround && !packet.onGround && dy > 0``, then ``player.move(dx, dy, dz)`` with the
      client's displacement (no collision: the client already resolved it), then
      ``player.onGround = packet.onGround``;
    * ``EntityPlayer.l()`` -> ``EntityHuman.t_()`` -> ``EntityLiving.t_()`` -> ``EntityHuman.m()``
      -> ``EntityLiving.m()``: every motion component with ``|m| < 0.005`` becomes 0 (players are
      server-world entities, ``bM()`` is true, so there is no 0.98 damping); no jump (``aY`` is
      never set for a player on the server); ``g(0, 0)``;
    * ``EntityLiving.g(float, float)`` with zero input: friction factor ``f5 = 0.91F``, or
      ``frictionFactor * 0.91F`` (float) when the server's ``onGround`` (the previous packet's
      flag) is set, read before the move; ``move(motX, motY, motZ)`` from the last reported
      position; ``motY -= 0.08D; motY *= 0.9800000190734863D; motX *= f5; motZ *= f5``;
    * ``Entity.move``: a vertical collision calls ``Block.a(World, Entity)``, which sets
      ``motY = 0`` (and ``onGround = collided && dy < 0``); a horizontal collision sets the
      blocked component to 0;
    * ``EntityLiving.bF()``: ``motY = 0.42F`` (+ ``(amplifier + 1) * 0.1F`` with Jump Boost); with
      the server-side sprint flag ``motX -= sin(yaw * 0.017453292F) * 0.2F``,
      ``motZ += cos(...) * 0.2F`` (``MathHelper`` table, yaw as stored by ``setYawPitch``:
      ``yaw % 360F``);
    * ``EntityHuman.attack`` when the victim itself lands a hit with extra knockback: its own
      server motion X/Z ``*= 0.6D`` and ``setSprinting(false)``;
    * ``PlayerConnection.a(PacketPlayInEntityAction)``: ``C0B`` START/STOP sets the sprint flag;
    * non-melee knockback (rod, projectile, explosion) is not restored by the server: it stays in
      the motion; it is taken from the victim's ``unmatched_velocity`` ``S12`` (raw / 8000, so
      within one quantization step) at the end of its server tick.

    What the replay cannot know without the world: the ground height and walls. The ground is
    taken as flat at the height of the last packet sent on the ground; a horizontal collision is
    taken from the client's ``collidedHorizontally`` of the previous tick and zeroes X and Z;
    the block friction from the client's ``groundSlipperiness`` (0.6 if missing).

``client``
    The victim's actual movement: the difference of its last two sent positions (what a server
    that derives motion from client movement would hold).

``zero``
    The server ignores residual motion.

``free scale``
    Any of the above times a fitted coefficient. In the vanilla-family model (models.py) this is
    exactly what the friction divisors ``horizontalFriction`` / ``verticalFriction`` are, so it is
    not a separate column: a fit with free divisors under ``legacy`` reports e.g. "legacy residual
    motion, divided by 4.0".

Everything here is plain Python plus numpy (no scipy).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from .javamath import f32, legacy_cos, legacy_server_yaw, legacy_sin, widen

HYPOTHESES = ("legacy", "client", "zero")

GRAVITY = 0.08                          # motY -= 0.08D
VERTICAL_DRAG = 0.9800000190734863      # motY *= 0.9800000190734863D
AIR_FRICTION = widen(f32(0.91))         # f5 = 0.91F
NEGLIGIBLE = 0.005                      # if (Math.abs(motX) < 0.005D) motX = 0.0D
JUMP_VELOCITY = widen(f32(0.42))        # EntityLiving.bE(): 0.42F
GROUND_MOTION_Y = (0.0 - GRAVITY) * VERTICAL_DRAG   # motY of a player standing on the ground
DEFAULT_SLIPPERINESS = 0.6              # Block.frictionFactor of ordinary blocks
_JUMP_DEG_TO_RAD = f32(0.017453292)
_SPRINT_JUMP = f32(0.2)
_JUMP_BOOST = f32(0.1)
_F091 = f32(0.91)


@dataclass(frozen=True)
class ShadowParams:
    """Settings of the legacy shadow model (the defaults are 1.8.8)."""

    # Factor on the server's copy of the victim's motion X/Z when the victim lands a hit with
    # extra knockback (EntityHuman.attack: 0.6D; Selenium: attackerSlowdown).
    attacker_slowdown: float = 0.6
    # Whether such a hit clears the victim's server-side sprint flag (Selenium: resetsSprint).
    resets_sprint: bool = True
    # Replay non-restored knockback from unmatched_velocity rows.
    external_knockback: bool = True
    # Zero X/Z when the client reported a horizontal collision.
    horizontal_collisions: bool = True


@dataclass
class Event:
    """Something that changes the shadow state between movement packets.

    ``order`` is either a record seq of the victim's file (``by == "seq"``: same TCP stream as the
    movement packets, so it is processed in seq order) or a server tick (``by == "tick"``: applied
    after every movement packet processed up to that tick).
    """

    by: str                     # "seq" or "tick"
    order: float
    kind: str                   # "sprint", "own_hit", "set_motion"
    value: Any = None


@dataclass
class ShadowStream:
    """The reconstruction for one file: row i is the state after movement packet i was processed."""

    key: str
    legacy: np.ndarray          # (n, 3) server motion under the legacy model
    client: np.ndarray          # (n, 3) difference of the last two sent positions (NaN before two)
    server_on_ground: np.ndarray  # (n,) bool, the server's onGround after packet i
    server_sprinting: np.ndarray  # (n,) bool, the server's sprint flag after packet i
    ticks_airborne: np.ndarray  # (n,) int, packets since the last on-ground packet
    last_external: np.ndarray   # (n,) float: server tick of the last non-restored knockback, NaN if none
    # (n,) bool: the legacy motion still carries a non-restored knockback that is only known to
    # one quantization step (S12 / 8000). Cleared once X and Z have been zeroed by the 0.005
    # threshold and Y reset by a ground collision: from then on the replay is exact again.
    uncertain: np.ndarray = None  # type: ignore[assignment]
    events_used: Dict[str, int] = field(default_factory=dict)

    def at(self, hypothesis: str, move_index: Optional[int]) -> Tuple[float, float, float]:
        if move_index is None or move_index < 0 or move_index >= len(self.legacy):
            return (math.nan, math.nan, math.nan)
        if hypothesis == "legacy":
            row = self.legacy[move_index]
        elif hypothesis == "client":
            row = self.client[move_index]
        elif hypothesis == "zero":
            return (0.0, 0.0, 0.0)
        else:
            raise ValueError("unknown residual hypothesis %r (known: %s)" % (hypothesis, ", ".join(HYPOTHESES)))
        return (float(row[0]), float(row[1]), float(row[2]))


# ------------------------------------------------------------------------------ the replay

def _column(movement: Mapping[str, Sequence[Any]], name: str, n: int, default: Any) -> List[Any]:
    values = movement.get(name)
    if values is None:
        return [default] * n
    return [default if v is None else v for v in values]


def replay_legacy(movement: Mapping[str, Sequence[Any]], events: Sequence[Event] = (),
                  params: ShadowParams = ShadowParams(), key: str = "?") -> ShadowStream:
    """Runs the legacy shadow model over a movement table (pair.json ``streams.<key>.movement``)."""
    n = len(movement.get("seq", ()))
    seqs = _column(movement, "seq", n, 0)
    xs = _column(movement, "x", n, math.nan)
    ys = _column(movement, "y", n, math.nan)
    zs = _column(movement, "z", n, math.nan)
    yaws = _column(movement, "yaw", n, 0.0)
    grounds = _column(movement, "onGround", n, True)
    has_pos = _column(movement, "has_pos", n, True)
    proc = _column(movement, "processing_tick", n, None)
    slips = _column(movement, "groundSlipperiness", n, DEFAULT_SLIPPERINESS)
    hcoll = _column(movement, "collidedHorizontally", n, False)
    jboost = _column(movement, "jump_boost", n, 0)

    seq_events = sorted((e for e in events if e.by == "seq"), key=lambda e: e.order)
    tick_events = sorted((e for e in events if e.by == "tick"), key=lambda e: e.order)
    si = ti = 0
    used: Dict[str, int] = {}

    legacy = np.full((n, 3), math.nan)
    client = np.full((n, 3), math.nan)
    on_ground_out = np.zeros(n, dtype=bool)
    sprint_out = np.zeros(n, dtype=bool)
    airborne = np.zeros(n, dtype=np.int64)
    last_ext = np.full(n, math.nan)
    uncertain_out = np.zeros(n, dtype=bool)
    uncertain = False

    mx = my = mz = 0.0
    server_ground = True
    sprinting = False
    pos_y: Optional[float] = None          # the server's position (last reported)
    ground_y: Optional[float] = None       # flat-ground assumption
    prev_slip = DEFAULT_SLIPPERINESS
    prev_hcoll = False
    last_pos: Optional[Tuple[float, float, float]] = None
    before_last_pos: Optional[Tuple[float, float, float]] = None
    air = 0
    ext_tick = math.nan

    def apply(e: Event) -> None:
        nonlocal mx, my, mz, sprinting, ext_tick, uncertain
        used[e.kind] = used.get(e.kind, 0) + 1
        if e.kind == "sprint":
            sprinting = bool(e.value)
        elif e.kind == "own_hit":
            # EntityHuman.attack: this.motX *= 0.6D; this.motZ *= 0.6D; this.setSprinting(false)
            mx *= params.attacker_slowdown
            mz *= params.attacker_slowdown
            if params.resets_sprint:
                sprinting = False
        elif e.kind == "set_motion" and params.external_knockback:
            mx, my, mz = (float(e.value[0]), float(e.value[1]), float(e.value[2]))
            ext_tick = e.order
            uncertain = True

    for i in range(n):
        while si < len(seq_events) and seq_events[si].order < seqs[i]:
            apply(seq_events[si])
            si += 1
        p_tick = proc[i]
        while ti < len(tick_events) and p_tick is not None and tick_events[ti].order < p_tick:
            apply(tick_events[ti])
            ti += 1

        # EntityLiving.m(): negligible components become 0
        if abs(mx) < NEGLIGIBLE:
            mx = 0.0
        if abs(my) < NEGLIGIBLE:
            my = 0.0
        if abs(mz) < NEGLIGIBLE:
            mz = 0.0
        # EntityLiving.g(0, 0): friction from the server's onGround (previous packet's flag)
        if server_ground:
            friction = widen(f32(prev_slip) * _F091)
        else:
            friction = AIR_FRICTION
        # Entity.move(mot): vertical collision with the (flat) ground -> Block.a: motY = 0
        if pos_y is None or ground_y is None:
            collided_down = server_ground and my <= 0.0
        else:
            collided_down = my < 0.0 and pos_y + my < ground_y
        if collided_down:
            my = 0.0
            if uncertain and mx == 0.0 and mz == 0.0:
                uncertain = False
        if params.horizontal_collisions and prev_hcoll:
            mx = 0.0
            mz = 0.0
        my -= GRAVITY
        my *= VERTICAL_DRAG
        mx *= friction
        mz *= friction

        # setLocation(o, p, q, yaw, pitch): the new yaw; then the jump test with the server's
        # onGround as the move above left it
        y = ys[i]
        if has_pos[i] and pos_y is not None and y == y:
            dy = y - pos_y
            if collided_down and not grounds[i] and dy > 0.0:
                my = JUMP_VELOCITY
                level = int(jboost[i] or 0)
                if level > 0:
                    my += widen(f32(level) * _JUMP_BOOST)
                if sprinting:
                    angle = legacy_server_yaw(float(yaws[i])) * _JUMP_DEG_TO_RAD
                    mx -= widen(legacy_sin(angle) * _SPRINT_JUMP)
                    mz += widen(legacy_cos(angle) * _SPRINT_JUMP)

        # player.onGround = packet.onGround; the reported position is taken
        server_ground = bool(grounds[i])
        if has_pos[i] and y == y:
            pos_y = float(y)
            p = (float(xs[i]), float(y), float(zs[i]))
            before_last_pos, last_pos = last_pos, p
        elif pos_y is None and y == y:
            pos_y = float(y)
        if server_ground and pos_y is not None:
            ground_y = pos_y
        air = 0 if server_ground else air + 1
        prev_slip = float(slips[i]) if slips[i] is not None else DEFAULT_SLIPPERINESS
        prev_hcoll = bool(hcoll[i])

        legacy[i] = (mx, my, mz)
        if last_pos is not None and before_last_pos is not None:
            client[i] = (last_pos[0] - before_last_pos[0], last_pos[1] - before_last_pos[1],
                         last_pos[2] - before_last_pos[2])
        on_ground_out[i] = server_ground
        sprint_out[i] = sprinting
        airborne[i] = air
        last_ext[i] = ext_tick
        uncertain_out[i] = uncertain

    return ShadowStream(key=key, legacy=legacy, client=client, server_on_ground=on_ground_out,
                        server_sprinting=sprint_out, ticks_airborne=airborne, last_external=last_ext,
                        events_used=used, uncertain=uncertain_out)


# ------------------------------------------------------------------------- pair.json glue

def events_for(doc: Mapping[str, Any], key: str) -> List[Event]:
    """The shadow events of file ``key`` from a pair.json document."""
    events: List[Event] = []
    streams = (doc.get("streams") or {}).get(key) or {}
    for s in streams.get("sprint_actions", ()):
        action = str(s.get("action", "")).upper()
        if "START" in action:
            events.append(Event("seq", s["seq"], "sprint", True))
        elif "STOP" in action:
            events.append(Event("seq", s["seq"], "sprint", False))
    for h in doc.get("hits", ()):
        label = h.get("label")
        att = h.get("attacker") or {}
        vel = h.get("velocity") or {}
        if label in ("matched", "matched_no_velocity") and att.get("file") == key and att.get("c02_seq") is not None:
            sprint = bool((att.get("sprint") or {}).get("server"))
            level = att.get("knockback_level") or 0
            if sprint or level > 0:
                events.append(Event("seq", att["c02_seq"], "own_hit", None))
        if label == "unmatched_velocity" and vel.get("file") == key and vel.get("raw") is not None:
            tick = vel.get("tick")
            if tick is not None:
                raw = vel["raw"]
                events.append(Event("tick", float(tick) + 0.5, "set_motion",
                                    (raw[0] / 8000.0, raw[1] / 8000.0, raw[2] / 8000.0)))
    return events


def shadow_for_pair(doc: Mapping[str, Any], params: ShadowParams = ShadowParams()) -> Dict[str, ShadowStream]:
    """One ShadowStream per file key that has a movement stream."""
    out: Dict[str, ShadowStream] = {}
    for key, streams in (doc.get("streams") or {}).items():
        movement = (streams or {}).get("movement")
        if not movement:
            continue
        out[key] = replay_legacy(movement, events_for(doc, key), params, key=key)
    return out


__all__ = ["HYPOTHESES", "ShadowParams", "Event", "ShadowStream", "replay_legacy", "events_for",
           "shadow_for_pair"]
