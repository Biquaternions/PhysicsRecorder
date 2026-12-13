"""Entity id <-> (uuid, name, type) tracker, rebuilt from the recorded stream.

Feed the records of one file in seq order (`feed_frame`, or `feed_record` and `feed_packet` if
the payload is already decoded); the tracker then answers for the point in the stream reached.
Sources:

  * S01 JoinGame: the own entity id; a new world, so every other entity is forgotten;
  * S07 Respawn: the world is replaced and every entity but the player is gone;
  * S0C SpawnPlayer: a player (uuid; the name comes from S38 or from ENTITY_JOIN);
  * S0E SpawnObject and S0F SpawnMob: an object or mob with its type (and the data int of S0E:
    the owner of a fishing hook, the shooter of an arrow);
  * S13 DestroyEntities: removal;
  * S38 PlayerListItem: the name of each uuid (ADD_PLAYER), the tab list;
  * SELF_INFO and ENTITY_JOIN records: the own id, uuid and name; players already in the world.

An entity that the recording filter dropped is unknown here, as it is to the policy. A name can
arrive after the spawn (S38 after S0C): `name_of` looks it up when asked.
"""

from __future__ import annotations

import uuid as _uuid
from dataclasses import dataclass, field
from typing import Any, Iterator, Optional

from . import protocol47
from .container import Frame
from .records import NET_RX, decode_payload

SELF_INFO = 0x10
ENTITY_JOIN = 0x34

# Object types of S0E (docs/validation/network.md section G).
OBJECT_TYPES = {
    1: "boat", 2: "item", 10: "minecart", 50: "primed_tnt", 51: "ender_crystal", 60: "arrow",
    61: "snowball", 62: "egg", 63: "large_fireball", 64: "small_fireball", 65: "ender_pearl",
    66: "wither_skull", 70: "falling_block", 71: "item_frame", 72: "eye_of_ender", 73: "potion",
    75: "experience_bottle", 76: "firework", 77: "leash_knot", 78: "armor_stand", 90: "fishing_hook",
}

# Mob types of S0F (the 1.8 entity registry ids).
MOB_TYPES = {
    50: "creeper", 51: "skeleton", 52: "spider", 53: "giant", 54: "zombie", 55: "slime", 56: "ghast",
    57: "zombie_pigman", 58: "enderman", 59: "cave_spider", 60: "silverfish", 61: "blaze",
    62: "magma_cube", 63: "ender_dragon", 64: "wither", 65: "bat", 66: "witch", 67: "endermite",
    68: "guardian", 90: "pig", 91: "sheep", 92: "cow", 93: "chicken", 94: "squid", 95: "wolf",
    96: "mooshroom", 97: "snow_golem", 98: "ocelot", 99: "iron_golem", 100: "horse", 101: "rabbit",
    120: "villager",
}

# Packets the tracker reads (clientbound ids).
_TRACKED_PACKETS = frozenset({0x01, 0x07, 0x0C, 0x0E, 0x0F, 0x13, 0x38})


def uuid_from_longs(most: int, least: int) -> str:
    """The hyphenated UUID of two signed 64-bit halves (as ENTITY_JOIN and SELF_INFO store it)."""
    return str(_uuid.UUID(int=((most & (2**64 - 1)) << 64) | (least & (2**64 - 1))))


@dataclass
class Entity:
    entity_id: int
    kind: str  # "player", "object" or "mob"
    type_id: Optional[int] = None  # S0E / S0F type id; None for players
    type_name: str = "player"
    uuid: Optional[str] = None
    name: Optional[str] = None  # as known when it was last set; use EntityTracker.name_of
    data: Optional[int] = None  # S0E data int
    spawn_seq: Optional[int] = None
    is_self: bool = False


@dataclass
class EntityTracker:
    self_id: Optional[int] = None
    self_uuid: Optional[str] = None
    self_name: Optional[str] = None
    entities: dict[int, Entity] = field(default_factory=dict)
    names_by_uuid: dict[str, str] = field(default_factory=dict)  # every name seen, never removed
    tab_list: dict[str, dict[str, Any]] = field(default_factory=dict)  # online players of S38

    # -- feeding ----------------------------------------------------------------------------

    def feed_frame(self, frame: Frame) -> None:
        """Reads what the tracker needs from one frame of the file; other frames are ignored."""
        t = frame.type_id
        if t == NET_RX:
            fields = decode_payload(t, frame.payload)
            if (fields is None or fields.get("packetId") not in _TRACKED_PACKETS
                    or fields.get("cut") or fields.get("withheld")):
                return
            packet = protocol47.decode_packet("S", fields["data"])
            if "_error" not in packet:
                self.feed_packet(fields["packetId"], packet, frame.seq)
        elif t == SELF_INFO or t == ENTITY_JOIN:
            fields = decode_payload(t, frame.payload)
            if fields is not None and "_error" not in fields:
                self.feed_record(t, fields, frame.seq)

    def feed_record(self, type_id: int, fields: dict[str, Any], seq: Optional[int] = None) -> None:
        """A decoded SELF_INFO or ENTITY_JOIN record (other types are ignored)."""
        if type_id not in (SELF_INFO, ENTITY_JOIN):
            return
        uuid = uuid_from_longs(fields["uuidMost"], fields["uuidLeast"])
        name = fields["name"]
        entity_id = fields["entityId"]
        self.names_by_uuid[uuid] = name
        if type_id == SELF_INFO:
            self.self_id = entity_id
            self.self_uuid = uuid
            self.self_name = name
        self.entities[entity_id] = Entity(entity_id, "player", None, "player", uuid, name,
                                          None, seq, is_self=type_id == SELF_INFO)

    def feed_packet(self, packet_id: int, fields: dict[str, Any], seq: Optional[int] = None) -> None:
        """A decoded clientbound packet (the dict `decode_packet("S", ...)` returns)."""
        if packet_id == 0x01:
            self._join(fields["entityId"], seq)
        elif packet_id == 0x07:
            self.entities = {i: e for i, e in self.entities.items() if i == self.self_id}
        elif packet_id == 0x0C:
            uuid = fields["uuid"]
            self.entities[fields["entityId"]] = Entity(
                fields["entityId"], "player", None, "player", uuid, self.names_by_uuid.get(uuid),
                None, seq)
        elif packet_id == 0x0E:
            type_id = fields["type"]
            self.entities[fields["entityId"]] = Entity(
                fields["entityId"], "object", type_id, OBJECT_TYPES.get(type_id, f"object_{type_id}"),
                None, None, fields.get("data"), seq)
        elif packet_id == 0x0F:
            type_id = fields["type"]
            self.entities[fields["entityId"]] = Entity(
                fields["entityId"], "mob", type_id, MOB_TYPES.get(type_id, f"mob_{type_id}"),
                None, None, None, seq)
        elif packet_id == 0x13:
            for entity_id in fields["entityIds"]:
                if entity_id != self.self_id:
                    self.entities.pop(entity_id, None)
        elif packet_id == 0x38:
            self._player_list(fields)

    def _join(self, entity_id: int, seq: Optional[int]) -> None:
        self.entities.clear()
        self.self_id = entity_id
        known = self.self_uuid is not None
        self.entities[entity_id] = Entity(
            entity_id, "player", None, "player", self.self_uuid if known else None,
            self.self_name if known else None, None, seq, is_self=True)

    def _player_list(self, fields: dict[str, Any]) -> None:
        action = fields["actionId"]
        for entry in fields["players"]:
            uuid = entry.get("uuid")
            if uuid is None:
                continue
            if action == 0:
                self.names_by_uuid[uuid] = entry["name"]
                self.tab_list[uuid] = {"name": entry["name"], "gameMode": entry["gameMode"],
                                       "ping": entry["ping"]}
                # A spawn before its S38 gets the name now.
                for e in self.entities.values():
                    if e.uuid == uuid and e.name is None:
                        e.name = entry["name"]
            elif action == 1 and uuid in self.tab_list:
                self.tab_list[uuid]["gameMode"] = entry["gameMode"]
            elif action == 2 and uuid in self.tab_list:
                self.tab_list[uuid]["ping"] = entry["ping"]
            elif action == 4:
                self.tab_list.pop(uuid, None)

    # -- queries ----------------------------------------------------------------------------

    def get(self, entity_id: int) -> Optional[Entity]:
        return self.entities.get(entity_id)

    def uuid_of(self, entity_id: int) -> Optional[str]:
        e = self.entities.get(entity_id)
        return e.uuid if e is not None else None

    def name_of(self, entity_id: int) -> Optional[str]:
        """Player name, or None for an unknown entity, an object, a mob or an unnamed player."""
        e = self.entities.get(entity_id)
        if e is None:
            return None
        if e.name is not None:
            return e.name
        return self.names_by_uuid.get(e.uuid) if e.uuid is not None else None

    def type_of(self, entity_id: int) -> Optional[str]:
        e = self.entities.get(entity_id)
        return e.type_name if e is not None else None

    def describe(self, entity_id: int) -> dict[str, Any]:
        """{"entityId", "type", "uuid", "name"} of an entity; "type" is None if it is unknown."""
        e = self.entities.get(entity_id)
        return {"entityId": entity_id, "type": e.type_name if e else None,
                "uuid": e.uuid if e else None, "name": self.name_of(entity_id)}

    def ids_for_name(self, name: str) -> set[int]:
        """Entity ids of the players that carry this name now (case-insensitive: Minecraft names
        are unique ignoring case)."""
        wanted = name.lower()
        return {i for i in self.entities if (self.name_of(i) or "").lower() == wanted}

    def players(self) -> Iterator[Entity]:
        return (e for e in self.entities.values() if e.kind == "player")
