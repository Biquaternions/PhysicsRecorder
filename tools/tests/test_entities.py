"""prc/entities.py: the id <-> uuid/name/type tracker."""

from __future__ import annotations

import unittest

from prc.container import Frame
from prc.entities import EntityTracker, uuid_from_longs

from . import prc_encoder as enc
from . import wire_encoder as w

UUID_A = "00000000-0000-0001-0000-000000000001"
UUID_B = "00000000-0000-0002-0000-000000000002"


def frame(type_id: int, seq: int, payload: bytes) -> Frame:
    return Frame(type_id, seq, seq * 1000, seq, seq, payload, 0)


def rx(seq: int, data: bytes, **kw: int) -> Frame:
    return frame(enc.NET_RX, seq, enc.net_rx_payload(data, **kw))


def join(entity_id: int) -> bytes:
    return bytes([0x01]) + w.i32(entity_id) + bytes([0, 0, 2, 10]) + w.string("default") + w.boolean(False)


def list_add(uuid_most: int, uuid_least: int, name: str) -> bytes:
    return (bytes([0x38]) + w.varint(0) + w.varint(1) + w.uuid_bytes(uuid_most, uuid_least) + w.string(name)
            + w.varint(0) + w.varint(0) + w.varint(0) + w.boolean(False))


def spawn_player(entity_id: int, uuid_most: int, uuid_least: int) -> bytes:
    return (bytes([0x0C]) + w.varint(entity_id) + w.uuid_bytes(uuid_most, uuid_least) + w.i32(0) * 3
            + w.b(0) + w.b(0) + w.short(0) + w.meta())


def spawn_object(entity_id: int, kind: int, data: int = 0) -> bytes:
    return (bytes([0x0E]) + w.varint(entity_id) + w.b(kind) + w.i32(0) * 3 + w.b(0) + w.b(0) + w.i32(data)
            + (w.short(0) * 3 if data > 0 else b""))


def spawn_mob(entity_id: int, kind: int) -> bytes:
    return (bytes([0x0F]) + w.varint(entity_id) + w.ub(kind) + w.i32(0) * 3 + w.b(0) * 3 + w.short(0) * 3
            + w.meta())


def destroy(*ids: int) -> bytes:
    return bytes([0x13]) + w.varint(len(ids)) + b"".join(w.varint(i) for i in ids)


class TrackerTest(unittest.TestCase):
    def test_own_id_and_self_info(self) -> None:
        t = EntityTracker()
        t.feed_frame(rx(1, join(42)))
        self.assertEqual(t.self_id, 42)
        self.assertEqual(t.type_of(42), "player")
        t.feed_frame(frame(enc.SELF_INFO, 2, enc.self_info_payload(42, 1, 1, "Me", 0, 0, 2)))
        self.assertEqual((t.self_uuid, t.name_of(42), t.self_name), (UUID_A, "Me", "Me"))
        t.feed_frame(rx(3, join(43)))  # a new world: the id changes, the entities are gone
        self.assertEqual((t.self_id, sorted(t.entities)), (43, [43]))
        self.assertEqual(t.name_of(43), "Me")  # the name of the account stays known

    def test_player_spawn_name_from_list_before_and_after(self) -> None:
        t = EntityTracker()
        t.feed_frame(rx(1, list_add(1, 1, "Alice")))
        t.feed_frame(rx(2, spawn_player(100, 1, 1)))
        self.assertEqual((t.name_of(100), t.uuid_of(100), t.type_of(100)), ("Alice", UUID_A, "player"))
        t.feed_frame(rx(3, spawn_player(101, 2, 2)))  # the list entry comes later
        self.assertIsNone(t.name_of(101))
        t.feed_frame(rx(4, list_add(2, 2, "Bob")))
        self.assertEqual(t.name_of(101), "Bob")
        self.assertEqual(t.ids_for_name("bob"), {101})
        self.assertEqual(t.ids_for_name("ALICE"), {100})
        self.assertEqual(t.ids_for_name("nobody"), set())
        self.assertEqual(t.describe(100), {"entityId": 100, "type": "player", "uuid": UUID_A, "name": "Alice"})

    def test_objects_and_mobs(self) -> None:
        t = EntityTracker()
        t.feed_frame(rx(1, spawn_object(200, 60, data=100)))
        t.feed_frame(rx(2, spawn_object(201, 90, data=7)))
        t.feed_frame(rx(3, spawn_object(202, 99)))
        t.feed_frame(rx(4, spawn_mob(300, 54)))
        t.feed_frame(rx(5, spawn_mob(301, 200)))
        self.assertEqual([t.type_of(i) for i in (200, 201, 202, 300, 301)],
                         ["arrow", "fishing_hook", "object_99", "zombie", "mob_200"])
        self.assertEqual(t.get(201).data, 7)
        self.assertEqual(t.get(300).kind, "mob")
        self.assertIsNone(t.name_of(300))

    def test_destroy_and_reuse_of_an_id(self) -> None:
        t = EntityTracker()
        t.feed_frame(rx(1, join(1)))
        t.feed_frame(rx(2, spawn_player(100, 1, 1)))
        t.feed_frame(rx(3, spawn_mob(100 + 1, 54)))
        t.feed_frame(rx(4, destroy(100, 101, 555, 1)))  # the own id is not removed
        self.assertEqual(sorted(t.entities), [1])
        t.feed_frame(rx(5, spawn_mob(100, 55)))
        self.assertEqual(t.type_of(100), "slime")

    def test_respawn_keeps_only_self(self) -> None:
        t = EntityTracker()
        t.feed_frame(rx(1, join(1)))
        t.feed_frame(rx(2, spawn_player(100, 1, 1)))
        t.feed_frame(rx(3, bytes([0x07]) + w.i32(0) + w.ub(1) + w.ub(0) + w.string("default")))
        self.assertEqual(sorted(t.entities), [1])
        self.assertEqual(t.self_id, 1)

    def test_entity_join_and_tab_list(self) -> None:
        t = EntityTracker()
        t.feed_frame(frame(enc.ENTITY_JOIN, 1, enc.entity_join_payload(77, 2, 2, "Bob")))
        self.assertEqual((t.name_of(77), t.uuid_of(77)), ("Bob", UUID_B))
        t.feed_frame(rx(2, list_add(2, 2, "Bob")))
        self.assertEqual(t.tab_list[UUID_B]["name"], "Bob")
        t.feed_frame(rx(3, bytes([0x38]) + w.varint(2) + w.varint(1) + w.uuid_bytes(2, 2) + w.varint(88)))
        self.assertEqual(t.tab_list[UUID_B]["ping"], 88)
        t.feed_frame(rx(4, bytes([0x38]) + w.varint(4) + w.varint(1) + w.uuid_bytes(2, 2)))
        self.assertNotIn(UUID_B, t.tab_list)
        self.assertEqual(t.names_by_uuid[UUID_B], "Bob")  # kept: "players seen"

    def test_damaged_and_cut_frames_are_ignored(self) -> None:
        t = EntityTracker()
        t.feed_frame(rx(1, spawn_mob(5, 54)[:-3]))  # inconsistent data: decode error
        t.feed_frame(rx(2, spawn_mob(6, 54), flags=enc.FLAG_CUT))
        t.feed_frame(rx(3, b"\x0c", flags=enc.FLAG_WITHHELD))
        t.feed_frame(frame(enc.NET_RX, 4, b"\x00"))  # damaged record
        t.feed_frame(frame(enc.SELF_INFO, 5, b"\x01"))
        t.feed_frame(frame(enc.MARKER, 6, enc.str_("x")))
        self.assertEqual(t.entities, {})

    def test_uuid_from_longs(self) -> None:
        self.assertEqual(uuid_from_longs(-1, -2), "ffffffff-ffff-ffff-ffff-fffffffffffe")
        self.assertEqual(uuid_from_longs(0x0123456789ABCDEF, 0), "01234567-89ab-cdef-0000-000000000000")


if __name__ == "__main__":
    unittest.main()
