from __future__ import annotations

import unittest
from typing import Optional

from prc.packets import CLIENTBOUND, NETWORK_THREAD_IDS, SERVERBOUND, packet_name, read_packet_id
from prc.records import decode_payload

from . import prc_encoder as enc

VELOCITY = bytes([0x12, 0x05, 0x00, 0x10, 0x00, 0x20, 0x00, 0x30])  # S12, entity 5
USE_ENTITY = bytes([0x02, 0x07, 0x01])  # C02, entity 7, attack


class PacketNamesTest(unittest.TestCase):
    def test_tables_are_complete(self) -> None:
        self.assertEqual(sorted(CLIENTBOUND), list(range(0x00, 0x4A)))
        self.assertEqual(sorted(SERVERBOUND), list(range(0x00, 0x1A)))
        self.assertEqual((len(CLIENTBOUND), len(SERVERBOUND)), (74, 26))

    def test_names_carry_their_wire_id(self) -> None:
        for letter, table in (("S", CLIENTBOUND), ("C", SERVERBOUND)):
            for packet_id, name in table.items():
                with self.subTest(name=name):
                    self.assertRegex(name, r"^[SC][0-9A-F]{2} [A-Z][A-Za-z]+$")
                    self.assertEqual(name[:4], f"{letter}{packet_id:02X} ")
                    self.assertNotIn("Packet", name)
            # The class name part alone identifies the packet within its direction.
            stems = [name[4:] for name in table.values()]
            self.assertEqual(len(set(stems)), len(stems))

    def test_names(self) -> None:
        self.assertEqual(CLIENTBOUND[0x00], "S00 KeepAlive")
        self.assertEqual(CLIENTBOUND[0x01], "S01 JoinGame")
        self.assertEqual(CLIENTBOUND[0x08], "S08 PlayerPosLook")
        self.assertEqual(CLIENTBOUND[0x12], "S12 EntityVelocity")
        self.assertEqual(CLIENTBOUND[0x13], "S13 DestroyEntities")
        self.assertEqual(CLIENTBOUND[0x27], "S27 Explosion")
        self.assertEqual(CLIENTBOUND[0x3F], "S3F CustomPayload")
        self.assertEqual(CLIENTBOUND[0x49], "S49 UpdateEntityNBT")
        self.assertEqual(SERVERBOUND[0x00], "C00 KeepAlive")
        self.assertEqual(SERVERBOUND[0x02], "C02 UseEntity")
        self.assertEqual(SERVERBOUND[0x0A], "C0A Animation")
        self.assertEqual(SERVERBOUND[0x0B], "C0B EntityAction")
        self.assertEqual(SERVERBOUND[0x19], "C19 ResourcePackStatus")

    def test_names_that_differ_from_a_plain_reading_of_the_class_names(self) -> None:
        # The class of 0x1A is S19PacketEntityStatus; 0x19 is S19PacketEntityHeadLook.
        self.assertEqual(CLIENTBOUND[0x19], "S19 EntityHeadLook")
        self.assertEqual(CLIENTBOUND[0x1A], "S1A EntityStatus")
        # Nested classes of S14PacketEntity and of C03PacketPlayer.
        self.assertEqual([CLIENTBOUND[i] for i in range(0x14, 0x18)],
                         ["S14 Entity", "S15 EntityRelMove", "S16 EntityLook", "S17 EntityLookMove"])
        self.assertEqual([SERVERBOUND[i] for i in range(0x03, 0x07)],
                         ["C03 Player", "C04 PlayerPosition", "C05 PlayerLook", "C06 PlayerPosLook"])
        self.assertEqual(CLIENTBOUND[0x46], "S46 SetCompressionLevel")
        self.assertEqual(CLIENTBOUND[0x1B], "S1B EntityAttach")

    def test_packet_name(self) -> None:
        self.assertEqual(packet_name("S", 0x12), "S12 EntityVelocity")
        self.assertEqual(packet_name("C", 0x02), "C02 UseEntity")
        self.assertEqual(packet_name("S", 0x1A), "S1A EntityStatus")
        self.assertEqual(packet_name("C", 0x12), "C12 UpdateSign")
        self.assertEqual(packet_name("S", 0x7B), "S?? 0x7B")
        self.assertEqual(packet_name("S", 0x4A), "S?? 0x4A")
        self.assertEqual(packet_name("C", 0x1A), "C?? 0x1A")
        self.assertEqual(packet_name("C", 0x05DC), "C?? 0x5DC")
        for direction in ("s", "", "clientbound", "X"):
            with self.assertRaises(ValueError):
                packet_name(direction, 0)

    def test_network_thread_ids(self) -> None:
        self.assertEqual(NETWORK_THREAD_IDS, frozenset({0x00, 0x40, 0x46, 0x47, 0x48}))
        self.assertEqual(sorted(CLIENTBOUND[i][4:] for i in NETWORK_THREAD_IDS), [
            "Disconnect", "KeepAlive", "PlayerListHeaderFooter", "ResourcePackSend", "SetCompressionLevel"])

    def test_read_packet_id(self) -> None:
        self.assertEqual(read_packet_id(b"\x00"), 0)
        self.assertEqual(read_packet_id(b"\x12\xff\xff"), 0x12)
        self.assertEqual(read_packet_id(b"\x7f"), 0x7F)
        self.assertEqual(read_packet_id(b"\x80\x01"), 0x80)
        self.assertEqual(read_packet_id(b"\xdc\x0b\x00"), 1500)
        self.assertEqual(read_packet_id(b"\xff\xff\xff\xff\x07"), 2**31 - 1)
        self.assertIsNone(read_packet_id(b""))
        self.assertIsNone(read_packet_id(b"\x80"))
        self.assertIsNone(read_packet_id(b"\xff\xff\xff\xff"))
        self.assertIsNone(read_packet_id(b"\x80\x80\x80\x80\x80\x01"))  # longer than a VarInt
        self.assertEqual(read_packet_id(bytearray(b"\x12")), 0x12)


class PacketDecoderTest(unittest.TestCase):
    def decode_error(self, type_id: int, payload: bytes) -> tuple[dict, str]:
        out: Optional[dict] = decode_payload(type_id, payload)
        assert out is not None
        self.assertIn("_error", out)
        error = out.pop("_error")
        self.assertIsInstance(error, str)
        return out, error

    def test_net_rx(self) -> None:
        out = decode_payload(enc.NET_RX, enc.net_rx_payload(VELOCITY))
        self.assertEqual(out, {"packetId": 0x12, "packet": "S12 EntityVelocity", "cut": False,
                               "withheld": False, "originalLength": 8, "data": VELOCITY})
        assert out is not None
        self.assertEqual(list(out), ["packetId", "packet", "cut", "withheld", "originalLength", "data"])
        self.assertIs(type(out["data"]), bytes)
        self.assertIs(type(out["cut"]), bool)
        self.assertIs(type(out["withheld"]), bool)
        # Spelled out byte by byte: flags, originalLength, length of data, data.
        self.assertEqual(decode_payload(0x50, bytes([0x00, 0x03, 0x03, 0x1A, 0x00, 0x02])), {
            "packetId": 0x1A, "packet": "S1A EntityStatus", "cut": False, "withheld": False,
            "originalLength": 3, "data": b"\x1a\x00\x02"})

    def test_net_tx(self) -> None:
        out = decode_payload(enc.NET_TX, enc.net_tx_payload(USE_ENTITY))
        self.assertEqual(out, {"packetId": 0x02, "packet": "C02 UseEntity", "cut": False,
                               "withheld": False, "thread": "client", "originalLength": 3,
                               "data": USE_ENTITY})
        assert out is not None
        self.assertEqual(list(out), ["packetId", "packet", "cut", "withheld", "thread",
                                     "originalLength", "data"])
        # flags, thread, originalLength, length of data, data.
        self.assertEqual(decode_payload(0x51, bytes([0x00, 0x01, 0x02, 0x02, 0x00, 0x2A])), {
            "packetId": 0x00, "packet": "C00 KeepAlive", "cut": False, "withheld": False,
            "thread": "network", "originalLength": 2, "data": b"\x00\x2a"})

    def test_the_two_directions_use_their_own_table(self) -> None:
        data = b"\x12\x00"
        rx = decode_payload(enc.NET_RX, enc.net_rx_payload(data))
        tx = decode_payload(enc.NET_TX, enc.net_tx_payload(data))
        assert rx is not None and tx is not None
        self.assertEqual((rx["packet"], tx["packet"]), ("S12 EntityVelocity", "C12 UpdateSign"))

    def test_flags(self) -> None:
        cases = {0: (False, False), enc.FLAG_CUT: (True, False), enc.FLAG_WITHHELD: (False, True),
                 enc.FLAG_CUT | enc.FLAG_WITHHELD: (True, True)}
        for flags, expected in cases.items():
            with self.subTest(flags=flags):
                rx = decode_payload(enc.NET_RX, enc.net_rx_payload(b"\x21\x00", flags=flags,
                                                                   original_length=70_000))
                tx = decode_payload(enc.NET_TX, enc.net_tx_payload(b"\x17", flags=flags,
                                                                   original_length=300))
                assert rx is not None and tx is not None
                self.assertEqual((rx["cut"], rx["withheld"]), expected)
                self.assertEqual((tx["cut"], tx["withheld"]), expected)
                self.assertEqual((rx["originalLength"], rx["data"]), (70_000, b"\x21\x00"))
                self.assertEqual((tx["originalLength"], tx["data"]), (300, b"\x17"))
                self.assertNotIn("_error", rx)
                self.assertNotIn("_error", tx)

    def test_unknown_flag_bits_are_reported(self) -> None:
        fields, error = self.decode_error(enc.NET_RX, enc.net_rx_payload(VELOCITY, flags=0x85))
        self.assertEqual(fields, {"packetId": 0x12, "packet": "S12 EntityVelocity", "cut": True,
                                  "withheld": False, "originalLength": 8, "data": VELOCITY})
        self.assertIn("0x84", error)
        fields, error = self.decode_error(enc.NET_TX, enc.net_tx_payload(USE_ENTITY, flags=0x04))
        self.assertEqual((fields["packetId"], fields["thread"]), (0x02, "client"))
        self.assertIn("0x04", error)

    def test_thread(self) -> None:
        expected = {enc.THREAD_CLIENT: "client", enc.THREAD_NETWORK: "network",
                    enc.THREAD_OTHER: "other", 3: 3, 0x7F: 0x7F, 0xFF: 0xFF}
        for thread, name in expected.items():
            with self.subTest(thread=thread):
                out = decode_payload(enc.NET_TX, enc.net_tx_payload(USE_ENTITY, thread=thread))
                assert out is not None
                self.assertEqual(out["thread"], name)
                self.assertIs(type(out["thread"]), type(name))
                self.assertNotIn("_error", out)
                self.assertEqual(out["packet"], "C02 UseEntity")

    def test_empty_data(self) -> None:
        self.assertEqual(decode_payload(enc.NET_RX, enc.net_rx_payload(b"", original_length=9)), {
            "packetId": None, "packet": None, "cut": False, "withheld": False, "originalLength": 9,
            "data": b""})
        self.assertEqual(decode_payload(enc.NET_TX, enc.net_tx_payload(b"", thread=2)), {
            "packetId": None, "packet": None, "cut": False, "withheld": False, "thread": "other",
            "originalLength": 0, "data": b""})
        # Data that ends inside the id.
        out = decode_payload(enc.NET_RX, enc.net_rx_payload(b"\x80", flags=enc.FLAG_CUT, original_length=5))
        self.assertEqual(out, {"packetId": None, "packet": None, "cut": True, "withheld": False,
                               "originalLength": 5, "data": b"\x80"})

    def test_withheld_packet_is_its_id_only(self) -> None:
        out = decode_payload(enc.NET_RX, enc.net_rx_payload(b"\x02", flags=enc.FLAG_WITHHELD,
                                                            original_length=57))
        self.assertEqual(out, {"packetId": 0x02, "packet": "S02 Chat", "cut": False, "withheld": True,
                               "originalLength": 57, "data": b"\x02"})

    def test_unknown_packet_id(self) -> None:
        out = decode_payload(enc.NET_RX, enc.net_rx_payload(b"\x7b\x01"))
        assert out is not None
        self.assertEqual((out["packetId"], out["packet"]), (0x7B, "S?? 0x7B"))
        out = decode_payload(enc.NET_TX, enc.net_tx_payload(b"\xdc\x0b"))
        assert out is not None
        self.assertEqual((out["packetId"], out["packet"]), (1500, "C?? 0x5DC"))

    def test_large_data(self) -> None:
        data = bytes([0x26]) + bytes(range(256)) * 400
        out = decode_payload(enc.NET_RX, enc.net_rx_payload(data))
        assert out is not None
        self.assertEqual((out["packet"], out["originalLength"], out["data"]),
                         ("S26 MapChunkBulk", len(data), data))

    def test_apply_records(self) -> None:
        for type_id in (enc.PKT_APPLY_BEGIN, enc.PKT_APPLY_END):
            self.assertEqual(decode_payload(type_id, enc.apply_payload(0)), {"rxSeq": 0})
            self.assertEqual(decode_payload(type_id, enc.apply_payload(300)), {"rxSeq": 300})
            self.assertEqual(decode_payload(type_id, b"\xac\x02"), {"rxSeq": 300})
            self.assertEqual(decode_payload(type_id, enc.apply_payload(2**64 - 1)), {"rxSeq": 2**64 - 1})
            fields, error = self.decode_error(type_id, b"")
            self.assertEqual(fields, {})
            self.assertIn("rxSeq", error)
            fields, error = self.decode_error(type_id, b"\x05\x00")
            self.assertEqual(fields, {"rxSeq": 5})
            self.assertIn("1 unread", error)

    def test_every_cut_of_a_packet_payload(self) -> None:
        full_rx = enc.net_rx_payload(VELOCITY, flags=enc.FLAG_CUT, original_length=300)
        full_tx = enc.net_tx_payload(USE_ENTITY, thread=enc.THREAD_NETWORK, original_length=300)
        # Fields that are complete after this many payload bytes; the error names the next one.
        rx_steps = [({}, "flags"),
                    ({"cut": True, "withheld": False}, "originalLength"),
                    ({"cut": True, "withheld": False}, "originalLength"),
                    ({"cut": True, "withheld": False, "originalLength": 300}, "data")]
        tx_steps = [({}, "flags"),
                    ({"cut": False, "withheld": False}, "thread"),
                    ({"cut": False, "withheld": False, "thread": "network"}, "originalLength"),
                    ({"cut": False, "withheld": False, "thread": "network"}, "originalLength"),
                    ({"cut": False, "withheld": False, "thread": "network", "originalLength": 300}, "data")]
        for type_id, full, steps in ((enc.NET_RX, full_rx, rx_steps), (enc.NET_TX, full_tx, tx_steps)):
            for cut in range(len(full)):
                with self.subTest(type=type_id, cut=cut):
                    fields, error = self.decode_error(type_id, full[:cut])
                    expected, failing = steps[min(cut, len(steps) - 1)]
                    self.assertEqual(fields, expected)
                    self.assertTrue(error.startswith(failing + ": "), error)
            self.assertNotIn("_error", decode_payload(type_id, full) or {})

    def test_unread_bytes(self) -> None:
        fields, error = self.decode_error(enc.NET_RX, enc.net_rx_payload(VELOCITY) + b"\x00\x00")
        self.assertEqual(fields["data"], VELOCITY)
        self.assertIn("2 unread", error)

    def test_invalid_original_length(self) -> None:
        fields, error = self.decode_error(enc.NET_RX, b"\x00" + b"\x80" * 10 + b"\x01")
        self.assertEqual(fields, {"cut": False, "withheld": False})
        self.assertTrue(error.startswith("originalLength: "))


if __name__ == "__main__":
    unittest.main()
