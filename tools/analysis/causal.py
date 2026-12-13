"""Causal chains of one .prc recording (PLAN.md section 10, `prcdump.py --causal`).

Two kinds of chain, each a plain JSON-ready dict:

* attack chain, per ATTACK record (and per acted-on left CLICK without ATTACK, a miss; and per
  C02 ATTACK without ATTACK record, for recordings older than the combat records). The client
  order verified live (HANDOFF.md section 5.1) is

      CLICK -> C0A -> ATTACK -> [C09] -> C02 -> ATTACK_RESULT -> player tick (PLAYER_PRE)

  followed by the server's answer: the target's hurt (S1A status 2, S0B animation 1, S29 hurt
  sound; S1C metadata reported too), the target's movement packets (observed knockback), and
  the echo of the server's sprint reset to the attacker itself (own S1C sprint bit cleared,
  then own S20), which only comes when the server held the attacker sprinting (ATTACK flag
  serverSprintState) and registered the hit.

* own-S12 chain, per NET_RX S12 for the own entity id: RX -> PKT_APPLY_BEGIN/END ->
  PLAYER_PRE motion of the next player tick (expected == S12 raw / 8000) -> C04/C06 positions
  of the next ticks -> any S08 correction; plus the attacker if the S12 came in a burst with a
  hurt for self and a swing (S0B animation 0) of another player.

    stream = load("x.prc")
    attacks = attack_chains(stream); hits = s12_chains(stream)
    summary = summarize(attacks, hits)
    print(format_table(attacks[0]))

Ticks: every event carries the client tick it belongs to by position (the tick of the last
TICK_START before it), which is exact also for records of the network thread, whose recorded
`tick` is approximate (FORMAT.md 4.3). Times are milliseconds from the record timestamps.
"""

from __future__ import annotations

import math
import os
import statistics
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional, Union

from prc import protocol47
from prc.container import PrcFile
from prc.entities import EntityTracker
from prc.records import decode_payload

SELF_INFO, ENTITY_JOIN, AUTO_INPUT = 0x10, 0x34, 0x15
TICK_START = 0x21
PLAYER_PRE, PLAYER_POST, OTHER_PLAYER = 0x30, 0x31, 0x32
CLICK, ATTACK, ATTACK_RESULT = 0x43, 0x44, 0x45
NET_RX, NET_TX, APPLY_BEGIN, APPLY_END = 0x50, 0x51, 0x53, 0x54

_KEEP = frozenset({SELF_INFO, ENTITY_JOIN, AUTO_INPUT, TICK_START, PLAYER_PRE, PLAYER_POST,
                   OTHER_PLAYER, CLICK, ATTACK, ATTACK_RESULT, NET_RX, NET_TX, APPLY_BEGIN,
                   APPLY_END})

# Clientbound packets decoded (others keep id and time only).
_RX_DECODE = frozenset({0x01, 0x07, 0x08, 0x0B, 0x0C, 0x0E, 0x0F, 0x12, 0x13, 0x15, 0x17, 0x18,
                        0x1A, 0x1C, 0x20, 0x29, 0x38})
# Serverbound packets decoded.
_TX_DECODE = frozenset({0x02, 0x04, 0x06, 0x09, 0x0B})
_TX_MOVE = frozenset({0x03, 0x04, 0x05, 0x06})
_ENTITY_TRACKER_PACKETS = frozenset({0x01, 0x07, 0x0C, 0x0E, 0x0F, 0x13, 0x38})

SPRINT_BIT = 0x08  # entity flag byte, metadata index 0
HEALTH_INDEX = 6
SLOWDOWN = 0.6  # client-side attacker slowdown (PLAN 2.6)
TICK_MS = 50.0

# Order in which the client links of an attack click are expected (HANDOFF 5.1).
CLIENT_ORDER = ("CLICK", "C0A", "ATTACK", "C09", "C02", "ATTACK_RESULT", "PLAYER_PRE")


@dataclass(slots=True)
class Event:
    i: int  # index in Stream.events
    seq: int
    t_ns: int
    tick: int  # by position: tick of the last TICK_START at or before this record
    frame: int  # as recorded
    type_id: int
    f: dict[str, Any]  # decoded record fields; for NET_RX/NET_TX the decoded packet
    pid: Optional[int] = None  # packet id of NET_RX/NET_TX
    self_id: Optional[int] = None  # own entity id at this point of the stream
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class Stream:
    path: Optional[str]
    events: list[Event]
    rx_index: dict[int, int]  # NET_RX seq -> event index
    apply_begin: dict[int, int]  # rxSeq -> event index
    apply_end: dict[int, int]
    tick_start: dict[int, int]  # tick -> event index of its TICK_START
    tracker: EntityTracker  # state at the end of the stream

    def __len__(self) -> int:
        return len(self.events)


# ---------------------------------------------------------------------------------------------
# Loading


def load(source: Union[str, "os.PathLike[str]", PrcFile]) -> Stream:
    """Reads the records the chains need; tolerant of truncated files (as PrcFile is)."""
    if isinstance(source, PrcFile):
        return _load(source)
    with PrcFile.open(source) as prc:
        return _load(prc)


def _load(prc: PrcFile) -> Stream:
    events: list[Event] = []
    rx_index: dict[int, int] = {}
    apply_begin: dict[int, int] = {}
    apply_end: dict[int, int] = {}
    tick_start: dict[int, int] = {}
    tracker = EntityTracker()
    server_pos: dict[int, list[int]] = {}  # entity -> raw 1/32 block position (S0C/S18/S15/S17)
    other_dist: dict[int, float] = {}  # entity -> distance of its last OTHER_PLAYER record
    last_move_tx: Optional[tuple[float, float, float]] = None
    tick = 0
    for fr in prc.frames():
        t = fr.type_id
        if t not in _KEEP:
            continue
        fields = decode_payload(t, fr.payload)
        if fields is None:
            continue
        pid: Optional[int] = None
        if t in (NET_RX, NET_TX):
            pid = fields.get("packetId")
            wanted = _RX_DECODE if t == NET_RX else _TX_DECODE
            if (pid in wanted and "_error" not in fields and not fields.get("cut")
                    and not fields.get("withheld")):
                packet = protocol47.decode_packet("S" if t == NET_RX else "C", fields["data"])
                if "_error" in packet:
                    packet = {}
            else:
                packet = {}
            fields = packet
        elif "_error" in fields:
            continue
        if t == TICK_START:
            tick = fr.tick
        ev = Event(len(events), fr.seq, fr.t_ns, tick, fr.frame, t, fields, pid)
        # Entity tracking, in stream order.
        if t == NET_RX and fields:
            if pid in _ENTITY_TRACKER_PACKETS:
                tracker.feed_packet(pid, fields, fr.seq)
                if pid in (0x01, 0x07):
                    server_pos.clear()
                    other_dist.clear()
                elif pid == 0x13:
                    for eid in fields.get("entityIds", ()):
                        server_pos.pop(eid, None)
                        other_dist.pop(eid, None)
            _track_position(ev, server_pos)
            if pid in (0x0B, 0x1A, 0x12, 0x29, 0x1C):
                eid = fields.get("entityId")
                if isinstance(eid, int):
                    ev.extra["who"] = tracker.describe(eid)
                    if eid in other_dist:
                        ev.extra["distance"] = other_dist[eid]
            if pid == 0x08 and last_move_tx is not None:
                ev.extra["lastReported"] = last_move_tx
        elif t in (SELF_INFO, ENTITY_JOIN):
            tracker.feed_record(t, fields, fr.seq)
        elif t == OTHER_PLAYER:
            eid = fields.get("entityId")
            other_dist[eid] = fields.get("distance")
            if eid not in server_pos:
                server_pos[eid] = [fields["serverPosX"], fields["serverPosY"], fields["serverPosZ"]]
        elif t == NET_TX and pid in (0x04, 0x06) and fields:
            last_move_tx = (fields["x"], fields["y"], fields["z"])
        elif t in (ATTACK, ATTACK_RESULT):
            ev.extra["who"] = tracker.describe(fields["targetId"])
        ev.self_id = tracker.self_id
        if t == NET_RX:
            rx_index[fr.seq] = ev.i
        elif t == APPLY_BEGIN:
            apply_begin.setdefault(fields["rxSeq"], ev.i)
        elif t == APPLY_END:
            apply_end.setdefault(fields["rxSeq"], ev.i)
        elif t == TICK_START:
            tick_start.setdefault(tick, ev.i)
        events.append(ev)
    return Stream(prc.path, events, rx_index, apply_begin, apply_end, tick_start, tracker)


def _track_position(ev: Event, server_pos: dict[int, list[int]]) -> None:
    """Movement packets get extra["delta"]: the move in 1/32 blocks (None if unknown)."""
    f = ev.f
    pid = ev.pid
    if pid == 0x0C or pid == 0x18:
        eid = f.get("entityId")
        new = [f.get("xRaw"), f.get("yRaw"), f.get("zRaw")]
        if None in new:
            return
        old = server_pos.get(eid)
        if pid == 0x18:
            ev.extra["delta"] = [n - o for n, o in zip(new, old)] if old is not None else None
        server_pos[eid] = new
    elif pid in (0x15, 0x17):
        eid = f.get("entityId")
        d = [f.get("dxRaw"), f.get("dyRaw"), f.get("dzRaw")]
        if None in d:
            return
        ev.extra["delta"] = d
        if eid in server_pos:
            server_pos[eid] = [p + q for p, q in zip(server_pos[eid], d)]


# ---------------------------------------------------------------------------------------------
# Helpers


def _ms(a: Event, b: Event) -> float:
    """Milliseconds from a to b."""
    return round((b.t_ns - a.t_ns) / 1e6, 3)


def _link(name: str, ev: Event, anchor: Optional[Event] = None, **extra: Any) -> dict[str, Any]:
    out: dict[str, Any] = {"link": name, "seq": ev.seq, "tick": ev.tick, "frame": ev.frame,
                           "t": round(ev.t_ns / 1e9, 6)}
    if anchor is not None:
        out["dtMs"] = _ms(anchor, ev)
        out["dtTicks"] = ev.tick - anchor.tick
    out.update(extra)
    return out


def _since(name: str, ev: Event, ref: Event) -> dict[str, Any]:
    return {f"since{name}Ms": _ms(ref, ev), f"since{name}Ticks": ev.tick - ref.tick}


def _flags(ev: Event) -> list[str]:
    v = ev.f.get("flags")
    return v if isinstance(v, list) else []


def _vec(f: dict[str, Any], prefix: str) -> list[float]:
    return [f[prefix + "X"], f[prefix + "Y"], f[prefix + "Z"]]


def _is_rx(ev: Event, pid: int) -> bool:
    return ev.type_id == NET_RX and ev.pid == pid


def _is_tx(ev: Event, pid: int) -> bool:
    return ev.type_id == NET_TX and ev.pid == pid


def _is_c02_attack(ev: Event) -> bool:
    return _is_tx(ev, 0x02) and ev.f.get("actionId") == 1


def _meta(ev: Event, index: int) -> Any:
    for entry in ev.f.get("metadata") or ():
        if entry.get("index") == index:
            return entry.get("value")
    return None


def _is_hurt_sound(ev: Event, near: Optional[list[float]]) -> bool:
    name = ev.f.get("soundName")
    if not isinstance(name, str) or not name.endswith(".hurt"):
        return False
    if near is None:
        return True
    x, y, z = ev.f.get("x"), ev.f.get("y"), ev.f.get("z")
    if None in (x, y, z):
        return True
    return math.dist((x, y, z), near) <= 4.0


def _first(events: list[Event], start: int, stop: int, pred) -> Optional[Event]:
    for k in range(start, min(stop, len(events))):
        if pred(events[k]):
            return events[k]
    return None


def _tick_end_index(s: Stream, start: int, last_tick: int) -> int:
    """Index of the first event after `start` whose tick is above last_tick."""
    if not s.tick_start:
        # A recording without TICK_START records (early dev files): ticks by time.
        e = s.events[start]
        return _time_end_index(s, start, e.t_ns + int((last_tick + 1 - e.tick) * TICK_MS * 1e6))
    k = s.tick_start.get(last_tick + 1)
    if k is not None and k > start:
        return k
    # The tick may be missing (dropped record): scan.
    k = start
    n = len(s.events)
    while k < n and s.events[k].tick <= last_tick:
        k += 1
    return k


def _time_end_index(s: Stream, start: int, limit_ns: int) -> int:
    k = start
    n = len(s.events)
    while k < n and s.events[k].t_ns <= limit_ns:
        k += 1
    return k


def _describe(ev: Optional[Event], eid: int) -> dict[str, Any]:
    if ev is not None and "who" in ev.extra:
        return ev.extra["who"]
    return {"entityId": eid, "type": None, "uuid": None, "name": None}


# ---------------------------------------------------------------------------------------------
# Attack chains


def attack_chains(s: Stream, *, window_ticks: int = 10, hurt_window_ms: float = 1000.0,
                  echo_window_ticks: int = 20) -> list[dict[str, Any]]:
    """One chain per ATTACK, per acted-on left CLICK without ATTACK (miss), and per C02 ATTACK
    without ATTACK record, in stream order; numbered from 1 in "index"."""
    ev = s.events
    chains: list[dict[str, Any]] = []
    used_c02: set[int] = set()
    used_click: set[int] = set()
    anchors: list[tuple[str, int]] = []
    for e in ev:
        if e.type_id == ATTACK:
            anchors.append(("attack", e.i))
    for kind, a in anchors:
        chain = _attack_chain(s, a, window_ticks, hurt_window_ms, echo_window_ticks)
        if chain.get("_c02") is not None:
            used_c02.add(chain["_c02"])
        if chain.get("_click") is not None:
            used_click.add(chain["_click"])
        chains.append(chain)
    for e in ev:
        if (e.type_id == CLICK and e.i not in used_click and e.f.get("button") == "left"
                and "actedOn" in _flags(e)):
            chains.append(_miss_chain(s, e.i))
        elif _is_c02_attack(e) and e.i not in used_c02:
            chains.append(_attack_chain(s, e.i, window_ticks, hurt_window_ms, echo_window_ticks,
                                        from_c02=True))
    chains.sort(key=lambda c: c["seq"])
    _resolve_ambiguous_hurts(chains)
    for n, c in enumerate(chains, 1):
        c["index"] = n
        if "_answer" in c:
            _server_answer(s, c)
        c.pop("_c02", None)
        c.pop("_click", None)
        c.pop("_hurt_i", None)
        c.pop("_answer", None)
        _finish_status(c)
    # Keys in a readable order.
    return [_ordered(c) for c in chains]


_KEY_ORDER = ("chain", "index", "kind", "status", "seq", "tick", "t", "target", "auto", "links",
              "order", "motion", "hurt", "knockback", "sprintEcho", "missing", "deviations",
              "notes")


def _ordered(c: dict[str, Any]) -> dict[str, Any]:
    out = {k: c[k] for k in _KEY_ORDER if k in c}
    out.update({k: v for k, v in c.items() if k not in out})
    return out


def _auto_tag(s: Stream, click_i: int) -> Optional[dict[str, Any]]:
    """The AUTO_INPUT KEY attack/click of the same tick before this CLICK, if any."""
    ev = s.events
    tick = ev[click_i].tick
    k = click_i - 1
    while k >= 0 and ev[k].tick == tick and ev[k].type_id != TICK_START:
        e = ev[k]
        if e.type_id == CLICK:
            break
        if (e.type_id == AUTO_INPUT and e.f.get("event") == "KEY"
                and e.f.get("binding") == "attack" and e.f.get("action") == "click"):
            return {"runId": e.f.get("runId"), "clickIndex": e.f.get("clickIndex"), "seq": e.seq}
        k -= 1
    return None


def _miss_chain(s: Stream, c: int) -> dict[str, Any]:
    ev = s.events
    click = ev[c]
    stop = c + 1
    while stop < len(ev) and ev[stop].type_id not in (CLICK, ATTACK, TICK_START):
        stop += 1
    links = [_link("CLICK", click, click, button="left", hitType=click.f.get("hitType"),
                   hitEntityId=click.f.get("hitEntityId"), flags=_flags(click))]
    c0a = _first(ev, c + 1, stop, lambda e: _is_tx(e, 0x0A))
    missing, deviations = [], []
    if c0a is not None:
        links.append(_link("C0A", c0a, click))
    else:
        missing.append("C0A")
    hit_type = click.f.get("hitType")
    kind = "block" if hit_type == "block" else "miss"
    if hit_type == "entity":
        kind = "entity_without_attack"
        deviations.append("CLICK hit an entity but no ATTACK followed")
    return {"chain": "attack", "kind": kind, "seq": click.seq, "tick": click.tick,
            "t": round(click.t_ns / 1e9, 6),
            "target": _describe(None, click.f.get("hitEntityId", -1)) if hit_type == "entity" else None,
            "auto": _auto_tag(s, c), "links": links, "missing": missing,
            "deviations": deviations, "notes": [], "_click": c}


def _attack_chain(s: Stream, a: int, window_ticks: int, hurt_window_ms: float,
                  echo_window_ticks: int, from_c02: bool = False) -> dict[str, Any]:
    ev = s.events
    n = len(ev)
    anchor_ev = ev[a]
    tick = anchor_ev.tick
    missing: list[str] = []
    deviations: list[str] = []
    notes: list[str] = []
    attack: Optional[Event] = None if from_c02 else anchor_ev

    # The tick's bounds, and the previous/next attack-ish boundaries.
    lo = a - 1
    while lo >= 0 and ev[lo].type_id != TICK_START and ev[lo].type_id != ATTACK and not (
            from_c02 and _is_c02_attack(ev[lo])):
        lo -= 1
    lo += 1  # first index after the boundary
    hi = a + 1
    while hi < n and ev[hi].type_id not in (TICK_START, ATTACK, CLICK) and not (
            from_c02 and _is_c02_attack(ev[hi])):
        hi += 1

    # CLICK: the last left CLICK before the anchor in the same segment.
    click = None
    for k in range(a - 1, lo - 1, -1):
        if ev[k].type_id == CLICK and ev[k].f.get("button") == "left":
            click = ev[k]
            break
    if from_c02:
        target_id = anchor_ev.f.get("entityId")
        c02: Optional[Event] = anchor_ev
        deviations.append("no ATTACK record for this C02 (recording without combat records?)")
    else:
        target_id = attack.f["targetId"]
        c02 = _first(ev, a + 1, hi, _is_c02_attack)
        if c02 is None:
            # Anywhere later, before the next ATTACK (out of the verified place).
            k = a + 1
            while k < n and ev[k].type_id != ATTACK:
                if _is_c02_attack(ev[k]):
                    c02 = ev[k]
                    deviations.append("C02 not in the attack's tick/segment")
                    break
                k += 1
    anchor = click or anchor_ev
    start = click.i + 1 if click is not None else lo
    c0a = None
    for k in range(a - 1, start - 1, -1):
        if _is_tx(ev[k], 0x0A):
            c0a = ev[k]
            break
    if c0a is None:
        late = _first(ev, a + 1, max(hi, c02.i if c02 is not None else hi),
                      lambda e: _is_tx(e, 0x0A))
        if late is not None:
            c0a = late
    c09 = None
    result = None
    if attack is not None:
        end = c02.i if c02 is not None else hi
        c09 = _first(ev, a + 1, end, lambda e: _is_tx(e, 0x09))
        result = _first(ev, a + 1, hi,
                        lambda e: e.type_id == ATTACK_RESULT and e.f.get("targetId") == target_id)
        if result is None:
            result = _first(ev, a + 1, hi, lambda e: e.type_id == ATTACK_RESULT)
    last_client = result or c02 or anchor_ev
    pre = _first(ev, last_client.i + 1, n, lambda e: e.type_id == PLAYER_PRE)
    post = _first(ev, pre.i + 1, n, lambda e: e.type_id == PLAYER_POST) if pre is not None else None

    links: list[dict[str, Any]] = []
    present: dict[str, Event] = {}
    for name, e in (("CLICK", click), ("C0A", c0a), ("ATTACK", attack), ("C09", c09),
                    ("C02", c02), ("ATTACK_RESULT", result), ("PLAYER_PRE", pre)):
        if e is None:
            if name not in ("C09",) and not (name in ("ATTACK", "ATTACK_RESULT") and from_c02):
                missing.append(name)
            continue
        present[name] = e
        extra: dict[str, Any] = {}
        if name == "CLICK":
            extra = {"hitType": e.f.get("hitType"), "hitEntityId": e.f.get("hitEntityId"),
                     "flags": _flags(e)}
        elif name == "C02":
            extra = {"entityId": e.f.get("entityId")}
            if e.f.get("entityId") != target_id:
                deviations.append(f"C02 names entity {e.f.get('entityId')}, ATTACK {target_id}")
        elif name == "C09":
            extra = {"slot": e.f.get("slot")}
        elif name == "ATTACK":
            extra = {"targetKind": e.f.get("targetKind"), "flags": _flags(e),
                     "distance": e.f.get("distance")}
        links.append(_link(name, e, anchor, **extra))

    links.sort(key=lambda link: link["seq"])  # as observed

    # Verified order.
    order_dev = []
    names = [nm for nm in CLIENT_ORDER if nm in present]
    for x in range(len(names)):
        for y in range(x + 1, len(names)):
            if present[names[x]].seq > present[names[y]].seq:
                order_dev.append(f"{names[y]} before {names[x]}")
    if pre is not None and attack is not None and pre.tick != attack.tick:
        order_dev.append(f"player tick after the attack is tick {pre.tick}, not {attack.tick}")
    if click is not None and attack is not None and click.tick != attack.tick:
        order_dev.append("CLICK and ATTACK in different ticks")
    deviations.extend(order_dev)
    order = {"expected": list(CLIENT_ORDER), "observed": names, "verified": not order_dev,
             "deviations": order_dev}

    chain: dict[str, Any] = {
        "chain": "attack", "kind": "attack" if not from_c02 else "c02_without_attack_record",
        "seq": anchor.seq, "tick": anchor.tick, "t": round(anchor.t_ns / 1e9, 6),
        "target": _describe(attack or result or c02, target_id),
        "auto": _auto_tag(s, click.i) if click is not None else None,
        "links": links, "order": order, "_c02": c02.i if c02 is not None else None,
        "_click": click.i if click is not None else None,
    }
    if click is not None and click.f.get("hitEntityId") not in (None, -1, target_id):
        notes.append(f"CLICK hit test names entity {click.f.get('hitEntityId')}")

    # Own motion and sprint around the attack.
    if attack is not None:
        chain["motion"] = _motion(attack, result, post, s, deviations)

    # Server's answer.
    ref = c02 or anchor_ev
    target_pos = _vec(attack.f, "target") if attack is not None else None
    chain["hurt"] = _hurt(s, ref, target_id, target_pos, hurt_window_ms, chain)
    # Knockback and sprint echo depend on the hurt, which may still move to another attack
    # (_resolve_ambiguous_hurts): computed by _server_answer afterwards.
    server_sprint = None if attack is None else ("serverSprintState" in _flags(attack))
    chain["_answer"] = (ref.i, target_id, server_sprint, window_ticks, echo_window_ticks)
    chain["knockback"] = None
    chain["sprintEcho"] = None
    chain["missing"] = missing
    chain["deviations"] = deviations
    chain["notes"] = notes
    return chain


def _motion(attack: Event, result: Optional[Event], post: Optional[Event], s: Stream,
            deviations: list[str]) -> dict[str, Any]:
    f = attack.f
    before = _vec(f, "motion")
    sprint_before = "sprinting" in _flags(attack)
    kb_level = f.get("knockbackLevel") or 0
    expected = f.get("targetKind") == "player" and (sprint_before or kb_level > 0)
    out: dict[str, Any] = {"before": before, "sprintBefore": sprint_before,
                           "serverSprintBefore": "serverSprintState" in _flags(attack),
                           "knockbackLevel": kb_level, "slowdownExpected": expected}
    if result is None:
        out["after"] = None
        return out
    after = _vec(result.f, "motion")
    sprint_after = "sprinting" in _flags(result)
    slowed = after[0] == before[0] * SLOWDOWN and after[2] == before[2] * SLOWDOWN
    unchanged = after[0] == before[0] and after[2] == before[2]
    if before[0] == 0.0 and before[2] == 0.0:
        observed: Optional[bool] = None  # x 0.6 of nothing cannot be seen
    elif slowed:
        observed = True
    elif unchanged:
        observed = False
    else:
        observed = None
        deviations.append("motion changed between ATTACK and ATTACK_RESULT, but not by x0.6")
    out.update({"after": after, "sprintAfter": sprint_after, "slowdownObserved": observed,
                "yUnchanged": after[1] == before[1]})
    if expected and observed is False:
        deviations.append("client slowdown x0.6 expected but not applied")
    if not expected and observed is True:
        deviations.append("client slowdown x0.6 applied but not expected")
    if expected and sprint_before and sprint_after:
        deviations.append("sprint not reset by the attack")
    if post is not None:
        out["sprintPlayerPost"] = "sprinting" in _flags(post)
        out["playerPostMotion"] = _vec(post.f, "motion")
    # C0B sprint packets in the attack tick and the next one.
    c0b = []
    k = attack.i + 1
    while k < len(s.events) and s.events[k].tick <= attack.tick + 1:
        e = s.events[k]
        if _is_tx(e, 0x0B) and e.f.get("action") in ("START_SPRINTING", "STOP_SPRINTING"):
            c0b.append({"seq": e.seq, "tick": e.tick, "action": e.f.get("action")})
        k += 1
    out["c0bSprint"] = c0b
    return out


def _hurt(s: Stream, ref: Event, target_id: int, target_pos: Optional[list[float]],
          window_ms: float, chain: dict[str, Any]) -> dict[str, Any]:
    ev = s.events
    end = _time_end_index(s, ref.i + 1, ref.t_ns + int(window_ms * 1e6))
    found: dict[str, Event] = {}
    for k in range(ref.i + 1, end):
        e = ev[k]
        if e.type_id != NET_RX or not e.f:
            continue
        if e.pid == 0x1A and e.f.get("entityId") == target_id and e.f.get("status") == 2:
            found.setdefault("S1A", e)
        elif e.pid == 0x0B and e.f.get("entityId") == target_id and e.f.get("animation") == 1:
            found.setdefault("S0B", e)
        elif e.pid == 0x29 and _is_hurt_sound(e, target_pos):
            found.setdefault("S29", e)
        elif e.pid == 0x1C and e.f.get("entityId") == target_id:
            found.setdefault("S1C", e)
            if _meta(e, HEALTH_INDEX) is not None:
                found.setdefault("S1C_health", e)
    out: dict[str, Any] = {}
    for name in ("S1A", "S0B", "S29", "S1C", "S1C_health"):
        e = found.get(name)
        if e is None:
            out[name] = None
            continue
        item = _link(name, e, None, **_since("C02", e, ref))
        if name.startswith("S1C"):
            item["health"] = _meta(e, HEALTH_INDEX)
        if name == "S29":
            item["sound"] = e.f.get("soundName")
        out[name] = item
    evidence = [found[k] for k in ("S1A", "S0B", "S29") if k in found]
    first = min(evidence, key=lambda e: e.seq) if evidence else None
    chain["_hurt_i"] = first.i if first is not None else None
    if first is not None:
        out["first"] = first.seq
        out["rttMs"] = _ms(ref, first)
        out["rttTicks"] = first.tick - ref.tick
        # Other attacks on the same target sent between C02 and the hurt: ambiguous.
        others = [ev[k].seq for k in range(ref.i + 1, first.i)
                  if _is_c02_attack(ev[k]) and ev[k].f.get("entityId") == target_id]
        out["laterC02Before"] = others
    else:
        out["first"] = None
        out["rttMs"] = None
        out["rttTicks"] = None
        out["laterC02Before"] = []
    out["_ref"] = ref.seq
    return out


def _server_answer(s: Stream, c: dict[str, Any]) -> None:
    ref_i, target_id, server_sprint, window_ticks, echo_window_ticks = c["_answer"]
    ref = s.events[ref_i]
    hurt_ev = s.events[c["_hurt_i"]] if c.get("_hurt_i") is not None else None
    c["knockback"] = _knockback(s, hurt_ev or ref, target_id, window_ticks,
                                "hurt" if hurt_ev is not None else "C02")
    c["sprintEcho"] = _sprint_echo(s, ref, hurt_ev, echo_window_ticks, server_sprint,
                                   c["deviations"])


def _resolve_ambiguous_hurts(chains: list[dict[str, Any]]) -> None:
    """A hurt that arrived after a later C02 on the same target is given to the attack whose
    C02 + median unambiguous RTT is closest to it; the other attacks lose it."""
    rtts = [c["hurt"]["rttMs"] for c in chains if c.get("hurt") and c["hurt"]["rttMs"] is not None
            and not c["hurt"]["laterC02Before"]]
    median = statistics.median(rtts) if rtts else None
    by_hurt: dict[int, list[dict[str, Any]]] = {}
    for c in chains:
        h = c.get("hurt")
        if h and h["first"] is not None:
            by_hurt.setdefault(h["first"], []).append(c)
    for hurt_seq, claimants in by_hurt.items():
        if len(claimants) < 2:
            if claimants and claimants[0]["hurt"]["laterC02Before"]:
                claimants[0]["hurt"]["ambiguous"] = True
            continue
        if median is None:
            winner = claimants[-1]  # the latest C02 before the hurt
        else:
            winner = min(claimants, key=lambda c: abs(c["hurt"]["rttMs"] - median))
        for c in claimants:
            c["hurt"]["ambiguous"] = True
            if c is winner:
                continue
            h = c["hurt"]
            how = (f"median RTT {median:.3f} ms" if median is not None
                   else "no unambiguous RTT: latest C02")
            c["notes"].append(f"hurt at seq {hurt_seq} attributed to the attack at seq "
                              f"{winner['seq']} ({how})")
            h["attributedTo"] = winner["seq"]
            for key in ("S1A", "S0B", "S29", "first", "rttMs", "rttTicks"):
                h[key] = None
            c["_hurt_i"] = None


def _knockback(s: Stream, start_ev: Event, target_id: int, window_ticks: int,
               start_name: str) -> dict[str, Any]:
    ev = s.events
    first_tick = start_ev.tick
    end = _tick_end_index(s, start_ev.i, first_tick + window_ticks - 1)
    per_tick: dict[int, list[int]] = {}
    packets = []
    velocity = []
    unknown = 0
    for k in range(start_ev.i, end):
        e = ev[k]
        if e.type_id != NET_RX or not e.f or e.f.get("entityId") != target_id:
            continue
        if e.pid in (0x15, 0x17, 0x18):
            d = e.extra.get("delta")
            name = {0x15: "S15", 0x17: "S17", 0x18: "S18"}[e.pid]
            packets.append({"packet": name, "seq": e.seq, "tickOffset": e.tick - first_tick,
                            "delta": d})
            if d is None:
                unknown += 1
                continue
            acc = per_tick.setdefault(e.tick - first_tick, [0, 0, 0])
            for j in range(3):
                acc[j] += d[j]
        elif e.pid == 0x12:
            velocity.append({"seq": e.seq, "tickOffset": e.tick - first_tick,
                             "raw": [e.f.get("vxRaw"), e.f.get("vyRaw"), e.f.get("vzRaw")]})
    total = [sum(v[j] for v in per_tick.values()) for j in range(3)]
    return {"from": start_name, "fromSeq": start_ev.seq, "windowTicks": window_ticks,
            "sum32": total, "sumBlocks": [v / 32 for v in total],
            "perTick": [{"tickOffset": t, "delta32": per_tick[t]} for t in sorted(per_tick)],
            "packets": len(packets), "unknownTeleports": unknown, "targetS12": velocity}


def _sprint_echo(s: Stream, ref: Event, hurt: Optional[Event], window_ticks: int,
                 server_sprint: Optional[bool], deviations: list[str]) -> dict[str, Any]:
    ev = s.events
    end = _tick_end_index(s, ref.i, ref.tick + window_ticks)
    echo = None
    stopped_by = None
    for k in range(ref.i + 1, end):
        e = ev[k]
        if _is_tx(e, 0x0B) and e.f.get("action") in ("START_SPRINTING", "STOP_SPRINTING"):
            stopped_by = {"seq": e.seq, "action": e.f.get("action")}
            break
        if (_is_rx(e, 0x1C) and e.self_id is not None and e.f.get("entityId") == e.self_id
                and _meta(e, 0) is not None):
            echo = e
            break
    expected = bool(hurt is not None and server_sprint)
    out: dict[str, Any] = {"expected": expected, "serverSprintBefore": server_sprint}
    if echo is None:
        out["S1C"] = None
        out["S20"] = None
        if stopped_by is not None:
            out["stoppedAtC0B"] = stopped_by
        if expected:
            deviations.append("no own S1C sprint echo after a registered hit while the server "
                              "held sprint")
        return out
    flags = _meta(echo, 0)
    sprint = bool(flags & SPRINT_BIT) if isinstance(flags, int) else None
    item = _link("S1C", echo, None, sprint=sprint, flagsByte=flags, **_since("C02", echo, ref))
    if hurt is not None:
        item.update(_since("Hurt", echo, hurt))
    out["S1C"] = item
    s20 = _first(ev, echo.i + 1, _tick_end_index(s, echo.i, echo.tick + 1),
                 lambda e: _is_rx(e, 0x20) and e.f.get("entityId") == echo.self_id)
    out["S20"] = _link("S20", s20, None, **_since("C02", s20, ref)) if s20 is not None else None
    if expected and sprint:
        deviations.append("own S1C after the hit still has sprint on")
    if not expected:
        out["note"] = "own S1C flags after the C02 without an expected sprint reset"
    if hurt is not None and echo.seq < hurt.seq:
        deviations.append("sprint echo before the target's hurt")
    return out


def _finish_status(c: dict[str, Any]) -> None:
    if c["kind"] in ("miss", "block", "entity_without_attack"):
        c["status"] = c["kind"] if c["kind"] != "entity_without_attack" else "incomplete"
        return
    optional = ("PLAYER_PRE", "CLICK") if c["kind"] == "c02_without_attack_record" else ("PLAYER_PRE",)
    client_missing = [m for m in c["missing"] if m not in optional]
    hurt = c.get("hurt") or {}
    if client_missing:
        c["status"] = "incomplete"
    elif hurt.get("first") is None:
        c["status"] = "no_damage"
        if "hurt" not in c["missing"]:
            c["missing"].append("hurt")
    else:
        c["status"] = "complete"
    if "hurt" in c and c["hurt"] is not None:
        c["hurt"].pop("_ref", None)


# ---------------------------------------------------------------------------------------------
# Own-S12 chains


def s12_chains(s: Stream, *, window_ticks: int = 10, burst_ms: float = 50.0) -> list[dict[str, Any]]:
    ev = s.events
    out = []
    for e in ev:
        if (_is_rx(e, 0x12) and e.f and e.self_id is not None
                and e.f.get("entityId") == e.self_id):
            out.append(_s12_chain(s, e, window_ticks, burst_ms))
    for n, c in enumerate(out, 1):
        c["index"] = n
    return [_ordered_hit(c) for c in out]


_HIT_ORDER = ("chain", "index", "status", "seq", "tick", "t", "velocityRaw", "velocity",
              "attacker", "links", "integration", "positions", "correction", "missing",
              "deviations", "notes")


def _ordered_hit(c: dict[str, Any]) -> dict[str, Any]:
    out = {k: c[k] for k in _HIT_ORDER if k in c}
    out.update({k: v for k, v in c.items() if k not in out})
    return out


def _s12_chain(s: Stream, rx: Event, window_ticks: int, burst_ms: float) -> dict[str, Any]:
    ev = s.events
    n = len(ev)
    raw = [rx.f["vxRaw"], rx.f["vyRaw"], rx.f["vzRaw"]]
    expected = [v / 8000.0 for v in raw]
    missing: list[str] = []
    deviations: list[str] = []
    notes: list[str] = []
    links = []
    last_tx = None
    last_move = None
    for k in range(rx.i - 1, -1, -1):
        e = ev[k]
        if e.type_id == NET_TX:
            if last_tx is None:
                last_tx = e
            if e.pid in _TX_MOVE:
                last_move = e
                break
    rx_link = _link("NET_RX S12", rx, rx)
    if last_tx is not None:
        rx_link["sinceLastTxMs"] = _ms(last_tx, rx)
        rx_link["lastTx"] = {"seq": last_tx.seq, "packetId": last_tx.pid}
    if last_move is not None:
        rx_link["sinceLastMoveTxMs"] = _ms(last_move, rx)
    links.append(rx_link)
    b = s.apply_begin.get(rx.seq)
    en = s.apply_end.get(rx.seq)
    for name, k in (("PKT_APPLY_BEGIN", b), ("PKT_APPLY_END", en)):
        if k is None:
            missing.append(name)
        else:
            links.append(_link(name, ev[k], rx))
    after = en if en is not None else (b if b is not None else rx.i)
    pre = _first(ev, after + 1, n, lambda e: e.type_id == PLAYER_PRE)
    post = _first(ev, pre.i + 1, n, lambda e: e.type_id == PLAYER_POST) if pre is not None else None
    integration: dict[str, Any] = {"expectedMotion": expected}
    if pre is None:
        missing.append("PLAYER_PRE")
    else:
        links.append(_link("PLAYER_PRE", pre, rx))
        motion = _vec(pre.f, "motion")
        equal = motion == expected
        integration.update({"preMotion": motion, "preEqual": equal,
                            "preDiff": [m - x for m, x in zip(motion, expected)]})
        # What happened between the apply and the player tick.
        between = []
        for k in range(after + 1, pre.i):
            e = ev[k]
            if e.type_id == ATTACK_RESULT:
                between.append("ATTACK_RESULT")
            elif e.type_id == APPLY_BEGIN:
                r = s.rx_index.get(e.f["rxSeq"])
                if r is not None:
                    other = ev[r]
                    if other.pid == 0x08 or other.pid == 0x27 or (
                            other.pid == 0x12 and other.f.get("entityId") == other.self_id):
                        between.append({0x08: "S08", 0x27: "S27", 0x12: "S12"}[other.pid])
        integration["between"] = between
        if "ATTACK_RESULT" in between:
            slowed = [expected[0] * SLOWDOWN, expected[1], expected[2] * SLOWDOWN]
            integration["preEqualAfterSlowdown"] = motion == slowed
            notes.append("own attack between apply and player tick (x0.6 on the fresh velocity)")
        if not equal and not between:
            deviations.append("PLAYER_PRE motion differs from S12/8000")
        if post is not None:
            integration["postMotion"] = _vec(post.f, "motion")
            integration["postPos"] = _vec(post.f, "pos")
            integration["prePos"] = _vec(pre.f, "pos")
    # Positions sent over the next ticks, from the player tick.
    start_ev = pre or rx
    end = _tick_end_index(s, start_ev.i, start_ev.tick + window_ticks - 1)
    positions = []
    for k in range(start_ev.i, end):
        e = ev[k]
        if e.type_id == NET_TX and e.pid in (0x04, 0x06) and e.f:
            positions.append({"seq": e.seq, "tickOffset": e.tick - start_ev.tick,
                              "packet": "C04" if e.pid == 0x04 else "C06",
                              "pos": [e.f["x"], e.f["y"], e.f["z"]],
                              "onGround": e.f.get("onGround")})
    corrections = []
    for k in range(rx.i + 1, end):
        e = ev[k]
        if _is_rx(e, 0x08) and e.f:
            item = _link("S08", e, rx)
            pos = [e.f["x"], e.f["y"], e.f["z"]]
            rel = e.f.get("relative") or []
            item["pos"] = pos
            item["relative"] = rel
            last = e.extra.get("lastReported")
            if last is not None and not rel:
                item["deltaVsReported"] = [p - q for p, q in zip(pos, last)]
            elif rel:
                item["deltaVsReported"] = None
            corrections.append(item)
    if corrections:
        deviations.append(f"{len(corrections)} S08 correction(s) within {window_ticks} ticks")
    return {"chain": "s12", "status": "ok" if not missing and not deviations else (
                "incomplete" if missing else "deviation"),
            "seq": rx.seq, "tick": rx.tick, "t": round(rx.t_ns / 1e9, 6), "velocityRaw": raw,
            "velocity": expected, "attacker": _attacker(s, rx, burst_ms), "links": links,
            "integration": integration, "positions": positions, "correction": corrections,
            "missing": missing, "deviations": deviations, "notes": notes}


def _attacker(s: Stream, rx: Event, burst_ms: float) -> dict[str, Any]:
    """The burst before the S12: hurt for self (S1A 2 / S0B 1) and the swing of another
    player (S0B 0); the attacker is the last swinging player."""
    ev = s.events
    limit = rx.t_ns - int(burst_ms * 1e6)
    hurt = []
    swings = []
    projectile = None
    k = rx.i - 1
    while k >= 0 and ev[k].t_ns >= limit:
        e = ev[k]
        if e.type_id == NET_RX and e.f:
            eid = e.f.get("entityId")
            if e.pid == 0x1A and eid == rx.self_id and e.f.get("status") == 2:
                hurt.append({"packet": "S1A", "seq": e.seq})
            elif e.pid == 0x0B and eid == rx.self_id and e.f.get("animation") == 1:
                hurt.append({"packet": "S0B", "seq": e.seq})
            elif e.pid == 0x0B and eid != rx.self_id and e.f.get("animation") == 0:
                who = e.extra.get("who") or {}
                swings.append((e, who))
            elif e.pid == 0x29 and e.f.get("soundName") == "random.bowhit":
                projectile = e.seq
        k -= 1
    out: dict[str, Any] = {"hurtForSelf": sorted(hurt, key=lambda h: h["seq"])}
    players = [(e, who) for e, who in swings if who.get("type") in ("player", None)]
    if hurt and players:
        e, who = players[0]  # the latest swing before the S12
        out.update({"entity": who, "swingSeq": e.seq, "msBeforeS12": _ms(e, rx),
                    "distance": e.extra.get("distance")})
    else:
        out["entity"] = None
        if not hurt:
            out["note"] = "no hurt for self in the burst (not a melee hit?)"
        elif projectile is not None:
            out["note"] = f"projectile hit (random.bowhit at seq {projectile})"
        elif not players:
            out["note"] = "no swing of another player in the burst"
            # A swing up to two ticks earlier is reported as a candidate only.
            k2 = k
            limit2 = rx.t_ns - int((burst_ms + 2 * TICK_MS) * 1e6)
            while k2 >= 0 and ev[k2].t_ns >= limit2:
                e = ev[k2]
                if (_is_rx(e, 0x0B) and e.f and e.f.get("animation") == 0
                        and e.f.get("entityId") != rx.self_id
                        and (e.extra.get("who") or {}).get("type") in ("player", None)):
                    out["candidate"] = {"entity": e.extra.get("who"), "swingSeq": e.seq,
                                        "msBeforeS12": _ms(e, rx),
                                        "distance": e.extra.get("distance")}
                    out["note"] += f"; swing of entity {e.f.get('entityId')} {_ms(e, rx):.1f} ms before"
                    break
                k2 -= 1
    return out


# ---------------------------------------------------------------------------------------------
# Whole file


def analyze(source: Union[str, "os.PathLike[str]", PrcFile, Stream], **kw: Any) -> dict[str, Any]:
    s = source if isinstance(source, Stream) else load(source)
    attacks = attack_chains(s, **{k: v for k, v in kw.items()
                                  if k in ("window_ticks", "hurt_window_ms", "echo_window_ticks")})
    hits = s12_chains(s, **{k: v for k, v in kw.items() if k in ("window_ticks", "burst_ms")})
    return {"attacks": attacks, "hits": hits, "summary": summarize(attacks, hits)}


def _dist(values: list[float]) -> Optional[dict[str, float]]:
    if not values:
        return None
    v = sorted(values)
    return {"n": len(v), "min": v[0], "median": statistics.median(v), "max": v[-1],
            "mean": round(statistics.fmean(v), 3)}


def summarize(attacks: Iterable[dict[str, Any]], hits: Iterable[dict[str, Any]]) -> dict[str, Any]:
    attacks = list(attacks)
    hits = list(hits)
    att = [c for c in attacks if c["kind"] in ("attack", "c02_without_attack_record")]
    status: dict[str, int] = {}
    for c in attacks:
        status[c["status"]] = status.get(c["status"], 0) + 1
    rtts = [c["hurt"]["rttMs"] for c in att if c["hurt"].get("rttMs") is not None]
    rtt_ticks = [c["hurt"]["rttTicks"] for c in att if c["hurt"].get("rttTicks") is not None]
    pre = [c["integration"].get("preEqual") for c in hits if "preEqual" in c["integration"]]
    echo_expected = [c for c in att if c.get("sprintEcho", {}).get("expected")]
    echo_found = [c for c in echo_expected if c["sprintEcho"].get("S1C") is not None]
    return {
        "attackChains": len(att),
        "missChains": sum(1 for c in attacks if c["kind"] in ("miss", "block")),
        "status": status,
        "orderVerified": sum(1 for c in att if c.get("order", {}).get("verified")),
        "automated": sum(1 for c in attacks if c.get("auto")),
        "rttMs": _dist(rtts),
        "rttTicks": _dist([float(t) for t in rtt_ticks]),
        "sprintEchoExpected": len(echo_expected),
        "sprintEchoFound": len(echo_found),
        "s12Chains": len(hits),
        "s12PreEqual": sum(1 for p in pre if p),
        "s12PreChecked": len(pre),
        "s12WithAttacker": sum(1 for c in hits if c["attacker"].get("entity")),
        "s12WithCorrection": sum(1 for c in hits if c["correction"]),
    }


# ---------------------------------------------------------------------------------------------
# Table output


def _fmt_vec(v: Optional[list[float]], digits: int = 4) -> str:
    if v is None:
        return "-"
    return "(" + ", ".join(f"{x:.{digits}f}" if isinstance(x, float) else str(x) for x in v) + ")"


def _fmt_dt(item: Optional[dict[str, Any]], key: str = "dtMs", ticks: str = "dtTicks") -> str:
    if item is None:
        return "-"
    return f"+{item[key]:.3f} ms ({item[ticks]:+d} t)"


def _target_text(t: Optional[dict[str, Any]]) -> str:
    if not t:
        return "-"
    name = t.get("name") or "?"
    return f"{t.get('entityId')} {name} ({t.get('type') or 'unknown'})"


def format_table(c: dict[str, Any]) -> str:
    if c["chain"] == "s12":
        return _format_hit(c)
    return _format_attack(c)


def _format_attack(c: dict[str, Any]) -> str:
    lines = []
    head = (f"attack #{c['index']}  {c['kind']}  status {c['status']}  seq {c['seq']}  tick "
            f"{c['tick']}  t {c['t']:.6f}s")
    if c.get("target"):
        head += f"  target {_target_text(c['target'])}"
    if c.get("auto"):
        head += f"  [auto run {c['auto']['runId']} click {c['auto']['clickIndex']}]"
    lines.append(head)
    for link in c["links"]:
        detail = ""
        if link["link"] == "CLICK":
            detail = f"hit={link.get('hitType')} entity={link.get('hitEntityId')} flags={','.join(link.get('flags') or []) or '-'}"
        elif link["link"] == "ATTACK":
            detail = (f"kind={link.get('targetKind')} flags={','.join(link.get('flags') or []) or '-'}"
                      f" distance={link.get('distance')}")
        elif link["link"] == "C02":
            detail = f"entity={link.get('entityId')}"
        elif link["link"] == "C09":
            detail = f"slot={link.get('slot')}"
        lines.append(f"    {link['dtMs']:+10.3f} ms  t{link['tick']:<7d} f{link['frame']:<8d} "
                     f"seq {link['seq']:<8d} {link['link']:<14s} {detail}".rstrip())
    if "order" in c:
        o = c["order"]
        lines.append("  order: " + ("verified" if o["verified"] else
                                    "DEVIATES: " + "; ".join(o["deviations"])))
    m = c.get("motion")
    if m:
        after = m.get("after")
        lines.append(
            f"  motion: before {_fmt_vec(m['before'])} sprint {'on' if m['sprintBefore'] else 'off'}"
            f" (server {'on' if m['serverSprintBefore'] else 'off'}) -> after {_fmt_vec(after)}"
            + (f" sprint {'on' if m.get('sprintAfter') else 'off'}" if after is not None else "")
            + f"; x0.6 expected {'yes' if m['slowdownExpected'] else 'no'}, observed "
            + {True: "yes", False: "no", None: "n/a"}[m.get("slowdownObserved")]
            + (f"; PLAYER_POST sprint {'on' if m.get('sprintPlayerPost') else 'off'}"
               if "sprintPlayerPost" in m else "")
            + (f"; C0B {','.join(x['action'] for x in m['c0bSprint'])}" if m.get("c0bSprint") else ""))
    h = c.get("hurt")
    if h:
        parts = []
        for name in ("S1A", "S0B", "S29", "S1C"):
            item = h.get(name)
            parts.append(f"{name} " + ("-" if item is None else
                                       _fmt_dt(item, "sinceC02Ms", "sinceC02Ticks")))
        rtt = "-" if h.get("rttMs") is None else f"{h['rttMs']:.3f} ms ({h['rttTicks']} t)"
        lines.append(f"  hurt (after C02): {'; '.join(parts)}  -> RTT {rtt}"
                     + ("  [ambiguous]" if h.get("ambiguous") else ""))
    k = c.get("knockback")
    if k and "sum32" in k:
        per = " ".join(f"{p['tickOffset']:+d}:{_fmt_vec(p['delta32'])}" for p in k["perTick"])
        lines.append(f"  target movement ({k['windowTicks']} ticks from {k['from']}): sum "
                     f"{_fmt_vec(k['sum32'])}/32 = {_fmt_vec(k['sumBlocks'], 3)} blocks; "
                     f"per tick {per or '-'}"
                     + (f"; S12 {[v['raw'] for v in k['targetS12']]}" if k["targetS12"] else ""))
    e = c.get("sprintEcho")
    if e:
        s1c = e.get("S1C")
        if s1c is None:
            txt = "none" + (" (EXPECTED)" if e["expected"] else " (not expected)")
        else:
            txt = (f"S1C sprint {'on' if s1c['sprint'] else 'off'} "
                   f"{_fmt_dt(s1c, 'sinceC02Ms', 'sinceC02Ticks')} after C02"
                   + (f", {s1c['sinceHurtTicks']:+d} t after hurt" if "sinceHurtTicks" in s1c else "")
                   + ("; S20 " + _fmt_dt(e["S20"], "sinceC02Ms", "sinceC02Ticks")
                      if e.get("S20") else "; S20 -")
                   + ("" if e["expected"] else " (not expected)"))
        lines.append(f"  own sprint echo: {txt}")
    if c.get("missing"):
        lines.append(f"  missing: {', '.join(c['missing'])}")
    other = [d for d in c.get("deviations", []) if d not in c.get("order", {}).get("deviations", [])]
    if other:
        lines.append(f"  deviations: {'; '.join(other)}")
    if c.get("notes"):
        lines.append(f"  notes: {'; '.join(c['notes'])}")
    return "\n".join(lines)


def _format_hit(c: dict[str, Any]) -> str:
    lines = [f"hit #{c['index']}  own S12  status {c['status']}  seq {c['seq']}  tick {c['tick']}  "
             f"t {c['t']:.6f}s  raw {c['velocityRaw']} = {_fmt_vec(c['velocity'], 5)}"]
    a = c["attacker"]
    if a.get("entity"):
        lines.append(f"  attacker: {_target_text(a['entity'])} swing {a['msBeforeS12']:.3f} ms "
                     f"before, distance {a.get('distance')}")
    else:
        lines.append(f"  attacker: - ({a.get('note')})")
    for link in c["links"]:
        extra = ""
        if "sinceLastTxMs" in link:
            extra = f"last TX {link['sinceLastTxMs']:.3f} ms before"
            if "sinceLastMoveTxMs" in link:
                extra += f", last move TX {link['sinceLastMoveTxMs']:.3f} ms before"
        lines.append(f"    {link['dtMs']:+10.3f} ms  t{link['tick']:<7d} f{link['frame']:<8d} "
                     f"seq {link['seq']:<8d} {link['link']:<16s} {extra}".rstrip())
    i = c["integration"]
    if "preMotion" in i:
        lines.append(f"  PLAYER_PRE motion {_fmt_vec(i['preMotion'], 6)} == S12/8000: "
                     f"{'yes' if i['preEqual'] else 'NO'}"
                     + (f" (between: {', '.join(i['between'])})" if i.get("between") else "")
                     + (f"; PLAYER_POST motion {_fmt_vec(i['postMotion'], 6)}" if "postMotion" in i else ""))
    if c["positions"]:
        lines.append("  positions: " + " ".join(
            f"{p['tickOffset']:+d}:{p['packet']}{_fmt_vec(p['pos'], 3)}" for p in c["positions"]))
    for s08 in c["correction"]:
        lines.append(f"  S08 {_fmt_dt(s08)} after S12 pos {_fmt_vec(s08['pos'], 3)} "
                     f"delta vs reported {_fmt_vec(s08.get('deltaVsReported'), 3)}"
                     + (f" relative {s08['relative']}" if s08["relative"] else ""))
    if c["missing"]:
        lines.append(f"  missing: {', '.join(c['missing'])}")
    if c["deviations"]:
        lines.append(f"  deviations: {'; '.join(c['deviations'])}")
    if c["notes"]:
        lines.append(f"  notes: {'; '.join(c['notes'])}")
    return "\n".join(lines)


def format_summary(summary: dict[str, Any]) -> str:
    s = summary
    lines = ["summary:",
             f"  attack chains: {s['attackChains']} (order verified {s['orderVerified']}), "
             f"misses: {s['missChains']}, automated clicks: {s['automated']}",
             "  status: " + ", ".join(f"{k} {v}" for k, v in sorted(s["status"].items()))]
    r = s["rttMs"]
    if r:
        lines.append(f"  attack RTT (C02 -> first hurt): n {r['n']}, min {r['min']:.3f}, median "
                     f"{r['median']:.3f}, max {r['max']:.3f} ms")
    lines.append(f"  own sprint echo: {s['sprintEchoFound']} of {s['sprintEchoExpected']} expected")
    lines.append(f"  own S12 chains: {s['s12Chains']}, PLAYER_PRE == S12/8000: "
                 f"{s['s12PreEqual']} of {s['s12PreChecked']}, with attacker "
                 f"{s['s12WithAttacker']}, with S08 {s['s12WithCorrection']}")
    return "\n".join(lines)
