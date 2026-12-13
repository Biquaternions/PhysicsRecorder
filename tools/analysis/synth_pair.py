"""Synthetic paired recordings: level 2 of PLAN.md section 16.1.

Two clients and a server are simulated over a network with latency and jitter, and each client
writes a .prc file as the mod would (records of docs/FORMAT.md sections 7 to 10). The server
applies a reference formula (analysis/reference) to every accepted melee hit. Everything the
pairing and the fit should recover is kept as ground truth.

    sim = simulate_pair(PairSimConfig(seed=3), out_dir)
    sim.paths["A"], sim.paths["B"], sim.truth["hits"][0]

What is modelled (enough for pairing and knockback tests, not a full game):
  * server: 20 Hz ticks; serverbound packets are handled at the start of the first tick after
    they arrive, in arrival order across both connections (the 1.8 main-thread task queue);
    per movement packet the 1.8.8 zero-input physics on the player's server motion (residual
    motion r, PLAN 2.5) and the noDamageTicks decrement; the invulnerability window
    (noDamageTicks > 10: no damage, no knockback, no S1A); the reference formula with the
    server's own copies of positions, yaw (``server_yaw``), sprint flag (C0B and the reset after
    a hit) and r; S12 to the victim, S1A(2) to both, S06 to the victim; S03 every 20 ticks;
    S00 every 41 ticks per connection (id = server ms); S38 latency every ``s38_interval``
    ticks; optional S32 every tick; entity tracker every 2 ticks (S15/S16/S17/S18/S19) and
    metadata (S1C, also to the player itself: the sprint-reset echo); Selenium's needsSync
    follow-up S12 at the tracker pass after the hit; projectile, fishing rod and explosion
    knockback (not restored) for the unmatched-velocity labels.
  * clients: 20 Hz ticks with their own phase and clock drift; walking/sprinting toward the
    other player, optional jumps; 1.8 ground/air friction and gravity on flat ground; S12 sets
    the motion before the next tick; attack click order CLICK, C0A, ATTACK, C02, ATTACK_RESULT
    before the tick's movement; client-side x0.6 and sprint reset (sprint key held: back on in
    the same tick, no C0B; ``wtap``: forward released before the click, C0B STOP/START).
  * network: per-client one-way latency (upstream share configurable), jitter per server burst
    and per serverbound packet, TCP order kept.

The packet bodies are written here from the protocol-47 layouts (with tests/wire_encoder.py
primitives); the records with tests/prc_encoder.py. Neither shares code with tools/prc.
"""

from __future__ import annotations

import heapq
import json
import math
import os
import random
import uuid as _uuid
from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from .javamath import f32, legacy_cos, legacy_server_yaw, legacy_sin, widen
from .reference import REFERENCES
from .reference.types import HitInputs
from .reference.wire import lp_vec3_pack, via_backwards_s12, s12_encode

from tests import prc_encoder as enc
from tests import wire_encoder as w

NS = 1_000_000  # ns per ms
TICK_NS = 50 * NS
GROUND_Y = 4.0
GRAVITY = 0.08
DRAG = 0.9800000190734863
GROUND_FRICTION = 0.6 * 0.91
AIR_FRICTION = 0.91
# The server's friction factors (EntityLiving.g: float products widened to double).
SERVER_GROUND_FRICTION = widen(f32(0.6) * f32(0.91))
SERVER_AIR_FRICTION = widen(f32(0.91))
GROUND_MOTION_Y = (0.0 - GRAVITY) * DRAG
JUMP = widen(f32(0.42))
EYE = 1.62
SWORD = 276  # diamond sword

ENTITY_ID = {"A": 100, "B": 101}
UUIDS = {"A": (0x0000000A00004000, -0x7FFFFFFFFFFFFFF6), "B": (0x0000000B00004000, -0x7FFFFFFFFFFFFFF5)}
NAMES = {"A": "SynthA", "B": "SynthB"}


@dataclass(frozen=True)
class PairSimConfig:
    seed: int = 1
    duration_ticks: int = 1200
    reference: str = "spigot_1_8_8"
    params: Optional[Mapping[str, object]] = None
    # Network, per client (A, B): mean one-way latency, jitter (std, ms), share of the round
    # trip that is upstream (0.5 = symmetric).
    latency_ms: Tuple[float, float] = (25.0, 45.0)
    jitter_ms: Tuple[float, float] = (2.0, 2.0)
    upstream_share: Tuple[float, float] = (0.5, 0.5)
    clock_drift_ppm: Tuple[float, float] = (40.0, -25.0)
    # Combat: who attacks, click cadence in client ticks (+- jitter), sprint pattern per client
    # ("hold", "wtap", "off"), Knockback level of each sword, jump probability per tick.
    attackers: Tuple[str, ...] = ("A", "B")
    cadence_ticks: Tuple[int, int] = (4, 6)
    cadence_jitter: int = 1
    sprint: Tuple[str, str] = ("hold", "wtap")
    knockback_level: Tuple[int, int] = (0, 0)
    jump_probability: float = 0.03
    reach: float = 3.0
    # Server behaviour.
    s32_per_tick: bool = False
    s38_interval: int = 200
    needs_sync: Optional[bool] = None  # None: on for the Selenium references and for any module by name whose output carries an LpVec3
    needs_sync_to: Tuple[str, ...] = ("victim", "attacker")
    attack_tick_modulo: int = 1  # >1: attacks handled only in ticks with T % m == 1
    projectile_hits: int = 2  # snowball / fishing rod hits on B, at random times
    explosions: int = 1
    world_age0: int = 24000
    compressed: bool = False
    # Header and CLOCK values (for negative session-check tests).
    server_address: str = "127.0.0.1:25565"
    wall_clock_ms: int = 1_800_000_000_000


@dataclass
class SimResult:
    paths: Dict[str, str]
    truth: Dict[str, Any]
    config: PairSimConfig


# ------------------------------------------------------------------------------- packets

def _angle(deg: float) -> int:
    v = int(math.floor(deg * 256.0 / 360.0)) & 0xFF
    return v - 256 if v > 127 else v


def _flags_meta(flags: int) -> bytes:
    return w.meta(w.meta_entry(0, 0, w.b(flags if flags < 128 else flags - 256)))


class P:
    """Protocol-47 packet frames: id byte, then the body (big-endian)."""

    @staticmethod
    def s00(kid: int) -> bytes: return b"\x00" + w.varint(kid)

    @staticmethod
    def s01(eid: int) -> bytes:
        return b"\x01" + w.i32(eid) + w.ub(0) + w.b(0) + w.ub(2) + w.ub(20) + w.string("flat") + w.boolean(False)

    @staticmethod
    def s03(age: int, tod: int) -> bytes: return b"\x03" + w.i64(age) + w.i64(tod)

    @staticmethod
    def s04(eid: int, item: int, kb: int) -> bytes:
        nbt = None
        if kb > 0:
            ench = w.nbt_list_payload(10, [w.named(2, "id", w.short(19)) + w.named(2, "lvl", w.short(kb)) + b"\x00"])
            nbt = w.nbt_compound([w.named(9, "ench", ench)])
        return b"\x04" + w.varint(eid) + w.short(0) + w.slot(item, 1, 0, nbt)

    @staticmethod
    def s06(health: float) -> bytes: return b"\x06" + w.f32(health) + w.varint(20) + w.f32(5.0)

    @staticmethod
    def s0b(eid: int, anim: int) -> bytes: return b"\x0b" + w.varint(eid) + w.ub(anim)

    @staticmethod
    def s0c(eid: int, uuid: Tuple[int, int], raw: Tuple[int, int, int], yaw: float, item: int, flags: int) -> bytes:
        return (b"\x0c" + w.varint(eid) + w.uuid_bytes(*uuid) + w.i32(raw[0]) + w.i32(raw[1]) + w.i32(raw[2])
                + w.b(_angle(yaw)) + w.b(0) + w.short(item) + _flags_meta(flags))

    @staticmethod
    def s0e(eid: int, kind: int, raw: Tuple[int, int, int], data: int, vel: Tuple[int, int, int]) -> bytes:
        out = (b"\x0e" + w.varint(eid) + w.b(kind) + w.i32(raw[0]) + w.i32(raw[1]) + w.i32(raw[2])
               + w.b(0) + w.b(0) + w.i32(data))
        if data > 0:
            out += w.short(vel[0]) + w.short(vel[1]) + w.short(vel[2])
        return out

    @staticmethod
    def s12(eid: int, v: Tuple[int, int, int]) -> bytes:
        return b"\x12" + w.varint(eid) + w.short(v[0]) + w.short(v[1]) + w.short(v[2])

    @staticmethod
    def s13(ids: Sequence[int]) -> bytes: return b"\x13" + w.varint(len(ids)) + b"".join(w.varint(i) for i in ids)

    @staticmethod
    def s15(eid, d, on_ground) -> bytes:
        return b"\x15" + w.varint(eid) + w.b(d[0]) + w.b(d[1]) + w.b(d[2]) + w.boolean(on_ground)

    @staticmethod
    def s16(eid, yaw, pitch, on_ground) -> bytes:
        return b"\x16" + w.varint(eid) + w.b(yaw) + w.b(pitch) + w.boolean(on_ground)

    @staticmethod
    def s17(eid, d, yaw, pitch, on_ground) -> bytes:
        return (b"\x17" + w.varint(eid) + w.b(d[0]) + w.b(d[1]) + w.b(d[2]) + w.b(yaw) + w.b(pitch)
                + w.boolean(on_ground))

    @staticmethod
    def s18(eid, raw, yaw, pitch, on_ground) -> bytes:
        return (b"\x18" + w.varint(eid) + w.i32(raw[0]) + w.i32(raw[1]) + w.i32(raw[2]) + w.b(yaw) + w.b(pitch)
                + w.boolean(on_ground))

    @staticmethod
    def s19(eid, head) -> bytes: return b"\x19" + w.varint(eid) + w.b(head)

    @staticmethod
    def s1a(eid: int, status: int) -> bytes: return b"\x1a" + w.i32(eid) + w.b(status)

    @staticmethod
    def s1c(eid: int, flags: int) -> bytes: return b"\x1c" + w.varint(eid) + _flags_meta(flags)

    @staticmethod
    def s27(pos, radius, motion) -> bytes:
        return (b"\x27" + w.f32(pos[0]) + w.f32(pos[1]) + w.f32(pos[2]) + w.f32(radius) + w.i32(0)
                + w.f32(motion[0]) + w.f32(motion[1]) + w.f32(motion[2]))

    @staticmethod
    def s32(action: int) -> bytes: return b"\x32" + w.ub(0) + w.short(action) + w.boolean(False)

    @staticmethod
    def s38_add(entries) -> bytes:
        out = b"\x38" + w.varint(0) + w.varint(len(entries))
        for uuid, name, ping in entries:
            out += w.uuid_bytes(*uuid) + w.string(name) + w.varint(0) + w.varint(0) + w.varint(ping) + w.boolean(False)
        return out

    @staticmethod
    def s38_latency(entries) -> bytes:
        out = b"\x38" + w.varint(2) + w.varint(len(entries))
        for uuid, ping in entries:
            out += w.uuid_bytes(*uuid) + w.varint(ping)
        return out

    @staticmethod
    def c00(kid: int) -> bytes: return b"\x00" + w.varint(kid)

    @staticmethod
    def c02(eid: int) -> bytes: return b"\x02" + w.varint(eid) + w.varint(1)

    @staticmethod
    def c03(on_ground: bool) -> bytes: return b"\x03" + w.boolean(on_ground)

    @staticmethod
    def c04(x, y, z, on_ground) -> bytes: return b"\x04" + w.f64(x) + w.f64(y) + w.f64(z) + w.boolean(on_ground)

    @staticmethod
    def c05(yaw, pitch, on_ground) -> bytes: return b"\x05" + w.f32(yaw) + w.f32(pitch) + w.boolean(on_ground)

    @staticmethod
    def c06(x, y, z, yaw, pitch, on_ground) -> bytes:
        return b"\x06" + w.f64(x) + w.f64(y) + w.f64(z) + w.f32(yaw) + w.f32(pitch) + w.boolean(on_ground)

    @staticmethod
    def c0a() -> bytes: return b"\x0a"

    @staticmethod
    def c0b(eid: int, action: int) -> bytes: return b"\x0b" + w.varint(eid) + w.varint(action) + w.varint(0)


# --------------------------------------------------------------------------- the writer

class _FileWriter:
    """Collects one client's records as (server time, order, type, payload or builder)."""

    def __init__(self, key: str, start_ns: int, drift: float) -> None:
        self.key = key
        self.start_ns = start_ns
        self.drift = drift
        self.items: List[list] = []  # [server_ns, order, type, payload|callable, tick, rid]
        self._order = 0
        self._rid = 0
        self.tick = 0

    def client_ns(self, server_ns: float) -> int:
        return int(round((server_ns - self.start_ns) * (1.0 + self.drift)))

    def add(self, server_ns: float, type_id: int, payload, tick: Optional[int] = None) -> int:
        self._order += 1
        self._rid += 1
        self.items.append([server_ns, self._order, type_id, payload, self.tick if tick is None else tick, self._rid])
        return self._rid

    def write(self, path: str, header: Dict[str, Any], compressed: bool) -> Dict[int, int]:
        """Writes the file; returns rid -> seq."""
        self.items.sort(key=lambda it: (it[0], it[1]))
        seq_of: Dict[int, int] = {}
        seq = 0
        for it in self.items:
            seq += 1
            seq_of[it[5]] = seq
        frames = []
        for it in self.items:
            payload = it[3](seq_of) if callable(it[3]) else it[3]
            t = self.client_ns(it[0])
            frames.append(enc.F(it[2], seq_of[it[5]], t, it[4], it[4] * 6, payload))
        last_t = frames[-1].t_ns if frames else 0
        frames.append(enc.F(enc.END, seq, last_t + 1000, frames[-1].tick if frames else 0,
                            frames[-1].frame if frames else 0, enc.end_payload("disconnect", seq, 0)))
        with open(path, "wb") as fh:
            fh.write(enc.build_file(json.dumps(header), frames, compressed=compressed))
        return seq_of


# --------------------------------------------------------------------------- simulation

@dataclass
class _ServerPlayer:
    key: str
    eid: int
    pos: List[float]
    yaw: float = 0.0  # client yaw as last received
    pitch: float = 0.0
    on_ground: bool = True
    motion: List[float] = field(default_factory=lambda: [0.0, GROUND_MOTION_Y, 0.0])
    sprinting: bool = False
    no_damage_ticks: int = 0
    health: float = 20.0
    ping: int = 0
    meta_dirty: bool = False
    moves_processed: int = 0
    last_move_rid: Optional[int] = None
    last_pos_rid: Optional[int] = None
    last_look_rid: Optional[int] = None
    tracked_raw: Optional[Tuple[int, int, int]] = None
    tracked_yaw: int = 0
    tracked_pitch: int = 0
    tracked_head: int = 0
    tracker_phase: int = 0
    keepalive_phase: int = 0
    keepalive_pending: Optional[Tuple[int, int]] = None  # (id, send server ns)
    last_sync_motion: Optional[Tuple[float, float, float]] = None
    pending_sync: bool = False
    sync_attempt: Optional[Dict[str, Any]] = None
    kb_level: int = 0
    last_damage_tick: Optional[int] = None


@dataclass
class _ClientPlayer:
    key: str
    eid: int
    pos: List[float]
    prev: List[float]
    motion: List[float]
    yaw: float
    pitch: float = 0.0
    on_ground: bool = True
    sprinting: bool = False
    server_sprint_state: bool = False
    forward: bool = True
    back: bool = False
    sprint_key: bool = False
    health: float = 20.0
    hurt_time: int = 0
    hurt_resistant: int = 0
    last_sent: Optional[Tuple[float, float, float, float, float]] = None
    next_attack_tick: int = 10
    opp_raw: Optional[List[int]] = None
    opp_seen: bool = False
    wtap_release_at: Optional[int] = None
    tick: int = 0
    jump_ticks: int = 0
    tick_ns: float = 0.0
    pending_velocity: List[Tuple[int, int, int]] = field(default_factory=list)


class _Sim:
    def __init__(self, cfg: PairSimConfig, out_dir: str) -> None:
        self.cfg = cfg
        self.out_dir = out_dir
        self.rng = random.Random(cfg.seed)
        self.ref = resolve_reference(cfg.reference)
        self.params = self.ref.DEFAULTS if cfg.params is None else cfg.params
        self.selenium = cfg.reference.startswith("selenium")
        # a module outside REFERENCES (e.g. a blind formula, given by name): its own output decides
        # the wire, LpVec3 through ViaBackwards when it carries one, else the 1.8 S12
        self.wire_from_output = cfg.reference not in REFERENCES
        self.needs_sync = self.selenium if cfg.needs_sync is None else cfg.needs_sync
        # A module outside REFERENCES says through its output which server it runs on: a hit
        # that carries an LpVec3 is handled by a 26.4-based server, whose hurt path leaves the
        # victim's needsSync set (reference/_selenium.py), so the tracker sends the follow-up
        # velocity. HitOutput has no other field for it.
        self.auto_sync = cfg.needs_sync is None and self.wire_from_output
        self.lp_wire = self.selenium
        self.T0 = cfg.world_age0
        self.base_ns = 2_000 * NS  # server time of tick T0
        self.keys = ("A", "B")
        idx = {"A": 0, "B": 1}
        self.idx = idx
        # network
        self.d_up = {}
        self.d_down = {}
        for k in self.keys:
            rtt = 2.0 * cfg.latency_ms[idx[k]] * NS
            self.d_up[k] = rtt * cfg.upstream_share[idx[k]]
            self.d_down[k] = rtt - self.d_up[k]
        self.jit = {k: cfg.jitter_ms[idx[k]] * NS for k in self.keys}
        self.last_arrival_down = {k: 0.0 for k in self.keys}
        self.last_arrival_up = {k: 0.0 for k in self.keys}
        self.burst_jitter: Dict[Tuple[str, int, int], float] = {}
        self._in_tick: Dict[Tuple[str, int], int] = {}
        # players: A at x=0, B at x=3 facing each other
        spawn = {"A": [0.5, GROUND_Y, 0.5], "B": [3.5, GROUND_Y, 0.5]}
        self.sp = {k: _ServerPlayer(k, ENTITY_ID[k], list(spawn[k]), kb_level=cfg.knockback_level[idx[k]])
                   for k in self.keys}
        self.sp["A"].tracker_phase, self.sp["B"].tracker_phase = 0, 1
        self.sp["A"].keepalive_phase, self.sp["B"].keepalive_phase = 7, 23
        self.join_tick = {"A": self.T0 + 2, "B": self.T0 + 13}
        self.cp: Dict[str, _ClientPlayer] = {}
        for k in self.keys:
            o = "B" if k == "A" else "A"
            yaw = _facing(spawn[k], spawn[o])
            self.cp[k] = _ClientPlayer(k, ENTITY_ID[k], list(spawn[k]), list(spawn[k]), [0.0, 0.0, 0.0], yaw,
                                       sprint_key=cfg.sprint[idx[k]] in ("hold", "wtap"))
            self.sp[k].yaw = yaw
        # files
        self.drift = {k: cfg.clock_drift_ppm[idx[k]] * 1e-6 for k in self.keys}
        self.writers: Dict[str, _FileWriter] = {}
        self.client_phase = {k: self.rng.uniform(0.05, 0.95) * TICK_NS for k in self.keys}
        self.wall0_ms = cfg.wall_clock_ms
        self.clock_err_ms = {"A": 3.0, "B": -7.0}
        # queues
        self.server_inbox: List[Tuple[float, int, str, str, bytes, int, Any]] = []
        self.client_inbox: Dict[str, List[Tuple[float, int, int, bytes, int]]] = {k: [] for k in self.keys}
        self._n = 0
        self.s32_action = -1
        self.next_entity = 500
        self.objects: Dict[int, Dict[str, Any]] = {}
        # truth
        self.rx_truth: Dict[str, Dict[int, int]] = {k: {} for k in self.keys}  # rid -> send tick
        self.tx_truth: Dict[str, Dict[int, Optional[int]]] = {k: {} for k in self.keys}  # rid -> proc tick
        self.hits: List[Dict[str, Any]] = []
        self.other_velocity: List[Dict[str, Any]] = []
        self.attempt_by_rid: Dict[Tuple[str, int], Dict[str, Any]] = {}
        self.hit_events: List[Tuple[int, str]] = []
        self._schedule_extras()

    # -- helpers ------------------------------------------------------------------------

    def server_ns(self, T: int) -> float:
        return self.base_ns + (T - self.T0) * TICK_NS

    def other(self, k: str) -> str:
        return "B" if k == "A" else "A"

    def _schedule_extras(self) -> None:
        cfg = self.cfg
        self.extra_events: Dict[int, List[Tuple[str, Any]]] = {}
        lo, hi = self.T0 + 120, self.T0 + cfg.duration_ticks - 60
        if hi <= lo:
            return
        for i in range(cfg.projectile_hits):
            T = self.rng.randint(lo, hi)
            kind = "snowball" if i % 2 == 0 else "fishing_rod"
            self.extra_events.setdefault(T, []).append(("spawn", kind))
        for _ in range(cfg.explosions):
            T = self.rng.randint(lo, hi)
            self.extra_events.setdefault(T, []).append(("explosion", None))

    # -- network ------------------------------------------------------------------------

    def send_to_client(self, k: str, T: int, phase_ms: float, data: bytes) -> None:
        """A clientbound packet sent in tick T, `phase_ms` into the tick."""
        if self.cp_joined_tick(k) is None or T < self.join_tick[k]:
            return
        self._n += 1
        ckey = (k, T)
        self._in_tick[ckey] = self._in_tick.get(ckey, 0) + 1
        send = self.server_ns(T) + phase_ms * NS + self._in_tick[ckey] * 2_000
        key = (k, T, int(phase_ms))
        j = self.burst_jitter.get(key)
        if j is None:
            j = abs(self.rng.gauss(0.0, self.jit[k]))
            self.burst_jitter[key] = j
        arrival = send + self.d_down[k] + j
        arrival = max(arrival, self.last_arrival_down[k] + 5_000)
        self.last_arrival_down[k] = arrival
        wr = self.writers[k]
        rid = wr.add(arrival, enc.NET_RX, enc.net_rx_payload(data), tick=None)
        self.rx_truth[k][rid] = T
        heapq.heappush(self.client_inbox[k], (arrival, self._n, rid, data, T))

    def cp_joined_tick(self, k: str) -> Optional[int]:
        return self.join_tick.get(k)

    def send_to_server(self, k: str, t_send: float, data: bytes, thread: int = 0, meta: Any = None) -> int:
        self._n += 1
        arrival = t_send + self.d_up[k] + abs(self.rng.gauss(0.0, self.jit[k]))
        arrival = max(arrival, self.last_arrival_up[k] + 5_000)
        self.last_arrival_up[k] = arrival
        rid = self.writers[k].add(t_send, enc.NET_TX, enc.net_tx_payload(data, thread=thread))
        self.tx_truth[k][rid] = None
        heapq.heappush(self.server_inbox, (arrival, self._n, k, "pkt", data, rid, meta))
        return rid

    # -- server -------------------------------------------------------------------------

    def server_tick(self, T: int) -> None:
        cfg = self.cfg
        s = self.server_ns(T)
        # joins
        for k in self.keys:
            if T == self.join_tick[k]:
                self._join(k, T)
        # jobs: packets that arrived before the tick start
        deferred = []
        while self.server_inbox and self.server_inbox[0][0] <= s:
            item = heapq.heappop(self.server_inbox)
            arrival, n, k, kind, data, rid, meta = item
            if data[0] == 0x02 and cfg.attack_tick_modulo > 1 and T % cfg.attack_tick_modulo != 1:
                deferred.append(item)
                continue
            self.tx_truth[k][rid] = T
            self._current_arrival = arrival
            self._handle(k, data, rid, meta, T)
        for item in deferred:
            heapq.heappush(self.server_inbox, item)
        # world: time update
        if (T - self.T0) % 20 == 0:
            for k in self.keys:
                self.send_to_client(k, T, 1.0, P.s03(T, T))
        for ev, arg in self.extra_events.get(T, ()):
            self._extra(ev, arg, T)
        for oid, obj in list(self.objects.items()):
            if obj.get("hit_tick") == T:
                self._object_hit(oid, obj, T)
        # tracker pass
        self._tracker(T)
        # network phase
        for k in self.keys:
            sp = self.sp[k]
            if T < self.join_tick[k]:
                continue
            if (T - self.join_tick[k]) % 41 == sp.keepalive_phase % 41 and T > self.join_tick[k]:
                kid = int(self.server_ns(T) / NS + 987_654) & 0x7FFFFFFF
                sp.keepalive_pending = (kid, self.server_ns(T) + 4 * NS)
                self.send_to_client(k, T, 4.0, P.s00(kid))
            if cfg.s32_per_tick:
                self.send_to_client(k, T, 4.5, P.s32(_i16(self.s32_action)))
            if cfg.s38_interval and (T - self.T0) % cfg.s38_interval == 0 and T > self.join_tick[k]:
                self.send_to_client(k, T, 4.2, P.s38_latency(
                    [(UUIDS[x], self.sp[x].ping) for x in self.keys if T >= self.join_tick[x]]))
        if cfg.s32_per_tick:
            self.s32_action -= 1
            if self.s32_action < -32768:
                self.s32_action = -1

    def _join(self, k: str, T: int) -> None:
        sp = self.sp[k]
        self.writers[k] = _FileWriter(k, int(self.server_ns(T) - 1 * NS), self.drift[k])
        self.send_to_client(k, T, 0.2, P.s01(sp.eid))
        present = [x for x in self.keys if self.join_tick[x] <= T]
        self.send_to_client(k, T, 0.3, P.s38_add([(UUIDS[x], NAMES[x], self.sp[x].ping) for x in present]))
        self.send_to_client(k, T, 0.31, P.s06(20.0))
        o = self.other(k)
        if self.join_tick[o] < T:
            self._spawn_for(k, o, T)
            self.send_to_client(o, T, 0.35, P.s38_add([(UUIDS[k], NAMES[k], 0)]))
            self._spawn_for(o, k, T)

    def _spawn_for(self, viewer: str, k: str, T: int) -> None:
        sp = self.sp[k]
        raw = _raw(sp.pos)
        sp.tracked_raw = raw
        sp.tracked_yaw = _angle(sp.yaw)
        self.send_to_client(viewer, T, 0.4, P.s0c(sp.eid, UUIDS[k], raw, sp.yaw, SWORD, self._flags(sp)))
        self.send_to_client(viewer, T, 0.41, P.s04(sp.eid, SWORD, sp.kb_level))

    def _flags(self, sp: _ServerPlayer) -> int:
        return 0x08 if sp.sprinting else 0

    def _handle(self, k: str, data: bytes, rid: int, meta: Any, T: int) -> None:
        sp = self.sp[k]
        pid = data[0]
        if pid in (0x03, 0x04, 0x05, 0x06):
            self._movement(sp, meta, rid)
        elif pid == 0x0B:
            sp.sprinting = meta == "start"
            sp.meta_dirty = True
        elif pid == 0x0A:
            o = self.other(k)
            self.send_to_client(o, T, 0.5, P.s0b(sp.eid, 0))
        elif pid == 0x02:
            self._attack(k, rid, meta, T)
        elif pid == 0x00:
            if sp.keepalive_pending and meta == sp.keepalive_pending[0]:
                arrival_ns = self._current_arrival
                rtt = int((arrival_ns - sp.keepalive_pending[1]) / NS)
                sp.ping = (sp.ping * 3 + rtt) // 4
                sp.keepalive_pending = None

    def _movement(self, sp: _ServerPlayer, m: Dict[str, Any], rid: int) -> None:
        # PlayerConnection.a(PacketPlayInFlying) of Spigot 1.8.8, for a player on flat ground at
        # GROUND_Y (PLAN 2.5). Order: player.l() runs the zero-input physics on the server's copy
        # of the motion (EntityLiving.m, then g(0, 0) with its move(mot) from the last reported
        # position); setLocation takes the new yaw; then bF() (jump) if the player was on the
        # ground after that move and the packet leaves the ground with dy > 0; the reported
        # position replaces the server's at the end.
        mo = sp.motion
        new_ground = m["onGround"]
        # EntityLiving.m(): every component below 0.005 in magnitude becomes 0 (players are
        # server-world entities, so there is no 0.98 damping there).
        for i in range(3):
            if abs(mo[i]) < 0.005:
                mo[i] = 0.0
        # EntityLiving.g(0, 0): friction factor from the on-ground flag of the previous packet
        # (frictionFactor * 0.91F in float; 0.91F in the air), read before the move.
        friction = SERVER_GROUND_FRICTION if sp.on_ground else SERVER_AIR_FRICTION
        # Entity.move(motX, motY, motZ): moving down into the ground is a vertical collision,
        # Block.a(World, Entity) sets motY = 0, and onGround becomes true.
        collided_down = mo[1] < 0.0 and sp.pos[1] + mo[1] < GROUND_Y
        if collided_down:
            mo[1] = 0.0
        mo[1] -= GRAVITY
        mo[1] *= DRAG
        mo[0] *= friction
        mo[2] *= friction
        # setLocation(o, p, q, yaw, pitch): the yaw is stored as yaw % 360F (setYawPitch).
        if m.get("look") is not None:
            sp.yaw, sp.pitch = m["look"]
            sp.last_look_rid = rid
        if m.get("pos") is not None:
            dy = m["pos"][1] - sp.pos[1]
            if collided_down and not new_ground and dy > 0:
                # EntityLiving.bF(): motY = 0.42F; sprint: motX -= sin(yaw * 0.017453292F) * 0.2F
                mo[1] = JUMP
                if sp.sprinting:
                    a = legacy_server_yaw(sp.yaw) * f32(0.017453292)
                    mo[0] -= widen(legacy_sin(a) * f32(0.2))
                    mo[2] += widen(legacy_cos(a) * f32(0.2))
        if m.get("pos") is not None:
            sp.pos = list(m["pos"])
            sp.last_pos_rid = rid
        sp.on_ground = new_ground
        sp.moves_processed += 1
        sp.last_move_rid = rid
        if sp.no_damage_ticks > 0:
            sp.no_damage_ticks -= 1

    def _attack(self, k: str, rid: int, meta: Dict[str, Any], T: int) -> None:
        cfg = self.cfg
        a = self.sp[k]
        o = self.other(k)
        v = self.sp[o]
        attempt = self.attempt_by_rid[(k, rid)]
        attempt["server_tick"] = T
        attempt["victim_no_damage_ticks"] = v.no_damage_ticks
        if v.no_damage_ticks > 10:
            attempt["accepted"] = False
            attempt["reason"] = "invulnerable"
            return
        hit = HitInputs(
            attacker_x=a.pos[0], attacker_y=a.pos[1], attacker_z=a.pos[2],
            attacker_yaw=float(self.ref.server_yaw(float(f32(a.yaw)))),
            attacker_sprinting=a.sprinting, knockback_level=a.kb_level,
            victim_x=v.pos[0], victim_y=v.pos[1], victim_z=v.pos[2],
            victim_motion_x=v.motion[0], victim_motion_y=v.motion[1], victim_motion_z=v.motion[2],
            victim_on_ground=v.on_ground,
            degenerate_draws=tuple(self.rng.random() for _ in range(16)),
        )
        out = self.ref.apply(hit, self.params)
        attempt["accepted"] = True
        attempt["reason"] = None
        attempt["hit_inputs"] = asdict(hit)
        attempt["velocity"] = list(out.velocity)
        attempt["victim_last_move_rid"] = v.last_move_rid
        attempt["victim_moves_processed"] = v.moves_processed
        attempt["attacker_last_pos_rid"] = a.last_pos_rid
        attempt["attacker_last_look_rid"] = a.last_look_rid
        attempt["server_sprint"] = a.sprinting
        v.no_damage_ticks = 20
        v.health -= 1.0
        v.last_damage_tick = T
        if self.wire_from_output:
            s12 = via_backwards_s12(out.lp_vec3) if out.lp_vec3 is not None else out.s12
            if out.lp_vec3 is not None:
                self.lp_wire = True
        else:
            s12 = via_backwards_s12(out.lp_vec3) if self.selenium else out.s12
        attempt["s12"] = list(s12)
        # damageEntity broadcasts the hurt status before attack() sends the velocity
        attempt["s1a_rid_victim"] = self._send_tracked(o, T, 0.6, P.s1a(v.eid, 2))
        attempt["s1a_rid_attacker"] = self._send_tracked(k, T, 0.6, P.s1a(v.eid, 2))
        if out.packet_sent:
            attempt["s12_rid"] = self._send_tracked(o, T, 0.61, P.s12(v.eid, s12))
        self.send_to_client(o, T, 0.62, P.s06(max(v.health, 1.0)))
        v.motion = list(out.victim_motion_after)
        # EntityHuman.attack: this.motX *= 0.6D; this.motZ *= 0.6D (the server's copy of the
        # attacker's motion; Selenium: attackerSlowdown).
        a.motion[0] *= out.attacker_motion_multiplier
        a.motion[2] *= out.attacker_motion_multiplier
        if out.attacker_sprint_cleared:
            if a.sprinting:
                a.meta_dirty = True
            a.sprinting = False
        if self.needs_sync or (self.auto_sync and out.lp_vec3 is not None):
            v.pending_sync = True
            v.sync_attempt = attempt
        self.hit_events.append((T, o))

    def _send_tracked(self, k: str, T: int, phase: float, data: bytes) -> int:
        self.send_to_client(k, T, phase, data)
        return self.writers[k].items[-1][5] if k in self.writers else -1

    def _extra(self, ev: str, arg: Any, T: int) -> None:
        v = self.sp["B"]
        if ev == "spawn":
            oid = self.next_entity
            self.next_entity += 1
            a = self.sp["A"]
            raw = _raw([a.pos[0], a.pos[1] + EYE, a.pos[2]])
            if arg == "snowball":
                data = P.s0e(oid, 61, raw, 0, (0, 0, 0))
            else:
                data = P.s0e(oid, 90, raw, a.eid, (0, 0, 0))
            for k in self.keys:
                self.send_to_client(k, T, 1.5, data)
            self.objects[oid] = {"kind": arg, "hit_tick": T + 3, "spawn_tick": T}
        elif ev == "explosion":
            if v.no_damage_ticks > 10:
                return
            push = (0.3 * self.rng.choice((-1, 1)), 0.25, 0.2)
            v.motion = [v.motion[0] + push[0], v.motion[1] + push[1], v.motion[2] + push[2]]
            v.no_damage_ticks = 20
            ev_truth = {"cause": "explosion", "server_tick": T, "victim": "B"}
            ev_truth["s27_rid"] = self._send_tracked("B", T, 1.6, P.s27(
                (v.pos[0] + 2.0, v.pos[1], v.pos[2]), 3.0, push))
            ev_truth["s1a_rid"] = self._send_tracked("B", T, 1.61, P.s1a(v.eid, 2))
            self.send_to_client("A", T, 1.61, P.s1a(v.eid, 2))
            vel = s12_encode(*v.motion)
            ev_truth["s12"] = list(vel)
            # tracker pass: own metadata (health) before the velocity (EntityTrackerEntry.track)
            self.send_to_client("B", T, 3.19, P.s1c(v.eid, self._flags(v)))
            ev_truth["s12_rid"] = self._send_tracked("B", T, 3.2, P.s12(v.eid, vel))
            self.other_velocity.append(ev_truth)

    def _object_hit(self, oid: int, obj: Dict[str, Any], T: int) -> None:
        v = self.sp["B"]
        if v.no_damage_ticks > 10:
            obj["hit_tick"] = T + 2
            return
        v.no_damage_ticks = 20
        mo = v.motion
        d = (-0.7, -0.7)
        n = math.hypot(*d)
        mo[0] = mo[0] / 2 - d[0] / n * 0.4
        mo[1] = min(mo[1] / 2 + 0.4, 0.4000000059604645)
        mo[2] = mo[2] / 2 - d[1] / n * 0.4
        ev = {"cause": obj["kind"], "server_tick": T, "victim": "B", "object_id": oid}
        ev["s1a_rid"] = self._send_tracked("B", T, 1.7, P.s1a(v.eid, 2))
        self.send_to_client("A", T, 1.7, P.s1a(v.eid, 2))
        vel = s12_encode(*mo)
        ev["s12"] = list(vel)
        self.send_to_client("B", T, 3.19, P.s1c(v.eid, self._flags(v)))
        ev["s12_rid"] = self._send_tracked("B", T, 3.2, P.s12(v.eid, vel))
        if obj["kind"] == "snowball":
            for k in self.keys:
                self.send_to_client(k, T, 3.3, P.s13([oid]))
            del self.objects[oid]
        else:
            obj["hit_tick"] = None
        self.other_velocity.append(ev)

    def _tracker(self, T: int) -> None:
        for k in self.keys:
            sp = self.sp[k]
            o = self.other(k)
            if T < self.join_tick[k] or T < self.join_tick[o] or sp.tracked_raw is None:
                if sp.meta_dirty and T >= self.join_tick[k]:
                    self.send_to_client(k, T, 3.0, P.s1c(sp.eid, self._flags(sp)))
                    sp.meta_dirty = False
                continue
            if (T % 2) == sp.tracker_phase:
                raw = _raw(sp.pos)
                yaw, pitch = _angle(sp.yaw), _angle(sp.pitch)
                d = tuple(raw[i] - sp.tracked_raw[i] for i in range(3))
                moved = any(d)
                looked = (yaw, pitch) != (sp.tracked_yaw, sp.tracked_pitch)
                if max(abs(x) for x in d) >= 128:
                    self.send_to_client(o, T, 3.0, P.s18(sp.eid, raw, yaw, pitch, sp.on_ground))
                elif moved and looked:
                    self.send_to_client(o, T, 3.0, P.s17(sp.eid, d, yaw, pitch, sp.on_ground))
                elif moved:
                    self.send_to_client(o, T, 3.0, P.s15(sp.eid, d, sp.on_ground))
                elif looked:
                    self.send_to_client(o, T, 3.0, P.s16(sp.eid, yaw, pitch, sp.on_ground))
                if looked:
                    self.send_to_client(o, T, 3.01, P.s19(sp.eid, yaw))
                sp.tracked_raw, sp.tracked_yaw, sp.tracked_pitch = raw, yaw, pitch
            if sp.meta_dirty:
                for x in (o, k):
                    self.send_to_client(x, T, 3.02, P.s1c(sp.eid, self._flags(sp)))
                sp.meta_dirty = False
            if sp.pending_sync:
                sp.pending_sync = False
                mot = tuple(sp.motion)
                last = sp.last_sync_motion
                if last is None or sum((mot[i] - last[i]) ** 2 for i in range(3)) > 1e-7:
                    sp.last_sync_motion = mot
                    vel = via_backwards_s12(lp_vec3_pack(*mot)) if self.lp_wire else s12_encode(*mot)
                    att = sp.sync_attempt
                    rids = {}
                    if "victim" in self.cfg.needs_sync_to:
                        rids["victim"] = self._send_tracked(k, T, 3.03, P.s12(sp.eid, vel))
                    if "attacker" in self.cfg.needs_sync_to:
                        rids["attacker"] = self._send_tracked(o, T, 3.03, P.s12(sp.eid, vel))
                    if att is not None:
                        att.setdefault("follow_ups", []).append({"server_tick": T, "s12": list(vel), "rids": rids})

    # -- clients -------------------------------------------------------------------------

    def client_tick(self, k: str, t: float) -> None:
        cfg = self.cfg
        c = self.cp[k]
        wr = self.writers[k]
        c.tick += 1
        wr.tick = c.tick
        o = self.other(k)
        # Packets received before this tick are applied in the frame before it.
        inbox = self.client_inbox[k]
        apply_t = t - 0.2 * NS
        i = 0
        while inbox and inbox[0][0] <= apply_t:
            arrival, n, rid, data, T = heapq.heappop(inbox)
            if data[0] != 0x00:  # S00 is handled on the network thread: no apply records
                self._client_apply(k, c, data, rid, apply_t + i * 1_000)
                i += 1
        wr.add(t, enc.TICK_START, enc.tick_payload(0b111100, 1, 0.0, 1.0))
        if c.tick == 1:
            sp = self.sp[k]
            wr.add(t + 1_000, enc.SELF_INFO, enc.self_info_payload(sp.eid, UUIDS[k][0], UUIDS[k][1], NAMES[k], 0, 0, 2))
            wr.add(t + 2_000, enc.WORLD, enc.world_payload(True, 0))
            if c.opp_seen:
                wr.add(t + 3_000, enc.ENTITY_JOIN, enc.entity_join_payload(
                    ENTITY_ID[o], UUIDS[o][0], UUIDS[o][1], NAMES[o]))
        idx = self.idx[k]
        mode = cfg.sprint[idx]
        opp = None
        if c.opp_raw is not None:
            opp = [c.opp_raw[0] / 32.0, c.opp_raw[1] / 32.0, c.opp_raw[2] / 32.0]
        dist = math.hypot(opp[0] - c.pos[0], opp[2] - c.pos[2]) if opp else 99.0
        # aim and movement intent
        if opp:
            c.yaw = _facing(c.pos, opp) + self.rng.gauss(0.0, 4.0)
        c.forward = dist > 2.2
        c.back = dist < 1.4  # step back when the two overlap (there is no entity collision here)
        if mode == "wtap" and c.wtap_release_at is not None and c.tick == c.wtap_release_at:
            c.forward = False
        c.sprint_key = mode in ("hold", "wtap")
        # attack (before the movement of the tick)
        attacking = (k in cfg.attackers and opp is not None and c.tick >= c.next_attack_tick
                     and dist <= cfg.reach and c.tick > 5)
        if attacking:
            self._client_attack(k, c, t, opp, dist)
            cad = cfg.cadence_ticks[idx] + self.rng.randint(-cfg.cadence_jitter, cfg.cadence_jitter)
            c.next_attack_tick = c.tick + max(1, cad)
            if mode == "wtap":
                c.wtap_release_at = c.next_attack_tick - 2
        # PLAYER_PRE
        wr.add(t + 20_000, enc.PLAYER_PRE, self._state_payload(c, pre=True))
        self._client_move(c, mode)
        wr.add(t + 30_000, enc.PLAYER_POST, self._post_payload(c))
        # C0B
        if c.sprinting != c.server_sprint_state:
            c.server_sprint_state = c.sprinting
            self.send_to_server(k, t + 35_000, P.c0b(c.eid, 3 if c.sprinting else 4), meta="start" if c.sprinting else "stop")
        # movement packet
        x, y, z = c.pos
        prev = c.last_sent
        moved = prev is None or (x - prev[0]) ** 2 + (y - prev[1]) ** 2 + (z - prev[2]) ** 2 > 9e-4 or c.tick % 20 == 0
        looked = prev is None or (c.yaw, c.pitch) != (prev[3], prev[4])
        yawf, pitchf = float(f32(c.yaw)), float(f32(c.pitch))
        m: Dict[str, Any] = {"onGround": c.on_ground, "pos": None, "look": None}
        if moved and looked:
            data = P.c06(x, y, z, yawf, pitchf, c.on_ground)
            m["pos"], m["look"] = (x, y, z), (yawf, pitchf)
        elif moved:
            data = P.c04(x, y, z, c.on_ground)
            m["pos"] = (x, y, z)
        elif looked:
            data = P.c05(yawf, pitchf, c.on_ground)
            m["look"] = (yawf, pitchf)
        else:
            data = P.c03(c.on_ground)
        if moved or looked:
            c.last_sent = (x if moved else prev[0], y if moved else prev[1], z if moved else prev[2],
                           c.yaw if looked else prev[3], c.pitch if looked else prev[4])
        self.send_to_server(k, t + 40_000, data, meta=m)
        wr.add(t + 50_000, enc.TICK_END, enc.tick_payload(0b111100, 1, 0.0, 1.0))
        if c.tick % 20 == 1:
            wall = self.wall0_ms + t / NS + self.clock_err_ms[k]
            wr.add(t + 51_000, enc.CLOCK, enc.i64(int(wall)))
        if c.hurt_time > 0:
            c.hurt_time -= 1
        if c.hurt_resistant > 0:
            c.hurt_resistant -= 1

    def _client_attack(self, k: str, c: _ClientPlayer, t: float, opp: List[float], dist: float) -> None:
        wr = self.writers[k]
        o = self.other(k)
        tid = ENTITY_ID[o]
        eye = (c.pos[0], c.pos[1] + EYE, c.pos[2])
        hit = (opp[0], opp[1] + 1.0, opp[2])
        wr.add(t + 10_000, enc.CLICK, enc.click_payload(0, 1, 0, 0, 3, tid, (0, 0, 0), 255, hit, eye,
                                                        c.yaw, c.yaw, c.pitch, 3.0))
        self.send_to_server(k, t + 11_000, P.c0a(), meta=None)
        kb = self.cfg.knockback_level[self.idx[k]]
        flags = (1 if c.sprinting else 0) | (2 if c.on_ground else 0) | (128 if c.server_sprint_state else 0)
        wr.add(t + 12_000, enc.ATTACK, enc.attack_payload(
            tid, 1, flags, c.motion, 0.0, c.yaw, c.pitch, SWORD, 0, kb, 0, 1.0, 0.0, opp, opp, opp, 0, 0, 0,
            20.0, hit, dist))
        rid = self.send_to_server(k, t + 13_000, P.c02(tid), meta={"target": o})
        attempt = {"attacker": k, "victim": o, "c02_rid": rid, "client_tick": c.tick,
                   "client_sprinting": c.sprinting, "accepted": None, "server_tick": None}
        self.attempt_by_rid[(k, rid)] = attempt
        self.hits.append(attempt)
        if c.sprinting or kb > 0:
            c.motion[0] *= 0.6
            c.motion[2] *= 0.6
            c.sprinting = False
        wr.add(t + 14_000, enc.ATTACK_RESULT, enc.attack_result_payload(tid, c.motion, 1 if c.sprinting else 0))

    def _client_move(self, c: _ClientPlayer, mode: str) -> None:
        cfg = self.cfg
        c.prev = list(c.pos)
        # sprint logic (sprint key held: on whenever moving forward)
        if c.forward and c.sprint_key:
            c.sprinting = True
        if not c.forward:
            c.sprinting = False
        if c.on_ground and self.rng.random() < cfg.jump_probability:
            c.motion[1] = JUMP
            if c.sprinting:
                a = math.radians(c.yaw)
                c.motion[0] -= math.sin(a) * 0.2
                c.motion[2] += math.cos(a) * 0.2
            c.jump_ticks = 10
        friction = GROUND_FRICTION if c.on_ground else AIR_FRICTION
        speed = 0.1 * (1.3 if c.sprinting else 1.0)
        accel = speed * (0.16277136 / (friction ** 3)) if c.on_ground else (0.026 if c.sprinting else 0.02)
        if c.forward or c.back:
            fwd = 0.98 if c.forward else -0.98
            a = math.radians(c.yaw)
            c.motion[0] += -math.sin(a) * fwd * accel
            c.motion[2] += math.cos(a) * fwd * accel
        c.pos[0] += c.motion[0]
        c.pos[1] += c.motion[1]
        c.pos[2] += c.motion[2]
        if c.pos[1] <= GROUND_Y:
            c.pos[1] = GROUND_Y
            c.motion[1] = 0.0
            c.on_ground = True
        else:
            c.on_ground = False
        c.motion[1] = (c.motion[1] - GRAVITY) * DRAG
        c.motion[0] *= friction
        c.motion[2] *= friction
        if c.jump_ticks > 0:
            c.jump_ticks -= 1

    def _client_apply(self, k: str, c: _ClientPlayer, data: bytes, rid: int, t: float) -> None:
        wr = self.writers[k]
        rid_ref = rid
        wr.add(t, enc.PKT_APPLY_BEGIN, lambda seqs, r=rid_ref: enc.apply_payload(seqs[r]))
        pid = data[0]
        o = self.other(k)
        if pid == 0x12:
            eid, vel = _parse_s12(data)
            if eid == c.eid:
                c.motion = [vel[0] / 8000.0, vel[1] / 8000.0, vel[2] / 8000.0]
        elif pid == 0x0C:
            raw = _parse_s0c_raw(data)
            c.opp_raw = list(raw)
            c.opp_seen = True
        elif pid in (0x15, 0x17):
            d = (_sb(data[2]), _sb(data[3]), _sb(data[4]))
            if c.opp_raw is not None:
                for i in range(3):
                    c.opp_raw[i] += d[i]
        elif pid == 0x18:
            raw = tuple(int.from_bytes(data[2 + 4 * i:6 + 4 * i], "big", signed=True) for i in range(3))
            c.opp_raw = list(raw)
        elif pid == 0x1A:
            eid = int.from_bytes(data[1:5], "big", signed=True)
            if eid == c.eid and data[5] == 2:
                c.hurt_time = 10
                c.hurt_resistant = 20
        elif pid == 0x1C:
            eid = data[1]
            if eid == c.eid:
                flags = data[3]
                c.sprinting = bool(flags & 0x08)  # the client applies the echo to itself
        wr.add(t + 500, enc.PKT_APPLY_END, lambda seqs, r=rid_ref: enc.apply_payload(seqs[r]))

    def _state_payload(self, c: _ClientPlayer, pre: bool) -> bytes:
        flags = (1 if c.on_ground else 0) | (8 if c.sprinting else 0)
        return enc.player_pre_payload(
            c.eid, c.pos, c.prev, c.motion, c.yaw, c.pitch, c.yaw, c.yaw, c.pitch, flags, 0.0, c.health,
            c.hurt_time, 10, c.hurt_resistant, 0, 0.98 if c.forward else 0.0, 0.0)

    def _post_payload(self, c: _ClientPlayer) -> bytes:
        flags = (1 if c.on_ground else 0) | (8 if c.sprinting else 0)
        block = enc.player_state_block(
            c.eid, c.pos, c.prev, c.motion, c.yaw, c.pitch, c.yaw, c.yaw, c.pitch, flags, 0.0, c.health,
            c.hurt_time, 10, c.hurt_resistant, 0, 0.98 if c.forward else 0.0, 0.0)
        kb = self.cfg.knockback_level[self.idx[c.key]]
        return enc.player_post_payload(
            block, 1.0 if c.forward else 0.0, 0.0, 4 if c.sprint_key else 0, 0, 0, 0.02, 0.1, 0.1, 0.0, 20,
            0.6, c.pos[1], 2, 0.6, 0, 0, 0, SWORD, 0, [(19, kb)] if kb else [], [], 0,
            c.last_sent[:3] if c.last_sent else c.pos, c.yaw, c.pitch,
            1 if c.server_sprint_state else 0, -1)

    # -- driver --------------------------------------------------------------------------

    def run(self) -> SimResult:
        cfg = self.cfg
        events: List[Tuple[float, int, str, Any]] = []
        end_T = self.T0 + cfg.duration_ticks
        for T in range(self.T0, end_T + 1):
            heapq.heappush(events, (self.server_ns(T), 0, "server", T))
        for k in self.keys:
            start = self.server_ns(self.join_tick[k]) + 2 * TICK_NS + self.client_phase[k]
            step = TICK_NS / (1.0 + self.drift[k])
            n = int((self.server_ns(end_T) - start) / step) - 2
            for i in range(n):
                heapq.heappush(events, (start + i * step, 1, k, None))
        while events:
            t, kind, who, arg = heapq.heappop(events)
            # keep-alive answers go out on the network thread at the arrival time
            self._answer_keepalives(t)
            if who == "server":
                self.server_tick(arg)
            else:
                self.client_tick(who, t)
        return self._finish()

    def _answer_keepalives(self, now: float) -> None:
        for k in self.keys:
            inbox = self.client_inbox[k]
            # Look at keep-alives that arrived before `now` and were not answered yet.
            for item in list(inbox):
                arrival, n, rid, data, T = item
                if data[0] == 0x00 and arrival <= now and (k, rid) not in self._answered:
                    self._answered.add((k, rid))
                    kid = _parse_varint(data, 1)[0]
                    self._ka_send(k, arrival + 20_000, kid)

    _answered: set = set()

    def _ka_send(self, k: str, t: float, kid: int) -> None:
        self._n += 1
        arrival = t + self.d_up[k] + abs(self.rng.gauss(0.0, self.jit[k]))
        arrival = max(arrival, self.last_arrival_up[k] + 5_000)
        self.last_arrival_up[k] = arrival
        rid = self.writers[k].add(t, enc.NET_TX, enc.net_tx_payload(P.c00(kid), thread=1))
        self.tx_truth[k][rid] = None
        heapq.heappush(self.server_inbox, (arrival, self._n, k, "ka", P.c00(kid), rid, kid))

    def _finish(self) -> SimResult:
        cfg = self.cfg
        paths = {}
        seqs: Dict[str, Dict[int, int]] = {}
        for k in self.keys:
            wr = self.writers[k]
            header = {
                "recordingId": str(_uuid.UUID(int=self.rng.getrandbits(128), version=4)),
                "createdUnixMs": int(self.wall0_ms + wr.start_ns / NS + self.clock_err_ms[k]),
                "modVersion": "synth", "recordSchema": 1, "mcVersion": "1.8.9", "protocol": 47,
                "serverAddress": cfg.server_address, "startReason": "connect",
            }
            path = os.path.join(self.out_dir, "synth_%s_seed%d.prc" % (k, cfg.seed))
            seqs[k] = wr.write(path, header, cfg.compressed)
            paths[k] = path
        truth = self._truth(seqs)
        return SimResult(paths, truth, cfg)

    def _truth(self, seqs: Dict[str, Dict[int, int]]) -> Dict[str, Any]:
        def sq(k, rid):
            return None if rid is None or rid < 0 else seqs[k].get(rid)

        hits = []
        for h in self.hits:
            k, o = h["attacker"], h["victim"]
            e = {
                "attacker": k, "victim": o,
                "c02_seq": sq(k, h["c02_rid"]), "client_tick": h["client_tick"],
                "server_tick": h["server_tick"], "accepted": h["accepted"], "reason": h.get("reason"),
                "client_sprinting": h["client_sprinting"],
            }
            if h.get("accepted"):
                e.update({
                    "s12": h["s12"], "velocity": h["velocity"],
                    "s12_seq": sq(o, h.get("s12_rid")),
                    "s1a_seq_victim": sq(o, h["s1a_rid_victim"]),
                    "s1a_seq_attacker": sq(k, h["s1a_rid_attacker"]),
                    "hit_inputs": h["hit_inputs"], "server_sprint": h["server_sprint"],
                    "victim_last_move_seq": sq(o, h["victim_last_move_rid"]),
                    "victim_moves_processed": h["victim_moves_processed"],
                    "attacker_last_pos_seq": sq(k, h["attacker_last_pos_rid"]),
                    "attacker_last_look_seq": sq(k, h["attacker_last_look_rid"]),
                    "follow_ups": [{"server_tick": f["server_tick"], "s12": f["s12"],
                                    "seqs": {("victim" if r == "victim" else "attacker"):
                                             sq(o if r == "victim" else k, rid) for r, rid in f["rids"].items()}}
                                   for f in h.get("follow_ups", [])],
                })
            hits.append(e)
        other = []
        for ev in self.other_velocity:
            e = {key: v for key, v in ev.items() if not key.endswith("_rid")}
            for key, v in ev.items():
                if key.endswith("_rid"):
                    e[key[:-4] + "_seq"] = sq(ev["victim"], v)
            other.append(e)
        rx = {k: {seqs[k][rid]: T for rid, T in self.rx_truth[k].items()} for k in self.keys}
        tx = {k: {seqs[k][rid]: T for rid, T in self.tx_truth[k].items()} for k in self.keys}
        return {
            "hits": hits, "other_velocity": other, "rx_send_tick": rx, "tx_processing_tick": tx,
            "entity_ids": dict(ENTITY_ID), "names": dict(NAMES),
            "rtt_ms": {k: (self.d_up[k] + self.d_down[k]) / NS for k in self.keys},
            "server_ping": {k: self.sp[k].ping for k in self.keys},
        }


# ---------------------------------------------------------------------------- utilities

def resolve_reference(name: str):
    """A reference module by name: REFERENCES first, then analysis.reference.blind.<name>, then a
    dotted module path. The module is only imported, never inspected here."""
    if name in REFERENCES:
        return REFERENCES[name]
    import importlib
    for mod in ("analysis.reference.blind." + name, name):
        try:
            return importlib.import_module(mod)
        except ImportError:
            continue
    raise ValueError("unknown reference %r" % name)


def _i16(v: int) -> int:
    v &= 0xFFFF
    return v - 0x10000 if v > 0x7FFF else v


def _sb(b: int) -> int:
    return b - 256 if b > 127 else b


def _parse_varint(data: bytes, pos: int) -> Tuple[int, int]:
    value = shift = 0
    while True:
        b = data[pos]
        pos += 1
        value |= (b & 0x7F) << shift
        if b < 0x80:
            break
        shift += 7
    return value, pos


def _parse_s12(data: bytes) -> Tuple[int, Tuple[int, int, int]]:
    eid, pos = _parse_varint(data, 1)
    v = tuple(int.from_bytes(data[pos + 2 * i:pos + 2 + 2 * i], "big", signed=True) for i in range(3))
    return eid, v  # type: ignore[return-value]


def _parse_s0c_raw(data: bytes) -> Tuple[int, int, int]:
    eid, pos = _parse_varint(data, 1)
    pos += 16
    return tuple(int.from_bytes(data[pos + 4 * i:pos + 4 + 4 * i], "big", signed=True) for i in range(3))  # type: ignore


def _raw(pos: Sequence[float]) -> Tuple[int, int, int]:
    return (int(math.floor(pos[0] * 32.0)), int(math.floor(pos[1] * 32.0)), int(math.floor(pos[2] * 32.0)))


def _facing(frm: Sequence[float], to: Sequence[float]) -> float:
    return math.degrees(math.atan2(-(to[0] - frm[0]), to[2] - frm[2]))


def simulate_pair(config: Optional[PairSimConfig] = None, out_dir: str = ".") -> SimResult:
    """Runs the simulation and writes the two files into out_dir."""
    cfg = config or PairSimConfig()
    os.makedirs(out_dir, exist_ok=True)
    sim = _Sim(cfg, out_dir)
    sim._answered = set()
    return sim.run()


__all__ = ["PairSimConfig", "SimResult", "simulate_pair", "ENTITY_ID", "NAMES"]
