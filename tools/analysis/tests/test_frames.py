"""analysis.frames on files built with tests/prc_encoder.py, plus a smoke test on dev recordings.

Skipped when pandas is missing (use tools/.venv/bin/python).
"""

from __future__ import annotations

import glob
import os
import tempfile
import unittest

try:
    import pandas as pd
except ImportError:  # the default system python has none
    pd = None

from tests import prc_encoder as enc
from tests import wire_encoder as w
from tests.prc_encoder import F

if pd is not None:
    from analysis import frames

HEADER = '{"formatVersion":1}'
UUID_A = (1, 10)
UUID_B = (2, 20)


def block(eid=7, x=0.0, health=20.0, flags=0b1):
    return enc.player_state_block(eid, (x, 64.0, 0.0), (x - 1, 64.0, 0.0), (0.1, 0.0, 0.0),
                                  90.0, 5.0, 90.0, 89.0, 4.0, flags, 0.0, health, 0, 10, 0, 0,
                                  0.98, 0.0)


def post(x=0.0, flags=0b1):
    return enc.player_post_payload(
        block(x=x, flags=flags), 1.0, 0.0, 0b1, 0, 0, 0.02, 0.1, 0.1, 0.0, 20, 0.6, 63.0, 2, 0.6,
        0, 0, 0, 276, 0, [(19, 2)], [(1, 0, 100)], 0, (x, 64.0, 0.0), 90.0, 5.0, 0, 0)


def other(eid, x):
    return enc.other_player_payload(eid, (x, 64, 0), (x, 64, 0), 1.0, 2.0, 3.0, (x, 64, 0), 1.0, 2.0,
                                    0, (0, 0, 0), (0, 0, 0), 0b1, 0, 20.0, 0, 3.5)


def join_pkt(eid):
    return bytes([0x01]) + w.i32(eid) + bytes([0, 0, 2, 10]) + w.string("default") + w.boolean(False)


def list_add(uuid, name):
    return (bytes([0x38]) + w.varint(0) + w.varint(1) + w.uuid_bytes(*uuid) + w.string(name)
            + w.varint(0) + w.varint(0) + w.varint(0) + w.boolean(False))


def spawn(eid, uuid):
    return (bytes([0x0C]) + w.varint(eid) + w.uuid_bytes(*uuid) + w.i32(0) * 3 + w.b(0) * 2
            + w.short(0) + w.meta())


def velocity(eid):
    return bytes([0x12]) + w.varint(eid) + w.short(8000) + w.short(0) + w.short(0)


def destroy(*ids):
    return bytes([0x13]) + w.varint(len(ids)) + b"".join(w.varint(i) for i in ids)


def build() -> bytes:
    def f(seq, t, tick, type_id, payload):
        return F(type_id, seq, t, tick, tick * 2, payload)
    tick_p = enc.tick_payload(0b11, 1, 0.5, 1.0)
    frs = [
        f(1, 1_000, 0, enc.SELF_INFO, enc.self_info_payload(7, 1, 1, "Me", 0, 0, 2)),
        f(2, 2_000, 0, enc.NET_RX, enc.net_rx_payload(join_pkt(7))),
        f(3, 3_000, 0, enc.NET_RX, enc.net_rx_payload(list_add(UUID_A, "Alice"))),
        f(4, 4_000, 0, enc.NET_RX, enc.net_rx_payload(spawn(9, UUID_A))),
        f(5, 50_000_000, 1, enc.TICK_START, tick_p),
        f(6, 50_000_100, 1, enc.PLAYER_PRE, enc.player_pre_payload(
            7, (0, 64, 0), (-1, 64, 0), (0.1, 0, 0), 90.0, 5.0, 90.0, 89.0, 4.0, 0b1, 0.0, 20.0,
            0, 10, 0, 0, 0.98, 0.0)),
        f(7, 50_000_200, 1, enc.NET_RX, enc.net_rx_payload(velocity(9))),
        f(8, 50_000_300, 1, enc.NET_TX, enc.net_tx_payload(bytes([0x02]) + w.varint(9) + w.varint(1))),
        f(9, 50_000_400, 1, enc.OTHER_PLAYER, other(9, 5.0)),
        f(10, 50_000_500, 1, enc.PLAYER_POST, post()),
        f(11, 50_000_600, 1, enc.TICK_END, tick_p),
        f(12, 100_000_000, 2, enc.TICK_START, enc.tick_payload(0b1, 1, 0.5, 1.0)),
        f(13, 100_000_100, 2, enc.NET_RX, enc.net_rx_payload(destroy(9))),
        f(14, 100_000_200, 2, enc.NET_RX, enc.net_rx_payload(velocity(9))),
        f(15, 100_000_300, 2, enc.OTHER_PLAYER, other(9, 6.0)),
        f(16, 100_000_400, 2, enc.TICK_END, enc.tick_payload(0b1, 1, 0.5, 1.0)),
        f(17, 100_000_500, 2, enc.FRAME, enc.frame_payload(0.25, 1, 144)),
        f(18, 100_000_600, 2, enc.NET_RX, enc.net_rx_payload(b"\x7e\x01")),
    ]
    return enc.build_file(HEADER, frs, compressed=True)


@unittest.skipIf(pd is None, "pandas is not installed")
class FramesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._dir = tempfile.TemporaryDirectory(prefix="frames-test-")
        cls.path = os.path.join(cls._dir.name, "a.prc")
        with open(cls.path, "wb") as fh:
            fh.write(build())

    @classmethod
    def tearDownClass(cls):
        cls._dir.cleanup()

    def test_ticks_rows_and_times(self):
        t = frames.ticks(self.path)
        self.assertEqual(list(t["tick"]), [1, 2])
        r = t[t.tick == 1].iloc[0]
        self.assertEqual(r.t_ns, 50_000_000)
        self.assertAlmostEqual(r.t_s, 0.05)
        self.assertEqual(r.end_t_ns, 50_000_600)
        self.assertEqual(r.start_elapsedTicks, 1)
        self.assertAlmostEqual(r.start_renderPartialTicks, 0.5)
        self.assertEqual(r.start_flags, "paused|screenOpen")
        self.assertTrue(r.start_flags_paused)

    def test_ticks_pre_post_columns_and_types(self):
        t = frames.ticks(self.path)
        r = t[t.tick == 1].iloc[0]
        self.assertEqual(r.pre_entityId, 7)
        self.assertEqual(r.pre_posY, 64.0)
        self.assertAlmostEqual(r.pre_motionX, 0.1)
        self.assertTrue(r.pre_flags_onGround)
        self.assertEqual(r.post_heldItemId, 276)
        self.assertEqual(r.post_enchantments, [{"id": 19, "level": 2}])
        self.assertTrue(pd.api.types.is_integer_dtype(t["pre_entityId"]))
        self.assertEqual(str(t["pre_entityId"].dtype), "Int64")  # tick 2 has no PRE
        self.assertTrue(pd.isna(t[t.tick == 2].iloc[0].pre_entityId))
        self.assertFalse(any(c.endswith("version") for c in t.columns))

    def test_other_players_names(self):
        o = frames.other_players(self.path)
        self.assertEqual(list(o["entityId"]), [9, 9])
        self.assertEqual(list(o["name"]), ["Alice", "Alice"])
        self.assertEqual(list(o["posX"]), [5.0, 6.0])
        self.assertEqual(list(o["seq"]), [9, 15])
        self.assertTrue(o["flags_onGround"].all())

    def test_packets_all_and_filter(self):
        p = frames.packets(self.path)
        self.assertEqual(list(p["seq"]), [2, 3, 4, 7, 8, 13, 14, 18])
        self.assertEqual(list(p["dir"]), list("SSSSCSSS"))
        self.assertEqual(list(p["record"][:1]), ["NET_RX"])
        only = frames.packets(self.path, ids=["S12"])
        self.assertEqual(list(only["seq"]), [7, 14])
        self.assertEqual(list(frames.packets(self.path, ids=[0x02])["seq"]), [8])
        self.assertEqual(list(frames.packets(self.path, ids=[("C", 0x02)])["seq"]), [8])
        self.assertEqual(list(frames.packets(self.path, ids="S12 EntityVelocity")["seq"]), [7, 14])
        self.assertEqual(len(frames.packets(self.path, ids=[0x7F])), 0)

    def test_packets_decoded_fields_and_entity_names(self):
        p = frames.packets(self.path, ids=["S12"])
        self.assertEqual(list(p["d_entityId"]), [9, 9])
        self.assertEqual(list(p["d_entityId_name"]), ["Alice", None])  # destroyed by seq 14
        self.assertEqual(p.iloc[0].packet, "S12 EntityVelocity")
        self.assertEqual(p.iloc[0].packetId, 0x12)
        self.assertEqual(p.iloc[0]["size"], len(velocity(9)))
        tx = frames.packets(self.path, ids=["C02"])
        self.assertEqual(tx.iloc[0].d_entityId_name, "Alice")
        self.assertEqual(tx.iloc[0].thread, "client")

    def test_destroy_names_resolve_before_removal(self):
        d = frames.packets(self.path, ids=[0x13])
        self.assertEqual(d.iloc[0].d_entityIds, [9])
        self.assertEqual(d.iloc[0].d_entityIds_name, ["Alice"])

    def test_packets_without_decode_and_raw(self):
        p = frames.packets(self.path, ids=["S12"], decode=False, raw=True)
        self.assertNotIn("d_entityId", p.columns)
        self.assertEqual(p.iloc[0].data, velocity(9))

    def test_packets_decode_error_is_kept(self):
        p = frames.packets(self.path, ids=[0x7E])
        self.assertIn("no codec", p.iloc[0].error)

    def test_records_generic_and_frames(self):
        r = frames.records(self.path, "SELF_INFO")
        self.assertEqual((r.iloc[0]["name"], r.iloc[0].entityId), ("Me", 7))
        self.assertEqual(list(frames.records(self.path, 0x21)["seq"]), [5, 12])
        f = frames.frames(self.path)
        self.assertEqual(f.iloc[0].fps, 144)
        self.assertEqual(f.iloc[0].t_ns, 100_000_500)
        with self.assertRaises(ValueError):
            frames.records(self.path, "NOPE")

    def test_empty_result_has_head_columns(self):
        r = frames.records(self.path, "CLICK")
        self.assertEqual(len(r), 0)
        self.assertEqual(list(r.columns), ["seq", "t_ns", "t_s", "tick", "frame"])

    def test_header(self):
        self.assertEqual(frames.header(self.path), {"formatVersion": 1})


@unittest.skipIf(pd is None, "pandas is not installed")
class DevRecordingsSmoke(unittest.TestCase):
    def test_every_dev_recording(self):
        root = os.path.join(os.path.dirname(__file__), "..", "..", "..", "run", "physicsrecorder",
                            "recordings")
        paths = sorted(glob.glob(os.path.join(root, "*.prc")))
        if not paths:
            self.skipTest("no dev recordings")
        for path in paths:
            with self.subTest(os.path.basename(path)):
                t = frames.ticks(path)
                self.assertIn("tick", t.columns)
                self.assertTrue(t["tick"].is_monotonic_increasing)
                p = frames.packets(path)
                if len(p):
                    self.assertTrue(p["t_ns"].is_monotonic_increasing)
                frames.other_players(path)
                frames.frames(path)
