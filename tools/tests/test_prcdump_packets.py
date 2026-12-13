"""prcdump on packet records: dump output, --packets / --with-apply, and the summary."""

from __future__ import annotations

import json
import unittest
from typing import Optional

from . import prc_encoder as enc
from .prc_encoder import F
from .test_prcdump import CliTest

MS = 1_000_000

JOIN = bytes([0x01, 0, 0, 0, 1, 0, 0, 2, 10, 1]) + b"x" + bytes([0])  # S01, 12 bytes: entity 1, level type "x"
VELOCITY_A = bytes([0x12, 0x05, 0x0F, 0xA0, 0x0C, 0x80, 0x00, 0x00])  # S12
VELOCITY_B = bytes([0x12, 0x07, 0x00, 0x00, 0x0C, 0x80, 0x00, 0x00])
CHUNKS = bytes([0x26]) + bytes(range(60))  # S26, the first 61 bytes of a longer frame
BRAND = bytes([0x17]) + b"\x08MC|Brand\x05forge"  # C17
ATTACK = bytes([0x02, 0x07, 0x01])  # C02


def rx(seq: int, data: bytes, t: Optional[int] = None, **kw: int) -> F:
    return F(enc.NET_RX, seq, seq * 1000 if t is None else t, seq, 2 * seq, enc.net_rx_payload(data, **kw))


def tx(seq: int, data: bytes, t: Optional[int] = None, **kw: int) -> F:
    return F(enc.NET_TX, seq, seq * 1000 if t is None else t, seq, 2 * seq, enc.net_tx_payload(data, **kw))


def begin(seq: int, rx_seq: int, t: Optional[int] = None) -> F:
    return F(enc.PKT_APPLY_BEGIN, seq, seq * 1000 if t is None else t, seq, 2 * seq, enc.apply_payload(rx_seq))


def end(seq: int, rx_seq: int, t: Optional[int] = None) -> F:
    return F(enc.PKT_APPLY_END, seq, seq * 1000 if t is None else t, seq, 2 * seq, enc.apply_payload(rx_seq))


def marker(seq: int, text: str, t: Optional[int] = None) -> F:
    return F(enc.MARKER, seq, seq * 1000 if t is None else t, seq, 2 * seq, enc.str_(text))


# t is seq microseconds, tick is seq, frame is twice seq.
PACKET_FRAMES = [
    rx(1, JOIN),
    marker(2, "joined"),
    begin(3, 1),
    end(4, 1),
    tx(5, BRAND),
    rx(6, VELOCITY_A),
    rx(7, CHUNKS, flags=enc.FLAG_CUT, original_length=48_211),
    begin(8, 6),
    end(9, 6),
    begin(10, 7),
    end(11, 7),
    tx(12, ATTACK, thread=enc.THREAD_NETWORK),
    rx(13, VELOCITY_B),
    tx(14, b"\x7b", thread=5),
    rx(15, b"", original_length=4),
    begin(16, 13),
    end(17, 13),
    rx(18, b"\x02", flags=enc.FLAG_WITHHELD, original_length=57),
    F(0x52, 19, 19_000, 19, 38, b"\x01\x02"),  # a retired type id
    F(enc.END, 19, 20_000, 19, 38, enc.end_payload("stopped", 19, 0)),
]


class PacketCliTest(CliTest):
    packets: str

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.packets = cls.write("packets.prc", enc.build_file("{}", PACKET_FRAMES, compressed=True))

    def details(self) -> dict[str, str]:
        """The indented `label: value` lines of the last summary."""
        result = {}
        for line in self.text.splitlines():
            label, sep, value = line.partition(":")
            if sep and line.startswith(" "):
                result[label.strip()] = value.strip()
        return result

    def packet_rows(self) -> list[list[str]]:
        """The rows of the packet table of the last summary, split at whitespace."""
        return [line.split() for line in self.text.splitlines() if line.startswith(("  NET_RX  ", "  NET_TX  "))]

    def summarise(self, name: str, frames: list[F]) -> dict[str, str]:
        """Top-level lines of the summary of a file with these frames; details() gives the rest."""
        return self.summary(self.write(name, enc.build_file("{}", frames)))


class PacketDumpTest(PacketCliTest):
    def test_ndjson(self) -> None:
        lines = self.dump(self.packets)
        self.assertEqual(len(lines), len(PACKET_FRAMES))
        self.assertEqual(lines[0], '{"seq":1,"t":1e-06,"tNs":1000,"tick":1,"frame":2,"type":"NET_RX",'
                                   '"packetId":1,"packet":"S01 JoinGame","cut":false,"withheld":false,'
                                   '"originalLength":12,"data":{"entityId":1,"gameMode":0,"hardcore":false,'
                                   '"dimension":0,"difficulty":2,"maxPlayers":10,"levelType":"x",'
                                   '"reducedDebugInfo":false}}')
        self.assertEqual(lines[2], '{"seq":3,"t":3e-06,"tNs":3000,"tick":3,"frame":6,'
                                   '"type":"PKT_APPLY_BEGIN","rxSeq":1}')
        self.assertEqual(lines[3], '{"seq":4,"t":4e-06,"tNs":4000,"tick":4,"frame":8,'
                                   '"type":"PKT_APPLY_END","rxSeq":1}')
        self.assertEqual(lines[4], '{"seq":5,"t":5e-06,"tNs":5000,"tick":5,"frame":10,"type":"NET_TX",'
                                   '"packetId":23,"packet":"C17 CustomPayload","cut":false,"withheld":false,'
                                   '"thread":"client","originalLength":16,"data":{"channel":"MC|Brand",'
                                   '"payloadLength":6,"payloadHex":"05666f726765","brand":"forge"}}')
        objs = [json.loads(line) for line in lines]
        for obj in objs:
            self.assertEqual("payloadHex" in obj, obj["type"] == "UNKNOWN_0x52")
            self.assertEqual("data" in obj, obj["type"] in ("NET_RX", "NET_TX") and obj["packet"] is not None)
        # A cut packet is decoded as far as it goes, marked truncated, and shows the whole data.
        self.assertEqual((objs[6]["packet"], objs[6]["cut"], objs[6]["originalLength"], objs[6]["dataHex"]),
                         ("S26 MapChunkBulk", True, 48_211, CHUNKS.hex()))
        self.assertTrue(objs[6]["data"]["truncated"])
        self.assertNotIn("_error", objs[6]["data"])
        self.assertEqual((objs[5]["data"]["entityId"], objs[5]["data"]["vxRaw"], objs[5]["data"]["vx"]),
                         (5, 4000, 0.5))
        self.assertNotIn("dataHex", objs[5])
        self.assertEqual(objs[11]["data"], {"entityId": 7, "action": "ATTACK", "actionId": 1})
        self.assertEqual((objs[11]["packet"], objs[11]["thread"]), ("C02 UseEntity", "network"))
        # Withheld: only the id, no hex needed besides what the record holds.
        self.assertEqual((objs[17]["packet"], objs[17]["withheld"], objs[17]["dataHex"]), ("S02 Chat", True, "02"))
        self.assertEqual(objs[17]["data"], {"truncated": True, "withheld": True})

    def test_thread_out_of_range_and_unknown_packet_id(self) -> None:
        obj = json.loads(self.dump(self.packets, "--seq", "14")[0])
        self.assertEqual((obj["packetId"], obj["packet"], obj["thread"]), (0x7B, "C?? 0x7B", 5))
        self.assertNotIn("_error", obj)

    def test_empty_data(self) -> None:
        self.assertEqual(self.dump(self.packets, "--seq", "15"), [
            '{"seq":15,"t":1.5e-05,"tNs":15000,"tick":15,"frame":30,"type":"NET_RX","packetId":null,'
            '"packet":null,"cut":false,"withheld":false,"originalLength":4,"dataHex":""}'])
        row = self.dump(self.packets, "--seq", "15", "--format", "table")[1]
        self.assertTrue(row.endswith("packetId=null packet=null cut=false withheld=false originalLength=4 dataHex="))

    def test_raw_hex_adds_the_payload(self) -> None:
        obj = json.loads(self.dump(self.packets, "--seq", "12", "--raw-hex")[0])
        self.assertEqual(obj["dataHex"], "020701")
        self.assertEqual(obj["payloadHex"], "000103" + "03" + "020701")  # flags, thread, lengths, data
        self.assertEqual(list(obj)[-2:], ["dataHex", "payloadHex"])

    def test_table(self) -> None:
        lines = self.dump(self.packets, "--format", "table")
        self.assertEqual(len(lines), 1 + len(PACKET_FRAMES))
        self.assertEqual(lines[1].split()[:5], ["1", "0.000001", "1", "2", "NET_RX"])
        self.assertTrue(lines[1].endswith('packetId=1 packet="S01 JoinGame" cut=false withheld=false '
                                          'originalLength=12 data={"entityId": 1, "gameMode": 0, '
                                          '"hardcore": false, "dimension": 0, "difficulty": 2, '
                                          '"maxPlayers": 10, "levelType": "x", "reducedDebugInfo": false}'))
        self.assertTrue(lines[3].endswith("PKT_APPLY_BEGIN  rxSeq=1"))
        self.assertTrue(lines[4].endswith("PKT_APPLY_END    rxSeq=1"))
        self.assertTrue(lines[12].endswith('packetId=2 packet="C02 UseEntity" cut=false withheld=false '
                                           'thread="network" originalLength=3 data={"entityId": 7, '
                                           '"action": "ATTACK", "actionId": 1}'))
        self.assertTrue(lines[14].endswith('thread=5 originalLength=1 data={"_error": "no codec for '
                                           'packet id 0x7B"} dataHex=7b'))

    def test_table_shortens_long_data(self) -> None:
        row = self.dump(self.packets, "--format", "table", "--seq", "7")[1]
        self.assertIn("cut=true withheld=false originalLength=48211 data={", row)
        self.assertTrue(row.endswith(" dataHex=" + CHUNKS[:32].hex() + "..."))
        row = self.dump(self.packets, "--format", "table", "--seq", "7", "--raw-hex")[1]
        self.assertIn(" dataHex=" + CHUNKS.hex() + " payloadHex=01d3f8023d" + CHUNKS.hex(), row)
        self.assertNotIn("...", row)
        # Exactly 32 bytes are not shortened.
        path = self.write("data32.prc", enc.build_file("{}", [rx(1, bytes(32)), rx(2, bytes(33))]))
        rows = self.dump(path, "--format", "table")
        self.assertTrue(rows[1].endswith("dataHex=" + "00" * 32))
        self.assertTrue(rows[2].endswith("dataHex=" + "00" * 32 + "..."))

    def test_damaged_packet_payload(self) -> None:
        frames = [F(enc.NET_RX, 1, 0, 0, 0, enc.net_rx_payload(VELOCITY_A)[:-2]),
                  F(enc.PKT_APPLY_BEGIN, 2, 0, 0, 0, b""),
                  F(enc.NET_TX, 3, 0, 0, 0, enc.net_tx_payload(ATTACK, flags=0x40))]
        objs = [json.loads(line) for line in self.dump(self.write("damaged-packets.prc",
                                                                  enc.build_file("{}", frames)))]
        self.assertEqual(list(objs[0])[6:], ["cut", "withheld", "originalLength", "_error", "payloadHex"])
        self.assertTrue(objs[0]["_error"].startswith("data: "))
        self.assertEqual(list(objs[1])[6:], ["_error", "payloadHex"])
        self.assertEqual((objs[2]["packet"], objs[2]["dataHex"], objs[2]["payloadHex"]),
                         ("C02 UseEntity", "020701", "40000303020701"))
        self.assertIn("0x40", objs[2]["_error"])

    def test_retired_type_ids_are_unknown_types(self) -> None:
        obj = json.loads(self.dump(self.packets, "--types", "0x52")[0])
        self.assertEqual((obj["type"], obj["payloadHex"], obj["payloadLen"]), ("UNKNOWN_0x52", "0102", 2))
        for name in ("NET_TX_WIRE", "ENTITY_LEAVE"):
            code, out, err = self.run_cli(self.packets, "--types", name)
            self.assertEqual((code, out), (2, ""))
            self.assertIn("unknown record type", err)
        self.assertEqual(self.dump(self.packets, "--types", "SESSION_INFO,ATTACK_RESULT,0x16,0x45"), [])


class PacketFilterTest(PacketCliTest):
    def shown(self, *argv: str) -> list[int]:
        """The seqs of the data records a dump with these options shows."""
        return [o["seq"] for o in map(json.loads, self.dump(self.packets, *argv)) if "meta" not in o]

    def test_packets_alone_shows_only_these_packets(self) -> None:
        self.assertEqual(self.shown("--packets", "S12"), [6, 13])
        self.assertEqual(self.shown("--packets", "C02"), [12])
        self.assertEqual(self.shown("--packets", "S12,C02,S26"), [6, 7, 12, 13])
        self.assertEqual(self.shown("--packets", "S01,S02,C17"), [1, 5, 18])
        self.assertEqual(self.shown("--packets", "S1A"), [])
        # Meta records are record types like the others: not shown without --types.
        self.assertEqual(self.dump(self.packets, "--packets", "S1A"), [])
        self.assertEqual(self.seqs_and_types(self.dump(self.packets, "--packets", "S12")),
                         [(6, "NET_RX"), (13, "NET_RX")])

    def test_packet_spellings(self) -> None:
        self.assertEqual(self.shown("--packets", "s12, c2 ,S1"), [1, 6, 12, 13])
        self.assertEqual(self.shown("--packets", "S12 EntityVelocity,c02 useentity"), [6, 12, 13])
        self.assertEqual(self.shown("--packets", "C7B"), [14])  # an id without a name
        self.assertEqual(self.shown("--packets", "S12,S12"), [6, 13])

    def test_direction_matters(self) -> None:
        self.assertEqual(self.shown("--packets", "C12"), [])
        self.assertEqual(self.shown("--packets", "S17"), [])  # 0x17 was only sent
        self.assertEqual(self.shown("--packets", "S02"), [18])  # 0x02 received, not the C02 sent
        self.assertEqual(self.shown("--packets", "S7B"), [])

    def test_record_without_a_packet_id_is_never_listed(self) -> None:
        for packets in ("S00", "S01,S02,S12,S26,C00,C02,C17,C7B"):
            self.assertNotIn(15, self.shown("--packets", packets))

    def test_with_apply(self) -> None:
        self.assertEqual(self.seqs_and_types(self.dump(self.packets, "--packets", "S12", "--with-apply")), [
            (6, "NET_RX"), (8, "PKT_APPLY_BEGIN"), (9, "PKT_APPLY_END"),
            (13, "NET_RX"), (16, "PKT_APPLY_BEGIN"), (17, "PKT_APPLY_END")])
        self.assertEqual(self.shown("--packets", "S01,S26", "--with-apply"), [1, 3, 4, 7, 10, 11])
        # Serverbound packets have no apply records; a clientbound one without any shows alone.
        self.assertEqual(self.shown("--packets", "C02", "--with-apply"), [12])
        self.assertEqual(self.shown("--packets", "S02", "--with-apply"), [18])
        self.assertEqual(self.shown("--with-apply", "--packets", "S1A"), [])

    def test_types_adds_other_record_types(self) -> None:
        self.assertEqual(self.shown("--packets", "S12", "--types", "MARKER"), [2, 6, 13])
        self.assertEqual(self.seqs_and_types(self.dump(self.packets, "--packets", "C02", "--types", "END,0x52")),
                         [(12, "NET_TX"), (19, "UNKNOWN_0x52"), (19, "END")])
        self.assertEqual(self.shown("--packets", "S1A", "--types", "MARKER"), [2])

    def test_types_does_not_decide_about_net_rx_and_net_tx(self) -> None:
        # Naming the type does not bring back the packets that are not listed ...
        self.assertEqual(self.shown("--packets", "S12", "--types", "NET_RX"), [6, 13])
        self.assertEqual(self.shown("--packets", "S12", "--types", "NET_RX,NET_TX,MARKER"), [2, 6, 13])
        # ... and leaving it out does not hide the ones that are.
        self.assertEqual(self.shown("--packets", "S12,C02", "--types", "NET_TX"), [6, 12, 13])
        self.assertEqual(self.shown("--packets", "C02", "--types", "NET_RX"), [12])

    def test_apply_records_are_ordinary_types_without_with_apply(self) -> None:
        self.assertEqual(self.shown("--packets", "S12", "--types", "PKT_APPLY_BEGIN"), [3, 6, 8, 10, 13, 16])
        self.assertEqual(self.shown("--packets", "S12", "--types", "PKT_APPLY_END,MARKER"),
                         [2, 4, 6, 9, 11, 13, 17])

    def test_with_apply_decides_about_the_apply_records(self) -> None:
        expected = [6, 8, 9, 13, 16, 17]
        self.assertEqual(self.shown("--packets", "S12", "--with-apply", "--types", "PKT_APPLY_BEGIN"), expected)
        self.assertEqual(self.shown("--packets", "S12", "--with-apply", "--types", "NET_TX"), expected)
        self.assertEqual(self.shown("--packets", "S12", "--with-apply", "--types", "MARKER"), [2] + expected)

    def test_ranges_apply_to_each_record_on_its_own(self) -> None:
        self.assertEqual(self.shown("--packets", "S12", "--seq", "7-"), [13])
        self.assertEqual(self.shown("--packets", "S12,C02", "--tick", "-12"), [6, 12])
        # The NET_RX at seq 6 lies outside the range, its apply records inside.
        self.assertEqual(self.shown("--packets", "S12", "--with-apply", "--seq", "8-16"), [8, 9, 13, 16])
        self.assertEqual(self.shown("--packets", "S12", "--with-apply", "--time", "0.000009-0.000010"), [9])
        self.assertEqual(self.shown("--packets", "S12", "--with-apply", "--types", "MARKER", "--seq", "-8"),
                         [2, 6, 8])

    def test_apply_records_that_do_not_follow_the_rules(self) -> None:
        frames = [
            begin(1, 2),  # before its NET_RX: not "the seq of a listed NET_RX earlier in the file"
            rx(2, VELOCITY_A),
            end(3, 2),  # END without BEGIN
            end(4, 2),  # a second END for the same packet
            rx(5, VELOCITY_B),
            begin(6, 5),
            begin(7, 5),
            F(enc.PKT_APPLY_END, 8, 8000, 8, 16, b""),  # damaged: no rxSeq
            end(9, 5),
        ]
        path = self.write("apply-odd.prc", enc.build_file("{}", frames))
        seqs = [json.loads(line)["seq"] for line in self.dump(path, "--packets", "S12", "--with-apply")]
        self.assertEqual(seqs, [2, 3, 5, 6, 7, 9])

    def test_table_format(self) -> None:
        lines = self.dump(self.packets, "--packets", "S12", "--with-apply", "--format", "table")
        self.assertEqual([line.split()[0] for line in lines], ["seq", "6", "8", "9", "13", "16", "17"])

    def test_bad_arguments(self) -> None:
        bad = [
            ["--with-apply"],
            ["--with-apply", "--types", "NET_RX"],
            ["--packets", ""],
            ["--packets", "S12,"],
            ["--packets", "12"],
            ["--packets", "0x12"],
            ["--packets", "X12"],
            ["--packets", "S"],
            ["--packets", "S123"],
            ["--packets", "S1G"],
            ["--packets", "S0x12"],
            ["--packets", "S12 EntityTeleport"],
            ["--packets", "S12 Entity Velocity"],
            ["--packets", "S7B Nothing"],
            ["--packets", "S12;C02"],
            ["--summary", "--packets", "S12"],
            ["--header", "--packets", "S12"],
            ["--summary", "--packets", "S12", "--with-apply"],
        ]
        for argv in bad:
            with self.subTest(argv=argv):
                code, out, err = self.run_cli(self.packets, *argv)
                self.assertEqual((code, out), (2, ""))
                self.assertIn("error:", err)
        _, _, err = self.run_cli(self.packets, "--packets", "S12 EntityTeleport")
        self.assertIn("S12 EntityVelocity", err)

    def test_help_explains_the_combination(self) -> None:
        code, out, err = self.run_cli("--help")
        self.assertEqual((code, err), (0, ""))
        for text in ("--packets", "--with-apply", "packet filter:", "whether --types names the type or not",
                     "Without --types, --packets shows"):
            self.assertIn(text, out)


class PacketSummaryTest(PacketCliTest):
    def test_no_packet_section_without_packet_records(self) -> None:
        s = self.summary(self.plain)
        for label in ("packets", "first packet received", "packet apply"):
            self.assertNotIn(label, s)
        self.assertNotIn("NET_RX", self.text)

    def test_packet_table(self) -> None:
        s = self.summary(self.packets)
        self.assertEqual(s["packets"], "6 received (NET_RX), 3 sent (NET_TX)")
        self.assertIn("\n  record  id    packet ", self.text)
        self.assertEqual(self.packet_rows(), [
            # record, id, packet, count, sum of originalLength, cut, withheld
            ["NET_RX", "0x01", "S01", "JoinGame", "1", "12", "0", "0"],
            ["NET_RX", "0x02", "S02", "Chat", "1", "57", "0", "1"],
            ["NET_RX", "0x12", "S12", "EntityVelocity", "2", "16", "0", "0"],
            ["NET_RX", "0x26", "S26", "MapChunkBulk", "1", "48211", "1", "0"],
            ["NET_RX", "-", "(no", "packet", "id)", "1", "4", "0", "0"],
            ["NET_TX", "0x02", "C02", "UseEntity", "1", "3", "0", "0"],
            ["NET_TX", "0x17", "C17", "CustomPayload", "1", "16", "0", "0"],
            ["NET_TX", "0x7B", "C??", "0x7B", "1", "1", "0", "0"],
        ])
        self.assertEqual(s["first packet received"], "S01 JoinGame (seq 1)")
        # The rest of the summary is as before.
        self.assertEqual(s["frames"], "20 (19 data records, 1 meta records)")
        self.assertEqual(s["end"], 'clean (END, reason "stopped")')

    def test_packet_table_sums(self) -> None:
        frames = [rx(1, VELOCITY_A, flags=enc.FLAG_CUT, original_length=100),
                  rx(2, VELOCITY_B, flags=enc.FLAG_CUT | enc.FLAG_WITHHELD, original_length=1_000_000),
                  rx(3, VELOCITY_A),
                  rx(4, b"\x12", flags=enc.FLAG_WITHHELD, original_length=20),
                  tx(5, b"\x12" + bytes(9)),
                  tx(6, b"\x12", flags=enc.FLAG_CUT, original_length=5000)]
        s = self.summarise("sums.prc", frames)
        self.assertEqual(s["packets"], "4 received (NET_RX), 2 sent (NET_TX)")
        self.assertEqual(self.packet_rows(), [
            ["NET_RX", "0x12", "S12", "EntityVelocity", "4", "1000128", "2", "2"],
            ["NET_TX", "0x12", "C12", "UpdateSign", "2", "5010", "1", "0"],
        ])
        # The columns stay aligned for the longest name.
        s = self.summarise("wide.prc", [tx(1, b"\x10"), rx(2, b"\x47")])
        lines = [line for line in self.text.splitlines() if line.startswith(("  record  ", "  NET_RX  ", "  NET_TX  "))]
        self.assertEqual(len({len(line) for line in lines}), 1)
        self.assertIn("C10 CreativeInventoryAction ", lines[2])

    def test_first_packet_received(self) -> None:
        s = self.summarise("first.prc", [tx(1, BRAND), marker(2, ""), rx(3, VELOCITY_A), rx(4, JOIN)])
        self.assertEqual(s["first packet received"], "S12 EntityVelocity (seq 3)")
        s = self.summarise("first-none.prc", [tx(1, BRAND)])
        self.assertEqual(s["first packet received"], "none (no NET_RX record)")
        self.assertEqual(s["packets"], "0 received (NET_RX), 1 sent (NET_TX)")
        s = self.summarise("first-empty.prc", [rx(1, b""), rx(2, JOIN)])
        self.assertEqual(s["first packet received"], "(no packet id) (seq 1)")
        s = self.summarise("first-unknown.prc", [rx(1, b"\x7b")])
        self.assertEqual(s["first packet received"], "S?? 0x7B (seq 1)")

    def test_apply_accounting_of_a_regular_file(self) -> None:
        s = self.summary(self.packets)
        self.assertEqual(s["packet apply"], "4 PKT_APPLY_BEGIN, 4 PKT_APPLY_END")
        d = self.details()
        self.assertEqual(d["BEGIN without END"], "0")
        self.assertEqual(d["END without BEGIN"], "0")
        self.assertEqual(d["END not matching the open BEGIN"], "0")
        self.assertEqual(d["rxSeq without a waiting NET_RX"], "0")
        # Seq 15 (no id) and seq 18; the whole file lies within its last second.
        self.assertEqual(d["NET_RX without apply"], "2")
        self.assertEqual(d["by design"], "0 (S00, S40, S46, S47, S48: handled on the network thread)")
        self.assertEqual(d["others"], "2 (2 of them within the last second of the file)")
        self.assertNotIn("others before the last second", d)

    def test_section_appears_for_apply_records_alone(self) -> None:
        s = self.summarise("apply-only.prc", [begin(1, 0), end(2, 0)])
        self.assertEqual(s["packets"], "0 received (NET_RX), 0 sent (NET_TX)")
        self.assertEqual(self.packet_rows(), [])
        self.assertNotIn("  record ", self.text)
        self.assertEqual(s["packet apply"], "1 PKT_APPLY_BEGIN, 1 PKT_APPLY_END")
        self.assertEqual(self.details()["rxSeq without a waiting NET_RX"].split()[0], "2")

    def test_begin_without_end(self) -> None:
        frames = [rx(1, VELOCITY_A), rx(2, VELOCITY_B), rx(3, VELOCITY_A),
                  begin(4, 1), begin(5, 2), end(6, 2), begin(7, 3), end(8, 3)]
        s = self.summarise("begin.prc", frames)
        self.assertEqual(s["packet apply"], "3 PKT_APPLY_BEGIN, 2 PKT_APPLY_END")
        d = self.details()
        self.assertEqual(d["BEGIN without END"], "1")
        self.assertEqual((d["END without BEGIN"], d["END not matching the open BEGIN"]), ("0", "0"))
        self.assertEqual(d["rxSeq without a waiting NET_RX"], "0")
        # A BEGIN alone counts as an apply of its packet.
        self.assertEqual(d["NET_RX without apply"], "0")

    def test_begin_open_at_the_end_of_the_file(self) -> None:
        frames = [rx(1, VELOCITY_A), rx(2, VELOCITY_B), begin(3, 1), begin(4, 2)]
        self.summarise("begin-open.prc", frames)
        self.assertEqual(self.details()["BEGIN without END"],
                         "2 (the last BEGIN is still open at the end of the file)")
        self.summarise("begin-open-1.prc", frames[:3])
        self.assertEqual(self.details()["BEGIN without END"],
                         "1 (the last BEGIN is still open at the end of the file)")

    def test_end_without_begin(self) -> None:
        frames = [rx(1, VELOCITY_A), rx(2, VELOCITY_B), end(3, 1), begin(4, 2), end(5, 2), end(6, 2)]
        s = self.summarise("end.prc", frames)
        self.assertEqual(s["packet apply"], "1 PKT_APPLY_BEGIN, 3 PKT_APPLY_END")
        d = self.details()
        self.assertEqual(d["END without BEGIN"], "2")
        self.assertEqual((d["BEGIN without END"], d["END not matching the open BEGIN"]), ("0", "0"))
        # The END at seq 3 is the apply of seq 1; the one at seq 6 names a packet applied before.
        self.assertEqual(d["rxSeq without a waiting NET_RX"].split()[0], "1")
        self.assertEqual(d["NET_RX without apply"], "0")

    def test_end_not_matching_the_open_begin(self) -> None:
        frames = [rx(1, VELOCITY_A), rx(2, VELOCITY_B), begin(3, 1), end(4, 2), end(5, 1)]
        s = self.summarise("mismatch.prc", frames)
        self.assertEqual(s["packet apply"], "1 PKT_APPLY_BEGIN, 2 PKT_APPLY_END")
        d = self.details()
        self.assertEqual(d["END not matching the open BEGIN"], "1")
        # The BEGIN stays open over the END that is not its own, and is closed by the next.
        self.assertEqual((d["BEGIN without END"], d["END without BEGIN"]), ("0", "0"))
        self.assertEqual(d["rxSeq without a waiting NET_RX"], "0")
        self.assertEqual(d["NET_RX without apply"], "0")
        # What a dropped END and a dropped BEGIN in a row leave behind.
        frames = [rx(1, VELOCITY_A), rx(2, VELOCITY_B), rx(3, VELOCITY_A),
                  begin(4, 1), end(7, 2), begin(8, 3), end(9, 3)]
        self.summarise("mismatch-drops.prc", frames)
        d = self.details()
        self.assertEqual((d["BEGIN without END"], d["END without BEGIN"], d["END not matching the open BEGIN"]),
                         ("1", "0", "1"))

    def test_rx_seq_that_is_no_earlier_net_rx(self) -> None:
        note = " apply record(s): no earlier NET_RX has that seq, or it had its apply already"
        # No NET_RX has seq 9.
        self.summarise("rxseq-unknown.prc", [rx(1, VELOCITY_A), begin(2, 9), end(3, 9)])
        d = self.details()
        self.assertEqual(d["rxSeq without a waiting NET_RX"], "2" + note)
        self.assertEqual((d["BEGIN without END"], d["END without BEGIN"], d["END not matching the open BEGIN"]),
                         ("0", "0", "0"))
        self.assertEqual(d["NET_RX without apply"], "1")
        # The NET_RX comes after its apply records.
        self.summarise("rxseq-later.prc", [begin(1, 3), end(2, 3), rx(3, VELOCITY_A)])
        d = self.details()
        self.assertEqual(d["rxSeq without a waiting NET_RX"], "2" + note)
        self.assertEqual(d["NET_RX without apply"], "1")
        # The same packet applied twice.
        self.summarise("rxseq-twice.prc", [rx(1, VELOCITY_A), begin(2, 1), end(3, 1), begin(4, 1), end(5, 1)])
        d = self.details()
        self.assertEqual(d["rxSeq without a waiting NET_RX"], "2" + note)
        self.assertEqual(d["NET_RX without apply"], "0")
        # The seq of a record that is not a NET_RX, and of a packet that never has an apply.
        self.summarise("rxseq-other.prc", [tx(1, ATTACK), rx(2, b"\x00\x2a"), begin(3, 1), end(4, 1), begin(5, 2)])
        d = self.details()
        self.assertEqual(d["rxSeq without a waiting NET_RX"], "3" + note)
        self.assertEqual(d["by design"].split()[0], "1")

    def test_damaged_apply_payload(self) -> None:
        frames = [rx(1, VELOCITY_A), F(enc.PKT_APPLY_BEGIN, 2, 2000, 2, 4, b""),
                  F(enc.PKT_APPLY_END, 3, 3000, 3, 6, b""), begin(4, 1), F(enc.PKT_APPLY_END, 5, 5000, 5, 10, b"")]
        s = self.summarise("apply-damaged.prc", frames)
        self.assertEqual(s["packet apply"], "2 PKT_APPLY_BEGIN, 2 PKT_APPLY_END")
        d = self.details()
        self.assertEqual(d["rxSeq without a waiting NET_RX"].split()[0], "3")
        self.assertEqual(d["END not matching the open BEGIN"], "1")
        self.assertEqual(d["BEGIN without END"], "1 (the last BEGIN is still open at the end of the file)")

    def test_damaged_packet_payload(self) -> None:
        frames = [F(enc.NET_RX, 1, 1000, 1, 2, b"\x01"), F(enc.NET_TX, 2, 2000, 2, 4, b""), rx(3, JOIN)]
        s = self.summarise("packet-damaged.prc", frames)
        self.assertEqual(s["packets"], "2 received (NET_RX), 1 sent (NET_TX)")
        self.assertEqual(self.packet_rows(), [
            ["NET_RX", "0x01", "S01", "JoinGame", "1", "12", "0", "0"],
            ["NET_RX", "-", "(no", "packet", "id)", "1", "0", "1", "0"],
            ["NET_TX", "-", "(no", "packet", "id)", "1", "0", "0", "0"],
        ])

    def test_net_rx_without_apply(self) -> None:
        second = 1000 * MS
        frames = [
            rx(1, JOIN, t=0),
            rx(2, b"\x00\x2a", t=1 * MS),  # the five that never have an apply
            rx(3, b"\x40\x00", t=2 * MS),
            rx(4, b"\x46\x80\x02", t=3 * MS),
            rx(5, b"\x47\x00\x00", t=4 * MS),
            rx(6, b"\x48\x00\x00", t=5 * MS),
            rx(7, b"\x00\x2b", t=6 * MS),
            rx(8, b"\x3f\x03FML", t=7 * MS),  # consumed by Forge, say
            rx(9, b"\x3f\x03FML", t=8 * MS),
            rx(10, VELOCITY_A, t=9 * MS),  # never applied, long before the end
            begin(11, 1, t=10 * MS),
            end(12, 1, t=11 * MS),
            rx(13, VELOCITY_B, t=5 * second - 1),  # just more than a second before the end
            rx(14, b"", t=5 * second),  # exactly one second before the end
            rx(15, VELOCITY_A, t=5 * second + 1),
            rx(16, b"\x00\x2c", t=5 * second + 2),
            rx(17, JOIN, t=5 * second + 3),
            begin(18, 17, t=5 * second + 4),
            marker(19, "last", t=6 * second),
        ]
        s = self.summarise("no-apply.prc", frames)
        self.assertEqual(s["duration"], "6.000000 s (t of the last frame)")
        self.assertEqual(s["packet apply"], "2 PKT_APPLY_BEGIN, 1 PKT_APPLY_END")
        d = self.details()
        self.assertEqual(d["NET_RX without apply"], "13")
        self.assertEqual(d["by design"], "7 (S00, S40, S46, S47, S48: handled on the network thread)")
        self.assertEqual(d["others"], "6 (2 of them within the last second of the file)")
        self.assertEqual(d["others before the last second"], "2 S12 EntityVelocity, 2 S3F CustomPayload")
        self.assertEqual(d["rxSeq without a waiting NET_RX"], "0")

    def test_summary_of_a_file_cut_inside_an_apply(self) -> None:
        data = enc.build_file("{}", [rx(1, VELOCITY_A), begin(2, 1), end(3, 1)])
        s = self.summary(self.write("cut-apply.prc", data[:-2]))
        self.assertEqual(s["packet apply"], "1 PKT_APPLY_BEGIN, 0 PKT_APPLY_END")
        self.assertEqual(self.details()["BEGIN without END"],
                         "1 (the last BEGIN is still open at the end of the file)")
        self.assertIn("TRUNCATED", s["end"])


if __name__ == "__main__":
    unittest.main()
