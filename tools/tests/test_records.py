"""Decoders of the records of FORMAT.md sections 9 and 10."""

from __future__ import annotations

import json
import math
import unittest
from typing import Any

from prc.records import DECODERS, decode_payload, type_name

from . import prc_encoder as enc
from . import record_samples as S


def decode(type_id: int, payload: bytes) -> dict[str, Any]:
    out = decode_payload(type_id, payload)
    assert out is not None
    return out


class RoundTripTest(unittest.TestCase):
    def test_every_record_round_trips(self) -> None:
        self.assertEqual(set(S.CASES), set(DECODERS) & set(S.CASES))
        for type_id, (payload, expected) in S.CASES.items():
            with self.subTest(type=type_name(type_id)):
                self.assertEqual(decode(type_id, payload), {"version": 1, **expected})

    def test_field_order_is_the_layout_order(self) -> None:
        out = decode(enc.CLICK, S.CASES[enc.CLICK][0])
        self.assertEqual(list(out)[:6], ["version", "button", "flags", "leftClickCounter",
                                         "rightClickDelayTimer", "hitType"])
        self.assertEqual(list(out)[-4:], ["yawHead", "yaw", "pitch", "reach"])

    def test_nan_and_negative_zero_survive(self) -> None:
        nan = float("nan")
        payload = S.post(S.block(pos=(nan, -0.0, 0.0), yaw=nan), input_forward=-0.0, land_movement_factor=nan)
        out = decode(enc.PLAYER_POST, payload)
        self.assertTrue(math.isnan(out["posX"]) and math.isnan(out["yaw"]) and math.isnan(out["landMovementFactor"]))
        self.assertEqual(math.copysign(1, out["posY"]), -1)
        self.assertEqual(math.copysign(1, out["posZ"]), 1)
        self.assertEqual(math.copysign(1, out["inputForward"]), -1)
        out = decode(enc.ATTACK, S.CASES[enc.ATTACK][0])
        self.assertEqual(math.copysign(1, out["motionY"]), -1)

    def test_flags(self) -> None:
        def flags(bits: int) -> Any:
            return decode(enc.ATTACK_RESULT, enc.attack_result_payload(0, (0, 0, 0), bits))["flags"]
        self.assertEqual(flags(0), [])
        self.assertEqual(flags(1), ["sprinting"])
        self.assertEqual(flags(0b110), ["bit1", "bit2"])
        self.assertEqual(flags(1 << 63), ["bit63"])
        self.assertEqual(decode(enc.TICK_START, enc.tick_payload(0b111111, 0, 0.0, 0.0))["flags"],
                         ["paused", "screenOpen", "hasFocus", "worldPresent", "playerPresent", "windowActive"])
        # Every named bit of the player block.
        names = decode(enc.PLAYER_PRE, enc.u8(1) + S.block(flags=(1 << 19) - 1))["flags"]
        self.assertEqual(names, ["onGround", "collidedHorizontally", "collidedVertically", "sprinting",
                                 "sneaking", "isAirBorne", "inWater", "onLadder", "inWeb", "usingItem",
                                 "blocking", "flying", "riding", "swingInProgress", "isJumping", "dead",
                                 "inLava", "sleeping", "allowFlying"])

    def test_enumerations(self) -> None:
        def game_type(n: int) -> Any:
            return decode(enc.SELF_INFO, enc.self_info_payload(0, 0, 0, "", n, 0, 0))["gameType"]
        self.assertEqual([game_type(n) for n in (0, 1, 2, 3, 255, 4, 254)],
                         ["survival", "creative", "adventure", "spectator", "notSet", 4, 254])

        def binding(n: int) -> Any:
            return decode(enc.KEY, enc.key_payload(1, True, True, 0, 0, n))["binding"]
        self.assertEqual([binding(n) for n in (0, 1, 8, 11, 12, 13, 21, 22, 255)],
                         ["none", "forward", "attack", "drop", "inventory", "hotbar1", "hotbar9", 22, 255])
        self.assertEqual(len({binding(n) for n in range(22)}), 22)

        def kind(n: int) -> Any:
            return decode(enc.PROJECTILE, enc.projectile_payload(1, n, (0, 0, 0), (0, 0, 0), 0))["kind"]
        self.assertEqual([kind(n) for n in range(10)],
                         ["other", "arrow", "snowball", "egg", "enderPearl", "fishingHook", "potion",
                          "fireball", "primedTnt", 9])
        click = lambda **kw: decode(enc.CLICK, S._click(**kw))  # noqa: E731
        self.assertEqual([click(button=n)["button"] for n in (0, 1, 2)], ["left", "right", 2])
        self.assertEqual([click(hit_type=n)["hitType"] for n in range(5)],
                         ["none", "miss", "block", "entity", 4])
        self.assertEqual([decode(enc.ATTACK, S._attack(target_kind=n))["targetKind"] for n in range(4)],
                         ["other", "player", "livingOther", 3])

    def test_click_without_block(self) -> None:
        out = decode(enc.CLICK, S._click(hit_type=3, hit_entity_id=99, block=(0, 0, 0), block_side=255))
        self.assertEqual((out["hitEntityId"], out["blockX"], out["blockSide"]), (99, 0, 255))

    def test_repeated_groups(self) -> None:
        out = decode(enc.PLAYER_POST, S.post(enchantments=[], potion_effects=[]))
        self.assertEqual((out["enchantments"], out["potionEffects"]), ([], []))
        out = decode(enc.PLAYER_POST, S.post(enchantments=[(19, 2)], potion_effects=[]))
        self.assertEqual((out["enchantments"], out["potionEffects"]), ([{"id": 19, "level": 2}], []))
        out = decode(enc.PLAYER_POST, S.post(enchantments=[], potion_effects=[(1, 0, 5)]))
        self.assertEqual(out["potionEffects"], [{"id": 1, "amplifier": 0, "duration": 5}])
        self.assertEqual(out["positionUpdateTicks"], 19)  # the fields after the groups are in place

    def test_world_not_present_and_bad_bool(self) -> None:
        self.assertEqual(decode(enc.WORLD, enc.world_payload(False, 0)),
                         {"version": 1, "present": False, "dimension": 0})
        out = decode(enc.WORLD, b"\x01\x02\x00")
        self.assertEqual(out["version"], 1)
        self.assertNotIn("present", out)
        self.assertTrue(out["_error"].startswith("present:"))


class SessionInfoTest(unittest.TestCase):
    def test_json_object(self) -> None:
        out = decode(enc.SESSION_INFO, enc.session_info_payload('{"a":1,"b":[true,null],"u":"ü"}'))
        self.assertEqual(out, {"version": 1, "info": {"a": 1, "b": [True, None], "u": "ü"}})

    def test_invalid_json(self) -> None:
        out = decode(enc.SESSION_INFO, enc.session_info_payload('{"a":'))
        self.assertEqual((out["version"], out["infoText"]), (1, '{"a":'))
        self.assertNotIn("info", out)
        self.assertTrue(out["_error"].startswith("json:"))

    def test_deeply_nested_json_does_not_raise(self) -> None:
        out = decode(enc.SESSION_INFO, enc.session_info_payload("[" * 100_000))
        self.assertIn("_error", out)

    def test_cut_and_extra_bytes(self) -> None:
        good = enc.session_info_payload("{}")
        for cut in range(len(good)):
            self.assertIn("_error", decode(enc.SESSION_INFO, good[:cut]))
        self.assertIn("unread", decode(enc.SESSION_INFO, good + b"\x00")["_error"])
        self.assertIn("UTF-8", decode(enc.SESSION_INFO, b"\x01\x01\xff")["_error"])

    def test_versions(self) -> None:
        out = decode(enc.SESSION_INFO, enc.session_info_payload("{}", version=2) + b"extra")
        self.assertEqual(out, {"version": 2, "info": {}})
        self.assertEqual(decode(enc.SESSION_INFO, enc.session_info_payload("{}", version=0)),
                         {"version": 0, "_error": "version: 0 is not a valid version"})


class CutTest(unittest.TestCase):
    def test_every_cut_of_every_record(self) -> None:
        for type_id, (payload, _) in S.CASES.items():
            if type_id == enc.SESSION_INFO:
                continue
            with self.subTest(type=type_name(type_id)):
                for cut in range(len(payload)):
                    out = decode(type_id, payload[:cut])
                    self.assertIn("_error", out, cut)
                full = decode(type_id, payload)
                self.assertNotIn("_error", full)

    def test_player_state_block_cut_keeps_the_fields_before_it(self) -> None:
        for type_id, payload in ((enc.PLAYER_PRE, S.CASES[enc.PLAYER_PRE][0]),
                                 (enc.PLAYER_POST, S.CASES[enc.PLAYER_POST][0])):
            expected = decode(type_id, payload)
            names = list(expected)
            # Offsets where each field ends are not needed: the fields of a cut payload are a
            # prefix of the full result, and the next field is the one named in the error.
            seen = -1
            for cut in range(len(payload)):
                out = decode(type_id, payload[:cut])
                error = out.pop("_error")
                got = list(out)
                self.assertEqual(got, names[:len(got)])
                self.assertEqual({k: expected[k] for k in got}, out)
                self.assertTrue(error.startswith(f"{names[len(got)] if len(got) < len(names) else ''}:")
                                or len(got) == 0, (cut, error))
                self.assertGreaterEqual(len(got), seen)  # a longer prefix never reads fewer fields
                seen = len(got)
            self.assertEqual(seen, len(names) - 1)

    def test_error_names_the_field(self) -> None:
        out = decode(enc.PLAYER_PRE, enc.u8(1) + S.block()[:3])
        self.assertEqual(list(out), ["version", "entityId", "_error"])
        self.assertTrue(out["_error"].startswith("posX:"))
        self.assertEqual(decode(enc.PLAYER_PRE, b""), {"_error": decode(enc.PLAYER_PRE, b"")["_error"]})

    def test_cut_inside_a_group(self) -> None:
        with_ench = S.post(enchantments=[(19, 2)], potion_effects=[(1, 1, 1200)])
        without = S.post(enchantments=[], potion_effects=[(1, 1, 1200)])
        count_at = next(i for i, (x, y) in enumerate(zip(with_ench, without)) if x != y)
        self.assertEqual(with_ench[count_at], 1)
        # After the count and the id, before the level: the half-read list is not emitted.
        out = decode(enc.PLAYER_POST, with_ench[:count_at + 2])
        self.assertTrue(out["_error"].startswith("enchantments:"))
        self.assertNotIn("enchantments", out)
        self.assertIn("heldItemDamage", out)

    def test_trailing_bytes(self) -> None:
        for type_id, (payload, _) in S.CASES.items():
            with self.subTest(type=type_name(type_id)):
                out = decode(type_id, payload + b"\x00")
                self.assertIn("unread byte(s)", out["_error"])


class VersionTest(unittest.TestCase):
    def test_higher_version_ignores_the_tail(self) -> None:
        for type_id, (payload, expected) in S.CASES.items():
            for version in (2, 255):
                for tail in (b"", b"\x01", bytes(range(200))):
                    with self.subTest(type=type_name(type_id), version=version, tail=len(tail)):
                        out = decode(type_id, bytes([version]) + payload[1:] + tail)
                        self.assertEqual(out, {"version": version, **expected})

    def test_higher_version_cut_is_still_an_error(self) -> None:
        payload = bytes([2]) + S.CASES[enc.PLAYER_POST][0][1:]
        out = decode(enc.PLAYER_POST, payload[:-3])
        self.assertEqual(out["version"], 2)
        self.assertIn("_error", out)

    def test_version_zero(self) -> None:
        for type_id, (payload, _) in S.CASES.items():
            with self.subTest(type=type_name(type_id)):
                self.assertEqual(decode(type_id, b"\x00" + payload[1:]),
                                 {"version": 0, "_error": "version: 0 is not a valid version"})

    def test_empty_payload(self) -> None:
        for type_id in S.CASES:
            with self.subTest(type=type_name(type_id)):
                out = decode(type_id, b"")
                self.assertEqual(list(out), ["_error"])
                self.assertTrue(out["_error"].startswith("version:"))


class AutoInputTest(unittest.TestCase):
    """AUTO_INPUT (FORMAT.md section 7): four events and what follows runId."""

    def test_every_event_round_trips(self) -> None:
        for payload, expected in S.AUTO_CASES:
            with self.subTest(event=expected["event"], run=expected["runId"]):
                self.assertEqual(decode(enc.AUTO_INPUT, payload), {"version": 1, **expected})

    def test_field_order(self) -> None:
        out = decode(enc.AUTO_INPUT, S.AUTO_CASES[0][0])
        self.assertEqual(list(out), ["version", "event", "runId", "count", "cadenceTicks", "startTicks",
                                     "aimMode", "aimOffsetDeg", "sprintMode", "resetLeadTicks", "targetId"])

    def test_enumerations_and_unknown_values(self) -> None:
        def key(binding: int, action: int) -> dict:
            return decode(enc.AUTO_INPUT, enc.auto_key_payload(1, binding, action, 1))
        self.assertEqual([key(7, a)["action"] for a in (0, 1, 2, 3, 4)],
                         ["released", "pressed", "click", "returned", 4])
        self.assertEqual([key(b, 1)["binding"] for b in (1, 7, 8, 99)], ["forward", "sprint", "attack", 99])

        def start(aim: int, sprint: int) -> dict:
            return decode(enc.AUTO_INPUT, enc.auto_run_start_payload(1, 1, 1, 0, aim, 0.0, sprint, 0, -1))
        self.assertEqual([(start(a, s)["aimMode"], start(a, s)["sprintMode"])
                          for a, s in ((0, 0), (1, 1), (2, 2), (3, 3))],
                         [("keep", "off"), ("lock", "hold"), ("offset", "reset"), (3, 3)])

    def test_unknown_event_gives_the_raw_bytes(self) -> None:
        out = decode(enc.AUTO_INPUT, enc.auto_input_payload(9, 300, b"\x01\xff\x00"))
        self.assertEqual(out, {"version": 1, "event": 9, "runId": 300, "rest": b"\x01\xff\x00"})
        out = decode(enc.AUTO_INPUT, enc.auto_input_payload(200, 1))
        self.assertEqual(out["rest"], b"")

    def test_later_version_skips_unknown_trailing_fields(self) -> None:
        for payload, expected in S.AUTO_CASES:
            out = decode(enc.AUTO_INPUT, bytes([2]) + payload[1:] + b"\x07\x08extra")
            self.assertEqual(out, {"version": 2, **expected})

    def test_version_zero_and_empty(self) -> None:
        self.assertEqual(decode(enc.AUTO_INPUT, b"\x00\x00\x01"),
                         {"version": 0, "_error": "version: 0 is not a valid version"})
        self.assertTrue(decode(enc.AUTO_INPUT, b"")["_error"].startswith("version:"))
        self.assertTrue(decode(enc.AUTO_INPUT, b"\x01")["_error"].startswith("event:"))
        self.assertTrue(decode(enc.AUTO_INPUT, b"\x01\x01")["_error"].startswith("runId:"))

    def test_every_cut_and_trailing_byte(self) -> None:
        for payload, expected in S.AUTO_CASES:
            for cut in range(len(payload) - 1 if expected["event"] == "RUN_END" else len(payload)):
                if cut >= 3:
                    self.assertIn("_error", decode(enc.AUTO_INPUT, payload[:cut]), (expected["event"], cut))
            self.assertIn("unread", decode(enc.AUTO_INPUT, payload + b"\x00")["_error"])

    def test_cut_run_end_reason(self) -> None:
        payload = enc.auto_run_end_payload(5, 3, "completed")
        out = decode(enc.AUTO_INPUT, payload[:-3])
        self.assertEqual((out["clicksDone"], "reason" in out), (3, False))
        self.assertTrue(out["_error"].startswith("reason:"))

    def test_negative_target_and_big_run_id(self) -> None:
        out = decode(enc.AUTO_INPUT, enc.auto_aim_payload(2**40, -1, 0.0, -0.0, 1.0, 2.0))
        self.assertEqual((out["runId"], out["targetId"]), (2**40, -1))


class JsonTest(unittest.TestCase):
    def test_decoded_fields_are_json_serialisable(self) -> None:
        for type_id, (payload, _) in S.CASES.items():
            json.dumps(decode(type_id, payload), allow_nan=True)


if __name__ == "__main__":
    unittest.main()
