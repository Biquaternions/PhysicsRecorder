"""prcdump on the tick, player, input and combat records: NDJSON, table and summary."""

from __future__ import annotations

import json
import unittest

from . import prc_encoder as enc
from . import record_samples as S
from .prc_encoder import F
from .test_prcdump import CliTest


def rec(type_id: int, seq: int, payload: bytes, tick: int = 1, frame: int = 1) -> F:
    return F(type_id, seq, seq * 1000, tick, frame, payload)


def tick_start(seq: int, tick: int) -> F:
    return rec(enc.TICK_START, seq, enc.tick_payload(0b11000, 1, 0.5, 1.0), tick)


def render(seq: int, tick: int) -> F:
    return rec(enc.FRAME, seq, enc.frame_payload(0.5, 1, 60), tick)


# Ticks of 2, 1, 3 frames, then the last tick (not complete, so not counted); two frames before the first tick do not count.
FRAMES = [
    render(1, 0), render(2, 0),
    tick_start(3, 1), render(4, 1), render(5, 1),
    tick_start(6, 2), render(7, 2),
    tick_start(8, 3), render(9, 3), render(10, 3), render(11, 3),
    tick_start(12, 4),
    rec(enc.SESSION_INFO, 13, enc.session_info_payload(json.dumps(S.INFO)), 4),
    rec(enc.PLAYER_PRE, 14, S.CASES[enc.PLAYER_PRE][0], 4),
    rec(enc.PLAYER_POST, 15, S.CASES[enc.PLAYER_POST][0], 4),
    rec(enc.OTHER_PLAYER, 16, S.CASES[enc.OTHER_PLAYER][0], 4),
    rec(enc.KEY, 17, S.CASES[enc.KEY][0], 4),
    rec(enc.KEY, 18, S.CASES[enc.KEY][0], 4),
    rec(enc.MOUSE_BUTTON, 19, S.CASES[enc.MOUSE_BUTTON][0], 4),
    rec(enc.LOOK_DELTA, 20, S.CASES[enc.LOOK_DELTA][0], 4),
    rec(enc.CLICK, 21, S.CASES[enc.CLICK][0], 4),
    rec(enc.ATTACK, 22, S.CASES[enc.ATTACK][0], 4),
    rec(enc.ATTACK_RESULT, 23, S.CASES[enc.ATTACK_RESULT][0], 4),
    rec(enc.PLAYER_POST, 24, S.CASES[enc.PLAYER_POST][0][:40], 4),  # cut
    rec(enc.SELF_INFO, 25, S.CASES[enc.SELF_INFO][0], 4),
]


class RecordCliTest(CliTest):
    path: str

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.path = cls.write("records.prc", enc.build_file("{}", FRAMES, compressed=True))

    def test_ndjson_is_complete(self) -> None:
        objs = {o["seq"]: o for o in map(json.loads, self.dump(self.path))}
        post = objs[15]
        self.assertEqual({k: v for k, v in post.items() if k not in ("seq", "t", "tNs", "tick", "frame", "type")},
                         {"version": 1, **S.CASES[enc.PLAYER_POST][1]})
        self.assertEqual(objs[13]["info"], S.INFO)
        self.assertEqual(objs[22]["targetKind"], "livingOther")
        self.assertIn("_error", objs[24])
        self.assertIn("payloadHex", objs[24])

    def test_table_is_one_line_per_frame(self) -> None:
        lines = self.dump(self.path, "--format", "table")
        self.assertEqual(len(lines), len(FRAMES) + 1)
        by_seq = {int(line.split()[0]): line for line in lines[1:]}
        post = by_seq[15]
        self.assertIn("PLAYER_POST", post)
        for text in ("pos=(1.500, -64.250,", "yaw=-725.50", "flags=onGround,sprinting,dead,bit20",
                     "input=(1.00, -1.00)", "inputFlags=jump,sprintKey"):
            self.assertIn(text, post)
        self.assertNotIn("prevPosX", post)
        self.assertNotIn("enchantments", post)
        self.assertIn("pos=", by_seq[14])
        self.assertNotIn("input=", by_seq[14])
        self.assertIn("hitType=block", by_seq[21])
        self.assertIn("kind=livingOther", by_seq[22])
        self.assertIn("username=\"Steve\"", by_seq[13])
        # Records without a formatter show every field; a broken one does too.
        self.assertIn("elapsedTicks=1", by_seq[3])
        self.assertIn("binding=\"hotbar2\"", by_seq[17])
        self.assertIn("_error=", by_seq[24])
        self.assertIn("entityId=", by_seq[24])
        self.assertIn("gameType=\"notSet\"", by_seq[25])

    def test_table_with_raw_hex_keeps_the_summary(self) -> None:
        line = [l for l in self.dump(self.path, "--format", "table", "--raw-hex", "--types", "PLAYER_PRE")][1]
        self.assertIn("pos=(1.500, -64.250, 1e+300)", line)
        self.assertIn("payloadHex=", line)

    def test_summary(self) -> None:
        d = self.summary(self.path)
        self.assertEqual(d["ticks"], "4 (TICK_START)")
        self.assertEqual(d["rendered frames"], "8 (FRAME)")
        self.assertTrue(d["frames per tick"].startswith("min 1, median 2, max 3"), d["frames per tick"])
        self.assertEqual(d["input records"], "KEY 2, MOUSE_BUTTON 1, LOOK_DELTA 1, CLICK 1, ATTACK 1")

    def test_summary_lines_only_when_present(self) -> None:
        d = self.summary(self.write("plain.prc", enc.golden_plain()))
        for label in ("ticks", "rendered frames", "frames per tick", "input records"):
            self.assertNotIn(label, d)
        # One tick: no tick is complete, so no distribution.
        d = self.summary(self.write("one.prc", enc.build_file("{}", [tick_start(1, 1), render(2, 1)])))
        self.assertEqual((d["ticks"], d["rendered frames"]), ("1 (TICK_START)", "1 (FRAME)"))
        self.assertNotIn("frames per tick", d)

    def test_median_of_odd_count(self) -> None:
        frames = [tick_start(1, 1), render(2, 1), tick_start(3, 2), tick_start(4, 3), render(5, 3),
                  render(6, 3), render(7, 3), tick_start(8, 4)]
        d = self.summary(self.write("odd.prc", enc.build_file("{}", frames)))
        self.assertTrue(d["frames per tick"].startswith("min 0, median 1, max 3"), d["frames per tick"])


if __name__ == "__main__":
    unittest.main()
