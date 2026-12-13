"""prc/protocol47.py: packet codecs, on bytes built by hand from the 1.8.8 server sources."""

from __future__ import annotations

import random
import unittest
from typing import Any

from prc import protocol47 as p
from prc.packets import CLIENTBOUND, SERVERBOUND

from . import wire_encoder as w


def rx(packet_id: int, body: bytes = b"", **kw: Any) -> dict[str, Any]:
    return p.decode_packet("S", bytes([packet_id]) + body, **kw)


def tx(packet_id: int, body: bytes = b"", **kw: Any) -> dict[str, Any]:
    return p.decode_packet("C", bytes([packet_id]) + body, **kw)


class PrimitiveTest(unittest.TestCase):
    def test_varint(self) -> None:
        for value in (0, 1, 127, 128, 300, 2**21, 2**31 - 1, -1, -2**31):
            with self.subTest(value=value):
                self.assertEqual(p.WireReader(w.varint(value)).varint(), value)
        self.assertEqual(w.varint(-1), b"\xff\xff\xff\xff\x0f")
        with self.assertRaises(p.FormatError):
            p.WireReader(b"\x80\x80\x80\x80\x80\x01").varint()  # six bytes: "VarInt too big"
        with self.assertRaises(p.Truncated):
            p.WireReader(b"\x80").varint()

    def test_varlong(self) -> None:
        for value in (0, 1, 2**40, -1, -2**63, 2**63 - 1):
            with self.subTest(value=value):
                self.assertEqual(p.WireReader(w.varlong(value)).varlong(), value)

    def test_position(self) -> None:
        for xyz in ((0, 0, 0), (1, 2, 3), (-1, -1, -1), (-33554432, -2048, 33554431),
                    (33554431, 2047, -33554432), (-100, 63, 7)):
            with self.subTest(xyz=xyz):
                self.assertEqual(p.WireReader(w.block_pos(*xyz)).position(), dict(zip("xyz", xyz)))
        # Bit layout by hand: x 3, y 4, z 5 -> 3 << 38 | 4 << 26 | 5
        self.assertEqual(w.block_pos(3, 4, 5), ((3 << 38) | (4 << 26) | 5).to_bytes(8, "big"))

    def test_uuid_and_string(self) -> None:
        r = p.WireReader(w.uuid_bytes(0x0123456789ABCDEF, -2) + w.string("héé€"))
        self.assertEqual(r.uuid(), "01234567-89ab-cdef-ffff-fffffffffffe")
        self.assertEqual(r.string(10), "héé€")
        self.assertTrue(r.at_end())

    def test_string_limits(self) -> None:
        with self.assertRaises(p.FormatError):
            p.WireReader(w.string("abcdef")).string(5)  # more characters than the limit
        with self.assertRaises(p.FormatError):
            p.WireReader(w.varint(-1)).string()
        with self.assertRaises(p.FormatError):
            p.WireReader(w.varint(21)).string(5)  # more bytes than 4 per character
        with self.assertRaises(p.Truncated):
            p.WireReader(w.varint(5) + b"ab").string()
        # Invalid UTF-8 is replaced, as the game does.
        self.assertEqual(p.WireReader(w.varint(2) + b"\xff\xfe").string(), "��")

    def test_string_limit_counts_utf16_units(self) -> None:
        # PacketDataSerializer.c(i) compares String.length() (UTF-16 units) with i: a character
        # above U+FFFF counts twice.
        self.assertEqual(p.WireReader(w.string("\U0001F600" * 8)).string(16), "\U0001F600" * 8)
        with self.assertRaises(p.FormatError):
            p.WireReader(w.string("\U0001F600" * 9)).string(16)

    def test_failed_read_changes_nothing(self) -> None:
        r = p.WireReader(w.varint(5) + b"ab")
        with self.assertRaises(p.Truncated):
            r.string()
        self.assertEqual(r.pos, 0)

    def test_chat_text(self) -> None:
        self.assertEqual(p.chat_text({"text": "a", "extra": [{"text": "b"}, "c"]}), "abc")
        self.assertEqual(p.chat_text({"translate": "chat.type.text", "with": ["x", {"text": "y"}]}),
                         "chat.type.text(x, y)")
        self.assertEqual(p.chat_text("plain"), "plain")
        self.assertEqual(p.chat_text(None), "")


class FixedPointTest(unittest.TestCase):
    def test_velocity_s12(self) -> None:
        out = rx(0x12, w.varint(300) + w.short(8000) + w.short(-4000) + w.short(1))
        self.assertEqual(out, {"entityId": 300, "vx": 1.0, "vxRaw": 8000, "vy": -0.5, "vyRaw": -4000,
                               "vz": 1 / 8000, "vzRaw": 1})

    def test_relative_move_s15_s17(self) -> None:
        out = rx(0x15, w.varint(7) + w.b(32) + w.b(-16) + w.b(1) + w.boolean(True))
        self.assertEqual(out, {"entityId": 7, "dx": 1.0, "dxRaw": 32, "dy": -0.5, "dyRaw": -16,
                               "dz": 1 / 32, "dzRaw": 1, "onGround": True})
        out = rx(0x17, w.varint(7) + w.b(0) + w.b(0) + w.b(0) + w.b(64) + w.b(-64) + w.boolean(False))
        self.assertEqual((out["yaw"], out["yawRaw"], out["pitch"], out["pitchRaw"]), (90.0, 64, -90.0, -64))

    def test_teleport_s18(self) -> None:
        out = rx(0x18, w.varint(9) + w.i32(-64) + w.i32(2048) + w.i32(33) + w.b(-128) + w.b(127)
                 + w.boolean(True))
        self.assertEqual((out["x"], out["xRaw"], out["y"], out["z"], out["zRaw"]), (-2.0, -64, 64.0, 33 / 32, 33))
        self.assertEqual((out["yaw"], out["yawRaw"], out["pitch"]), (-180.0, -128, 127 * 360 / 256))
        self.assertTrue(out["onGround"])

    def test_head_look_s19_and_status_s1a(self) -> None:
        self.assertEqual(rx(0x19, w.varint(3) + w.b(32)),
                         {"entityId": 3, "headYaw": 45.0, "headYawRaw": 32})
        self.assertEqual(rx(0x1A, w.i32(70000) + w.b(2)), {"entityId": 70000, "status": 2})
        self.assertEqual(rx(0x1A, w.i32(-1) + w.b(3)), {"entityId": -1, "status": 3})

    def test_sound_s29(self) -> None:
        out = rx(0x29, w.string("game.player.hurt") + w.i32(80) + w.i32(-8) + w.i32(0) + w.f32(1.0) + w.ub(63))
        self.assertEqual((out["soundName"], out["x"], out["y"], out["xRaw"], out["pitch"], out["pitchRaw"]),
                         ("game.player.hurt", 10.0, -1.0, 80, 1.0, 63))

    def test_keep_alive_and_time(self) -> None:
        self.assertEqual(rx(0x00, w.varint(123456)), {"keepAliveId": 123456})
        self.assertEqual(rx(0x03, w.i64(1000) + w.i64(-24000)), {"worldAge": 1000, "timeOfDay": -24000})


class SpawnTest(unittest.TestCase):
    def test_s0e_without_velocity(self) -> None:
        # data 0: no velocity shorts follow (the game reads them only for data > 0)
        body = (w.varint(1000) + w.b(60) + w.i32(320) + w.i32(2048) + w.i32(-32) + w.b(64) + w.b(-64)
                + w.i32(0))
        out = rx(0x0E, body)
        self.assertEqual(out, {"entityId": 1000, "type": 60, "x": 10.0, "xRaw": 320, "y": 64.0, "yRaw": 2048,
                               "z": -1.0, "zRaw": -32, "pitch": 90.0, "pitchRaw": 64, "yaw": -90.0,
                               "yawRaw": -64, "data": 0})

    def test_s0e_with_velocity(self) -> None:
        body = (w.varint(5) + w.b(90) + w.i32(0) + w.i32(0) + w.i32(0) + w.b(0) + w.b(0) + w.i32(77)
                + w.short(8000) + w.short(0) + w.short(-8000))
        out = rx(0x0E, body)
        self.assertEqual((out["data"], out["vx"], out["vy"], out["vz"], out["vzRaw"]), (77, 1.0, 0.0, -1.0, -8000))
        self.assertNotIn("_error", out)

    def test_s0e_negative_data_has_no_velocity(self) -> None:
        # The server writes the velocity only if data > 0, and the client reads it only then.
        body = w.varint(5) + w.b(10) + w.i32(0) * 3 + w.b(0) + w.b(0) + w.i32(-1)
        out = rx(0x0E, body)
        self.assertEqual(out["data"], -1)
        self.assertNotIn("vx", out)
        self.assertNotIn("_error", out)

    def test_s0e_velocity_missing_is_an_error(self) -> None:
        body = w.varint(5) + w.b(60) + w.i32(0) * 3 + w.b(0) + w.b(0) + w.i32(1)
        self.assertIn("_error", rx(0x0E, body))

    def test_s0e_type_is_a_signed_byte(self) -> None:
        # PacketPlayOutSpawnEntity.a: this.j = readByte() (signed, no & 255, unlike S0F).
        body = w.varint(5) + w.ub(0xC8) + w.i32(0) * 3 + w.b(0) + w.b(0) + w.i32(0)
        self.assertEqual(rx(0x0E, body)["type"], -56)

    def test_s0c_spawn_player_with_metadata(self) -> None:
        body = (w.varint(12) + w.uuid_bytes(1, 2) + w.i32(32) + w.i32(64) + w.i32(96) + w.b(32) + w.b(0)
                + w.short(276) + w.meta(w.meta_entry(0, 0, w.b(0x08)), w.meta_entry(3, 6, w.f32(20.0))))
        out = rx(0x0C, body)
        self.assertEqual(out["uuid"], "00000000-0000-0001-0000-000000000002")
        self.assertEqual((out["x"], out["y"], out["z"], out["yaw"], out["currentItem"]), (1.0, 2.0, 3.0, 45.0, 276))
        self.assertEqual(out["metadata"], [{"index": 0, "type": "byte", "value": 8},
                                           {"index": 6, "type": "float", "value": 20.0}])
        self.assertNotIn("_error", out)

    def test_s0f_spawn_mob(self) -> None:
        body = (w.varint(300) + w.ub(54) + w.i32(0) + w.i32(1) + w.i32(2) + w.b(1) + w.b(2) + w.b(3)
                + w.short(8) + w.short(-8) + w.short(0) + w.meta(w.meta_entry(0, 0, w.b(0))))
        out = rx(0x0F, body)
        self.assertEqual((out["type"], out["headYaw"], out["vx"], out["vy"]), (54, 3 * 360 / 256, 0.001, -0.001))
        self.assertEqual(out["metadata"], [{"index": 0, "type": "byte", "value": 0}])
        self.assertNotIn("_error", out)

    def test_s13_destroy_entities(self) -> None:
        self.assertEqual(rx(0x13, w.varint(3) + w.varint(1) + w.varint(300) + w.varint(2**21)),
                         {"entityIds": [1, 300, 2**21]})
        self.assertEqual(rx(0x13, w.varint(0)), {"entityIds": []})

    def test_s01_join_game(self) -> None:
        body = w.i32(42) + w.ub(0x09) + w.b(-1) + w.ub(2) + w.ub(20) + w.string("flat") + w.boolean(False)
        self.assertEqual(rx(0x01, body), {
            "entityId": 42, "gameMode": 1, "hardcore": True, "dimension": -1, "difficulty": 2,
            "maxPlayers": 20, "levelType": "flat", "reducedDebugInfo": False})

    def test_s07_respawn_and_s08_position(self) -> None:
        self.assertEqual(rx(0x07, w.i32(-1) + w.ub(1) + w.ub(0) + w.string("default")),
                         {"dimension": -1, "difficulty": 1, "gameMode": 0, "levelType": "default"})
        out = rx(0x08, w.f64(1.5) + w.f64(64.0) + w.f64(-3.5) + w.f32(90.0) + w.f32(-10.0) + w.ub(0x05))
        self.assertEqual((out["x"], out["z"], out["flags"], out["relative"]), (1.5, -3.5, 5, ["x", "z"]))


class MetadataTest(unittest.TestCase):
    def decode(self, *entries: bytes) -> list[dict[str, Any]]:
        out = rx(0x1C, w.varint(1) + w.meta(*entries))
        self.assertNotIn("_error", out)
        return out["metadata"]

    def test_all_eight_types(self) -> None:
        item = w.slot(276, 1, 5, w.nbt_compound([w.named(8, "n", w.nbt_utf("x"))]))
        entries = self.decode(
            w.meta_entry(0, 0, w.b(-3)),
            w.meta_entry(1, 1, w.short(-300)),
            w.meta_entry(2, 2, w.i32(70000)),
            w.meta_entry(3, 3, w.f32(0.5)),
            w.meta_entry(4, 4, w.string("héllo")),
            w.meta_entry(5, 5, item),
            w.meta_entry(6, 6, w.i32(1) + w.i32(-2) + w.i32(3)),
            w.meta_entry(7, 31, w.f32(1.0) + w.f32(2.0) + w.f32(-3.0)),
        )
        self.assertEqual(entries, [
            {"index": 0, "type": "byte", "value": -3},
            {"index": 1, "type": "short", "value": -300},
            {"index": 2, "type": "int", "value": 70000},
            {"index": 3, "type": "float", "value": 0.5},
            {"index": 4, "type": "string", "value": "héllo"},
            {"index": 5, "type": "slot", "value": {"id": 276, "count": 1, "damage": 5, "nbt": {"n": "x"}}},
            {"index": 6, "type": "position", "value": [1, -2, 3]},
            {"index": 31, "type": "rotation", "value": [1.0, 2.0, -3.0]},
        ])

    def test_empty_and_empty_slot(self) -> None:
        self.assertEqual(self.decode(), [])
        self.assertEqual(self.decode(w.meta_entry(5, 8, w.slot(-1))),
                         [{"index": 8, "type": "slot", "value": None}])

    def test_header_byte_split(self) -> None:
        # 0x7F is the terminator: type 3, index 31 would be 0x7F and is not an entry.
        self.assertEqual(w.meta_entry(3, 31, b""), b"\x7f")
        self.assertEqual(self.decode(w.meta_entry(2, 31, w.i32(1))), [{"index": 31, "type": "int", "value": 1}])
        # 0xE0 (type 7, index 0) is an entry, not a terminator.
        self.assertEqual(self.decode(w.meta_entry(7, 0, w.f32(0) * 3))[0]["type"], "rotation")

    def test_unterminated_metadata_is_an_error(self) -> None:
        out = rx(0x1C, w.varint(1) + w.meta_entry(0, 0, w.b(1)))
        self.assertIn("truncated", out["_error"])
        self.assertEqual(out["entityId"], 1)

    def test_cut_metadata_is_not_an_error(self) -> None:
        out = rx(0x1C, w.varint(1) + w.meta_entry(0, 0, w.b(1)), cut=True)
        self.assertEqual(out, {"entityId": 1, "truncated": True})


class SlotTest(unittest.TestCase):
    def test_slot_without_nbt_and_empty(self) -> None:
        out = rx(0x2F, w.b(0) + w.short(36) + w.slot(267, 1, 0))
        self.assertEqual(out["item"], {"id": 267, "count": 1, "damage": 0, "nbt": None})
        self.assertIsNone(rx(0x2F, w.b(-1) + w.short(-1) + w.slot(-1))["item"])
        self.assertEqual(rx(0x2F, w.b(-1) + w.short(-1) + w.slot(-1))["windowId"], -1)
        # any negative id is empty
        self.assertIsNone(rx(0x2F, w.b(0) + w.short(0) + w.short(-5))["item"])

    def test_slot_with_enchantments(self) -> None:
        ench = w.nbt_list_payload(10, [
            w.named(2, "id", w.short(19)) + w.named(2, "lvl", w.short(2)) + b"\x00"])
        tag = w.nbt_compound([w.named(9, "ench", ench),
                              w.named(10, "display", w.named(8, "Name", w.nbt_utf("Axe")) + b"\x00")])
        out = rx(0x04, w.varint(77) + w.short(0) + w.slot(276, 1, 12, tag))
        self.assertEqual(out["item"], {"id": 276, "count": 1, "damage": 12, "nbt": {
            "ench": [{"id": 19, "lvl": 2}], "display": {"Name": "Axe"}}})
        self.assertEqual((out["entityId"], out["slot"]), (77, 0))
        self.assertNotIn("_error", out)

    def test_window_items_s30(self) -> None:
        body = (w.ub(0) + w.short(3) + w.slot(1, 64, 0) + w.slot(-1) + w.slot(
            276, 1, 0, w.nbt_compound([w.named(1, "Unbreakable", w.b(1))])))
        out = rx(0x30, body)
        self.assertEqual([None if i is None else i["id"] for i in out["items"]], [1, None, 276])
        self.assertEqual(out["items"][2]["nbt"], {"Unbreakable": 1})
        self.assertNotIn("_error", out)
        self.assertEqual(rx(0x30, w.ub(0) + w.short(0))["items"], [])

    def test_count_is_signed_byte(self) -> None:
        self.assertEqual(rx(0x2F, w.b(0) + w.short(1) + w.slot(1, -1, 0))["item"]["count"], -1)

    def test_slot_nbt_error_is_reported(self) -> None:
        out = rx(0x2F, w.b(0) + w.short(1) + w.short(5) + w.b(1) + w.short(0) + w.ub(9))
        self.assertIn("_error", out)

    def test_c08_block_placement(self) -> None:
        body = w.block_pos(10, 64, -5) + w.ub(1) + w.slot(1, 1, 0) + w.ub(8) + w.ub(16) + w.ub(0)
        out = tx(0x08, body)
        self.assertEqual(out["position"], {"x": 10, "y": 64, "z": -5})
        self.assertEqual((out["face"], out["cursorX"], out["cursorXRaw"], out["cursorY"], out["cursorZ"]),
                         (1, 0.5, 8, 1.0, 0.0))
        self.assertEqual(out["heldItem"]["id"], 1)

    def test_c08_use_item_without_block(self) -> None:
        out = tx(0x08, w.block_pos(-1, -1, -1) + w.ub(255) + w.slot(267, 1, 0) + b"\x00\x00\x00")
        self.assertEqual((out["position"], out["face"]), ({"x": -1, "y": -1, "z": -1}, 255))
        out = tx(0x08, w.block_pos(-1, -1, -1) + w.ub(255) + w.slot(-1) + b"\x00\x00\x00")
        self.assertIsNone(out["heldItem"])
        self.assertNotIn("_error", out)

    def test_c0e_click_window_and_c10(self) -> None:
        out = tx(0x0E, w.b(0) + w.short(9) + w.b(1) + w.short(5) + w.b(1) + w.slot(3, 2, 0))
        self.assertEqual((out["windowId"], out["slot"], out["button"], out["actionNumber"], out["mode"],
                          out["item"]["count"]), (0, 9, 1, 5, 1, 2))
        out = tx(0x10, w.short(36) + w.slot(-1))
        self.assertEqual((out["slot"], out["item"]), (36, None))


class PlayerListTest(unittest.TestCase):
    ID1 = w.uuid_bytes(1, 1)
    ID2 = w.uuid_bytes(2, 2)

    def test_add_player_with_properties_and_display_name(self) -> None:
        entry1 = (self.ID1 + w.string("Alice") + w.varint(2)
                  + w.string("textures") + w.string("VALUE") + w.boolean(True) + w.string("SIG")
                  + w.string("other") + w.string("v2") + w.boolean(False)
                  + w.varint(1) + w.varint(42) + w.boolean(True) + w.string('{"text":"[A] Alice"}'))
        entry2 = self.ID2 + w.string("Bob") + w.varint(0) + w.varint(0) + w.varint(-1 & 0xFFFF) + w.boolean(False)
        out = rx(0x38, w.varint(0) + w.varint(2) + entry1 + entry2)
        self.assertNotIn("_error", out)
        self.assertEqual((out["action"], out["actionId"]), ("ADD_PLAYER", 0))
        a, b = out["players"]
        self.assertEqual((a["uuid"], a["name"], a["gameMode"], a["ping"]),
                         ("00000000-0000-0001-0000-000000000001", "Alice", 1, 42))
        self.assertEqual(a["properties"], [
            {"name": "textures", "value": "VALUE", "signed": True, "signature": "SIG"},
            {"name": "other", "value": "v2", "signed": False}])
        self.assertEqual(a["displayName"], {"text": "[A] Alice"})
        self.assertEqual((b["name"], b["properties"], b["hasDisplayName"], b["ping"]), ("Bob", [], False, 0xFFFF))
        self.assertNotIn("displayName", b)

    def test_other_actions(self) -> None:
        out = rx(0x38, w.varint(1) + w.varint(2) + self.ID1 + w.varint(3) + self.ID2 + w.varint(0))
        self.assertEqual((out["action"], [(e["gameMode"]) for e in out["players"]]), ("UPDATE_GAME_MODE", [3, 0]))
        out = rx(0x38, w.varint(2) + w.varint(1) + self.ID1 + w.varint(150))
        self.assertEqual((out["action"], out["players"][0]["ping"]), ("UPDATE_LATENCY", 150))
        out = rx(0x38, w.varint(3) + w.varint(2) + self.ID1 + w.boolean(True) + w.string('"hi"')
                 + self.ID2 + w.boolean(False))
        self.assertEqual((out["players"][0]["displayName"], out["players"][1]["hasDisplayName"]), ("hi", False))
        out = rx(0x38, w.varint(4) + w.varint(2) + self.ID1 + self.ID2)
        self.assertEqual(out["players"], [{"uuid": "00000000-0000-0001-0000-000000000001"},
                                          {"uuid": "00000000-0000-0002-0000-000000000002"}])
        self.assertNotIn("_error", out)

    def test_unknown_action_is_an_error(self) -> None:
        out = rx(0x38, w.varint(9) + w.varint(1) + self.ID1)
        self.assertIn("actionId 9", out["_error"])

    def test_cut_list_keeps_what_was_read(self) -> None:
        full = rx(0x38, w.varint(2) + w.varint(2) + self.ID1 + w.varint(7) + self.ID2 + w.varint(8))
        data = bytes([0x38]) + w.varint(2) + w.varint(2) + self.ID1 + w.varint(7) + self.ID2[:5]
        out = p.decode_packet("S", data, cut=True)
        self.assertTrue(out["truncated"])
        self.assertEqual(out["players"][0]["ping"], 7)
        self.assertEqual(len(full["players"]), 2)


class ExplosionAndPropertiesTest(unittest.TestCase):
    def test_s27_explosion(self) -> None:
        body = (w.f32(10.5) + w.f32(64.0) + w.f32(-3.5) + w.f32(4.0) + w.i32(2)
                + w.b(1) + w.b(-2) + w.b(3) + w.b(0) + w.b(0) + w.b(-1)
                + w.f32(0.5) + w.f32(0.25) + w.f32(-1.0))
        out = rx(0x27, body)
        self.assertNotIn("_error", out)
        self.assertEqual((out["x"], out["radius"]), (10.5, 4.0))
        # absolute positions use the position truncated towards zero: (10, 64, -3)
        self.assertEqual(out["records"], [
            {"dx": 1, "dy": -2, "dz": 3, "blockX": 11, "blockY": 62, "blockZ": 0},
            {"dx": 0, "dy": 0, "dz": -1, "blockX": 10, "blockY": 64, "blockZ": -4}])
        self.assertEqual((out["playerMotionX"], out["playerMotionY"], out["playerMotionZ"]), (0.5, 0.25, -1.0))

    def test_s27_base_is_a_java_int_cast(self) -> None:
        # (int) of a double: toward zero (-0.5 -> 0, not -1); NaN -> 0; above 2^31 - 1 clamps.
        body = (w.f32(-0.5) + w.f32(float("nan")) + w.f32(3e9) + w.f32(1.0) + w.i32(1)
                + w.b(-1) + w.b(2) + w.b(1) + w.f32(0) * 3)
        rec = rx(0x27, body)["records"][0]
        self.assertEqual((rec["blockX"], rec["blockY"]), (-1, 2))
        self.assertEqual(rec["blockZ"], -2**31)  # 2147483647 + 1 wraps in int arithmetic
        body = w.f32(float("-inf")) + w.f32(0) * 3 + w.i32(1) + w.b(-1) + w.b(0) + w.b(0) + w.f32(0) * 3
        self.assertEqual(rx(0x27, body)["records"][0]["blockX"], 2**31 - 1)  # -2^31 - 1 wraps

    def test_s27_without_records(self) -> None:
        out = rx(0x27, w.f32(0) * 4 + w.i32(0) + w.f32(1) * 3)
        self.assertEqual(out["records"], [])
        self.assertNotIn("_error", out)

    def test_s20_properties_with_modifiers(self) -> None:
        mod = w.uuid_bytes(0x662A6B8DA3E4B4D2, -0x5C2B3B3F6B2F0F5D) + w.f64(0.3) + w.b(2)
        body = (w.varint(5) + w.i32(2)
                + w.string("generic.movementSpeed") + w.f64(0.1) + w.varint(1) + mod
                + w.string("generic.maxHealth") + w.f64(20.0) + w.varint(0))
        out = rx(0x20, body)
        self.assertNotIn("_error", out)
        self.assertEqual(out["entityId"], 5)
        first, second = out["properties"]
        self.assertEqual((first["key"], first["value"]), ("generic.movementSpeed", 0.1))
        self.assertEqual(first["modifiers"], [{"uuid": "662a6b8d-a3e4-b4d2-a3d4-c4c094d0f0a3",
                                               "amount": 0.3, "operation": 2}])
        self.assertEqual((second["key"], second["modifiers"]), ("generic.maxHealth", []))

    def test_s20_count_is_an_int_not_a_varint(self) -> None:
        out = rx(0x20, w.varint(1) + w.i32(0))
        self.assertEqual(out, {"entityId": 1, "properties": []})

    def test_huge_count_is_rejected_quickly(self) -> None:
        out = rx(0x20, w.varint(1) + w.i32(2**31 - 1))
        self.assertIn("_error", out)
        out = rx(0x13, w.varint(10**9))
        self.assertIn("_error", out)
        self.assertIn("_error", rx(0x13, w.varint(-5)))


class ServerboundTest(unittest.TestCase):
    def test_c02_use_entity(self) -> None:
        self.assertEqual(tx(0x02, w.varint(812) + w.varint(1)),
                         {"entityId": 812, "action": "ATTACK", "actionId": 1})
        self.assertEqual(tx(0x02, w.varint(5) + w.varint(0)),
                         {"entityId": 5, "action": "INTERACT", "actionId": 0})
        out = tx(0x02, w.varint(5) + w.varint(2) + w.f32(0.25) + w.f32(1.5) + w.f32(-0.5))
        self.assertEqual(out, {"entityId": 5, "action": "INTERACT_AT", "actionId": 2,
                               "x": 0.25, "y": 1.5, "z": -0.5})
        self.assertIn("_error", tx(0x02, w.varint(5) + w.varint(2) + w.f32(0.25)))  # target floats cut
        self.assertIn("unread", tx(0x02, w.varint(5) + w.varint(1) + w.f32(0.25))["_error"])
        self.assertEqual(tx(0x02, w.varint(5) + w.varint(7))["action"], 7)  # unknown action stays a number

    def test_movement_packets(self) -> None:
        self.assertEqual(tx(0x03, b"\x01"), {"onGround": True})
        self.assertEqual(tx(0x04, w.f64(1.0) + w.f64(2.0) + w.f64(3.0) + b"\x00"),
                         {"x": 1.0, "y": 2.0, "z": 3.0, "onGround": False})
        self.assertEqual(tx(0x05, w.f32(90.0) + w.f32(-45.0) + b"\x01"),
                         {"yaw": 90.0, "pitch": -45.0, "onGround": True})
        out = tx(0x06, w.f64(1.0) + w.f64(2.0) + w.f64(3.0) + w.f32(10.0) + w.f32(20.0) + b"\x01")
        self.assertEqual(list(out), ["x", "y", "z", "yaw", "pitch", "onGround"])

    def test_c07_c0a_c0b_c0c(self) -> None:
        out = tx(0x07, w.varint(0) + w.block_pos(1, 2, 3) + w.ub(1))
        self.assertEqual(out, {"status": "START_DESTROY_BLOCK", "statusId": 0,
                               "position": {"x": 1, "y": 2, "z": 3}, "face": 1})
        self.assertEqual(tx(0x0A), {})
        self.assertEqual(tx(0x0B, w.varint(5) + w.varint(3) + w.varint(0)),
                         {"entityId": 5, "action": "START_SPRINTING", "actionId": 3, "jumpBoost": 0})
        out = tx(0x0C, w.f32(0.5) + w.f32(-1.0) + w.ub(3))
        self.assertEqual((out["sideways"], out["forward"], out["flags"], out["jump"], out["sneak"]),
                         (0.5, -1.0, 3, True, True))
        # PacketPlayInSteerVehicle.a: byte b0 = readByte() (signed)
        out = tx(0x0C, w.f32(0) + w.f32(0) + w.ub(0x82))
        self.assertEqual((out["flags"], out["jump"], out["sneak"]), (-126, False, True))

    def test_c12_sign_lines_are_limited_to_384(self) -> None:
        # PacketPlayInUpdateSign.a reads each line with c(384), not c(32767).
        line = '"' + "a" * 382 + '"'
        body = w.block_pos(1, 2, 3) + w.string(line) * 4
        self.assertEqual(tx(0x12, body)["line4"], "a" * 382)
        body = w.block_pos(1, 2, 3) + w.string('"' + "a" * 383 + '"') + w.string('""') * 3
        self.assertIn("_error", tx(0x12, body))

    def test_c15_c16_c17_c19(self) -> None:
        out = tx(0x15, w.string("en_US") + w.b(8) + w.b(0) + w.boolean(True) + w.ub(0x7F))
        self.assertEqual(out, {"locale": "en_US", "viewDistance": 8, "chatMode": 0, "chatColors": True,
                               "skinParts": 127})
        self.assertEqual(tx(0x16, w.varint(0)), {"action": "PERFORM_RESPAWN", "actionId": 0})
        out = tx(0x17, w.string("MC|Brand") + b"\x05forge")
        self.assertEqual(out, {"channel": "MC|Brand", "payloadLength": 6, "payloadHex": "05666f726765",
                               "brand": "forge"})
        out = tx(0x17, w.string("REGISTER") + b"FML|HS\x00")
        self.assertEqual((out["channel"], out["payloadLength"], "brand" in out), ("REGISTER", 7, False))
        self.assertEqual(tx(0x19, w.string("hash") + w.varint(3))["result"], "ACCEPTED")
        self.assertEqual(tx(0x18, w.uuid_bytes(0, 1))["target"], "00000000-0000-0000-0000-000000000001")

    def test_c14_tab_complete_and_chat(self) -> None:
        self.assertEqual(tx(0x14, w.string("/he") + w.boolean(False)), {"text": "/he", "hasPosition": False})
        out = tx(0x14, w.string("/he") + w.boolean(True) + w.block_pos(1, 2, 3))
        self.assertEqual(out["lookedAt"], {"x": 1, "y": 2, "z": 3})
        self.assertEqual(tx(0x01, w.string("hello")), {"message": "hello"})

    def test_misc_serverbound(self) -> None:
        self.assertEqual(tx(0x00, w.varint(1234)), {"keepAliveId": 1234})
        self.assertEqual(tx(0x09, w.short(4)), {"slot": 4})
        self.assertEqual(tx(0x0D, w.b(0)), {"windowId": 0})
        self.assertEqual(tx(0x0F, w.b(0) + w.short(-3) + w.b(1)),
                         {"windowId": 0, "actionNumber": -3, "accepted": True})
        out = tx(0x13, w.b(0x06) + w.f32(0.05) + w.f32(0.1))
        self.assertEqual((out["invulnerable"], out["flying"], out["allowFlying"], out["creative"]),
                         (False, True, True, False))
        self.assertEqual(tx(0x11, w.b(1) + w.b(2)), {"windowId": 1, "enchantment": 2})
        out = tx(0x12, w.block_pos(1, 2, 3) + w.string('"a"') + w.string('"b"') + w.string('""') + w.string('""'))
        self.assertEqual((out["line1"], out["line2"]), ("a", "b"))


class OtherClientboundTest(unittest.TestCase):
    def test_s02_chat(self) -> None:
        out = rx(0x02, w.string('{"text":"hi ","extra":[{"text":"there"}]}') + w.b(0))
        self.assertEqual((out["messageText"], out["position"]), ("hi there", 0))
        out = rx(0x02, w.string("not json") + w.b(1))  # parsed leniently
        self.assertEqual((out["message"], out["messageText"]), ("not json", "not json"))

    def test_s06_s09_s0b_s1f_s2b(self) -> None:
        self.assertEqual(rx(0x06, w.f32(14.5) + w.varint(20) + w.f32(5.0)),
                         {"health": 14.5, "food": 20, "saturation": 5.0})
        self.assertEqual(rx(0x09, w.b(3)), {"slot": 3})
        self.assertEqual(rx(0x0B, w.varint(5) + w.ub(4)), {"entityId": 5, "animation": 4})
        self.assertEqual(rx(0x1F, w.f32(0.5) + w.varint(7) + w.varint(100)),
                         {"experienceBar": 0.5, "level": 7, "totalExperience": 100})
        self.assertEqual(rx(0x2B, w.ub(3) + w.f32(1.0)), {"reason": 3, "value": 1.0})

    def test_s1b_s1d_s1e(self) -> None:
        self.assertEqual(rx(0x1B, w.i32(5) + w.i32(-1) + w.ub(1)), {"entityId": 5, "vehicleId": -1, "leash": 1})
        self.assertEqual(rx(0x1D, w.varint(5) + w.b(1) + w.b(2) + w.varint(600) + w.b(1)),
                         {"entityId": 5, "effectId": 1, "amplifier": 2, "duration": 600, "hideParticles": 1})
        self.assertEqual(rx(0x1E, w.varint(5) + w.ub(1)), {"entityId": 5, "effectId": 1})

    def test_s0d_s11_s2c_s25(self) -> None:
        self.assertEqual(rx(0x0D, w.varint(300) + w.varint(2)), {"collectedEntityId": 300, "collectorEntityId": 2})
        out = rx(0x11, w.varint(9) + w.i32(32) + w.i32(0) + w.i32(0) + w.short(5))
        self.assertEqual((out["x"], out["count"]), (1.0, 5))
        out = rx(0x2C, w.varint(9) + w.b(1) + w.i32(32) + w.i32(64) + w.i32(96))
        self.assertEqual((out["type"], out["z"]), (1, 3.0))
        out = rx(0x25, w.varint(9) + w.block_pos(1, 2, 3) + w.b(5))
        self.assertEqual((out["breakerId"], out["stage"]), (9, 5))

    def test_s0a_s10_s23_s24(self) -> None:
        self.assertEqual(rx(0x0A, w.varint(1) + w.block_pos(1, 2, 3))["position"], {"x": 1, "y": 2, "z": 3})
        out = rx(0x10, w.varint(1) + w.string("Kebab") + w.block_pos(0, 64, 0) + w.ub(2))
        self.assertEqual((out["title"], out["direction"]), ("Kebab", 2))
        out = rx(0x23, w.block_pos(5, 70, -5) + w.varint(1 << 4 | 3))
        self.assertEqual((out["blockState"], out["blockStateId"], out["blockStateMeta"]), (19, 1, 3))
        out = rx(0x24, w.block_pos(5, 70, -5) + w.ub(1) + w.ub(2) + w.varint(54))
        self.assertEqual((out["byte1"], out["byte2"], out["blockType"]), (1, 2, 54))

    def test_chunks(self) -> None:
        out = rx(0x21, w.i32(-3) + w.i32(4) + w.boolean(True) + w.ushort(0x8001) + w.varint(5) + bytes(5))
        self.assertEqual(out, {"chunkX": -3, "chunkZ": 4, "groundUpContinuous": True,
                               "primaryBitMask": 0x8001, "size": 5})
        # S22: position short is x << 12 | z << 8 | y
        out = rx(0x22, w.i32(1) + w.i32(2) + w.varint(2)
                 + w.ushort(3 << 12 | 4 << 8 | 70) + w.varint(2 << 4 | 1)
                 + w.ushort(15 << 12 | 15 << 8 | 255) + w.varint(0))
        self.assertEqual(out["records"], [
            {"x": 3, "z": 4, "y": 70, "blockState": 33, "blockStateId": 2, "blockStateMeta": 1},
            {"x": 15, "z": 15, "y": 255, "blockState": 0, "blockStateId": 0, "blockStateMeta": 0}])
        self.assertNotIn("_error", out)

    def test_s26_map_chunk_bulk(self) -> None:
        # two chunks: 2 sections with sky light, 1 section; each + 256 biome bytes
        size1 = 2 * 8192 + 2 * 2048 + 2 * 2048 + 256
        size2 = 1 * 8192 + 1 * 2048 + 1 * 2048 + 256
        head = (w.boolean(True) + w.varint(2) + w.i32(0) + w.i32(1) + w.ushort(0b101)
                + w.i32(-1) + w.i32(-2) + w.ushort(0b1000))
        out = rx(0x26, head + bytes(size1 + size2))
        self.assertNotIn("_error", out)
        self.assertEqual(out["dataLengths"], [size1, size2])
        self.assertEqual(out["chunks"][0], {"chunkX": 0, "chunkZ": 1, "primaryBitMask": 5})
        # without sky light: no third term
        size3 = 1 * 8192 + 1 * 2048 + 256
        out = rx(0x26, w.boolean(False) + w.varint(1) + w.i32(0) + w.i32(0) + w.ushort(1) + bytes(size3))
        self.assertEqual(out["dataLengths"], [size3])
        self.assertNotIn("_error", out)
        # short data is an error
        self.assertIn("_error", rx(0x26, w.boolean(False) + w.varint(1) + w.i32(0) + w.i32(0) + w.ushort(1)
                                   + bytes(size3 - 1)))

    def test_s2a_particles(self) -> None:
        base = (w.boolean(False) + w.f32(1) + w.f32(2) + w.f32(3) + w.f32(0) + w.f32(0) + w.f32(0)
                + w.f32(0.1) + w.i32(5))
        out = rx(0x2A, w.i32(9) + base)  # crit: no extra data
        self.assertEqual((out["particleId"], out["count"], out["data"]), (9, 5, []))
        out = rx(0x2A, w.i32(36) + base + w.varint(276) + w.varint(5))  # iconcrack: item id and damage
        self.assertEqual(out["data"], [276, 5])
        out = rx(0x2A, w.i32(37) + base + w.varint(1))  # blockcrack
        self.assertEqual(out["data"], [1])
        out = rx(0x2A, w.i32(38) + base + w.varint(1))
        self.assertEqual(out["data"], [1])
        self.assertNotIn("_error", rx(0x2A, w.i32(999) + base))  # unknown id: no data (barrier)

    def test_s28_s2d_s2e_s31_s32(self) -> None:
        out = rx(0x28, w.i32(1003) + w.block_pos(1, 2, 3) + w.i32(0) + w.boolean(True))
        self.assertEqual((out["effectId"], out["disableRelativeVolume"]), (1003, True))
        out = rx(0x2D, w.ub(1) + w.string("minecraft:chest") + w.string('{"text":"Chest"}') + w.ub(27))
        self.assertEqual((out["windowType"], out["slotCount"], "entityId" in out), ("minecraft:chest", 27, False))
        out = rx(0x2D, w.ub(2) + w.string("EntityHorse") + w.string('"Horse"') + w.ub(2) + w.i32(900))
        self.assertEqual(out["entityId"], 900)
        self.assertEqual(rx(0x2E, w.ub(2)), {"windowId": 2})
        self.assertEqual(rx(0x31, w.ub(2) + w.short(1) + w.short(-1)), {"windowId": 2, "property": 1, "value": -1})
        self.assertEqual(rx(0x32, w.ub(0) + w.short(5) + w.boolean(True)),
                         {"windowId": 0, "actionNumber": 5, "accepted": True})

    def test_s33_s34_s35_s36_s37(self) -> None:
        out = rx(0x33, w.block_pos(1, 2, 3) + w.string('"a"') + w.string('""') + w.string('""') + w.string('""'))
        self.assertEqual(out["line1"], "a")
        # maps: one icon (type 3, rotation 5) and a 2x3 patch of 6 bytes at (1, 2)
        out = rx(0x34, w.varint(7) + w.b(2) + w.varint(1) + w.b(3 << 4 | 5) + w.b(10) + w.b(-10)
                 + w.ub(2) + w.ub(3) + w.ub(1) + w.ub(2) + w.varint(6) + bytes(6))
        self.assertEqual(out["icons"], [{"type": 3, "rotation": 5, "x": 10, "y": -10}])
        self.assertEqual((out["columns"], out["rows"], out["x"], out["y"], out["dataLength"]), (2, 3, 1, 2, 6))
        out = rx(0x34, w.varint(7) + w.b(0) + w.varint(0) + w.ub(0))
        self.assertEqual((out["columns"], "rows" in out), (0, False))
        out = rx(0x35, w.block_pos(1, 2, 3) + w.ub(9) + w.nbt_compound([w.named(8, "id", w.nbt_utf("Sign"))]))
        self.assertEqual((out["action"], out["nbt"]), (9, {"id": "Sign"}))
        self.assertEqual(rx(0x36, w.block_pos(1, 2, 3))["position"]["z"], 3)
        out = rx(0x37, w.varint(2) + w.string("stat.jump") + w.varint(5) + w.string("stat.walk") + w.varint(300))
        self.assertEqual(out["statistics"][1], {"name": "stat.walk", "value": 300})

    def test_s39_s3a_s3b_s3c_s3d(self) -> None:
        out = rx(0x39, w.b(0x0D) + w.f32(0.05) + w.f32(0.1))
        self.assertEqual((out["invulnerable"], out["flying"], out["allowFlying"], out["creative"]),
                         (True, False, True, True))
        self.assertEqual(rx(0x3A, w.varint(2) + w.string("/help") + w.string("/home"))["matches"],
                         ["/help", "/home"])
        out = rx(0x3B, w.string("obj") + w.b(0) + w.string("Shown") + w.string("integer"))
        self.assertEqual((out["displayName"], out["renderType"]), ("Shown", "integer"))
        out = rx(0x3B, w.string("obj") + w.b(1))
        self.assertEqual(out, {"name": "obj", "mode": 1})
        out = rx(0x3C, w.string("Steve") + w.varint(0) + w.string("obj") + w.varint(12))
        self.assertEqual((out["action"], out["value"]), ("CHANGE", 12))
        out = rx(0x3C, w.string("Steve") + w.varint(1) + w.string("obj"))
        self.assertEqual((out["action"], "value" in out), ("REMOVE", False))
        self.assertEqual(rx(0x3D, w.b(1) + w.string("obj")), {"position": 1, "name": "obj"})

    def test_s3e_teams(self) -> None:
        create = (w.string("team") + w.b(0) + w.string("Disp") + w.string("[") + w.string("]") + w.b(3)
                  + w.string("always") + w.b(-1) + w.varint(2) + w.string("a") + w.string("b"))
        out = rx(0x3E, create)
        self.assertEqual((out["displayName"], out["prefix"], out["friendlyFlags"], out["color"], out["players"]),
                         ("Disp", "[", 3, -1, ["a", "b"]))
        self.assertNotIn("_error", out)
        out = rx(0x3E, w.string("team") + w.b(1))  # remove: nothing else
        self.assertEqual(out, {"name": "team", "mode": 1})
        out = rx(0x3E, w.string("team") + w.b(3) + w.varint(1) + w.string("x"))  # add players
        self.assertEqual(out["players"], ["x"])
        out = rx(0x3E, w.string("team") + w.b(2) + w.string("D") + w.string("p") + w.string("s") + w.b(0)
                 + w.string("never") + w.b(5))  # update: no players
        self.assertEqual((out["color"], "players" in out), (5, False))
        self.assertNotIn("_error", out)

    def test_s3f_custom_payload(self) -> None:
        out = rx(0x3F, w.string("MC|Brand") + w.string("vanilla"))
        self.assertEqual((out["channel"], out["brand"], out["payloadLength"]), ("MC|Brand", "vanilla", 8))
        out = rx(0x3F, w.string("FML|HS") + bytes([0, 2, 0, 0]))
        self.assertEqual((out["payloadHex"], "brand" in out), ("00020000", False))
        out = rx(0x3F, w.string("empty"))
        self.assertEqual((out["payloadLength"], out["payloadHex"]), (0, ""))

    def test_s40_to_s49(self) -> None:
        out = rx(0x40, w.string('{"text":"bye"}'))
        self.assertEqual(out["reasonText"], "bye")
        self.assertEqual(rx(0x41, w.ub(2)), {"difficulty": 2})
        self.assertEqual(rx(0x42, w.varint(0)), {"event": "ENTER_COMBAT", "eventId": 0})
        self.assertEqual(rx(0x42, w.varint(1) + w.varint(30) + w.i32(5)),
                         {"event": "END_COMBAT", "eventId": 1, "duration": 30, "entityId": 5})
        self.assertEqual(rx(0x42, w.varint(2) + w.varint(7) + w.i32(-1) + w.string("died")),
                         {"event": "ENTITY_DIED", "eventId": 2, "playerId": 7, "entityId": -1, "message": "died"})
        self.assertEqual(rx(0x43, w.varint(9)), {"entityId": 9})
        self.assertEqual(rx(0x46, w.varint(256)), {"threshold": 256})
        out = rx(0x47, w.string('{"text":"H"}') + w.string('{"text":"F"}'))
        self.assertEqual((out["header"], out["footer"]), ({"text": "H"}, {"text": "F"}))
        self.assertEqual(rx(0x48, w.string("http://x") + w.string("abc")), {"url": "http://x", "hash": "abc"})
        out = rx(0x49, w.varint(5) + w.nbt_compound([w.named(1, "OnGround", w.b(1))]))
        self.assertEqual((out["entityId"], out["nbt"]), (5, {"OnGround": 1}))
        self.assertIsNone(rx(0x49, w.varint(5) + b"\x00")["nbt"])

    def test_s44_world_border(self) -> None:
        self.assertEqual(rx(0x44, w.varint(0) + w.f64(100.0))["diameter"], 100.0)
        out = rx(0x44, w.varint(1) + w.f64(100.0) + w.f64(50.0) + w.varlong(2000))
        self.assertEqual((out["action"], out["oldDiameter"], out["newDiameter"], out["speed"]),
                         ("LERP_SIZE", 100.0, 50.0, 2000))
        out = rx(0x44, w.varint(2) + w.f64(1.5) + w.f64(-2.5))
        self.assertEqual((out["centerX"], out["centerZ"]), (1.5, -2.5))
        # PacketPlayOutWorldBorder.b, case INITIALIZE: ..., varint b (portal boundary), varint i
        # (getWarningDistance, blocks), varint h (getWarningTime, seconds). Defaults 5 and 15.
        out = rx(0x44, w.varint(3) + w.f64(0) + w.f64(0) + w.f64(60e6) + w.f64(60e6) + w.varlong(0)
                 + w.varint(29999984) + w.varint(5) + w.varint(15))
        self.assertEqual((out["portalTeleportBoundary"], out["warningBlocks"], out["warningTime"]), (29999984, 5, 15))
        self.assertNotIn("_error", out)
        self.assertEqual(rx(0x44, w.varint(4) + w.varint(15))["warningTime"], 15)
        self.assertEqual(rx(0x44, w.varint(5) + w.varint(5))["warningBlocks"], 5)

    def test_s45_title(self) -> None:
        self.assertEqual(rx(0x45, w.varint(0) + w.string('{"text":"T"}'))["textText"], "T")
        self.assertEqual(rx(0x45, w.varint(2) + w.i32(10) + w.i32(70) + w.i32(20))["stay"], 70)
        self.assertEqual(rx(0x45, w.varint(3)), {"action": "CLEAR", "actionId": 3})
        self.assertEqual(rx(0x45, w.varint(4)), {"action": "RESET", "actionId": 4})


class ErrorHandlingTest(unittest.TestCase):
    def test_trailing_bytes_are_reported(self) -> None:
        out = rx(0x12, w.varint(1) + w.short(1) * 3 + b"\x00\x00")
        self.assertEqual(out["_error"], "2 unread byte(s) after the last field")
        self.assertEqual(out["vzRaw"], 1)

    def test_truncated_packet_keeps_fields_before_the_cut(self) -> None:
        out = rx(0x12, w.varint(300) + w.short(8000) + b"\x00")
        self.assertEqual((out["entityId"], out["vxRaw"], "vy" in out), (300, 8000, False))
        self.assertIn("truncated", out["_error"])

    def test_cut_flag_means_truncated_without_error(self) -> None:
        out = rx(0x12, w.varint(300) + w.short(8000) + b"\x00", cut=True)
        self.assertEqual((out["entityId"], out["truncated"]), (300, True))
        self.assertNotIn("_error", out)
        # A cut packet that happens to be complete is also marked truncated.
        out = rx(0x12, w.varint(300) + w.short(1) * 3, cut=True)
        self.assertEqual((out["truncated"], "_error" in out), (True, False))

    def test_withheld(self) -> None:
        self.assertEqual(rx(0x02, withheld=True), {"truncated": True, "withheld": True})
        self.assertEqual(tx(0x01, withheld=True, cut=True), {"truncated": True, "withheld": True})

    def test_unknown_id_and_empty_frame(self) -> None:
        self.assertIn("no codec for packet id 0x7B", rx(0x7B)["_error"])
        self.assertIn("packet id", p.decode_packet("S", b"")["_error"])
        out = p.decode_packet("S", b"", cut=True)
        self.assertTrue(out["truncated"])

    def test_format_errors_do_not_raise(self) -> None:
        self.assertIn("_error", rx(0x01, w.i32(1) + w.ub(0) * 4 + w.varint(1000)))  # string over its limit
        self.assertIn("_error", rx(0x0C, w.varint(1) + b"\x00" * 3))

    def test_random_bytes_never_raise(self) -> None:
        rng = random.Random(47)
        for direction, table in (("S", CLIENTBOUND), ("C", SERVERBOUND)):
            for packet_id in table:
                for _ in range(150):
                    n = rng.randrange(0, 60)
                    data = bytes([packet_id]) + bytes(rng.randrange(256) for _ in range(n))
                    out = p.decode_packet(direction, data, cut=rng.random() < 0.3)
                    self.assertIsInstance(out, dict)

    def test_every_packet_has_a_codec_and_a_schema(self) -> None:
        for direction, table in (("S", CLIENTBOUND), ("C", SERVERBOUND)):
            for packet_id, name in table.items():
                with self.subTest(packet=name):
                    self.assertTrue(p.has_codec(direction, packet_id))
        self.assertEqual(set(p.CLIENTBOUND_FIELDS), set(CLIENTBOUND))
        self.assertEqual(set(p.SERVERBOUND_FIELDS), set(SERVERBOUND))
        lines = p.schema_lines()
        self.assertTrue(any("S12 EntityVelocity" in line for line in lines))
        self.assertTrue(any("C02 UseEntity" in line for line in lines))
        self.assertFalse(any("(no codec)" in line for line in lines))

    def test_default_field_names_do_not_collide_with_nothing_special(self) -> None:
        for fields in (*p.CLIENTBOUND_FIELDS.values(), *p.SERVERBOUND_FIELDS.values()):
            for name, _ in fields:
                self.assertNotIn(name, ("_error",))


class EntityFieldTest(unittest.TestCase):
    def test_entity_ids(self) -> None:
        self.assertEqual(p.entity_ids("S", 0x12, rx(0x12, w.varint(5) + w.short(0) * 3)), [5])
        self.assertEqual(p.entity_ids("S", 0x13, {"entityIds": [1, 2]}), [1, 2])
        self.assertEqual(p.entity_ids("S", 0x0D, {"collectedEntityId": 3, "collectorEntityId": 4}), [3, 4])
        self.assertEqual(p.entity_ids("S", 0x1B, {"entityId": 3, "vehicleId": 4}), [3, 4])
        self.assertEqual(p.entity_ids("C", 0x02, {"entityId": 9, "action": "ATTACK"}), [9])
        self.assertEqual(p.entity_ids("S", 0x06, {"health": 1.0}), [])
        self.assertEqual(p.entity_ids("S", 0x2D, {"windowId": 1}), [])

    def test_every_listed_field_exists_in_its_packet(self) -> None:
        def names(fields: Any) -> set[str]:
            found: set[str] = set()
            for name, kind in fields:
                found.add(name)
                found |= names(kind.children()) if kind.children() else set()
            return found
        for (direction, packet_id), listed in p.ENTITY_ID_FIELDS.items():
            table = p.TABLES[direction][packet_id]
            for field in listed:
                with self.subTest(packet=(direction, packet_id), field=field):
                    self.assertIn(field, names(table))

    def test_categories(self) -> None:
        cats = p.CATEGORIES
        self.assertIn(("S", 0x12), cats["velocity"])
        self.assertIn(("C", 0x04), cats["movement"])
        self.assertIn(("S", 0x19), cats["movement"])
        self.assertNotIn(("S", 0x1A), cats["movement"])
        self.assertIn(("S", 0x1A), cats["combat"])
        self.assertIn(("S", 0x3F), cats["misc"])
        self.assertNotIn(("S", 0x12), cats["misc"])
        everything = set().union(*cats.values())
        self.assertEqual(len(everything), len(CLIENTBOUND) + len(SERVERBOUND))


if __name__ == "__main__":
    unittest.main()
