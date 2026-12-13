"""prcdump: decoded packets, --entity / --entity-name, --packets spellings, --no-payload, csv,
parquet, --schema and the summary lines of phase 6."""

from __future__ import annotations

import csv
import io
import json
import unittest
from typing import Any, Optional

from . import prc_encoder as enc
from . import wire_encoder as w
from .prc_encoder import F
from .test_prcdump import CliTest

UUID1 = (1, 1)
UUID2 = (2, 2)


def join(entity_id: int) -> bytes:
    return bytes([0x01]) + w.i32(entity_id) + bytes([0, 0, 2, 10]) + w.string("default") + w.boolean(False)


def list_add(uuid: tuple[int, int], name: str) -> bytes:
    return (bytes([0x38]) + w.varint(0) + w.varint(1) + w.uuid_bytes(*uuid) + w.string(name)
            + w.varint(0) + w.varint(0) + w.varint(0) + w.boolean(False))


def spawn(entity_id: int, uuid: tuple[int, int]) -> bytes:
    return (bytes([0x0C]) + w.varint(entity_id) + w.uuid_bytes(*uuid) + w.i32(0) * 3 + w.b(0) * 2
            + w.short(0) + w.meta())


def velocity(entity_id: int, vx: int = 8000) -> bytes:
    return bytes([0x12]) + w.varint(entity_id) + w.short(vx) + w.short(0) + w.short(0)


def status(entity_id: int, code: int) -> bytes:
    return bytes([0x1A]) + w.i32(entity_id) + w.b(code)


def destroy(*ids: int) -> bytes:
    return bytes([0x13]) + w.varint(len(ids)) + b"".join(w.varint(i) for i in ids)


def use_entity(entity_id: int) -> bytes:
    return bytes([0x02]) + w.varint(entity_id) + w.varint(1)


def f(seq: int, type_id: int, payload: bytes) -> F:
    return F(type_id, seq, seq * 1_000_000, seq // 2, seq, payload)


def rx(seq: int, data: bytes, **kw: int) -> F:
    return f(seq, enc.NET_RX, enc.net_rx_payload(data, **kw))


def tx(seq: int, data: bytes, **kw: int) -> F:
    return f(seq, enc.NET_TX, enc.net_tx_payload(data, **kw))


FRAMES = [
    f(1, enc.SELF_INFO, enc.self_info_payload(7, 9, 9, "Me", 0, 0, 2)),
    rx(2, join(7)),
    rx(3, list_add(UUID1, "Alice")),
    rx(4, spawn(100, UUID1)),
    rx(5, list_add(UUID2, "Bob")),
    rx(6, spawn(101, UUID2)),
    rx(7, velocity(7)),
    rx(8, velocity(100, 4000)),
    rx(9, velocity(101, -4000)),
    f(10, enc.PKT_APPLY_BEGIN, enc.apply_payload(8)),
    f(11, enc.PKT_APPLY_END, enc.apply_payload(8)),
    tx(12, use_entity(100)),
    f(13, enc.ATTACK, enc.attack_payload(
        100, 1, 0, (0.0, 0.0, 0.0), 0.0, 0.0, 0.0, -1, 0, 0, 0, 1.0, 0.0, (0, 0, 0), (0, 0, 0), (0, 0, 0),
        0, 0, 0, 20.0, (0, 0, 0), 0.0)),
    rx(14, status(101, 2)),
    f(15, enc.OTHER_PLAYER, enc.other_player_payload(
        101, (0, 0, 0), (0, 0, 0), 0.0, 0.0, 0.0, (0, 0, 0), 0.0, 0.0, 0, (0, 0, 0), (0, 0, 0), 0, 0,
        20.0, -1, 3.0)),
    f(16, enc.MARKER, enc.str_("m")),
    rx(17, destroy(100)),
    rx(18, velocity(100)),  # an id that is gone: no longer Alice
    rx(19, spawn(100, UUID2)),  # the id returns for Bob
    rx(20, velocity(100)),
    tx(21, bytes([0x04]) + w.f64(1) + w.f64(2) + w.f64(3) + b"\x01"),
    rx(22, bytes([0x40]) + w.string('{"text":"bye"}')),
    f(23, enc.AUTO_INPUT, enc.auto_run_start_payload(1, 5, 10, 20, 1, 0.0, 0, 0, 100)),
    f(24, enc.AUTO_INPUT, enc.auto_run_end_payload(1, 5, "completed")),
    f(25, enc.AUTO_INPUT, enc.auto_input_payload(9, 2, b"\x01\x02")),
    F(enc.END, 25, 26_000_000, 12, 26, enc.end_payload("stopped", 25, 0)),
]

HEADER = ('{"recordingId":"00000000-0000-4000-8000-000000000002","createdUnixMs":1,"modVersion":"t",'
          '"recordSchema":1,"startReason":"rotated","previousRecordingId":"00000000-0000-4000-8000-000000000001"}')


class DecodeCliTest(CliTest):
    path: str

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.path = cls.write("decode.prc", enc.build_file(HEADER, FRAMES, compressed=True))

    def objs(self, *argv: str) -> list[dict[str, Any]]:
        return [json.loads(line) for line in self.dump(self.path, *argv)]

    def seqs(self, *argv: str) -> list[int]:
        return [o["seq"] for o in self.objs(*argv)]


class PacketDataTest(DecodeCliTest):
    def test_decoded_data_replaces_the_hex(self) -> None:
        o = self.objs("--seq", "8")[0]
        self.assertEqual(o["data"], {"entityId": 100, "vx": 0.5, "vxRaw": 4000, "vy": 0.0, "vyRaw": 0,
                                     "vz": 0.0, "vzRaw": 0})
        self.assertNotIn("dataHex", o)
        self.assertNotIn("payloadHex", o)

    def test_raw_hex_adds_the_bytes(self) -> None:
        o = self.objs("--seq", "8", "--raw-hex")[0]
        self.assertEqual(o["dataHex"], velocity(100, 4000).hex())
        self.assertIn("data", o)

    def test_no_payload(self) -> None:
        for o in self.objs("--types", "NET_RX,NET_TX", "--no-payload"):
            self.assertNotIn("data", o)
            self.assertNotIn("dataHex", o)
            self.assertNotIn("payloadHex", o)
            self.assertIn("packet", o)
        o = self.objs("--seq", "16", "--no-payload")[0]  # other records are untouched
        self.assertEqual(o["text"], "m")

    def test_cut_withheld_unknown_and_broken_packets(self) -> None:
        frames = [rx(1, velocity(5), flags=enc.FLAG_CUT, original_length=99),
                  rx(2, b"\x02", flags=enc.FLAG_WITHHELD, original_length=40),
                  rx(3, b"\x7b\x00"), rx(4, velocity(5) + b"\x00")]
        path = self.write("odd.prc", enc.build_file("{}", frames))
        a, b, c, d = [json.loads(line) for line in self.dump(path)]
        self.assertEqual((a["data"]["truncated"], "_error" in a["data"], a["dataHex"]),
                         (True, False, velocity(5).hex()))
        self.assertEqual((b["data"], b["dataHex"]), ({"truncated": True, "withheld": True}, "02"))
        self.assertIn("no codec", c["data"]["_error"])
        self.assertIn("unread", d["data"]["_error"])
        self.assertIn("dataHex", d)

    def test_table_shows_the_decoded_packet(self) -> None:
        rows = self.dump(self.path, "--format", "table", "--seq", "12")
        self.assertIn('data={"entityId": 100, "action": "ATTACK", "actionId": 1}', rows[1])

    def test_auto_input_records(self) -> None:
        objs = self.objs("--types", "AUTO_INPUT")
        self.assertEqual([(o["event"], o["runId"]) for o in objs],
                         [("RUN_START", 1), ("RUN_END", 1), (9, 2)])
        self.assertEqual((objs[0]["aimMode"], objs[0]["targetId"]), ("lock", 100))
        self.assertEqual(objs[2]["restHex"], "0102")


class PacketSelectionTest(DecodeCliTest):
    def test_names_ids_and_categories(self) -> None:
        self.assertEqual(self.seqs("--packets", "S12"), [7, 8, 9, 18, 20])
        self.assertEqual(self.seqs("--packets", "EntityVelocity"), [7, 8, 9, 18, 20])
        self.assertEqual(self.seqs("--packets", "entityvelocity,useentity"), [7, 8, 9, 12, 18, 20])
        self.assertEqual(self.seqs("--packets", "velocity"), [7, 8, 9, 18, 20])
        self.assertEqual(self.seqs("--packets", "movement"), [21])
        self.assertEqual(self.seqs("--packets", "combat"), [12, 14])
        self.assertEqual(self.seqs("--packets", "lifecycle"), [2, 3, 4, 5, 6, 17, 19, 22])
        self.assertEqual(self.seqs("--packets", "VELOCITY,S1A"), [7, 8, 9, 14, 18, 20])

    def test_a_name_means_every_direction_that_has_it(self) -> None:
        frames = [rx(1, bytes([0x00]) + w.varint(5)), tx(2, bytes([0x00]) + w.varint(5))]
        path = self.write("keepalive.prc", enc.build_file("{}", frames))
        self.assertEqual(len(self.dump(path, "--packets", "KeepAlive")), 2)
        self.assertEqual(len(self.dump(path, "--packets", "clock")), 2)
        self.assertEqual(len(self.dump(path, "--packets", "S00")), 1)

    def test_misc_is_everything_else(self) -> None:
        frames = [rx(1, bytes([0x2B, 3]) + w.f32(0)), rx(2, velocity(1))]
        path = self.write("misc.prc", enc.build_file("{}", frames))
        self.assertEqual([o["packetId"] for o in map(json.loads, self.dump(path, "--packets", "misc"))], [0x2B])

    def test_bad_items(self) -> None:
        for item in ("nothing", "velocity,", "S12 EntityTeleport"):
            code, out, err = self.run_cli(self.path, "--packets", item)
            self.assertEqual((code, out), (2, ""))
            self.assertIn("error:", err)


class EntityFilterTest(DecodeCliTest):
    def test_by_id(self) -> None:
        # entity 100: Alice until she is destroyed at 17, Bob from 19 on. A destroy packet
        # concerns the entity it removes.
        self.assertEqual(self.seqs("--entity", "100"),
                         [4, 8, 10, 11, 12, 13, 17, 18, 19, 20, 23])

    def test_self(self) -> None:
        self.assertEqual(self.seqs("--entity", "self"), [1, 2, 7])

    def test_by_name_follows_the_id(self) -> None:
        self.assertEqual(self.seqs("--entity-name", "Alice"), [4, 8, 10, 11, 12, 13, 17])
        self.assertEqual(self.seqs("--entity-name", "bob"), [6, 9, 14, 15, 19, 20, 23])  # 23: AUTO_INPUT target 100

    def test_name_and_id_are_a_union(self) -> None:
        self.assertEqual(self.seqs("--entity-name", "Bob", "--entity", "self"), [1, 2, 6, 7, 9, 14, 15, 19, 20, 23])

    def test_combines_with_other_filters(self) -> None:
        self.assertEqual(self.seqs("--entity", "100", "--packets", "S12"), [8, 18, 20])
        self.assertEqual(self.seqs("--entity", "100", "--types", "ATTACK,MARKER"), [13])
        self.assertEqual(self.seqs("--entity-name", "Alice", "--seq", "5-12"), [8, 10, 11, 12])
        self.assertEqual(self.seqs("--entity", "self", "--types", "SELF_INFO"), [1])

    def test_apply_records_follow_their_packet(self) -> None:
        self.assertEqual(self.seqs("--entity", "100", "--types", "PKT_APPLY_BEGIN,PKT_APPLY_END"), [10, 11])
        self.assertEqual(self.seqs("--entity", "101", "--types", "PKT_APPLY_BEGIN,PKT_APPLY_END"), [])

    def test_unknown_entity_and_bad_argument(self) -> None:
        self.assertEqual(self.seqs("--entity", "5555"), [])
        self.assertEqual(self.seqs("--entity-name", "Nobody"), [])
        code, out, err = self.run_cli(self.path, "--entity", "abc")
        self.assertEqual((code, out), (2, ""))
        code, out, err = self.run_cli(self.path, "--summary", "--entity", "1")
        self.assertEqual((code, out), (2, ""))

    def test_record_fields(self) -> None:
        # PLAYER_PRE/POST entityId, ownerId of a projectile, hitEntityId of a click
        frames = [
            f(1, enc.PROJECTILE, enc.projectile_payload(300, 1, (0, 0, 0), (0, 0, 0), 55)),
            f(2, enc.PROJECTILE, enc.projectile_payload(301, 1, (0, 0, 0), (0, 0, 0), -1)),
            f(3, enc.ATTACK_RESULT, enc.attack_result_payload(55, (0, 0, 0), 0)),
            f(4, enc.CLICK, enc.click_payload(0, 0, 0, 0, 3, 55, (0, 0, 0), 255, (0, 0, 0), (0, 0, 0),
                                              0.0, 0.0, 0.0, 4.5)),
        ]
        path = self.write("fields.prc", enc.build_file("{}", frames))
        self.assertEqual([o["seq"] for o in map(json.loads, self.dump(path, "--entity", "55"))], [1, 3, 4])


class CsvTest(DecodeCliTest):
    def rows(self, *argv: str) -> tuple[list[str], list[dict[str, str]]]:
        code, out, err = self.run_cli(self.path, "--format", "csv", *argv)
        self.assertEqual((code, err), (0, ""))
        reader = csv.DictReader(io.StringIO(out))
        return list(reader.fieldnames or []), list(reader)

    def test_flat_union(self) -> None:
        columns, rows = self.rows("--packets", "S12,C02,S38")
        self.assertEqual(columns[:6], ["seq", "t", "tNs", "tick", "frame", "type"])
        self.assertIn("data.entityId", columns)
        self.assertIn("data.vxRaw", columns)
        self.assertIn("data.players", columns)
        self.assertEqual(len(rows), 8)  # S12 x5, S38 x2, C02 x1
        row = next(r for r in rows if r["seq"] == "8")
        self.assertEqual((row["data.entityId"], row["data.vxRaw"], row["data.action"]), ("100", "4000", ""))
        row = next(r for r in rows if r["seq"] == "3")
        self.assertEqual(json.loads(row["data.players"])[0]["name"], "Alice")

    def test_csv_of_one_type_is_tidy(self) -> None:
        columns, rows = self.rows("--types", "AUTO_INPUT")
        self.assertEqual(columns[:6], ["seq", "t", "tNs", "tick", "frame", "type"])
        self.assertEqual([r["event"] for r in rows], ["RUN_START", "RUN_END", "9"])
        self.assertEqual(rows[0]["count"], "5")
        self.assertEqual(rows[1]["count"], "")

    def test_booleans_and_empty(self) -> None:
        _, rows = self.rows("--types", "NET_RX", "--packets", "S12", "--no-payload")
        self.assertEqual(rows[0]["cut"], "false")

    def test_with_out(self) -> None:
        import os
        out = os.path.join(self._dir.name, "out.csv")
        self.assertEqual(self.dump(self.path, "--format", "csv", "--types", "MARKER", "--out", out), [])
        with open(out, encoding="utf-8") as fh:
            self.assertEqual(len(fh.read().splitlines()), 2)


class ParquetTest(DecodeCliTest):
    def test_missing_dependency_is_a_clear_error(self) -> None:
        try:
            import pandas  # noqa: F401
            import pyarrow  # noqa: F401
        except ImportError:
            code, out, err = self.run_cli(self.path, "--parquet", self._dir.name + "/pq")
            self.assertEqual((code, out), (1, ""))
            self.assertIn("pandas and pyarrow", err)
            self.assertNotIn("Traceback", err)
        else:
            self.skipTest("pandas and pyarrow are installed")

    def test_bad_combinations(self) -> None:
        for argv in (["--parquet", "d", "--format", "csv"], ["--parquet", "d", "--out", "x"],
                     ["--summary", "--parquet", "d"]):
            code, out, err = self.run_cli(self.path, *argv)
            self.assertEqual((code, out), (2, ""), argv)

    def test_writes_files_if_installed(self) -> None:
        try:
            import pandas  # noqa: F401
            import pyarrow  # noqa: F401
        except ImportError:
            self.skipTest("pandas and pyarrow are not installed")
        import os
        directory = os.path.join(self._dir.name, "pq")
        code, out, err = self.run_cli(self.path, "--parquet", directory)
        self.assertEqual((code, out), (0, ""))
        self.assertTrue(os.path.exists(os.path.join(directory, "NET_RX.parquet")))

    def test_mixed_enum_column_becomes_text(self) -> None:
        # An AUTO_INPUT event this reader does not know is its raw int next to the names of the
        # known ones; pyarrow refuses such a column unless it is made text.
        import prcdump
        frames = [f(1, enc.AUTO_INPUT, enc.auto_key_payload(1, 8, 2, 1)),
                  f(2, enc.AUTO_INPUT, enc.auto_input_payload(9, 1, b"\x01\x02")),
                  f(3, enc.AUTO_INPUT, enc.auto_run_end_payload(1, 1, "completed"))]
        path = self.write("mixed_enum.prc", enc.build_file(HEADER, frames))
        rows = [prcdump._flatten(o) for o in (json.loads(line) for line in self.dump(path))]
        columns = prcdump._parquet_columns(rows)
        self.assertEqual(columns["event"], ["KEY", "9", "RUN_END"])
        self.assertEqual(columns["seq"], [1, 2, 3])  # a pure int column stays typed
        self.assertEqual(columns["clicksDone"], [None, None, 1])
        mixed = prcdump._parquet_columns([{"a": True}, {"a": 2}, {"a": b"\x0f"}, {"a": None},
                                          {"a": 2**64 - 1}])
        self.assertEqual(mixed["a"], ["true", "2", "0f", None, str(2**64 - 1)])
        try:
            import pandas  # noqa: F401
            import pyarrow  # noqa: F401
        except ImportError:
            return
        import os
        directory = os.path.join(self._dir.name, "pq_mixed")
        code, out, err = self.run_cli(path, "--parquet", directory)
        self.assertEqual((code, out, err.count("Traceback")), (0, "", 0))
        table = pandas.read_parquet(os.path.join(directory, "AUTO_INPUT.parquet"))
        self.assertEqual(list(table["event"]), ["KEY", "9", "RUN_END"])


class SchemaTest(DecodeCliTest):
    def test_schema(self) -> None:
        code, out, err = self.run_cli(self.path, "--schema")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("recordSchema: 1", out)
        self.assertIn("0x15 AUTO_INPUT", out)
        self.assertIn("[event 1 KEY]", out)
        self.assertIn("clickIndex: uvarint", out)
        self.assertIn("0x0E S0E SpawnObject", out)
        self.assertIn("only if data > 0:", out)
        self.assertIn("C02 UseEntity", out)
        self.assertIn("only if action is INTERACT_AT:", out)
        self.assertIn("S38 PlayerListItem", out)
        # every record type and every packet is listed
        from prc.packets import CLIENTBOUND, SERVERBOUND
        from prc.records import RECORD_TYPES
        for name in RECORD_TYPES.values():
            self.assertIn(f" {name}\n", out)
        for name in (*CLIENTBOUND.values(), *SERVERBOUND.values()):
            self.assertIn(f" {name}\n", out)

    def test_schema_takes_no_dump_options(self) -> None:
        code, out, err = self.run_cli(self.path, "--schema", "--types", "KEY")
        self.assertEqual((code, out), (2, ""))
        code, out, err = self.run_cli(self.path, "--schema", "--summary")
        self.assertEqual((code, out), (2, ""))


class SummaryTest(DecodeCliTest):
    def test_new_lines(self) -> None:
        s = self.summary(self.path)
        self.assertIn("00000000-0000-4000-8000-000000000001", s["continues"])
        self.assertTrue(s["auto runs"].startswith("1 started"), s["auto runs"])
        self.assertIn("1 \"completed\"", s["auto runs"])
        self.assertIn("5 clicks done", s["auto runs"])
        self.assertTrue(s["players seen"].startswith("3: Alice, Bob, Me"), s["players seen"])
        self.assertIn("the local player is Me", s["players seen"])

    def test_header_shows_previous_recording(self) -> None:
        code, out, err = self.run_cli(self.path, "--header")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["previousRecordingId"], "00000000-0000-4000-8000-000000000001")

    def test_no_new_lines_for_a_plain_file(self) -> None:
        # The golden file now carries previousRecordingId and AUTO_INPUT frames, so build a plain one.
        header = ('{"recordingId":"00000000-0000-4000-8000-000000000001","createdUnixMs":1700000000000,'
                  '"modVersion":"golden","recordSchema":1}')
        frames = [f for f in enc.GOLDEN_FRAMES if f.type_id != enc.AUTO_INPUT]
        plain = self.write("plain-no-auto.prc", enc.build_file(header, frames))
        s = self.summary(plain)
        for key in ("continues", "auto runs", "players seen"):
            self.assertNotIn(key, s)


if __name__ == "__main__":
    unittest.main()
