"""One .prc file loaded into the lists the pairing code works on (PLAN.md section 15).

Only what pairing and the hit table need is decoded: the packets of RX_DECODE / TX_DECODE, the
combat records, PLAYER_PRE/POST, CLOCK, SELF_INFO and the apply records. Every NET_RX keeps its
time, so the burst structure of the inbound stream is complete even for packets not decoded.

    rec = load("a.prc")
    rec.self_id, rec.rx[0].pid, rec.rx[0].f["keepAliveId"], rec.tracked.state_at(24, seq)
"""

from __future__ import annotations

import bisect
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from prc import protocol47
from prc.container import PrcFile
from prc.entities import EntityTracker
from prc.records import decode_payload

NET_RX, NET_TX, APPLY_BEGIN = 0x50, 0x51, 0x53
SELF_INFO, ENTITY_JOIN, CLOCK, MARKER, SCENARIO = 0x10, 0x34, 0x14, 0x12, 0x13
PLAYER_PRE, PLAYER_POST, CLICK, ATTACK, ATTACK_RESULT, END = 0x30, 0x31, 0x43, 0x44, 0x45, 0x02

# Clientbound packets that are decoded (the rest keep their time and id only).
RX_DECODE = frozenset({
    0x00, 0x01, 0x03, 0x04, 0x06, 0x07, 0x08, 0x0B, 0x0C, 0x0E, 0x0F, 0x12, 0x13, 0x14, 0x15,
    0x16, 0x17, 0x18, 0x19, 0x1A, 0x1C, 0x27, 0x29, 0x32, 0x38, 0x42,
})
TX_DECODE = frozenset({0x00, 0x02, 0x03, 0x04, 0x05, 0x06, 0x09, 0x0A, 0x0B, 0x0F})
MOVEMENT_TX = frozenset({0x03, 0x04, 0x05, 0x06})

KNOCKBACK_ENCHANTMENT = 19
SPRINT_FLAG_BIT = 0x08  # entity metadata index 0 (Entity.getFlag(3))


@dataclass(slots=True)
class Packet:
    seq: int
    t_ns: int
    tick: int
    pid: int
    f: Optional[Dict[str, Any]]  # decoded fields, None when not decoded / cut / withheld
    thread: Optional[str] = None  # NET_TX only


@dataclass(slots=True)
class Rec:
    """A decoded non-packet record."""
    seq: int
    t_ns: int
    tick: int
    f: Dict[str, Any]


@dataclass
class TrackedState:
    """Another player as the server last described it to this client (1/32 block, 1/256 turn)."""
    seq: int
    t_ns: int
    x_raw: int
    y_raw: int
    z_raw: int
    yaw_raw: int
    pitch_raw: int
    head_yaw_raw: Optional[int]
    on_ground: Optional[bool]
    flags: Optional[int]  # metadata index 0
    held_item: Optional[Dict[str, Any]]

    @property
    def pos(self) -> Tuple[float, float, float]:
        return (self.x_raw / 32.0, self.y_raw / 32.0, self.z_raw / 32.0)

    @property
    def yaw(self) -> float:
        return self.yaw_raw * 360.0 / 256.0

    @property
    def sprinting(self) -> Optional[bool]:
        return None if self.flags is None else bool(self.flags & SPRINT_FLAG_BIT)


class TrackedEntities:
    """Timeline of other players' server positions, rotations, flags and held items."""

    def __init__(self) -> None:
        self.states: Dict[int, List[TrackedState]] = {}
        self._seqs: Dict[int, List[int]] = {}
        self.events: Dict[int, List[Tuple[int, str]]] = {}  # entity -> [(seq, what)]

    def _push(self, eid: int, st: TrackedState, what: str) -> None:
        self.states.setdefault(eid, []).append(st)
        self._seqs.setdefault(eid, []).append(st.seq)
        self.events.setdefault(eid, []).append((st.seq, what))

    def last(self, eid: int) -> Optional[TrackedState]:
        s = self.states.get(eid)
        return s[-1] if s else None

    def feed(self, p: Packet, players: set) -> None:
        f = p.f
        if f is None:
            return
        pid = p.pid
        if pid == 0x0C:
            meta = _meta_flags(f.get("metadata"))
            self._push(f["entityId"], TrackedState(
                p.seq, p.t_ns, f["xRaw"], f["yRaw"], f["zRaw"], f["yawRaw"], f["pitchRaw"], None,
                None, meta, {"id": f["currentItem"], "damage": 0, "nbt": None}
                if f.get("currentItem", 0) > 0 else None), "spawn")
            return
        eid = f.get("entityId")
        if eid is None or eid not in players:
            return
        prev = self.last(eid)
        if prev is None:
            return
        st = TrackedState(p.seq, p.t_ns, prev.x_raw, prev.y_raw, prev.z_raw, prev.yaw_raw,
                          prev.pitch_raw, prev.head_yaw_raw, prev.on_ground, prev.flags, prev.held_item)
        if pid in (0x15, 0x17):
            st.x_raw += f["dxRaw"]
            st.y_raw += f["dyRaw"]
            st.z_raw += f["dzRaw"]
            st.on_ground = f["onGround"]
        if pid == 0x18:
            st.x_raw, st.y_raw, st.z_raw = f["xRaw"], f["yRaw"], f["zRaw"]
            st.on_ground = f["onGround"]
        if pid in (0x16, 0x17, 0x18):
            st.yaw_raw, st.pitch_raw = f["yawRaw"], f["pitchRaw"]
            if pid == 0x16:
                st.on_ground = f["onGround"]
        elif pid == 0x19:
            st.head_yaw_raw = f["headYawRaw"]
        elif pid == 0x1C:
            flags = _meta_flags(f.get("metadata"))
            if flags is None:
                return
            st.flags = flags
        elif pid == 0x04:
            if f.get("slot") != 0:
                return
            st.held_item = f.get("item")
        elif pid not in (0x15, 0x17, 0x18):
            return
        self._push(eid, st, {0x15: "move", 0x16: "look", 0x17: "move", 0x18: "teleport",
                             0x19: "head", 0x1C: "meta", 0x04: "equip"}[pid])

    def state_at(self, eid: int, seq: int) -> Optional[TrackedState]:
        """The state after every packet with a seq below `seq`."""
        seqs = self._seqs.get(eid)
        if not seqs:
            return None
        i = bisect.bisect_left(seqs, seq)
        return self.states[eid][i - 1] if i > 0 else None


def _meta_flags(meta: Any) -> Optional[int]:
    if not isinstance(meta, list):
        return None
    for entry in meta:
        if entry.get("index") == 0 and entry.get("type") == "byte":
            return int(entry["value"]) & 0xFF
    return None


def knockback_level_of(item: Optional[Dict[str, Any]]) -> Optional[int]:
    """Knockback enchantment level of an item stack as decoded from a slot (0 when none)."""
    if item is None:
        return 0
    tag = item.get("nbt")
    if not isinstance(tag, dict):
        return 0
    ench = tag.get("ench")
    if not isinstance(ench, list):
        return 0
    for e in ench:
        if isinstance(e, dict) and e.get("id") == KNOCKBACK_ENCHANTMENT:
            return int(e.get("lvl", 0))
    return 0


@dataclass
class Recording:
    path: str
    header: Dict[str, Any]
    rx: List[Packet] = field(default_factory=list)
    tx: List[Packet] = field(default_factory=list)
    clock: List[Tuple[int, int]] = field(default_factory=list)  # (t_ns, unixMs)
    attacks: List[Rec] = field(default_factory=list)
    attack_results: List[Rec] = field(default_factory=list)
    clicks: List[Rec] = field(default_factory=list)
    pre: List[Rec] = field(default_factory=list)
    post: List[Rec] = field(default_factory=list)
    markers: List[Rec] = field(default_factory=list)
    apply_begin: Dict[int, Tuple[int, int, int]] = field(default_factory=dict)  # rxSeq -> (seq, t_ns, tick)
    self_id: Optional[int] = None
    self_uuid: Optional[str] = None
    self_name: Optional[str] = None
    players: Dict[int, Dict[str, Optional[str]]] = field(default_factory=dict)  # every player id seen
    tracked: TrackedEntities = field(default_factory=TrackedEntities)
    entity_types: Dict[int, str] = field(default_factory=dict)  # every entity id seen -> type name
    entity_data: Dict[int, Optional[int]] = field(default_factory=dict)  # S0E data int
    first_t_ns: int = 0
    last_t_ns: int = 0
    clean_end: bool = False
    truncated: bool = False

    @property
    def recording_id(self) -> Optional[str]:
        return self.header.get("recordingId")

    @property
    def created_unix_ms(self) -> Optional[int]:
        v = self.header.get("createdUnixMs")
        return int(v) if isinstance(v, (int, float)) else None

    @property
    def server_address(self) -> Optional[str]:
        return self.header.get("serverAddress")

    def unix_ms_of(self, t_ns: float) -> Optional[float]:
        """Wall-clock time of a record time, from the CLOCK records (header as fallback)."""
        if self.clock:
            # offset = unixMs - t_ms, median over the records (CLOCK is read at the record time)
            offs = sorted(u - t / 1e6 for t, u in self.clock)
            return t_ns / 1e6 + offs[len(offs) // 2]
        if self.created_unix_ms is not None:
            return self.created_unix_ms + t_ns / 1e6
        return None

    def wall_range_ms(self) -> Optional[Tuple[float, float]]:
        a, b = self.unix_ms_of(self.first_t_ns), self.unix_ms_of(self.last_t_ns)
        return None if a is None or b is None else (a, b)

    def uuid_seen_as_player(self, uuid: Optional[str]) -> bool:
        return uuid is not None and any(p.get("uuid") == uuid for i, p in self.players.items()
                                        if i != self.self_id)

    def id_seen_as_player(self, eid: Optional[int]) -> bool:
        return eid is not None and eid != self.self_id and eid in self.players

    def tx_movement(self) -> List[Packet]:
        return [p for p in self.tx if p.pid in MOVEMENT_TX and p.f is not None]


def load(path: str) -> Recording:
    with PrcFile.open(path) as pf:
        rec = Recording(path=pf.path, header=dict(pf.header))
        tracker = EntityTracker()
        player_ids: set = set()
        first = True
        for fr in pf.frames():
            t = fr.type_id
            if first:
                rec.first_t_ns = fr.t_ns
                first = False
            rec.last_t_ns = fr.t_ns
            if t == NET_RX or t == NET_TX:
                d = decode_payload(t, fr.payload)
                if d is None or "_error" in d or d.get("packetId") is None:
                    continue
                pid = d["packetId"]
                direction = "S" if t == NET_RX else "C"
                f = None
                if (pid in (RX_DECODE if t == NET_RX else TX_DECODE)
                        and not d.get("cut") and not d.get("withheld")):
                    f = protocol47.decode_packet(direction, d["data"])
                    if "_error" in f:
                        f = None
                p = Packet(fr.seq, fr.t_ns, fr.tick, pid, f, d.get("thread"))
                if t == NET_RX:
                    rec.rx.append(p)
                    if f is not None:
                        if pid in (0x01, 0x07, 0x0C, 0x0E, 0x0F, 0x13, 0x38):
                            tracker.feed_packet(pid, f, fr.seq)
                            if pid == 0x0C:
                                player_ids.add(f["entityId"])
                                rec.players[f["entityId"]] = {"uuid": f["uuid"], "name": None}
                            elif pid in (0x0E, 0x0F):
                                rec.entity_types[f["entityId"]] = tracker.type_of(f["entityId"]) or "?"
                                rec.entity_data[f["entityId"]] = f.get("data")
                            elif pid == 0x01:
                                rec.self_id = f["entityId"]
                        rec.tracked.feed(p, player_ids)
                else:
                    rec.tx.append(p)
            elif t == APPLY_BEGIN:
                d = decode_payload(t, fr.payload)
                if d and "rxSeq" in d:
                    rec.apply_begin.setdefault(d["rxSeq"], (fr.seq, fr.t_ns, fr.tick))
            elif t == END:
                pass
            elif t in (SELF_INFO, ENTITY_JOIN, CLOCK, PLAYER_PRE, PLAYER_POST, CLICK, ATTACK,
                       ATTACK_RESULT, MARKER, SCENARIO):
                d = decode_payload(t, fr.payload)
                if d is None or "_error" in d:
                    continue
                if t == CLOCK:
                    rec.clock.append((fr.t_ns, d["unixMs"]))
                    continue
                r = Rec(fr.seq, fr.t_ns, fr.tick, d)
                if t == SELF_INFO:
                    tracker.feed_record(t, d, fr.seq)
                    if rec.self_uuid is None:
                        rec.self_id = tracker.self_id
                        rec.self_uuid = tracker.self_uuid
                        rec.self_name = tracker.self_name
                elif t == ENTITY_JOIN:
                    tracker.feed_record(t, d, fr.seq)
                    player_ids.add(d["entityId"])
                    rec.players[d["entityId"]] = {"uuid": tracker.uuid_of(d["entityId"]), "name": d["name"]}
                elif t == PLAYER_PRE:
                    rec.pre.append(r)
                elif t == PLAYER_POST:
                    rec.post.append(r)
                elif t == CLICK:
                    rec.clicks.append(r)
                elif t == ATTACK:
                    rec.attacks.append(r)
                elif t == ATTACK_RESULT:
                    rec.attack_results.append(r)
                else:
                    rec.markers.append(r)
        rec.clean_end = pf.clean_end
        rec.truncated = pf.truncated
    if rec.self_id is None:
        rec.self_id = tracker.self_id
    if rec.self_uuid is None:
        rec.self_uuid = tracker.self_uuid
        rec.self_name = tracker.self_name
    for eid, info in rec.players.items():
        if info.get("uuid") is not None and info.get("name") is None:
            info["name"] = tracker.names_by_uuid.get(info["uuid"])
    rec.players.pop(rec.self_id, None) if rec.self_id in rec.players and \
        rec.players[rec.self_id].get("uuid") == rec.self_uuid else None
    return rec


def last_before(records: List[Any], seq: int, pred=None) -> Optional[Any]:
    """The last record (sorted by seq) with a seq below `seq` that satisfies `pred`."""
    keys = [r.seq for r in records]
    i = bisect.bisect_left(keys, seq) - 1
    while i >= 0:
        if pred is None or pred(records[i]):
            return records[i]
        i -= 1
    return None


__all__ = ["Packet", "Rec", "Recording", "TrackedState", "TrackedEntities", "load", "last_before",
           "knockback_level_of", "MOVEMENT_TX"]
