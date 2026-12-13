"""No decoded field may take the name of a key the dump gives every frame.

prcdump merges the decoded fields of a record into the object that already holds the frame's own
keys, and writes a `bytes` field as hex under its name plus "Hex". A decoder that emitted "seq"
or "tick" would silently replace the frame's value in the output.
"""

from __future__ import annotations

import unittest

import prcdump
from prc.container import Frame
from prc.records import DECODERS, decode_payload, type_name

from . import prc_encoder as enc
from . import record_samples as S
from .record_samples import CASES

# Spelled out, not taken from prcdump: removing a key there must not weaken this test.
FRAME_KEYS = frozenset({"seq", "t", "tNs", "tick", "frame", "type", "meta", "payloadHex", "payloadLen"})

# Valid payloads for every type that has a decoder. A new decoder needs an entry here; give a
# decoder with optional parts enough samples to reach every field it can emit.
SAMPLES: dict[int, list[bytes]] = {
    enc.STATS: [enc.stats_payload(3, 17, 1, 12, 4, 77, 123456)],
    enc.END: [enc.end_payload("stopped", 5, 1)],
    enc.MARKER: [enc.str_("start")],
    enc.SCENARIO: [enc.str_("scenario-1")],
    enc.CLOCK: [enc.i64(1700000000123)],
    enc.NET_RX: [enc.net_rx_payload(b"\x12\x05\x00\x10"),
                 enc.net_rx_payload(b"", flags=enc.FLAG_CUT | enc.FLAG_WITHHELD, original_length=300)],
    enc.NET_TX: [enc.net_tx_payload(b"\x02\x07\x01", thread=enc.THREAD_NETWORK),
                 enc.net_tx_payload(b"\x80", thread=9, flags=enc.FLAG_CUT, original_length=300)],
    enc.PKT_APPLY_BEGIN: [enc.apply_payload(300)],
    enc.PKT_APPLY_END: [enc.apply_payload(300)],
    **{type_id: [payload] for type_id, (payload, _) in CASES.items()},
}

SAMPLES[enc.AUTO_INPUT] = [payload for payload, _ in S.AUTO_CASES]

# Valid payloads that are not checked for errors when cut short: a cut one can stay valid.
LENIENT_SAMPLES: dict[int, list[bytes]] = {
    enc.AUTO_INPUT: [enc.auto_input_payload(9, 1, b"\x07\x08")],
}

# Payloads that decode with an "_error" but reach a field no valid payload does.
ERROR_SAMPLES: dict[int, list[bytes]] = {
    enc.SESSION_INFO: [enc.session_info_payload("{not json")],
}


def problems(names: tuple[str, ...]) -> list[str]:
    """What is wrong with these field names of one decoder; empty if nothing is."""
    found = []
    for name in names:
        if not isinstance(name, str) or not name:
            found.append(f"{name!r} is not a name")
        elif name in FRAME_KEYS:
            found.append(f"{name!r} is a key of the frame")
        elif name + "Hex" in FRAME_KEYS:
            found.append(f"{name!r} would be written as {name + 'Hex'!r} if it held bytes")
        elif name.endswith("Hex"):
            found.append(f"{name!r} ends in Hex, which marks hex values in the dump")
        elif name.startswith("_"):
            found.append(f"{name!r} starts with an underscore, which is for \"_error\"")
    if len(set(names)) != len(names):
        found.append("a name is declared twice")
    return found


class FieldNamesTest(unittest.TestCase):
    def test_frame_keys_are_the_ones_the_dump_writes(self) -> None:
        self.assertEqual(frozenset(prcdump.FRAME_KEYS), FRAME_KEYS)
        # An undecoded meta record carries every one of them.
        obj = prcdump._frame_object(Frame(0x05, 1, 2, 3, 4, b"\x00", 0), raw_hex=True)
        self.assertEqual(frozenset(obj), FRAME_KEYS)
        # And a decoded one adds nothing but its fields and "_error".
        for type_id, samples in SAMPLES.items():
            for payload in (samples[0], samples[0] + b"\x00", samples[0][:-1]):
                obj = prcdump._frame_object(Frame(type_id, 1, 2, 3, 4, payload, 0), raw_hex=True)
                names = {n + "Hex" for n in DECODERS[type_id].names} | set(DECODERS[type_id].names)
                self.assertLessEqual(set(obj) - names - {"_error"}, FRAME_KEYS)

    def test_the_check_finds_collisions(self) -> None:
        self.assertEqual(problems(("text", "rxSeq", "data", "payloadId", "ticks", "Seq")), [])
        for name in sorted(FRAME_KEYS) + ["payload", "dataHex", "Hex", "_error", "_x", ""]:
            with self.subTest(name=name):
                self.assertEqual(len(problems(("fine", name))), 1)
        self.assertEqual(len(problems(("a", "b", "a"))), 1)

    def test_no_decoder_declares_a_colliding_name(self) -> None:
        for type_id, decoder in DECODERS.items():
            with self.subTest(type=type_name(type_id)):
                self.assertIsInstance(decoder.names, tuple)
                self.assertNotEqual(decoder.names, ())
                self.assertEqual(problems(decoder.names), [])

    def test_decoders_emit_only_the_names_they_declare(self) -> None:
        # The declaration is only worth something if it is true, also for a hand-written
        # decoder: run every decoder on valid, cut and overlong payloads and look at the keys.
        self.assertEqual(set(SAMPLES), set(DECODERS), "every decoder needs a sample payload here")
        for type_id, samples in SAMPLES.items():
            declared = set(DECODERS[type_id].names)
            reached: set[str] = set()
            for payload in samples:
                full = decode_payload(type_id, payload)
                assert full is not None
                self.assertNotIn("_error", full, "the sample itself must be valid")
                reached |= set(full)
                for data in [payload[:cut] for cut in range(len(payload))] + [payload + b"\x00"]:
                    with self.subTest(type=type_name(type_id), payload=data.hex()):
                        out = decode_payload(type_id, data)
                        assert out is not None
                        self.assertIn("_error", out)
                        self.assertLessEqual(set(out) - {"_error"}, declared)
            for payload in LENIENT_SAMPLES.get(type_id, []):
                out = decode_payload(type_id, payload)
                assert out is not None
                self.assertNotIn("_error", out)
                reached |= set(out)
            for payload in ERROR_SAMPLES.get(type_id, []):
                out = decode_payload(type_id, payload)
                assert out is not None
                self.assertIn("_error", out)
                self.assertLessEqual(set(out) - {"_error"}, declared)
                reached |= set(out) - {"_error"}
            with self.subTest(type=type_name(type_id)):
                self.assertEqual(reached, declared, "the samples must reach every declared field")

    def test_the_dump_renames_bytes_fields_only(self) -> None:
        frame = Frame(enc.NET_RX, 1, 2, 3, 4, enc.net_rx_payload(b"\x12\x05"), 0)
        obj = prcdump._frame_object(frame, raw_hex=False)
        self.assertEqual(list(obj), ["seq", "t", "tNs", "tick", "frame", "type", "packetId", "packet",
                                     "cut", "withheld", "originalLength", "dataHex"])
        self.assertEqual(obj["dataHex"], "1205")


if __name__ == "__main__":
    unittest.main()
