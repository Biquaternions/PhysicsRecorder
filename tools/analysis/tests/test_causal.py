"""analysis.causal and `prcdump.py --causal` on files built with tests/prc_encoder.py, plus a run
over the dev recordings in run/physicsrecorder/recordings/ (skipped if absent)."""

from __future__ import annotations

import contextlib
import glob
import io
import json
import os
import tempfile
import unittest
from typing import Any

import prcdump
from analysis import causal
from tests import prc_encoder as enc
from tests import wire_encoder as w
from tests.prc_encoder import F

HEADER = '{"recordingId":"causal-test","recordSchema":1}'
SELF, BOB, NEW_SELF = 10, 20, 11
BOB_UUID = (5, 6)
RECORDINGS = os.path.join(os.path.dirname(__file__), "..", "..", "..", "run", "physicsrecorder",
                          "recordings")

# Bits of the record flag sets (FORMAT.md sections 9 and 10).
SPRINTING_STATE = 1 << 3  # player state block
ATK_SPRINTING, ATK_ON_GROUND, ATK_SERVER_SPRINT = 1 << 0, 1 << 1, 1 << 7
CLICK_ACTED_ON = 1 << 0
HIT_MISS, HIT_ENTITY = 1, 3


# Packet frames (id, then body), written from the protocol, not from tools/prc.

def p_join(eid: int) -> bytes:
    return bytes([0x01]) + w.i32(eid) + bytes([0, 0, 2, 10]) + w.string("flat") + w.boolean(False)


def p_list_add(uuid: tuple[int, int], name: str) -> bytes:
    return (bytes([0x38]) + w.varint(0) + w.varint(1) + w.uuid_bytes(*uuid) + w.string(name)
            + w.varint(0) + w.varint(0) + w.varint(0) + w.boolean(False))


def p_spawn(eid: int, uuid: tuple[int, int], raw: tuple[int, int, int]) -> bytes:
    return (bytes([0x0C]) + w.varint(eid) + w.uuid_bytes(*uuid) + b"".join(w.i32(v) for v in raw)
            + w.b(0) * 2 + w.short(0) + w.meta())


def p_status(eid: int, status: int) -> bytes:
    return bytes([0x1A]) + w.i32(eid) + w.b(status)


def p_animation(eid: int, anim: int) -> bytes:
    return bytes([0x0B]) + w.varint(eid) + w.ub(anim)


def p_sound(name: str, pos: tuple[float, float, float]) -> bytes:
    return (bytes([0x29]) + w.string(name) + b"".join(w.i32(int(v * 8)) for v in pos)
            + w.f32(1.0) + w.ub(63))


def p_rel_move(eid: int, d: tuple[int, int, int]) -> bytes:
    return bytes([0x15]) + w.varint(eid) + b"".join(w.b(v) for v in d) + w.boolean(False)


def p_velocity(eid: int, v: tuple[int, int, int]) -> bytes:
    return bytes([0x12]) + w.varint(eid) + b"".join(w.short(x) for x in v)


def p_flags_meta(eid: int, flags: int) -> bytes:
    return bytes([0x1C]) + w.varint(eid) + w.meta(w.meta_entry(0, 0, w.b(flags)))


def p_health_meta(eid: int, health: float) -> bytes:
    return bytes([0x1C]) + w.varint(eid) + w.meta(w.meta_entry(3, 6, w.f32(health)))


def p_properties(eid: int, speed: float) -> bytes:
    return (bytes([0x20]) + w.varint(eid) + w.i32(1) + w.string("generic.movementSpeed")
            + w.f64(speed) + w.varint(0))


def p_poslook(pos: tuple[float, float, float]) -> bytes:
    return bytes([0x08]) + b"".join(w.f64(v) for v in pos) + w.f32(0) + w.f32(0) + w.ub(0)


def c_swing() -> bytes:
    return bytes([0x0A])


def c_attack(eid: int) -> bytes:
    return bytes([0x02]) + w.varint(eid) + w.varint(1)


def c_position(pos: tuple[float, float, float]) -> bytes:
    return bytes([0x04]) + b"".join(w.f64(v) for v in pos) + w.boolean(True)


def c_slot(slot: int) -> bytes:
    return bytes([0x09]) + w.short(slot)


class Builder:
    """Frames in stream order; time advances 0.1 ms per record and to 50 ms per tick."""

    def __init__(self) -> None:
        self.frames: list[F] = []
        self.seq = 0
        self.t = 0
        self.tick = 0
        self.frame = 0
        self.pos = (0.5, 4.0, 0.5)

    def add(self, type_id: int, payload: bytes, dt_us: int = 100) -> int:
        self.seq += 1
        self.t += dt_us * 1000
        self.frames.append(F(type_id, self.seq, self.t, self.tick, self.frame, payload))
        return self.seq

    def rx(self, data: bytes, apply: bool = True, dt_us: int = 100) -> int:
        seq = self.add(enc.NET_RX, enc.net_rx_payload(data), dt_us)
        if apply:
            self.apply(seq)
        return seq

    def apply(self, rx_seq: int) -> None:
        self.add(enc.PKT_APPLY_BEGIN, enc.apply_payload(rx_seq))
        self.add(enc.PKT_APPLY_END, enc.apply_payload(rx_seq))

    def tx(self, data: bytes) -> int:
        return self.add(enc.NET_TX, enc.net_tx_payload(data))

    def start_tick(self) -> int:
        self.tick += 1
        self.frame += 1
        self.t = max(self.t, self.tick * 50_000_000)
        return self.add(enc.TICK_START, enc.tick_payload(0b111100, 1, 0.5, 1.0), 0)

    def block(self, motion, sprint=False) -> bytes:
        return enc.player_state_block(SELF, self.pos, self.pos, motion, 0.0, 0.0, 0.0, 0.0, 0.0,
                                      0b1 | (SPRINTING_STATE if sprint else 0), 0.0, 20.0, 0, 0,
                                      0, 0, 0.0, 0.0)

    def pre(self, motion, sprint=False) -> int:
        return self.add(enc.PLAYER_PRE, b"\x01" + self.block(motion, sprint))

    def post(self, motion, sprint=False) -> int:
        return self.add(enc.PLAYER_POST, enc.player_post_payload(
            self.block(motion, sprint), 1.0, 0.0, 0b100 if sprint else 0, 0, 0, 0.02, 0.1, 0.1,
            0.0, 20, 0.6, self.pos[1], 2, 0.6, 0, 0, 0, 276, 0, [], [], 0, self.pos, 0.0, 0.0,
            0, -1))

    def player_tick(self, motion=(0.0, -0.0784, 0.0), sprint=False, move=None) -> None:
        self.pre(motion, sprint)
        self.post(motion, sprint)
        if move is not None:
            self.pos = move
            self.tx(c_position(move))

    def click(self, hit_type: int, entity: int, acted_on: bool = True) -> int:
        return self.add(enc.CLICK, enc.click_payload(
            0, CLICK_ACTED_ON if acted_on else 0, 0, 0, hit_type, entity, (0, 0, 0), 255,
            (3.1, 5.62, 0.5), (0.5, 5.62, 0.5), -90.0, -90.0, 0.0, 4.5))

    def attack(self, target: int, flags: int, motion) -> int:
        return self.add(enc.ATTACK, enc.attack_payload(
            target, 1, flags, motion, 0.0, -90.0, 0.0, 276, 0, 0, 0, 1.0, 0.0, (3.5, 4.0, 0.5),
            (3.5, 4.0, 0.5), (3.5, 4.0, 0.5), 0, 0, 0, 20.0, (3.1, 5.62, 0.5), 2.6))

    def result(self, target: int, motion, sprint: bool) -> int:
        return self.add(enc.ATTACK_RESULT, enc.attack_result_payload(target, motion, int(sprint)))

    def other_player(self, eid: int, distance: float) -> int:
        return self.add(enc.OTHER_PLAYER, enc.other_player_payload(
            eid, (3.5, 4.0, 0.5), (3.5, 4.0, 0.5), 0.0, 0.0, 0.0, (3.5, 4.0, 0.5), 0.0, 0.0, 0,
            (112, 128, 16), (0.0, 0.0, 0.0), 1, 0, 20.0, -1, distance))

    def idle(self, ticks: int) -> None:
        for _ in range(ticks):
            self.start_tick()
            self.player_tick()

    def build(self) -> bytes:
        return enc.build_file(HEADER, self.frames, compressed=True)


SPRINT_MOTION = (0.1395998944407139, -0.0784000015258789, 0.05)
SLOWED = (SPRINT_MOTION[0] * 0.6, SPRINT_MOTION[1], SPRINT_MOTION[2] * 0.6)


def scenario() -> tuple[bytes, dict[str, Any]]:
    """Every chain kind once, in this order: sprint hit (verified order, hurt, knockback, sprint
    echo), ignored click, miss, no-damage hit, automated hit with C09 and C02 before C0A, own
    S12 with attacker and S08, rejoin under a new id and an S12 for the old id (not own)."""
    b = Builder()
    marks: dict[str, Any] = {}
    b.rx(p_join(SELF))
    b.rx(p_list_add(BOB_UUID, "Bob"))
    b.rx(p_spawn(BOB, BOB_UUID, (112, 128, 16)))
    b.idle(2)
    b.other_player(BOB, 3.0)

    # 1. Sprint hit, verified order.
    b.start_tick()
    marks["click1"] = b.click(HIT_ENTITY, BOB)
    marks["c0a1"] = b.tx(c_swing())
    marks["attack1"] = b.attack(BOB, ATK_SPRINTING | ATK_ON_GROUND | ATK_SERVER_SPRINT, SPRINT_MOTION)
    marks["c02_1"] = b.tx(c_attack(BOB))
    b.result(BOB, SLOWED, False)
    b.player_tick(SLOWED, sprint=True, move=(0.6, 4.0, 0.55))
    b.start_tick()
    b.player_tick()
    marks["hurt1"] = b.rx(p_status(BOB, 2), dt_us=20_000)
    b.rx(p_sound("game.player.hurt", (3.5, 4.0, 0.5)))
    b.rx(p_health_meta(BOB, 18.0))
    marks["echo1"] = b.rx(p_flags_meta(SELF, 0))
    b.rx(p_properties(SELF, 0.1))
    b.start_tick()
    b.player_tick()
    b.rx(p_rel_move(BOB, (10, 8, 0)))
    b.start_tick()
    b.player_tick()
    b.rx(p_rel_move(BOB, (6, 4, -1)))
    b.idle(30)

    # 2. A click that is not acted on (miss cooldown), then a miss.
    b.start_tick()
    b.click(HIT_MISS, -1, acted_on=False)
    b.player_tick()
    b.start_tick()
    marks["miss"] = b.click(HIT_MISS, -1)
    b.tx(c_swing())
    b.player_tick()
    b.idle(30)

    # 3. No damage: nothing comes back.
    b.start_tick()
    marks["click3"] = b.click(HIT_ENTITY, BOB)
    b.tx(c_swing())
    b.attack(BOB, ATK_ON_GROUND, (0.0, -0.0784, 0.0))
    b.tx(c_attack(BOB))
    b.result(BOB, (0.0, -0.0784, 0.0), False)
    b.player_tick()
    b.idle(30)

    # 4. Automated click, C09 between ATTACK and C02, and C02 sent before C0A (a deviation).
    b.start_tick()
    b.add(enc.AUTO_INPUT, enc.auto_key_payload(3, 8, 2, 7))
    marks["click4"] = b.click(HIT_ENTITY, BOB)
    b.attack(BOB, ATK_ON_GROUND, (0.0, -0.0784, 0.0))
    b.tx(c_slot(2))
    b.tx(c_attack(BOB))
    b.tx(c_swing())
    b.result(BOB, (0.0, -0.0784, 0.0), False)
    b.player_tick()
    b.start_tick()
    b.rx(p_status(BOB, 2), dt_us=10_000)
    b.player_tick()
    b.idle(30)

    # 5. Own S12: Bob swings, self hurt, S12; next tick integrates it; S08 three ticks later.
    b.start_tick()
    b.player_tick(move=(0.5, 4.0, 0.5))
    b.other_player(BOB, 2.5)
    b.rx(p_animation(BOB, 0), dt_us=10_000)
    b.rx(p_status(SELF, 2))
    marks["s12"] = b.rx(p_velocity(SELF, (-3200, 2886, 0)))
    b.start_tick()
    b.player_tick((-0.4, 0.36075, 0.0), move=(0.1, 4.36, 0.5))
    b.start_tick()
    b.player_tick((-0.2, 0.27, 0.0), move=(-0.1, 4.6, 0.5))
    b.start_tick()
    b.player_tick((-0.18, 0.19, 0.0), move=(-0.3, 4.8, 0.5))
    b.rx(p_poslook((0.0, 4.5, 0.5)), dt_us=5_000)
    b.idle(12)

    # 6. Rejoin (server switch) with a new id: an S12 for the old id is not own any more.
    b.rx(p_join(NEW_SELF))
    b.idle(1)
    b.rx(p_velocity(SELF, (100, 0, 0)))
    marks["s12_new"] = b.rx(p_velocity(NEW_SELF, (800, 0, 0)))
    b.idle(3)
    return b.build(), marks


class CausalLibraryTest(unittest.TestCase):
    path: str
    marks: dict[str, Any]

    @classmethod
    def setUpClass(cls) -> None:
        cls._dir = tempfile.TemporaryDirectory()
        data, cls.marks = scenario()
        cls.path = os.path.join(cls._dir.name, "scenario.prc")
        with open(cls.path, "wb") as fh:
            fh.write(data)
        cls.result = causal.analyze(cls.path)
        cls.attacks = cls.result["attacks"]
        cls.hits = cls.result["hits"]

    @classmethod
    def tearDownClass(cls) -> None:
        cls._dir.cleanup()

    def test_chain_kinds(self) -> None:
        self.assertEqual([(c["kind"], c["status"]) for c in self.attacks],
                         [("attack", "complete"), ("miss", "miss"), ("attack", "no_damage"),
                          ("attack", "complete")])
        self.assertEqual([c["index"] for c in self.attacks], [1, 2, 3, 4])
        self.assertEqual(len(self.hits), 2)

    def test_verified_order(self) -> None:
        c = self.attacks[0]
        self.assertEqual(c["seq"], self.marks["click1"])
        self.assertTrue(c["order"]["verified"], c["order"])
        self.assertEqual([link["link"] for link in c["links"]],
                         ["CLICK", "C0A", "ATTACK", "C02", "ATTACK_RESULT", "PLAYER_PRE"])
        self.assertEqual(c["missing"], [])
        self.assertEqual(c["deviations"], [])
        self.assertEqual(c["target"]["name"], "Bob")
        self.assertIsNone(c["auto"])

    def test_motion_and_slowdown(self) -> None:
        m = self.attacks[0]["motion"]
        self.assertTrue(m["slowdownExpected"])
        self.assertTrue(m["slowdownObserved"])
        self.assertTrue(m["sprintBefore"])
        self.assertFalse(m["sprintAfter"])
        self.assertTrue(m["sprintPlayerPost"])
        self.assertEqual(m["after"], list(SLOWED))

    def test_hurt_and_rtt(self) -> None:
        h = self.attacks[0]["hurt"]
        self.assertEqual(h["S1A"]["seq"], self.marks["hurt1"])
        self.assertEqual(h["first"], self.marks["hurt1"])
        self.assertEqual(h["S29"]["sound"], "game.player.hurt")
        self.assertIsNone(h["S0B"])
        self.assertEqual(h["S1C_health"]["health"], 18.0)
        self.assertEqual(h["rttTicks"], 1)
        self.assertGreater(h["rttMs"], 20.0)

    def test_knockback(self) -> None:
        k = self.attacks[0]["knockback"]
        self.assertEqual(k["from"], "hurt")
        self.assertEqual(k["sum32"], [16, 12, -1])
        self.assertEqual(k["perTick"], [{"tickOffset": 1, "delta32": [10, 8, 0]},
                                        {"tickOffset": 2, "delta32": [6, 4, -1]}])

    def test_sprint_echo(self) -> None:
        e = self.attacks[0]["sprintEcho"]
        self.assertTrue(e["expected"])
        self.assertEqual(e["S1C"]["seq"], self.marks["echo1"])
        self.assertFalse(e["S1C"]["sprint"])
        self.assertEqual(e["S1C"]["sinceHurtTicks"], 0)
        self.assertIsNotNone(e["S20"])

    def test_miss(self) -> None:
        c = self.attacks[1]
        self.assertEqual(c["seq"], self.marks["miss"])
        self.assertEqual([link["link"] for link in c["links"]], ["CLICK", "C0A"])

    def test_no_damage(self) -> None:
        c = self.attacks[2]
        self.assertEqual(c["seq"], self.marks["click3"])
        self.assertIsNone(c["hurt"]["first"])
        self.assertIn("hurt", c["missing"])
        self.assertFalse(c["sprintEcho"]["expected"])
        self.assertTrue(c["order"]["verified"])

    def test_deviation_and_auto(self) -> None:
        c = self.attacks[3]
        self.assertEqual(c["auto"]["runId"], 3)
        self.assertEqual(c["auto"]["clickIndex"], 7)
        self.assertFalse(c["order"]["verified"])
        self.assertIn("C02 before C0A", c["order"]["deviations"])
        self.assertIn("C09", c["order"]["observed"])
        self.assertEqual(c["status"], "complete")

    def test_s12_chain(self) -> None:
        c = self.hits[0]
        self.assertEqual(c["seq"], self.marks["s12"])
        self.assertEqual(c["velocityRaw"], [-3200, 2886, 0])
        self.assertTrue(c["integration"]["preEqual"])
        self.assertEqual([link["link"] for link in c["links"]],
                         ["NET_RX S12", "PKT_APPLY_BEGIN", "PKT_APPLY_END", "PLAYER_PRE"])
        self.assertEqual(c["attacker"]["entity"]["name"], "Bob")
        self.assertEqual(c["attacker"]["distance"], 2.5)
        self.assertEqual([p["pos"] for p in c["positions"][:3]],
                         [[0.1, 4.36, 0.5], [-0.1, 4.6, 0.5], [-0.3, 4.8, 0.5]])
        self.assertEqual([p["tickOffset"] for p in c["positions"][:3]], [0, 1, 2])
        self.assertEqual(len(c["correction"]), 1)
        s08 = c["correction"][0]
        self.assertEqual(s08["dtTicks"], 3)
        self.assertEqual(s08["deltaVsReported"], [0.3, 4.5 - 4.8, 0.0])
        self.assertEqual(c["status"], "deviation")

    def test_rejoin_changes_own_id(self) -> None:
        c = self.hits[1]
        self.assertEqual(c["seq"], self.marks["s12_new"])
        self.assertEqual(c["velocityRaw"], [800, 0, 0])

    def test_summary(self) -> None:
        s = self.result["summary"]
        self.assertEqual((s["attackChains"], s["missChains"], s["orderVerified"]), (3, 1, 2))
        self.assertEqual((s["sprintEchoExpected"], s["sprintEchoFound"]), (1, 1))
        self.assertEqual((s["s12Chains"], s["s12PreEqual"]), (2, 1))
        self.assertEqual(s["automated"], 1)
        self.assertEqual(s["rttMs"]["n"], 2)

    def test_table_renders(self) -> None:
        for c in self.attacks + self.hits:
            text = causal.format_table(c)
            self.assertTrue(text.startswith(("attack #", "hit #")))
        self.assertIn("summary:", causal.format_summary(self.result["summary"]))


class CausalCliTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._dir = tempfile.TemporaryDirectory()
        cls.path = os.path.join(cls._dir.name, "scenario.prc")
        with open(cls.path, "wb") as fh:
            fh.write(scenario()[0])

    @classmethod
    def tearDownClass(cls) -> None:
        cls._dir.cleanup()

    def run_cli(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = prcdump.main(list(argv))
            except SystemExit as e:
                code = e.code
        return code, out.getvalue(), err.getvalue()

    def test_ndjson_one_chain_per_line(self) -> None:
        code, out, err = self.run_cli(self.path, "--causal")
        self.assertEqual((code, err), (0, ""))
        chains = [json.loads(line) for line in out.splitlines()]
        self.assertEqual([c["chain"] for c in chains], ["attack"] * 4 + ["s12"] * 2)
        self.assertEqual([c["seq"] for c in chains], sorted(c["seq"] for c in chains))

    def test_select_one(self) -> None:
        code, out, _ = self.run_cli(self.path, "--causal", "--attack", "3")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["status"], "no_damage")
        code, out, _ = self.run_cli(self.path, "--causal", "--hit", "1", "--format", "table")
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("hit #1"))
        self.assertIn("attacker: 20 Bob (player)", out)
        code, out, err = self.run_cli(self.path, "--causal", "--hit", "9")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("no hit chain 9", err)

    def test_table(self) -> None:
        code, out, err = self.run_cli(self.path, "--causal", "--format", "table")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("order: verified", out)
        self.assertRegex(out, r"order: DEVIATES: .*C02 before C0A")
        self.assertIn("[auto run 3 click 7]", out)
        self.assertIn("summary:", out)

    def test_bad_combinations(self) -> None:
        for argv in (["--attack", "1"], ["--causal", "--format", "csv"],
                     ["--causal", "--types", "CLICK"], ["--causal", "--summary"],
                     ["--causal", "--attack", "1", "--hit", "1"]):
            code, out, _ = self.run_cli(self.path, *argv)
            self.assertEqual((code, out), (2, ""), argv)


@unittest.skipUnless(glob.glob(os.path.join(RECORDINGS, "*.prc")), "no dev recordings")
class DevRecordingsTest(unittest.TestCase):
    def test_all_recordings(self) -> None:
        files = sorted(glob.glob(os.path.join(RECORDINGS, "*.prc")))
        results = {}
        for path in files:
            with self.subTest(path=os.path.basename(path)):
                results[path] = causal.analyze(path)
                for c in results[path]["attacks"] + results[path]["hits"]:
                    causal.format_table(c)
                    json.dumps(c)
        # The largest recording with ATTACK records: every attack chain in the verified order.
        with_attacks = [p for p, r in results.items()
                        if any(c["kind"] == "attack" for c in r["attacks"])]
        if with_attacks:
            largest = max(with_attacks, key=os.path.getsize)
            chains = [c for c in results[largest]["attacks"] if c["kind"] == "attack"]
            for c in chains:
                self.assertTrue(c["order"]["verified"], (os.path.basename(largest), c["seq"],
                                                         c["order"]))
                # An attack the server ignored (e.g. the target's spawn protection right after it
                # joined) has no hurt; any other missing link is a failure.
                missing = [m for m in c["missing"]
                           if not (m == "hurt" and c["status"] == "no_damage")]
                self.assertEqual(missing, [], c["seq"])
        # The largest recording overall (C02 without ATTACK records in the early ones): C0A
        # always precedes C02.
        largest = max(files, key=os.path.getsize)
        for c in results[largest]["attacks"]:
            self.assertEqual(c["order"]["deviations"] if "order" in c else [], [], c["seq"])


if __name__ == "__main__":
    unittest.main()
