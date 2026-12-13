"""Pairing of two recordings of one fight (PLAN.md section 15); output format: docs/PAIR_FORMAT.md.

    result = pair_paths("a.prc", "b.prc")        # dict, the pair.json document
    result = pair_paths("a.prc", None)           # single-file (degraded) mode, PLAN 16.9

Steps:
  1. per file: load (analysis/recording.py) and server clock (analysis/clock.py);
  2. same-session check: server address, overlapping wall-clock ranges, each file's own player
     seen as a tracked player in the other;
  3. shared events (S1A, S0B, S13, S0C, S04 sent to both clients in one tick) verify the two
     clocks; a file without S03 anchors is shifted onto the other;
  4. per direction (attacker file -> victim file): attacks (C02 ATTACK on the victim's id) are
     matched to the victim's hurt velocities (own S12 with own S1A(2)) by a monotone alignment
     on server ticks; unmatched attacks are ``no_damage``, unmatched velocities are labelled
     by visible cause; Selenium's needsSync second S12 is attached as a follow-up;
  5. per hit, the inputs of PLAN 15.1 from the exact source, with the fallbacks of the other
     file only in single-file mode.
"""

from __future__ import annotations

import bisect
import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .clock import ClockModel, estimate_clock
from .recording import (MOVEMENT_TX, Packet, Rec, Recording, TrackedState, knockback_level_of, load)

PAIR_FORMAT = "prc-pair"
PAIR_VERSION = 1
TOOL_VERSION = "1.0"

DEFAULT_WINDOW_TICKS = 10
FOLLOW_UP_TICKS = 3  # an own S12 without S1A this many ticks after a hurt velocity is its follow-up
PROJECTILE_TYPES = {60: "arrow", 61: "snowball", 62: "egg", 65: "ender_pearl", 73: "potion",
                    75: "experience_bottle", 64: "small_fireball", 63: "large_fireball", 66: "wither_skull"}
FISHING_HOOK = 90


def _r(v: Optional[float], nd: int = 6) -> Optional[float]:
    if v is None:
        return None
    v = float(v)
    return round(v, nd) if math.isfinite(v) else None


def _phi(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


@dataclass
class FileCtx:
    key: str
    rec: Recording
    clock: ClockModel
    tx_seqs: List[int] = field(default_factory=list)
    move: List[Packet] = field(default_factory=list)  # movement packets (C03-C06), seq order
    move_seqs: List[int] = field(default_factory=list)
    post_seqs: List[int] = field(default_factory=list)
    pre_seqs: List[int] = field(default_factory=list)
    attack_seqs: List[int] = field(default_factory=list)
    result_seqs: List[int] = field(default_factory=list)
    move_state: List[Dict[str, Any]] = field(default_factory=list)  # carried pos/look per move
    rtt_calibrated: Optional[float] = None

    def __post_init__(self) -> None:
        r = self.rec
        self.tx_seqs = [p.seq for p in r.tx]
        self.move = [p for p in r.tx if p.pid in MOVEMENT_TX and p.f is not None]
        self.move_seqs = [p.seq for p in self.move]
        self.post_seqs = [x.seq for x in r.post]
        self.pre_seqs = [x.seq for x in r.pre]
        self.attack_seqs = [x.seq for x in r.attacks]
        self.result_seqs = [x.seq for x in r.attack_results]
        x = y = z = yaw = pitch = None
        for p in self.move:
            f = p.f
            if p.pid in (0x04, 0x06):
                x, y, z = f["x"], f["y"], f["z"]
            if p.pid in (0x05, 0x06):
                yaw, pitch = f["yaw"], f["pitch"]
            self.move_state.append({"x": x, "y": y, "z": z, "yaw": yaw, "pitch": pitch,
                                    "onGround": f["onGround"]})

    @property
    def rtt_ns(self) -> float:
        return (self.rtt_calibrated if self.rtt_calibrated is not None else self.clock.ping.rtt_ms) * 1e6

    def arrival(self, t_tx: float) -> float:
        return self.clock.arrival_tick_float(t_tx, self.rtt_ns)

    def proc(self, t_tx: float) -> int:
        return int(math.ceil(self.arrival(t_tx) - 1e-9))

    def last_post(self, seq: int) -> Optional[Rec]:
        i = bisect.bisect_left(self.post_seqs, seq) - 1
        return self.rec.post[i] if i >= 0 else None

    def first_pre_after(self, seq: int) -> Optional[Rec]:
        i = bisect.bisect_right(self.pre_seqs, seq)
        return self.rec.pre[i] if i < len(self.rec.pre) else None


def load_ctx(path: str, key: str, rtt_ms: Optional[float] = None) -> FileCtx:
    rec = load(path)
    return FileCtx(key, rec, estimate_clock(rec, rtt_ms))


# ------------------------------------------------------------------------- session check

def session_check(a: FileCtx, b: FileCtx) -> Dict[str, Any]:
    ra, rb = a.rec, b.rec
    out: Dict[str, Any] = {}
    addr_a, addr_b = ra.server_address, rb.server_address
    out["server_address"] = [addr_a, addr_b]
    out["same_server_address"] = None if addr_a is None or addr_b is None else _norm_addr(addr_a) == _norm_addr(addr_b)
    wa, wb = ra.wall_range_ms(), rb.wall_range_ms()
    if wa and wb:
        overlap = min(wa[1], wb[1]) - max(wa[0], wb[0])
        out["wall_clock_ranges_ms"] = [[_r(wa[0], 1), _r(wa[1], 1)], [_r(wb[0], 1), _r(wb[1], 1)]]
        out["wall_clock_overlap_s"] = _r(overlap / 1000.0, 3)
        out["wall_clock_overlap"] = overlap > 0
    else:
        out["wall_clock_overlap"] = None
    out["a_self_seen_in_b"] = bool(rb.uuid_seen_as_player(ra.self_uuid) or rb.id_seen_as_player(ra.self_id))
    out["b_self_seen_in_a"] = bool(ra.uuid_seen_as_player(rb.self_uuid) or ra.id_seen_as_player(rb.self_id))
    out["distinct_players"] = ra.self_uuid != rb.self_uuid or ra.self_uuid is None
    checks = [out["same_server_address"], out["wall_clock_overlap"], out["a_self_seen_in_b"],
              out["b_self_seen_in_a"], out["distinct_players"]]
    out["same_session"] = all(c is not False for c in checks) and (out["a_self_seen_in_b"] or out["b_self_seen_in_a"])
    reasons = []
    if out["same_server_address"] is False:
        reasons.append("different server addresses")
    if out["wall_clock_overlap"] is False:
        reasons.append("wall-clock ranges do not overlap")
    if not out["a_self_seen_in_b"] and not out["b_self_seen_in_a"]:
        reasons.append("neither player is seen in the other file")
    if not out["distinct_players"]:
        reasons.append("both files were recorded by the same player")
    out["reasons"] = reasons
    return out


def _norm_addr(a: str) -> str:
    a = a.strip().lower()
    a = a.replace("localhost", "127.0.0.1")
    return a.lstrip("/")


# ------------------------------------------------------------------------- shared events

def _event_keys(ctx: FileCtx) -> Dict[tuple, List[Tuple[int, float, int]]]:
    out: Dict[tuple, List[Tuple[int, float, int]]] = {}
    c = ctx.clock
    for p in ctx.rec.rx:
        f = p.f
        if f is None:
            continue
        if p.pid == 0x1A:
            key = ("S1A", f["entityId"], f["status"])
        elif p.pid == 0x0B:
            key = ("S0B", f["entityId"], f["animation"])
        elif p.pid == 0x13:
            key = ("S13", tuple(sorted(f["entityIds"])))
        elif p.pid == 0x0C:
            key = ("S0C", f["entityId"])
        elif p.pid == 0x04:
            item = f.get("item")
            key = ("S04", f["entityId"], f["slot"], item["id"] if item else -1)
        else:
            continue
        out.setdefault(key, []).append((c.rx_send_tick(p), c.tick_float(p.t_ns), p.seq))
    return out


def shared_events(a: FileCtx, b: FileCtx, max_diff: float = 10.0) -> Dict[str, Any]:
    ea, eb = _event_keys(a), _event_keys(b)
    diffs_snap: List[int] = []
    diffs_float: List[float] = []
    by_kind: Dict[str, int] = {}
    for key, la in ea.items():
        lb = eb.get(key)
        if not lb:
            continue
        i = j = 0
        while i < len(la) and j < len(lb):
            d = la[i][1] - lb[j][1]
            if abs(d) <= max_diff:
                diffs_snap.append(la[i][0] - lb[j][0])
                diffs_float.append(d)
                by_kind[key[0]] = by_kind.get(key[0], 0) + 1
                i += 1
                j += 1
            elif d < 0:
                i += 1
            else:
                j += 1
    out: Dict[str, Any] = {"count": len(diffs_snap), "by_kind": by_kind}
    if diffs_snap:
        ds = sorted(diffs_snap)
        df = sorted(diffs_float)
        med = df[len(df) // 2]
        out["same_tick_fraction"] = _r(sum(1 for d in ds if d == 0) / len(ds), 4)
        out["median_offset_ticks"] = _r(med, 4)
        out["mad_ticks"] = _r(1.4826 * sorted(abs(x - med) for x in df)[len(df) // 2], 4)
        out["median_snapped_offset"] = ds[len(ds) // 2]
    return out


# ------------------------------------------------------------------------ victim events

@dataclass
class VEvent:
    """A velocity / hurt event of the victim's own entity."""
    s12: Optional[Packet]
    s1a: Optional[Packet]
    tick: int  # snapped server send tick
    tick_float: float
    cause: Optional[str] = None  # set for evidence of a non-melee cause
    cause_detail: Dict[str, Any] = field(default_factory=dict)
    follow_ups: List[Packet] = field(default_factory=list)
    adjacent: Optional[bool] = None  # S12 right after the S1A (melee signature), see victim_events
    melee_swing_by: List[int] = field(default_factory=list)


def victim_events(ctx: FileCtx) -> Tuple[List[VEvent], List[VEvent]]:
    """Own hurt velocities (S12 + S1A(2), or S1A(2) alone) and loose own S12 (no S1A)."""
    rec, c = ctx.rec, ctx.clock
    sid = rec.self_id
    s1a = [p for p in rec.rx if p.pid == 0x1A and p.f and p.f["entityId"] == sid and p.f["status"] == 2]
    s12 = [p for p in rec.rx if p.pid == 0x12 and p.f and p.f["entityId"] == sid]
    used_s1a = set()
    rx_seqs = [p.seq for p in rec.rx]
    events: List[VEvent] = []
    loose: List[VEvent] = []
    # An S12 belongs to the latest unused S1A(2) received before it, within a tick (more with
    # heavy jitter: the two can travel in different bursts).
    tol = 1.0 + 2.0 * c.uncertainty_ticks()
    s1a_tf = [c.tick_float(p.t_ns) for p in s1a]
    for v in s12:
        T = c.rx_send_tick(v)
        tf = c.tick_float(v.t_ns)
        best = None
        i = bisect.bisect_left(s1a_tf, tf - tol)
        while i < len(s1a) and s1a[i].seq < v.seq:
            if s1a[i].seq not in used_s1a:
                best = s1a[i]
            i += 1
        if best is not None:
            used_s1a.add(best.seq)
            ev = VEvent(v, best, c.rx_send_tick(best), c.tick_float(best.t_ns))
            # A melee hit sends the velocity right after the hurt status (EntityHuman.attack);
            # knockback from other sources leaves with the entity tracker, later in the tick.
            i0 = bisect.bisect_right(rx_seqs, best.seq)
            i1 = bisect.bisect_left(rx_seqs, v.seq)
            ev.adjacent = all(q.pid in (0x06, 0x29) for q in rec.rx[i0:i1])
            events.append(ev)
        else:
            loose.append(VEvent(v, None, T, c.tick_float(v.t_ns)))
    for p in s1a:
        if p.seq not in used_s1a:
            events.append(VEvent(None, p, c.rx_send_tick(p), c.tick_float(p.t_ns)))
    events.sort(key=lambda e: (e.s1a or e.s12).seq)
    # follow-ups: loose S12 within FOLLOW_UP_TICKS after a hurt velocity
    rest: List[VEvent] = []
    for lv in loose:
        host = None
        for e in reversed(events):
            if e.s12 is not None and e.s12.seq < lv.s12.seq and 0 <= lv.tick - e.tick <= FOLLOW_UP_TICKS:
                host = e
                break
            if (e.s1a or e.s12).seq < lv.s12.seq and lv.tick - e.tick > FOLLOW_UP_TICKS:
                break
        if host is not None:
            host.follow_ups.append(lv.s12)
        else:
            rest.append(lv)
    _label_causes(ctx, events + rest)
    return events, rest


def _label_causes(ctx: FileCtx, events: Sequence[VEvent]) -> None:
    rec, c = ctx.rec, ctx.clock
    sid = rec.self_id
    s27 = [(c.rx_send_tick(p), p) for p in rec.rx if p.pid == 0x27 and p.f]
    spawns: Dict[int, Tuple[int, int, Dict[str, Any]]] = {}
    destroys: Dict[int, int] = {}
    swings: List[Tuple[int, int]] = []
    for p in rec.rx:
        if p.f is None:
            continue
        if p.pid == 0x0E:
            spawns[p.f["entityId"]] = (c.rx_send_tick(p), p.f["type"], p.f)
        elif p.pid == 0x13:
            for eid in p.f["entityIds"]:
                destroys.setdefault(eid, c.rx_send_tick(p))
                # keep the first destroy after the spawn
        elif p.pid == 0x0B and p.f["animation"] == 0 and p.f["entityId"] != sid:
            swings.append((c.rx_send_tick(p), p.f["entityId"]))
    tol = 1.0 + 2.0 * c.uncertainty_ticks()
    for e in sorted(events, key=lambda ev: ev.tick):
        T = e.tick
        e.melee_swing_by = sorted({eid for t, eid in swings if T - 2 <= t <= T})
        for t, p in s27:
            if abs(c.tick_float(p.t_ns) - e.tick_float) <= tol:
                e.cause = "explosion"
                e.cause_detail = {"s27_seq": p.seq, "player_motion": [p.f["playerMotionX"], p.f["playerMotionY"],
                                                                      p.f["playerMotionZ"]]}
                break
        if e.cause:
            continue
        for eid, (ts, typ, f) in spawns.items():
            if ts > T or T - ts > 200:
                continue
            td = destroys.get(eid)
            if typ in PROJECTILE_TYPES and td is not None and abs(td - T) <= 2:
                e.cause = PROJECTILE_TYPES[typ]
                e.cause_detail = {"object_id": eid, "object_type": typ, "spawn_tick": ts, "destroy_tick": td,
                                  "owner_id": (f.get("data") or 0) - 1 if typ == 60 else None}
                break
            if typ == FISHING_HOOK and (td is None or td >= T) and T - ts <= 60:
                # Within 3 s of the cast only: a hooked player stays hooked for long, and later
                # hurts are not the rod's.
                e.cause = "fishing_rod"
                e.cause_detail = {"object_id": eid, "spawn_tick": ts, "owner_id": f.get("data")}
                break


# ------------------------------------------------------------------------------- attacks

@dataclass
class Attack:
    c02: Packet
    target: int
    attack: Optional[Rec]
    result: Optional[Rec]
    arrival: float
    proc: int


def attacks_on(ctx: FileCtx, target: Optional[int]) -> List[Attack]:
    rec = ctx.rec
    out = []
    for p in rec.tx:
        if p.pid != 0x02 or p.f is None or p.f.get("actionId") != 1:
            continue
        if target is not None and p.f["entityId"] != target:
            continue
        i = bisect.bisect_left(ctx.attack_seqs, p.seq) - 1
        att = rec.attacks[i] if i >= 0 and rec.attacks[i].f.get("targetId") == p.f["entityId"] \
            and p.seq - rec.attacks[i].seq < 50 else None
        j = bisect.bisect_right(ctx.result_seqs, p.seq)
        res = rec.attack_results[j] if j < len(rec.attack_results) and \
            rec.attack_results[j].seq - p.seq < 50 else None
        out.append(Attack(p, p.f["entityId"], att, res, ctx.arrival(p.t_ns), ctx.proc(p.t_ns)))
    return out


# ------------------------------------------------------------------------------ matching

class _MaxFenwick:
    def __init__(self, n: int) -> None:
        self.n = n
        self.t: List[Tuple[float, int]] = [(-math.inf, -1)] * (n + 1)

    def update(self, i: int, v: Tuple[float, int]) -> None:
        i += 1
        while i <= self.n:
            if v > self.t[i]:
                self.t[i] = v
            i += i & -i

    def query(self, i: int) -> Tuple[float, int]:
        """max over indices [0, i)."""
        best = (-math.inf, -1)
        while i > 0:
            if self.t[i] > best:
                best = self.t[i]
            i -= i & -i
        return best


def pair_cost(arrival: float, tick: int, lag0: float, sigma: float) -> float:
    """Cost of explaining a victim event in `tick` by an attack arriving at `arrival` (ticks).

    The server handles a packet at the first tick start after it arrives, plus a typical extra
    delay lag0, so the arrival should fall in (tick - lag0 - 1, tick - lag0]. Inside: almost
    free, the earlier the cheaper (the first attack of a tick is the one that lands). Later than
    that: only clock noise can explain it (Gaussian in sigma). Earlier: an extra server delay
    (linear per tick).
    """
    d = arrival - (tick - lag0)
    if -1.0 < d <= 0.0:
        return 0.2 * (d + 1.0)
    if d > 0.0:
        return min(9.0, 0.2 + 0.5 * (d / max(sigma, 0.05)) ** 2)
    return 0.2 + (-1.0 - d)


def match_monotone(attacks: Sequence[Attack], events: Sequence[VEvent], lag_min: int, lag_max: int,
                   lag0: float, penalty: Optional[Dict[int, float]] = None, sigma: float = 0.2) -> Dict[int, int]:
    """Order-preserving one-to-one matching of attacks to victim events; returns event -> attack.

    A pair is allowed when lag = event tick - attack processing tick is in [lag_min, lag_max];
    its score is 10 - pair_cost (- penalty of the event). The alignment with the highest total
    score wins (most pairs first, then the cheapest).
    """
    n = len(attacks)
    if n == 0 or not events:
        return {}
    fw = _MaxFenwick(n + 1)  # index 0 = "no attack yet"; attack rank r at index r + 1
    fw.update(0, (0.0, -1))
    states: List[Tuple[int, int, int]] = []  # (event, attack, previous state)
    best_overall = (0.0, -1)
    order = sorted(range(n), key=lambda i: attacks[i].c02.seq)
    sorted_procs = [attacks[i].proc for i in order]
    # processing ticks are non-decreasing in seq order up to noise: search a little wider
    for ei, e in enumerate(events):
        lo = bisect.bisect_left(sorted_procs, e.tick - lag_max - 3)
        hi = bisect.bisect_right(sorted_procs, e.tick - lag_min + 3)
        cands = []
        for r in range(lo, hi):
            a = attacks[order[r]]
            lag = e.tick - a.proc
            if not lag_min <= lag <= lag_max:
                continue
            score = 10.0 - pair_cost(a.arrival, e.tick, lag0, sigma) - (penalty.get(ei, 0.0) if penalty else 0.0)
            if score <= 0:
                continue
            prev = fw.query(r + 1)  # states whose attack rank is below r
            if prev[0] > -math.inf:
                cands.append((prev[0] + score, r, prev[1]))
        # All candidates of one event are scored before any is stored: no chaining within it.
        for total, r, prev_state in cands:
            states.append((ei, order[r], prev_state))
            sid = len(states) - 1
            fw.update(r + 1, (total, sid))
            if (total, sid) > best_overall:
                best_overall = (total, sid)
    out: Dict[int, int] = {}
    sid = best_overall[1]
    while sid is not None and sid >= 0:
        ei, ai, prev = states[sid]
        out[ei] = ai
        sid = prev
    return out


def calibrate_rtt(ctx: FileCtx, pairs: Sequence[Tuple[float, int]], lag0: float = 0.0,
                  span_ms: int = 40) -> Optional[float]:
    """Round trip (ms) that puts the most matched attacks into their observed tick.

    pairs: (C02 send time, observed processing tick). With the typical extra server delay lag0
    the arrival must fall in (T - lag0 - 1, T - lag0]. The round trip of the file (S38) is
    replaced only if another value within +-span_ms explains clearly more hits (at least a
    quarter more, and most of them); the best value nearest to it (plus up to 5 ms) is returned.
    """
    if len(pairs) < 3:
        return None
    base = ctx.clock.ping.rtt_ms

    def count(rtt: float) -> int:
        n = 0
        for t_tx, T in pairs:
            a = ctx.clock.arrival_tick_float(t_tx, rtt * 1e6)
            if T - lag0 - 1 < a <= T - lag0:
                n += 1
        return n

    counts = [(base + step, count(base + step)) for step in range(-span_ms, span_ms + 1) if base + step >= 0]
    if not counts:
        return None
    best = max(c for _, c in counts)
    here = count(base)
    if best < 1.25 * here or best < 0.6 * len(pairs) or best == here:
        return None
    # The best values form a plateau that can be wide (attacks sent in a fixed phase of the
    # client tick); its centre can overshoot and push attacks of the plateau's far side into the
    # next tick. Take the edge nearest to the measured round trip, moved a little inside.
    good = sorted((r for r, c in counts if c == best), key=lambda r: abs(r - base))
    edge = good[0]
    inside = [r for r in good if abs(r - edge) <= 5.0 and (r - base) * (edge - base) >= 0]
    return float(max(inside, key=lambda r: abs(r - base)))


# --------------------------------------------------------------------------- per-hit data

def _move_entry(ctx: FileCtx, i: int) -> Dict[str, Any]:
    p = ctx.move[i]
    st = ctx.move_state[i]
    arr = ctx.arrival(p.t_ns)
    return {"move_index": i, "seq": p.seq, "t_ns": p.t_ns, "client_tick": p.tick,
            "packet": "C%02X" % p.pid, "x": st["x"], "y": st["y"], "z": st["z"], "yaw": st["yaw"],
            "pitch": st["pitch"], "onGround": st["onGround"], "arrival_tick": _r(arr, 4),
            "processing_tick": int(math.ceil(arr - 1e-9))}


def _last_move(ctx: FileCtx, seq: int, pids) -> Optional[int]:
    i = bisect.bisect_left(ctx.move_seqs, seq) - 1
    while i >= 0:
        if ctx.move[i].pid in pids:
            return i
        i -= 1
    return None


def attacker_inputs(x: FileCtx, a: Attack, registered_before: Sequence[Tuple[int, int, bool]]) -> Dict[str, Any]:
    """Exact attacker inputs from the attacker's own file (PLAN 15.1).

    registered_before: (processing tick, c02 seq, knockback > 0) of this attacker's registered
    hits, used for the server-side sprint reset.
    """
    p = a.c02
    out: Dict[str, Any] = {
        "file": x.key, "entity_id": x.rec.self_id, "name": x.rec.self_name,
        "c02_seq": p.seq, "t_ns": p.t_ns, "client_tick": p.tick,
        "send_tick": _r(x.clock.tick_float(p.t_ns), 4),
        "arrival_tick": _r(a.arrival, 4), "processing_tick_est": a.proc,
    }
    ip = _last_move(x, p.seq, (0x04, 0x06))
    il = _last_move(x, p.seq, (0x05, 0x06))
    im = _last_move(x, p.seq, MOVEMENT_TX)
    if ip is not None:
        e = _move_entry(x, ip)
        out["position"] = {"x": e["x"], "y": e["y"], "z": e["z"], "seq": e["seq"], "packet": e["packet"],
                           "move_index": ip, "source": "attacker_tx"}
    else:
        out["position"] = None
    if il is not None:
        e = _move_entry(x, il)
        out["rotation"] = {"yaw": e["yaw"], "pitch": e["pitch"], "seq": e["seq"], "packet": e["packet"],
                           "source": "attacker_tx"}
    else:
        out["rotation"] = None
    out["on_ground_sent"] = x.move[im].f["onGround"] if im is not None else None
    out["sprint"] = _server_sprint(x, a, registered_before)
    att = a.attack
    if att is not None:
        f = att.f
        flags = f.get("flags", [])
        out["knockback_level"] = f.get("knockbackLevel")
        out["held_item"] = {"id": f.get("heldItemId"), "damage": f.get("heldItemDamage"),
                            "fire_aspect": f.get("fireAspectLevel"), "source": "attack_record"}
        out["attack_record"] = {
            "seq": att.seq, "flags": flags, "motion": [f.get("motionX"), f.get("motionY"), f.get("motionZ")],
            "fall_distance": f.get("fallDistance"), "yaw": f.get("yaw"), "pitch": f.get("pitch"),
            "reach_distance": f.get("distance"), "hit": [f.get("hitX"), f.get("hitY"), f.get("hitZ")],
            "target_client_pos": [f.get("targetX"), f.get("targetY"), f.get("targetZ")],
            "target_hurt_resistant_time": f.get("targetHurtResistantTime"),
            "critical_conditions": "criticalConditions" in flags,
        }
    else:
        out["knockback_level"] = None
        out["held_item"] = None
        out["attack_record"] = None
    if a.result is not None:
        f = a.result.f
        out["attack_result"] = {"seq": a.result.seq, "motion": [f.get("motionX"), f.get("motionY"), f.get("motionZ")],
                                "sprinting": "sprinting" in f.get("flags", [])}
    else:
        out["attack_result"] = None
    post = x.last_post(p.seq)
    if post is not None:
        pf = post.f
        out["client_state"] = {"post_seq": post.seq, "onGround": "onGround" in pf.get("flags", []),
                               "sprinting": "sprinting" in pf.get("flags", []),
                               "enchantments": pf.get("enchantments"), "heldItemId": pf.get("heldItemId")}
    return out


def _server_sprint(x: FileCtx, a: Attack, registered_before: Sequence[Tuple[int, int, bool]]) -> Dict[str, Any]:
    """Server-side sprint flag when the C02 is handled (PLAN 2.6).

    c0b_history: C0B START/STOP up to the C02, cleared by every registered hit with knockback > 0.
    s1c_echo: the last own S1C (sprint bit) sent before the C02's processing tick, then the C0B
    and registered hits processed after that echo's tick.
    """
    rec = x.rec
    p = a.c02
    state = False
    last_start_seq = None
    events: List[Tuple[int, int, str]] = []  # (seq, proc tick, kind)
    for q in rec.tx:
        if q.seq >= p.seq:
            break
        if q.pid == 0x0B and q.f is not None and q.f.get("actionId") in (3, 4):
            events.append((q.seq, x.proc(q.t_ns), "start" if q.f["actionId"] == 3 else "stop"))
            if q.f["actionId"] == 3:
                last_start_seq = q
    for T, seq, kb in registered_before:
        if seq < p.seq and kb:
            events.append((seq, T, "reset"))
    events.sort()
    for seq, T, kind in events:
        state = kind == "start"
    hist = state
    # echo
    echo = None
    for q in rec.rx:
        if q.seq >= p.seq:
            break
        if q.pid == 0x1C and q.f is not None and q.f["entityId"] == rec.self_id:
            for m in q.f.get("metadata", ()):
                if m.get("index") == 0 and m.get("type") == "byte":
                    echo = (x.clock.rx_send_tick(q), bool(m["value"] & 0x08), q.seq)
    if echo is not None:
        T_echo, st, eseq = echo
        for seq, T, kind in events:
            if T > T_echo and T <= a.proc:
                st = kind == "start"
        server, source = st, "s1c_echo"
    else:
        server, source = hist, "c0b_history"
    out = {"server": server, "source": source, "c0b_history": hist,
           "echo": None if echo is None else {"tick": echo[0], "sprinting": echo[1], "seq": echo[2]},
           "agree": None if echo is None else server == hist}
    if a.attack is not None:
        fl = a.attack.f.get("flags", [])
        out["client_sprinting"] = "sprinting" in fl
        out["client_server_sprint_state"] = "serverSprintState" in fl
    if last_start_seq is not None:
        out["ticks_since_sprint_start"] = p.tick - last_start_seq.tick
        out["server_ticks_since_sprint_start"] = a.proc - x.proc(last_start_seq.t_ns)
    else:
        out["ticks_since_sprint_start"] = None
        out["server_ticks_since_sprint_start"] = None
    return out


def velocity_info(y: FileCtx, e: VEvent) -> Dict[str, Any]:
    c = y.clock
    out: Dict[str, Any] = {"file": y.key, "entity_id": y.rec.self_id, "name": y.rec.self_name,
                           "tick": e.tick, "tick_float": _r(e.tick_float, 4), "source": "victim_s12"}
    if e.s1a is not None:
        out["hurt_seq"] = e.s1a.seq
        out["hurt_t_ns"] = e.s1a.t_ns
    if e.s12 is not None:
        f = e.s12.f
        raw = [f["vxRaw"], f["vyRaw"], f["vzRaw"]]
        out.update({"seq": e.s12.seq, "t_ns": e.s12.t_ns, "client_tick": e.s12.tick, "raw": raw,
                    "blocks_per_tick": [v / 8000.0 for v in raw], "s12_tick": c.rx_send_tick(e.s12)})
        ap = y.rec.apply_begin.get(e.s12.seq)
        if ap is not None:
            pre = y.first_pre_after(ap[0])
            out["applied"] = {"apply_seq": ap[0], "t_ns": ap[1], "client_tick": ap[2],
                              "next_pre_seq": pre.seq if pre else None,
                              "next_pre_motion": [pre.f["motionX"], pre.f["motionY"], pre.f["motionZ"]] if pre else None}
        else:
            out["applied"] = None
    else:
        out["raw"] = None
        out["source"] = "victim_s1a_only"
    out["follow_ups"] = [{"seq": q.seq, "t_ns": q.t_ns, "tick": c.rx_send_tick(q), "observer": "victim",
                          "raw": [q.f["vxRaw"], q.f["vyRaw"], q.f["vzRaw"]]} for q in e.follow_ups]
    ref = e.s12 or e.s1a
    post = y.last_post(ref.seq)
    if post is not None:
        pf = post.f
        fl = pf.get("flags", [])
        out["victim_state"] = {
            "post_seq": post.seq, "client_tick": post.tick,
            "pos": [pf["posX"], pf["posY"], pf["posZ"]], "motion": [pf["motionX"], pf["motionY"], pf["motionZ"]],
            "onGround": "onGround" in fl, "sprinting": "sprinting" in fl, "sneaking": "sneaking" in fl,
            "blocking": "blocking" in fl, "collidedHorizontally": "collidedHorizontally" in fl,
            "collidedVertically": "collidedVertically" in fl,
            "knockbackResistance": pf.get("knockbackResistance"), "groundSlipperiness": pf.get("groundSlipperiness"),
            "hurtResistantTime": pf.get("hurtResistantTime"), "potionEffects": pf.get("potionEffects"),
            "inputForward": pf.get("inputForward"), "inputStrafe": pf.get("inputStrafe"),
            "inputFlags": pf.get("inputFlags"),
        }
    else:
        out["victim_state"] = None
    return out


def victim_candidates(y: FileCtx, hit_tick: int, c02_arrival: Optional[float], sigma: float,
                      s12: Optional[Packet], before: int = 3, after: int = 2) -> Dict[str, Any]:
    """Victim movement packets around the one the server had processed last when it handled
    the C02 (PLAN 15.3)."""
    if not y.move:
        return {"candidates": [], "best_offset": None, "k": None}
    # The C02 was handled in hit_tick: it arrived in (hit_tick - 1, hit_tick].
    if c02_arrival is None:
        tau = hit_tick - 0.5
    else:
        tau = min(max(c02_arrival, hit_tick - 1 + 1e-6), float(hit_tick))
    upper = len(y.move) - 1
    if s12 is not None:
        # Causality: a packet sent after the velocity was received was not processed before the hit.
        upper = bisect.bisect_left(y.move_seqs, s12.seq) - 1
    arr = [y.arrival(p.t_ns) for p in y.move]
    k = -1
    for i in range(0, upper + 1):
        if arr[i] < tau:
            k = i
    lo = max(0, k - before)
    hi = min(upper, k + after)
    sig = max(sigma, 0.05)

    def p_processed(i: int) -> float:
        if i < 0:
            return 1.0
        if i > upper:
            return 0.0
        return _phi((tau - arr[i]) / sig)

    cands = []
    for i in range(lo, hi + 1):
        e = _move_entry(y, i)
        e["offset"] = i - k
        e["prob"] = _r(max(0.0, p_processed(i) - p_processed(i + 1)), 4)
        cands.append(e)
    # The server's position can also be one it set itself: the last S08 (teleport, also sent on
    # join) until it processes a movement packet the client sent after receiving it, or the spawn
    # position before any movement packet was processed (PLAN 15.3 edge case).
    tp = _position_set_by_server(y, hit_tick)
    if tp is not None:
        j = bisect.bisect_right(y.move_seqs, tp["seq"]) if tp["kind"] == "s08" else 0
        p_hold = 1.0 - p_processed(j)
        if p_hold > 1e-4:
            for e in cands:
                if e["move_index"] < j:
                    e["prob"] = 0.0  # overridden by the teleport
            tp["prob"] = _r(p_hold, 4)
            tp["offset"] = None
            cands.append(tp)
    return {"k": k if k >= 0 else None, "best_offset": 0 if k >= 0 else None, "c02_arrival_tick": _r(tau, 4),
            "sigma_ticks": _r(sig, 4), "causal_upper_move_index": upper, "candidates": cands}


def _position_set_by_server(y: FileCtx, hit_tick: int) -> Optional[Dict[str, Any]]:
    """The last S08 the server sent before ``hit_tick`` (absolute position, relative flags applied
    to the last movement state), or, without one, the spawn position (the client's position
    before its first movement packet) when no movement packet was sent before the hit."""
    s08 = None
    for p in y.rec.rx:
        if p.pid == 0x08 and p.f is not None and y.clock.rx_send_tick(p) <= hit_tick:
            s08 = p
    if s08 is not None:
        f = s08.f
        i = bisect.bisect_left(y.move_seqs, s08.seq) - 1
        prev = y.move_state[i] if i >= 0 else None
        rel = f.get("relative") or []
        pos = []
        for ax in ("x", "y", "z"):
            v = f[ax]
            if ax in rel:
                if prev is None or prev[ax] is None:
                    return None
                v = prev[ax] + v
            pos.append(v)
        return {"kind": "s08", "move_index": None, "residual_move_index": i if i >= 0 else None,
                "seq": s08.seq, "t_ns": s08.t_ns, "client_tick": s08.tick, "packet": "S08",
                "x": pos[0], "y": pos[1], "z": pos[2], "yaw": f.get("yaw"), "pitch": f.get("pitch"),
                "onGround": bool(prev["onGround"]) if prev is not None else True,
                "arrival_tick": None, "processing_tick": y.clock.rx_send_tick(s08)}
    if y.move and y.rec.pre:
        first = y.move[0]
        pre = next((r for r in y.rec.pre if r.seq < first.seq), None)
        if pre is not None:
            f = pre.f
            return {"kind": "spawn", "move_index": None, "residual_move_index": None, "seq": pre.seq,
                    "t_ns": pre.t_ns, "client_tick": pre.tick, "packet": None,
                    "x": f["posX"], "y": f["posY"], "z": f["posZ"], "yaw": f.get("yaw"), "pitch": f.get("pitch"),
                    "onGround": True, "arrival_tick": None, "processing_tick": None}
    return None


# ------------------------------------------------------------------------------- streams

def file_streams(ctx: FileCtx) -> Dict[str, Any]:
    """Per-file tables the regression replays (residual motion, PLAN 16.3)."""
    rec = ctx.rec
    mv: Dict[str, List[Any]] = {k: [] for k in (
        "seq", "t_ns", "client_tick", "packet", "x", "y", "z", "yaw", "pitch", "onGround", "has_pos",
        "has_look", "arrival_tick", "processing_tick", "post_seq", "collidedHorizontally",
        "collidedVertically", "groundSlipperiness", "client_sprinting", "jump_boost")}
    for i, p in enumerate(ctx.move):
        st = ctx.move_state[i]
        arr = ctx.arrival(p.t_ns)
        post = ctx.last_post(p.seq)
        pf = post.f if post is not None and post.tick == p.tick else None
        fl = pf.get("flags", []) if pf else []
        jb = None
        if pf:
            jb = 0
            for eff in pf.get("potionEffects", ()):
                if eff.get("id") == 8:
                    jb = eff.get("amplifier", 0) + 1
        for k, v in (("seq", p.seq), ("t_ns", p.t_ns), ("client_tick", p.tick), ("packet", "C%02X" % p.pid),
                     ("x", st["x"]), ("y", st["y"]), ("z", st["z"]), ("yaw", st["yaw"]), ("pitch", st["pitch"]),
                     ("onGround", st["onGround"]), ("has_pos", p.pid in (0x04, 0x06)),
                     ("has_look", p.pid in (0x05, 0x06)), ("arrival_tick", _r(arr, 4)),
                     ("processing_tick", int(math.ceil(arr - 1e-9))), ("post_seq", post.seq if pf else None),
                     ("collidedHorizontally", ("collidedHorizontally" in fl) if pf else None),
                     ("collidedVertically", ("collidedVertically" in fl) if pf else None),
                     ("groundSlipperiness", pf.get("groundSlipperiness") if pf else None),
                     ("client_sprinting", ("sprinting" in fl) if pf else None), ("jump_boost", jb)):
            mv[k].append(v)
    sprint = []
    for q in rec.tx:
        if q.pid == 0x0B and q.f is not None and q.f.get("actionId") in (3, 4):
            sprint.append({"seq": q.seq, "t_ns": q.t_ns, "action": q.f["action"],
                           "processing_tick": ctx.proc(q.t_ns)})
    echo = []
    for q in rec.rx:
        if q.pid == 0x1C and q.f is not None and q.f["entityId"] == rec.self_id:
            for m in q.f.get("metadata", ()):
                if m.get("index") == 0 and m.get("type") == "byte":
                    echo.append({"seq": q.seq, "tick": ctx.clock.rx_send_tick(q), "sprinting": bool(m["value"] & 0x08)})
    return {"movement": mv, "sprint_actions": sprint, "sprint_echo": echo}


# ---------------------------------------------------------------------------------- main

def _sigma(*ctxs: FileCtx) -> float:
    return math.sqrt(sum(c.clock.uncertainty_ticks() ** 2 for c in ctxs))


def _direction(x: FileCtx, y: FileCtx, window: int, hits: List[Dict[str, Any]],
               velocity_rows: Dict[int, Dict[str, Any]]) -> Dict[str, Any]:
    """Attacker file x, victim file y."""
    events, loose = victim_events(y)
    atts = attacks_on(x, y.rec.self_id)
    ping_ticks = (x.clock.ping.rtt_ms + y.clock.ping.rtt_ms) / 50.0
    lag_max = window + int(math.ceil(ping_ticks))
    unc = _sigma(x, y)
    lag_min = -max(1, int(math.ceil(2 * unc)))
    # Events with evidence of another cause stay candidates, but only a near-perfect lag can
    # take them (the evidence is circumstantial: the projectile or explosion may have hit someone
    # else nearby).
    matchable = list(events)
    penalty: Dict[int, float] = {}
    for i, e in enumerate(matchable):
        if e.cause is not None:
            if e.adjacent:
                penalty[i] = 4.0 if e.cause == "fishing_rod" else 7.0
            else:
                # Melee velocity is sent right after the hurt status (the attack handler sends
                # it); a velocity sent later at the tracker pass, with evidence of another cause,
                # is not a melee hit.
                penalty[i] = 10.0
    lag0 = 0.0
    m: Dict[int, int] = {}
    # Match, then first try to explain the matched ticks by a better round trip of the attacker
    # (S38 is smoothed and in whole ms); only what that cannot explain becomes a typical extra
    # server delay lag0. Repeat while something changes.
    for it in range(4):
        for a in atts:
            a.arrival = x.arrival(a.c02.t_ns)
            a.proc = int(math.ceil(a.arrival - 1e-9))
        m = match_monotone(atts, matchable, lag_min, lag_max, lag0, penalty, unc)
        if not m:
            break
        pairs_obs = [(atts[ai].c02.t_ns, matchable[ei].tick) for ei, ai in m.items()]
        rtt = calibrate_rtt(x, pairs_obs, lag0)
        if rtt is not None and (x.rtt_calibrated is None or abs(rtt - x.rtt_calibrated) > 0.5):
            x.rtt_calibrated = rtt
            continue
        lags = sorted(matchable[ei].tick - atts[ai].proc for ei, ai in m.items())
        new_lag0 = float(max(0, lags[len(lags) // 2]))
        if new_lag0 != lag0 and sum(1 for v in lags if v == new_lag0) >= 0.6 * len(lags):
            lag0 = new_lag0
            continue
        break
    matched_attacks = {ai: ei for ei, ai in m.items()}
    # registered hits of this attacker (for the server-side sprint reset), in order
    registered: List[Tuple[int, int, bool]] = []
    last_hit_tick: Optional[int] = None
    direction = {"attacker": x.key, "victim": y.key, "attacks": len(atts), "victim_events": len(events),
                 "matched": 0, "no_damage": 0, "lag_mode_ticks": lag0, "lag_window": [lag_min, lag_max],
                 "rtt_calibrated_ms": _r(x.rtt_calibrated, 2)}
    rows = []
    for ai, a in enumerate(atts):
        ei = matched_attacks.get(ai)
        if ei is not None:
            e = matchable[ei]
            kb = (a.attack.f.get("knockbackLevel", 0) if a.attack else 0) or 0
            att_in = attacker_inputs(x, a, registered)
            sprint_srv = att_in["sprint"]["server"]
            registered.append((e.tick, a.c02.seq, bool(kb > 0 or sprint_srv)))
            vel = velocity_info(y, e)
            # attacker-side observations of the same hit
            obs = _attacker_observations(x, y.rec.self_id, e.tick)
            vel["attacker_hurt_seq"] = obs["hurt_seq"]
            vel["follow_ups"] += obs["follow_ups"]
            cand = victim_candidates(y, e.tick, a.arrival, unc, e.s12)
            lag = e.tick - a.proc
            row = {"label": "matched" if e.s12 is not None else "matched_no_velocity",
                   "cause": "melee", "server_tick": e.tick, "lag_ticks": lag,
                   "alignment": {"sigma_ticks": _r(unc, 4), "lag_ticks": lag,
                                 "ok": abs(lag - lag0) <= 1,
                                 "arrival_in_tick": e.tick - 1 < a.arrival <= e.tick},
                   "attacker": att_in, "velocity": vel, "victim_position": cand,
                   "ticks_since_previous_hit": None if last_hit_tick is None else e.tick - last_hit_tick,
                   "other_cause_evidence": e.cause, "fishing_hook_out": e.cause == "fishing_rod"}
            last_hit_tick = e.tick
            velocity_rows[id(e)] = row
            direction["matched"] += 1
        else:
            att_in = attacker_inputs(x, a, registered)
            hint = "unknown"
            if last_hit_tick is not None and 0 <= a.proc - last_hit_tick <= 10:
                hint = "invulnerable"
            elif a.attack is not None and (a.attack.f.get("distance") or 0) > 6.0:
                hint = "out_of_reach"
            row = {"label": "no_damage", "cause": "melee", "server_tick": a.proc, "reason_hint": hint,
                   "ticks_since_previous_hit": None if last_hit_tick is None else a.proc - last_hit_tick,
                   "alignment": {"sigma_ticks": _r(unc, 4)}, "attacker": att_in,
                   "victim": {"file": y.key, "entity_id": y.rec.self_id, "name": y.rec.self_name}}
            direction["no_damage"] += 1
        rows.append(row)
    matched_ids = {id(matchable[ei]) for ei in m}
    for e in events:
        if id(e) in matched_ids:
            continue
        rows.append(_unmatched_row(y, e, x.rec.self_id))
    for e in loose:
        rows.append(_unmatched_row(y, e, x.rec.self_id))
    direction["unmatched_velocity"] = sum(1 for r in rows if r["label"] == "unmatched_velocity")
    hits.extend(rows)
    return direction


def _attacker_observations(x: FileCtx, victim_id: int, tick: int) -> Dict[str, Any]:
    hurt = None
    fol = []
    for p in x.rec.rx:
        if p.f is None or p.f.get("entityId") != victim_id:
            continue
        T = x.clock.rx_send_tick(p)
        if p.pid == 0x1A and p.f["status"] == 2 and abs(T - tick) <= 1 and hurt is None:
            hurt = p.seq
        elif p.pid == 0x12 and 0 <= T - tick <= FOLLOW_UP_TICKS:
            fol.append({"seq": p.seq, "t_ns": p.t_ns, "tick": T, "observer": "attacker",
                        "raw": [p.f["vxRaw"], p.f["vyRaw"], p.f["vzRaw"]]})
    return {"hurt_seq": hurt, "follow_ups": fol}


def _unmatched_row(y: FileCtx, e: VEvent, paired_attacker: Optional[int] = None) -> Dict[str, Any]:
    cause = e.cause
    if cause is None:
        if paired_attacker is not None and paired_attacker in e.melee_swing_by:
            cause = "melee_unmatched"
        else:
            cause = "melee_other" if e.melee_swing_by else "unknown"
    vel = velocity_info(y, e)
    return {"label": "unmatched_velocity", "cause": cause, "cause_detail": e.cause_detail,
            "melee_swing_by": e.melee_swing_by, "server_tick": e.tick, "velocity": vel}


# --------------------------------------------------------------------------- single file

def _victim_only(y: FileCtx, hits: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Victim file alone: attacker inputs from the attacker as tracked by the victim (PLAN 16.9)."""
    events, loose = victim_events(y)
    unc = _sigma(y)
    n = 0
    last: Dict[int, int] = {}
    for e in events:
        if e.cause in ("explosion",) or e.cause in PROJECTILE_TYPES.values():
            hits.append(_unmatched_row(y, e))
            continue
        ref = e.s12 or e.s1a
        attacker_id = e.melee_swing_by[0] if len(e.melee_swing_by) == 1 else None
        if attacker_id is None and e.melee_swing_by:
            attacker_id = e.melee_swing_by[-1]
        if attacker_id is None:
            hits.append(_unmatched_row(y, e))
            continue
        st = y.rec.tracked.state_at(attacker_id, ref.seq)
        info = y.rec.players.get(attacker_id, {})
        att = {"file": None, "entity_id": attacker_id, "name": info.get("name"), "uuid": info.get("uuid"),
               "source": "victim_tracked"}
        if st is not None:
            att["position"] = {"x": st.pos[0], "y": st.pos[1], "z": st.pos[2], "seq": st.seq,
                               "raw": [st.x_raw, st.y_raw, st.z_raw], "precision_blocks": 1 / 32.0,
                               "source": "victim_tracked"}
            att["rotation"] = {"yaw": st.yaw, "yaw_raw": st.yaw_raw, "head_yaw_raw": st.head_yaw_raw,
                               "precision_degrees": 360 / 256.0, "source": "victim_tracked"}
            att["on_ground_sent"] = st.on_ground
            att["sprint"] = {"server": st.sprinting, "source": "victim_metadata", "delayed": True}
            att["knockback_level"] = knockback_level_of(st.held_item) if st.held_item is not None else None
            att["held_item"] = None if st.held_item is None else {
                "id": st.held_item.get("id"), "damage": st.held_item.get("damage"), "source": "victim_s04"}
        cand = victim_candidates(y, e.tick, None, unc, e.s12)
        hits.append({"label": "matched" if e.s12 is not None else "matched_no_velocity", "cause": "melee",
                     "single_file": "victim", "server_tick": e.tick,
                     "alignment": {"sigma_ticks": _r(unc, 4), "attacker_from_swing": True},
                     "attacker": att, "velocity": velocity_info(y, e), "victim_position": cand,
                     "ticks_since_previous_hit": e.tick - last[attacker_id] if attacker_id in last else None,
                     "fishing_hook_out": e.cause == "fishing_rod"})
        last[attacker_id] = e.tick
        n += 1
    for e in loose:
        hits.append(_unmatched_row(y, e))
    return {"mode": "victim_only", "file": y.key, "matched": n}


def _attacker_only(x: FileCtx, hits: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Attacker file alone: registration from the target's S1A(2) as seen by the attacker; the
    victim from its tracked position; the velocity as the observed displacement (PLAN 16.9)."""
    atts = [a for a in attacks_on(x, None) if a.target in x.rec.players]
    hurts: Dict[int, List[Tuple[int, int]]] = {}
    for p in x.rec.rx:
        if p.pid == 0x1A and p.f and p.f["status"] == 2:
            hurts.setdefault(p.f["entityId"], []).append((x.clock.rx_send_tick(p), p.seq))
    used = set()
    registered: List[Tuple[int, int, bool]] = []
    unc = _sigma(x)
    lag_min, lag_max = -max(1, int(math.ceil(2 * unc))), 2 + int(math.ceil(x.clock.ping.rtt_ms / 50.0))
    n_reg = 0
    last: Dict[int, int] = {}
    # Each hurt goes to the latest attack whose processing tick is within the window before it.
    by_attack: Dict[int, Tuple[int, int]] = {}
    for tgt, hl in hurts.items():
        cand = [i for i, a in enumerate(atts) if a.target == tgt]
        for T, seq in hl:
            best = None
            for i in cand:
                lag = T - atts[i].proc
                if lag_min <= lag <= lag_max and i not in by_attack and atts[i].c02.seq < seq:
                    if best is None or abs(lag) < abs(T - atts[best].proc):
                        best = i
            if best is not None:
                by_attack[best] = (T, seq)
    for i, a in enumerate(atts):
        info = x.rec.players.get(a.target, {})
        att_in = attacker_inputs(x, a, registered)
        victim = {"file": None, "entity_id": a.target, "name": info.get("name"), "uuid": info.get("uuid")}
        st = x.rec.tracked.state_at(a.target, a.c02.seq)
        if st is not None:
            victim["position"] = {"x": st.pos[0], "y": st.pos[1], "z": st.pos[2], "seq": st.seq,
                                  "raw": [st.x_raw, st.y_raw, st.z_raw], "precision_blocks": 1 / 32.0,
                                  "source": "attacker_tracked"}
        if i in by_attack:
            T, seq = by_attack[i]
            kb = (a.attack.f.get("knockbackLevel", 0) if a.attack else 0) or 0
            registered.append((T, a.c02.seq, bool(kb > 0 or att_in["sprint"]["server"])))
            hits.append({"label": "registered", "cause": "melee", "single_file": "attacker", "server_tick": T,
                         "lag_ticks": T - a.proc, "alignment": {"sigma_ticks": _r(unc, 4)},
                         "attacker": att_in, "victim": victim, "attacker_hurt_seq": seq,
                         "velocity": _observed_displacement(x, a.target, seq, st),
                         "ticks_since_previous_hit": T - last[a.target] if a.target in last else None})
            last[a.target] = T
            n_reg += 1
        else:
            hint = "invulnerable" if a.target in last and 0 <= a.proc - last[a.target] <= 10 else "unknown"
            hits.append({"label": "no_damage", "cause": "melee", "single_file": "attacker",
                         "server_tick": a.proc, "reason_hint": hint, "alignment": {"sigma_ticks": _r(unc, 4)},
                         "attacker": att_in, "victim": victim,
                         "ticks_since_previous_hit": a.proc - last[a.target] if a.target in last else None})
    return {"mode": "attacker_only", "file": x.key, "attacks": len(atts), "registered": n_reg}


def _observed_displacement(x: FileCtx, eid: int, seq: int, before: Optional[TrackedState],
                           ticks: int = 6) -> Dict[str, Any]:
    states = x.rec.tracked.states.get(eid, [])
    if before is None:
        return {"source": "attacker_observed_displacement", "available": False}
    T0 = None
    track = []
    for st in states:
        if st.seq <= seq:
            continue
        T = x.clock.tick_float(st.t_ns)
        if T0 is None:
            T0 = T
        if T - T0 > ticks:
            break
        track.append({"seq": st.seq, "tick": _r(T, 3), "dx": (st.x_raw - before.x_raw) / 32.0,
                      "dy": (st.y_raw - before.y_raw) / 32.0, "dz": (st.z_raw - before.z_raw) / 32.0})
    return {"source": "attacker_observed_displacement", "available": bool(track),
            "precision_blocks": 1 / 32.0, "track": track}


# --------------------------------------------------------------------------------- entry

def pair_paths(path_a: str, path_b: Optional[str] = None, *, window: int = DEFAULT_WINDOW_TICKS,
               rtt_ms: Tuple[Optional[float], Optional[float]] = (None, None), force: bool = False,
               streams: bool = True) -> Dict[str, Any]:
    a = load_ctx(path_a, "A", rtt_ms[0])
    b = load_ctx(path_b, "B", rtt_ms[1]) if path_b else None
    return pair_contexts(a, b, window=window, force=force, streams=streams)


def pair_contexts(a: FileCtx, b: Optional[FileCtx], *, window: int = DEFAULT_WINDOW_TICKS,
                  force: bool = False, streams: bool = True) -> Dict[str, Any]:
    doc: Dict[str, Any] = {"format": PAIR_FORMAT, "version": PAIR_VERSION,
                           "tool": {"name": "prcpair", "version": TOOL_VERSION},
                           "units": {"position": "blocks", "velocity_raw": "S12 short (1/8000 block per tick)",
                                     "tick": "server tick (S03 worldAge scale)", "t_ns": "ns since the file's start",
                                     "angles": "degrees, as sent (yaw not wrapped)"}}
    hits: List[Dict[str, Any]] = []
    files = [a] + ([b] if b else [])
    doc["files"] = [_file_info(c) for c in files]
    directions = []
    if b is None:
        doc["mode"] = "single"
        has_vel = any(p.pid == 0x12 and p.f and p.f["entityId"] == a.rec.self_id for p in a.rec.rx)
        directions.append(_victim_only(a, hits))
        directions.append(_attacker_only(a, hits))
        doc["session"] = None
        doc["alignment"] = {"anchors": [a.clock.anchors], "residual_jitter_ticks": [_r(a.clock.residual_jitter_ticks, 4)],
                            "pings_ms": [_r(a.clock.ping.rtt_ms, 2)], "shared_events": None}
        doc["single_file_has_own_velocity"] = has_vel
    else:
        doc["mode"] = "paired"
        sess = session_check(a, b)
        doc["session"] = sess
        if not sess["same_session"] and not force:
            doc["hits"] = []
            doc["summary"] = {"error": "not the same session: " + "; ".join(sess["reasons"])}
            return doc
        shared = shared_events(a, b)
        # A file without absolute anchors is moved onto the other with the shared events.
        # (median_offset_ticks is A - B.)
        for x, y in ((a, b), (b, a)):
            if not x.clock.absolute and y.clock.absolute and shared.get("count"):
                off = shared["median_offset_ticks"]
                x.clock.shift_ticks = -off if x is a else off
                x.clock.shift_ticks = float(round(x.clock.shift_ticks))
                shared = shared_events(a, b)
                shared["shifted_file"] = x.key
        doc["alignment"] = {
            "anchors": [a.clock.anchors, b.clock.anchors],
            "residual_jitter_ticks": [_r(a.clock.residual_jitter_ticks, 4), _r(b.clock.residual_jitter_ticks, 4)],
            "pings_ms": [_r(a.clock.ping.rtt_ms, 2), _r(b.clock.ping.rtt_ms, 2)],
            "ping_jitter_ms": [_r(a.clock.ping.jitter_ms, 2), _r(b.clock.ping.jitter_ms, 2)],
            "shared_events": shared,
            "sigma_ticks": _r(_sigma(a, b), 4),
        }
        vrows: Dict[int, Dict[str, Any]] = {}
        directions.append(_direction(a, b, window, hits, vrows))
        directions.append(_direction(b, a, window, hits, vrows))
        doc["alignment"]["rtt_calibrated_ms"] = [_r(a.rtt_calibrated, 2), _r(b.rtt_calibrated, 2)]
        doc["files"] = [_file_info(c) for c in files]
    hits.sort(key=lambda h: (h["server_tick"], 0 if h["label"].startswith("matched") else 1))
    for i, h in enumerate(hits):
        h["id"] = i
    doc["directions"] = directions
    doc["hits"] = hits
    labels: Dict[str, int] = {}
    for h in hits:
        labels[h["label"]] = labels.get(h["label"], 0) + 1
    causes: Dict[str, int] = {}
    for h in hits:
        if h["label"] == "unmatched_velocity":
            causes[h["cause"]] = causes.get(h["cause"], 0) + 1
    doc["summary"] = {"labels": labels, "unmatched_causes": causes}
    if streams:
        doc["streams"] = {c.key: file_streams(c) for c in files}
    return doc


def _file_info(c: FileCtx) -> Dict[str, Any]:
    r = c.rec
    return {"key": c.key, "path": r.path, "recordingId": r.recording_id, "createdUnixMs": r.created_unix_ms,
            "serverAddress": r.server_address, "self": {"entityId": r.self_id, "uuid": r.self_uuid, "name": r.self_name},
            "clean_end": r.clean_end, "truncated": r.truncated, "clock": c.clock.to_json(),
            "rtt_calibrated_ms": _r(c.rtt_calibrated, 2)}


__all__ = ["pair_paths", "pair_contexts", "load_ctx", "session_check", "shared_events", "victim_events",
           "attacks_on", "match_monotone", "PAIR_FORMAT", "PAIR_VERSION", "FileCtx"]
