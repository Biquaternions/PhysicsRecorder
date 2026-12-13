from __future__ import annotations

import itertools
import os
import tempfile
import unittest
import zlib
from typing import Optional
from unittest import mock

from prc import container
from prc.container import MAX_BODY_LENGTH, Frame, PrcFile
from prc.primitives import FormatError
from prc.records import META_TYPES, RECORD_TYPES, decode_payload, is_meta, type_name

from . import prc_encoder as enc
from .prc_encoder import F

GOLDEN_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "golden")
GOLDEN_PLAIN_FILE = os.path.join(GOLDEN_DIR, "golden-v1-plain.prc")
GOLDEN_DEFLATE_FILE = os.path.join(GOLDEN_DIR, "golden-v1-deflate.prc")

# The golden content as a plain file, checked by hand against docs/FORMAT.md.
GOLDEN_PLAIN_HEX = (
    "50524331" "0100" "0000"
    "d001" "7b227265636f7264696e674964223a2230303030303030302d303030302d343030302d383030302d3030"
    "30303030303030303031222c2263726561746564556e69784d73223a313730303030303030303030302c"
    "226d6f6456657273696f6e223a22676f6c64656e222c227265636f7264536368656d61223a312c227374"
    "617274526561736f6e223a22726f7461746564222c2270726576696f75735265636f7264696e67496422"
    "3a2230303030303030302d303030302d343030302d383030302d303030303030303030303030227d"
    "0c" "12" "01" "d00f" "00" "00" "057374617274"
    "0e" "14" "02" "b817" "00" "01" "7b68e5cf8b010000"
    "17" "13" "03" "c701" "01" "01" "107363656e6172696f2d3120c3bc6ec3af"
    "0e" "7e" "05" "c082d6b907" "14" "ac02" "000102ff"
    "10" "01" "05" "e807" "14" "ac02" "0311010c044dc0c407"
    # AUTO_INPUT: RUN_START, KEY forward released, KEY sprint pressed, AIM, KEY attack click, RUN_END
    "19" "15" "06" "98a0d6b907" "15" "b602" "01" "00" "01" "02" "0c" "14" "01" "00000000" "02" "02" "d804"
    "0d" "15" "07" "c801" "15" "b602" "01" "01" "01" "01" "00" "01"
    "0d" "15" "08" "c801" "15" "b602" "01" "01" "01" "07" "01" "01"
    "1c" "15" "09" "c801" "16" "b702" "01" "02" "01" "d804" "0000b5c2" "00004441" "00003444" "0000c0bf"
    "10" "15" "0a" "a8a3d6b907" "29" "d804" "01" "01" "01" "08" "02" "01"
    "20" "15" "0b" "80a8d6b907" "36" "a006" "01" "03" "01" "02" "117265636f7264696e672073746f70706564"
    "0b" "12" "0c" "80a8d6b907" "64" "f02e" "00"
    "11" "02" "0c" "c801" "64" "f02e" "0773746f70706564" "0b01"
)

# Body offsets of the golden frames, from the lengths above.
GOLDEN_OFFSETS = (0, 13, 28, 52, 67, 84, 110, 124, 138, 167, 184, 217, 229)
GOLDEN_BODY_LENGTH = 247


class TempFiles(unittest.TestCase):
    """Writes test files into a directory that lives as long as the test class."""

    _dir: tempfile.TemporaryDirectory
    _count = 0

    @classmethod
    def setUpClass(cls) -> None:
        cls._dir = tempfile.TemporaryDirectory(prefix="prc-test-")

    @classmethod
    def tearDownClass(cls) -> None:
        cls._dir.cleanup()

    def write(self, data: bytes) -> str:
        TempFiles._count += 1
        path = os.path.join(self._dir.name, f"{TempFiles._count}.prc")
        with open(path, "wb") as fh:
            fh.write(data)
        return path

    def read(self, data: bytes) -> tuple[list[Frame], bool, bool]:
        """Returns (frames, truncated, clean_end) of a file with these bytes."""
        with PrcFile.open(self.write(data)) as f:
            frames = list(f.frames())
            return frames, f.truncated, f.clean_end

    def read_until_error(self, data: bytes) -> list[Frame]:
        """Reads a file whose body is corrupt: returns the frames yielded before the FormatError."""
        frames = []
        with PrcFile.open(self.write(data)) as f:
            with self.assertRaises(FormatError):
                for frame in f.frames():
                    frames.append(frame)
        return frames

    def assert_frames(self, actual: list[Frame], expected: list[F]) -> None:
        """Compares everything but the offsets."""
        self.assertEqual([F(a.type_id, a.seq, a.t_ns, a.tick, a.frame, a.payload) for a in actual],
                         list(expected))


VARIED_FRAMES = [
    F(0x12, 1, 0, 0, 0, b""),
    F(0x30, 2, 1, 0, 0, b"\x00"),
    F(0x00, 127, 127, 127, 127, bytes(range(256))),
    F(0xFF, 128, 128, 128, 128, bytes(200_000)),  # spans several read chunks
    F(0x31, 129, 100, 129, 300, b"abc"),  # negative dtNanos
    F(0x01, 129, 100, 129, 300, enc.stats_payload(0, 0, 0, 0, 5, 200_500, 0)),
    F(0x50, 2**32, 2**40, 2**21, 2**28, os.urandom(70_000)),
    F(0x51, 2**63, 2**62, 2**32 - 1, 2**32, b"\xff" * 127),
    F(0x52, 2**64 - 2, -5, 2**63, 2**64 - 1, b"\xff" * 128),  # t goes negative
    F(0x7E, 2**64 - 1, 2**63 - 6, 2**64 - 1, 0, b"x"),
    F(0x02, 2**64 - 1, 2**63 - 1, 2**64 - 1, 0, enc.end_payload("stopped", 9, 0)),
]


class RoundTripTest(TempFiles):
    def check(self, compressed: bool) -> None:
        data = enc.build_file(enc.GOLDEN_HEADER, VARIED_FRAMES, compressed=compressed)
        with PrcFile.open(self.write(data)) as f:
            self.assertEqual(f.format_version, 1)
            self.assertEqual(f.compressed, compressed)
            self.assertEqual(f.header_raw, enc.GOLDEN_HEADER)
            frames = list(f.frames())
            self.assertFalse(f.truncated)
            self.assertTrue(f.clean_end)
        self.assert_frames(frames, VARIED_FRAMES)
        lengths = [len(b) for b in enc.encode_frames(VARIED_FRAMES)]
        self.assertEqual([fr.offset for fr in frames], list(itertools.accumulate([0] + lengths[:-1])))
        for fr in frames:
            self.assertIs(type(fr.payload), bytes)

    def test_plain(self) -> None:
        self.check(False)

    def test_compressed(self) -> None:
        self.check(True)

    def test_frames_can_be_iterated_again_and_interleaved(self) -> None:
        data = enc.build_file(enc.GOLDEN_HEADER, VARIED_FRAMES, compressed=True)
        with PrcFile.open(self.write(data)) as f:
            first = list(f.frames())
            self.assertEqual(list(f.frames()), first)
            pairs = list(zip(f.frames(), f.frames()))
            self.assertEqual([a for a, _ in pairs], first)
            self.assertEqual([b for _, b in pairs], first)

    def test_header_longer_than_one_read_chunk(self) -> None:
        header = '{"pad":"' + "é" * 100_000 + '","recordSchema":1}'
        data = enc.build_file(header, enc.GOLDEN_FRAMES)
        with PrcFile.open(self.write(data)) as f:
            self.assertEqual(f.header_raw, header)
            self.assertEqual(f.header["recordSchema"], 1)
            self.assert_frames(list(f.frames()), list(enc.GOLDEN_FRAMES))

    def test_empty_body(self) -> None:
        self.assertEqual(self.read(enc.file_header("{}")), ([], False, False))
        # Compressed: no zlib stream at all, an unfinished one, a finished one.
        self.assertEqual(self.read(enc.file_header("{}", True)), ([], True, False))
        started = zlib.compressobj().flush(zlib.Z_SYNC_FLUSH)
        self.assertEqual(self.read(enc.file_header("{}", True) + started), ([], True, False))
        self.assertEqual(self.read(enc.file_header("{}", True) + zlib.compress(b"")), ([], False, False))

    def test_frames_after_end_are_still_yielded(self) -> None:
        frames = list(enc.GOLDEN_FRAMES) + [F(0x12, 7, 6_000_000_000, 120, 7000, enc.str_("late"))]
        for compressed in (False, True):
            with self.subTest(compressed=compressed):
                got, truncated, clean_end = self.read(
                    enc.build_file(enc.GOLDEN_HEADER, frames, compressed=compressed))
                self.assert_frames(got, frames)
                self.assertFalse(truncated)
                self.assertFalse(clean_end)

    def test_close(self) -> None:
        path = self.write(enc.golden_plain())
        f = PrcFile.open(path)
        f.close()
        with self.assertRaises(ValueError):
            next(f.frames())
        with PrcFile.open(path) as g:
            pass
        with self.assertRaises(ValueError):
            next(g.frames())


class GoldenTest(TempFiles):
    def check(self, path: str, compressed: bool) -> None:
        with PrcFile.open(path) as f:
            self.assertEqual(f.format_version, 1)
            self.assertEqual(f.compressed, compressed)
            self.assertEqual(f.header_raw, enc.GOLDEN_HEADER)
            self.assertEqual(f.header, {
                "recordingId": "00000000-0000-4000-8000-000000000001",
                "createdUnixMs": 1700000000000,
                "modVersion": "golden",
                "recordSchema": 1,
                "startReason": "rotated",
                "previousRecordingId": "00000000-0000-4000-8000-000000000000",
            })
            frames = list(f.frames())
            self.assertFalse(f.truncated)
            self.assertTrue(f.clean_end)
        # Spelled out, not taken from the encoder's table.
        self.assertEqual(
            [(type_name(fr.type_id), fr.seq, fr.t_ns, fr.tick, fr.frame) for fr in frames],
            [
                ("MARKER", 1, 1000, 0, 0),
                ("CLOCK", 2, 2500, 0, 1),
                ("SCENARIO", 3, 2400, 1, 1),
                ("UNKNOWN_0x7E", 5, 1_000_000_000, 20, 300),
                ("STATS", 5, 1_000_000_500, 20, 300),
                ("AUTO_INPUT", 6, 2_000_000_000, 21, 310),
                ("AUTO_INPUT", 7, 2_000_000_100, 21, 310),
                ("AUTO_INPUT", 8, 2_000_000_200, 21, 310),
                ("AUTO_INPUT", 9, 2_000_000_300, 22, 311),
                ("AUTO_INPUT", 10, 3_000_000_000, 41, 600),
                ("AUTO_INPUT", 11, 4_000_000_000, 54, 800),
                ("MARKER", 12, 5_000_000_000, 100, 6000),
                ("END", 12, 5_000_000_100, 100, 6000),
            ])
        self.assertEqual([fr.type_id for fr in frames],
                         [0x12, 0x14, 0x13, 0x7E, 0x01] + [0x15] * 6 + [0x12, 0x02])
        self.assertEqual([decode_payload(fr.type_id, fr.payload) for fr in frames], [
            {"text": "start"},
            {"unixMs": 1700000000123},
            {"name": "scenario-1 ünï"},
            None,
            {"queueDepth": 3, "maxQueueDepth": 17, "droppedRecords": 1, "droppedBytes": 12,
             "recordsWritten": 4, "bytesWritten": 77, "oldestAgeNanos": 123456},
            {"version": 1, "event": "RUN_START", "runId": 1, "count": 2, "cadenceTicks": 12,
             "startTicks": 20, "aimMode": "lock", "aimOffsetDeg": 0.0, "sprintMode": "reset",
             "resetLeadTicks": 2, "targetId": 300},
            {"version": 1, "event": "KEY", "runId": 1, "binding": "forward", "action": "released",
             "clickIndex": 1},
            {"version": 1, "event": "KEY", "runId": 1, "binding": "sprint", "action": "pressed",
             "clickIndex": 1},
            {"version": 1, "event": "AIM", "runId": 1, "targetId": 300, "yaw": -90.5, "pitch": 12.25,
             "fromYaw": 720.0, "fromPitch": -1.5},
            {"version": 1, "event": "KEY", "runId": 1, "binding": "attack", "action": "click",
             "clickIndex": 1},
            {"version": 1, "event": "RUN_END", "runId": 1, "clicksDone": 2,
             "reason": "recording stopped"},
            {"text": ""},
            {"reason": "stopped", "recordsWritten": 11, "droppedRecords": 1},
        ])
        self.assertEqual(frames[3].payload, bytes([0x00, 0x01, 0x02, 0xFF]))
        self.assertEqual(tuple(fr.offset for fr in frames), GOLDEN_OFFSETS)
        self.assert_frames(frames, list(enc.GOLDEN_FRAMES))

    def test_encoder_output_is_the_hand_checked_bytes(self) -> None:
        self.assertEqual(enc.golden_plain().hex(), GOLDEN_PLAIN_HEX)

    def test_encoder_decoded_table_matches(self) -> None:
        self.assertEqual(
            [decode_payload(f.type_id, f.payload) for f in enc.GOLDEN_FRAMES], list(enc.GOLDEN_DECODED))

    def test_built_plain(self) -> None:
        self.check(self.write(enc.golden_plain()), False)

    def test_built_deflate(self) -> None:
        self.check(self.write(enc.golden_deflate()), True)

    @unittest.skipUnless(os.path.exists(GOLDEN_PLAIN_FILE), "golden-v1-plain.prc not generated yet")
    def test_java_plain(self) -> None:
        self.check(GOLDEN_PLAIN_FILE, False)
        with open(GOLDEN_PLAIN_FILE, "rb") as fh:
            self.assertEqual(fh.read().hex(), enc.golden_plain().hex())

    @unittest.skipUnless(os.path.exists(GOLDEN_DEFLATE_FILE), "golden-v1-deflate.prc not generated yet")
    def test_java_deflate(self) -> None:
        self.check(GOLDEN_DEFLATE_FILE, True)


class TruncationTest(TempFiles):
    def test_plain_cut_at_every_length(self) -> None:
        data = enc.golden_plain()
        body_start = len(data) - GOLDEN_BODY_LENGTH
        self.assertEqual(body_start, len(enc.file_header(enc.GOLDEN_HEADER)))
        frame_ends = GOLDEN_OFFSETS[1:] + (GOLDEN_BODY_LENGTH,)
        for cut in range(body_start, len(data) + 1):
            with self.subTest(cut=cut):
                body = cut - body_start
                complete = sum(1 for end in frame_ends if end <= body)
                frames, truncated, clean_end = self.read(data[:cut])
                self.assert_frames(frames, list(enc.GOLDEN_FRAMES[:complete]))
                self.assertEqual(truncated, body != 0 and body not in frame_ends)
                self.assertEqual(clean_end, cut == len(data))

    def test_header_cut_at_every_length(self) -> None:
        data = enc.golden_plain()
        body_start = len(data) - GOLDEN_BODY_LENGTH
        for cut in range(body_start):
            with self.subTest(cut=cut):
                with self.assertRaises(FormatError):
                    PrcFile.open(self.write(data[:cut]))

    def test_compressed_cut_at_every_length(self) -> None:
        data = enc.golden_deflate()
        body_start = len(enc.file_header(enc.GOLDEN_HEADER, True))
        for cut in range(body_start, len(data) + 1):
            with self.subTest(cut=cut):
                frames, truncated, clean_end = self.read(data[:cut])
                self.assert_frames(frames, list(enc.GOLDEN_FRAMES[:len(frames)]))
                # Anything short of the complete stream, trailer included, counts as truncated.
                self.assertEqual(truncated, cut != len(data))
                self.assertEqual(clean_end, len(frames) == len(enc.GOLDEN_FRAMES))
        self.assertEqual(len(self.read(data)[0]), len(enc.GOLDEN_FRAMES))

    def test_compressed_with_sync_flushes_cut_at_every_length(self) -> None:
        head = enc.file_header(enc.GOLDEN_HEADER, True)
        encoded = enc.encode_frames(enc.GOLDEN_FRAMES)
        for finish in (True, False):
            body, flushed_at = enc.deflate_body(
                encoded, sync_flush_after=range(len(encoded)), finish=finish)
            data = head + body
            last_cut = len(data)
            for cut in range(len(head), last_cut + 1):
                with self.subTest(finish=finish, cut=cut):
                    frames, truncated, clean_end = self.read(data[:cut])
                    self.assert_frames(frames, list(enc.GOLDEN_FRAMES[:len(frames)]))
                    self.assertEqual(truncated, not (finish and cut == last_cut))
                    self.assertEqual(clean_end, len(frames) == len(encoded))
                    stream_len = cut - len(head)
                    # Every frame flushed at or before the cut is there, and no frame beyond the
                    # one being written when the cut happened.
                    flushed = sum(1 for at in flushed_at.values() if at <= stream_len)
                    self.assertGreaterEqual(len(frames), flushed)
                    self.assertLessEqual(len(frames), min(flushed + 1, len(encoded)))
            for index, at in flushed_at.items():
                with self.subTest(finish=finish, flushed_frame=index):
                    frames, truncated, _ = self.read(data[:len(head) + at])
                    self.assertEqual(len(frames), index + 1)
                    self.assertEqual(truncated, not (finish and len(head) + at == last_cut))

    def test_compressed_cut_at_every_length_with_small_inflate_pieces(self) -> None:
        # With the output of one inflate call capped this low, a call often fills its piece
        # exactly when the input runs out, with more output still pending inside zlib.
        frames = [F(0x30, i + 1, i * 10, i, i, bytes(40 + i) + bytes([i])) for i in range(40)]
        encoded = enc.encode_frames(frames)
        ends = list(itertools.accumulate(len(b) for b in encoded))
        head = enc.file_header("{}", True)
        body, _ = enc.deflate_body(encoded, level=9)
        with mock.patch.object(container, "_INFLATE_CHUNK", 16):
            for cut in range(len(body) + 1):
                with self.subTest(cut=cut):
                    inflatable = len(zlib.decompressobj().decompress(body[:cut]))
                    got, truncated, _ = self.read(head + body[:cut])
                    self.assertEqual(len(got), sum(1 for end in ends if end <= inflatable))
                    self.assertEqual(truncated, cut != len(body))
            self.assert_frames(self.read(head + body)[0], frames)

    def test_unfinished_stream_without_flush(self) -> None:
        # Whatever the compressor has emitted so far inflates; nothing raises.
        many = [F(0x30, i + 1, i * 1000, i, i, os.urandom(50)) for i in range(5000)]
        data = enc.build_file(enc.GOLDEN_HEADER, many, compressed=True, finish=False)
        frames, truncated, clean_end = self.read(data)
        self.assertGreater(len(frames), 0)
        self.assertLess(len(frames), len(many))
        self.assert_frames(frames, many[:len(frames)])
        self.assertTrue(truncated)
        self.assertFalse(clean_end)

    def test_cut_inside_a_long_length_prefix_or_large_frame(self) -> None:
        big = F(0x50, 1, 5, 0, 0, bytes(300_000))
        after = F(0x12, 2, 6, 0, 0, enc.str_("after"))
        head = enc.file_header("{}")
        first, second = enc.encode_frames([big, after])
        self.assertEqual(len(enc.uvarint(len(first) - 3)), 3)  # three-byte length prefix
        for cut in (1, 2, 3, 4, 70_000, len(first) - 1):
            with self.subTest(cut=cut):
                self.assertEqual(self.read(head + first[:cut]), ([], True, False))
        frames, truncated, _ = self.read(head + first + second[:-1])
        self.assert_frames(frames, [big])
        self.assertTrue(truncated)
        frames, truncated, _ = self.read(head + first + second)
        self.assert_frames(frames, [big, after])
        self.assertFalse(truncated)


class CorruptionTest(TempFiles):
    GOOD = list(enc.GOLDEN_FRAMES[:3])

    def good_body(self) -> bytes:
        return b"".join(enc.encode_frames(self.GOOD))

    def assert_open_fails(self, data: bytes, message: str) -> None:
        with self.assertRaisesRegex(FormatError, message):
            PrcFile.open(self.write(data))

    def assert_body_fails_after_good_frames(self, bad: bytes) -> None:
        for compressed in (False, True):
            with self.subTest(compressed=compressed):
                body = self.good_body() + bad
                if compressed:
                    body = zlib.compress(body)
                frames = self.read_until_error(enc.file_header("{}", compressed) + body)
                self.assert_frames(frames, self.GOOD)

    def test_bad_magic(self) -> None:
        self.assert_open_fails(enc.file_header("{}", magic=b"PRC2"), "magic")
        self.assert_open_fails(enc.file_header("{}", magic=b"prc1"), "magic")
        self.assert_open_fails(b"", "magic")
        self.assert_open_fails(b"PRC", "magic")

    def test_unsupported_version(self) -> None:
        self.assert_open_fails(enc.file_header("{}", version=2), "version 2")
        self.assert_open_fails(enc.file_header("{}", version=0), "version 0")

    def test_unknown_flag_bit(self) -> None:
        for flags in (0x0002, 0x0003, 0x8000, 0x8001):
            with self.subTest(flags=flags):
                self.assert_open_fails(enc.file_header("{}", flags=flags), "flag")

    def test_header_length_beyond_the_file(self) -> None:
        fixed = b"PRC1\x01\x00\x00\x00"
        self.assert_open_fails(fixed + enc.uvarint(3) + b"{}", "header")
        self.assert_open_fails(fixed + enc.uvarint(2**40) + b"{}", "header")
        self.assert_open_fails(fixed + enc.uvarint(2**64 - 1) + b"{}", "header")
        self.assert_open_fails(fixed, "header")
        self.assert_open_fails(fixed + b"\x80", "header")
        self.assert_open_fails(b"PRC1\x01\x00\x00", "header")

    def test_header_content(self) -> None:
        fixed = b"PRC1\x01\x00\x00\x00"
        self.assert_open_fails(fixed + enc.bytes_(b'{"a":\xff}'), "UTF-8")
        self.assert_open_fails(fixed + enc.str_('{"a":'), "JSON")
        self.assert_open_fails(fixed + enc.str_(""), "JSON")
        self.assert_open_fails(fixed + enc.str_("[1]"), "object")
        self.assert_open_fails(fixed + b"\xff" * 10 + b"\x01{}", "")  # 11-byte header length

    def test_body_length_17_mib(self) -> None:
        self.assert_body_fails_after_good_frames(enc.uvarint(17 * 1024 * 1024) + bytes(100))
        # Even when nothing follows: this is not a truncated frame.
        self.assert_body_fails_after_good_frames(enc.uvarint(17 * 1024 * 1024))
        self.assert_body_fails_after_good_frames(enc.uvarint(MAX_BODY_LENGTH + 1) + bytes(100))
        self.assert_body_fails_after_good_frames(enc.uvarint(2**64 - 1) + bytes(100))

    def test_body_length_of_exactly_16_mib_is_valid(self) -> None:
        payload = bytes(MAX_BODY_LENGTH - 5)
        frame = enc.frame_bytes(0x50, 1, 0, 0, 0, payload)
        self.assertEqual(frame[:4], enc.uvarint(MAX_BODY_LENGTH))
        for compressed in (False, True):
            with self.subTest(compressed=compressed):
                body = zlib.compress(frame, 1) if compressed else frame
                frames, truncated, _ = self.read(enc.file_header("{}", compressed) + body)
                self.assertEqual(len(frames), 1)
                self.assertEqual(len(frames[0].payload), len(payload))
                self.assertFalse(truncated)

    def test_body_length_smaller_than_the_fixed_fields(self) -> None:
        for length in (0, 1, 4):
            with self.subTest(length=length):
                self.assert_body_fails_after_good_frames(enc.uvarint(length) + bytes(8))
                self.assert_body_fails_after_good_frames(enc.uvarint(length))

    def test_fields_run_past_body_length(self) -> None:
        # bodyLength 5, but seq alone takes two bytes; then one where they run off the file.
        self.assert_body_fails_after_good_frames(bytes.fromhex("05" "12" "8001" "00" "00" "00" "0000"))
        self.assert_body_fails_after_good_frames(bytes.fromhex("05" "12" "00" "00" "00" "ff"))
        self.assert_body_fails_after_good_frames(bytes.fromhex("05" "12" "ff" "ff" "ff" "ff"))

    def test_overlong_varints_in_a_frame(self) -> None:
        eleven = "80" * 10 + "01"
        too_big = "ff" * 9 + "02"
        for bad in (eleven, too_big):
            for position in range(4):
                with self.subTest(varint=bad, field=position):
                    fields = ["01"] * 4
                    fields[position] = bad
                    body = bytes.fromhex("12" + "".join(fields) + "00" * 8)
                    self.assert_body_fails_after_good_frames(enc.uvarint(len(body)) + body)
        # The length prefix itself.
        self.assert_body_fails_after_good_frames(bytes.fromhex("80" * 10 + "01") + bytes(20))

    def test_largest_valid_varints_in_a_frame(self) -> None:
        body = bytes.fromhex("12" + "ff" * 9 + "01" + "00" + "ff" * 9 + "01" + "ff" * 9 + "01")
        frames, _, _ = self.read(enc.file_header("{}") + enc.uvarint(len(body)) + body)
        self.assertEqual((frames[0].seq, frames[0].tick, frames[0].frame, frames[0].payload),
                         (2**64 - 1, 2**64 - 1, 2**64 - 1, b""))

    def test_garbage_in_the_middle_of_a_zlib_stream(self) -> None:
        head = enc.file_header(enc.GOLDEN_HEADER, True)
        encoded = enc.encode_frames(enc.GOLDEN_FRAMES)
        body, flushed_at = enc.deflate_body(encoded, sync_flush_after=range(len(encoded)))
        cut = flushed_at[3]
        # After a sync flush the stream is byte-aligned; 0xFF there starts a block of the
        # reserved type 3.
        frames = self.read_until_error(head + body[:cut] + b"\xff" * 64 + body[cut:])
        self.assert_frames(frames, list(enc.GOLDEN_FRAMES[:4]))

    def test_zlib_header_is_garbage(self) -> None:
        self.assertEqual(self.read_until_error(enc.file_header("{}", True) + b"\x00\x01\x02\x03"), [])
        # A plain body in a file flagged as compressed.
        self.assertEqual(self.read_until_error(enc.file_header("{}", True) + self.good_body()), [])

    def test_zlib_checksum_mismatch(self) -> None:
        data = bytearray(enc.golden_deflate())
        data[-1] ^= 0xFF
        self.assert_frames(self.read_until_error(bytes(data)), list(enc.GOLDEN_FRAMES))

    def test_data_after_the_zlib_stream(self) -> None:
        frames = self.read_until_error(enc.golden_deflate() + b"\x00")
        self.assert_frames(frames, list(enc.GOLDEN_FRAMES))
        frames = self.read_until_error(enc.golden_deflate() + bytes(200_000))
        self.assert_frames(frames, list(enc.GOLDEN_FRAMES))

    def test_data_after_the_zlib_stream_on_a_read_boundary(self) -> None:
        stream = zlib.compress(b"".join(enc.encode_frames(enc.GOLDEN_FRAMES)))
        fixed = len(enc.file_header('{"pad":""}', True)) + 2  # the length prefix grows to 3 bytes
        header = '{"pad":"' + "x" * (64 * 1024 - fixed - len(stream)) + '"}'
        data = enc.file_header(header, True) + stream
        self.assertEqual(len(data), 64 * 1024)
        self.assert_frames(self.read(data)[0], list(enc.GOLDEN_FRAMES))
        self.assert_frames(self.read_until_error(data + b"\x00"), list(enc.GOLDEN_FRAMES))

    def test_compressed_flag_missing(self) -> None:
        # A zlib body in a file flagged as plain: 0x78 is read as a bodyLength of 120.
        data = enc.file_header("{}") + zlib.compress(self.good_body() * 50)
        with PrcFile.open(self.write(data)) as f:
            try:
                list(f.frames())
            except FormatError:
                pass  # either outcome is acceptable, as long as nothing else is raised


def synthetic(i: int) -> F:
    # The multiplication scrambles the payload enough that the compressed file stays large.
    return F(0x30 + i % 3, i + 1 + i // 1000, i * 50_000 - (i % 7) * 80_000, i // 10, i // 3,
             (i * 0x9E3779B97F4A7C15 % 2**64).to_bytes(8, "little") * (i % 6))


class LargeFileTest(TempFiles):
    N = 200_000

    def check(self, compressed: bool) -> None:
        data = enc.build_file(
            enc.GOLDEN_HEADER, (synthetic(i) for i in range(self.N)), compressed=compressed,
            sync_flush_after=range(0, self.N, 5000))
        path = self.write(data)
        del data
        count = 0
        with PrcFile.open(path) as f:
            frames = f.frames()
            first = next(frames)
            self.assert_frames([first], [synthetic(0)])
            # Streaming: the first frame costs one read chunk, not the file.
            self.assertLessEqual(f._fh.tell(), f.body_offset + 64 * 1024)
            self.assertGreater(os.path.getsize(path), 20 * 64 * 1024)
            count = 1
            offset = first.offset
            for fr in frames:
                expected = synthetic(count)
                if (fr.type_id, fr.seq, fr.t_ns, fr.tick, fr.frame, fr.payload) != expected:
                    self.fail(f"frame {count}: {fr} != {expected}")
                if fr.offset <= offset:
                    self.fail(f"frame {count}: offset {fr.offset} not above {offset}")
                offset = fr.offset
                count += 1
            self.assertFalse(f.truncated)
            self.assertFalse(f.clean_end)
        self.assertEqual(count, self.N)

    def test_plain(self) -> None:
        self.check(False)

    def test_compressed(self) -> None:
        self.check(True)

    def test_highly_compressible_body(self) -> None:
        # 48 MiB of body in a few dozen KiB of file: inflating a read chunk in one piece would
        # give it all at once, and each frame spans many pieces.
        payload = bytes(1024 * 1024)
        frames = [F(0x50, i + 1, i, i, i, payload) for i in range(48)]
        data = enc.build_file("{}", frames, compressed=True)
        self.assertLess(len(data), 64 * 1024)
        count = 0
        with PrcFile.open(self.write(data)) as f:
            for fr in f.frames():
                self.assertEqual((fr.seq, fr.t_ns, len(fr.payload)), (count + 1, count, len(payload)))
                count += 1
            self.assertFalse(f.truncated)
        self.assertEqual(count, len(frames))

    def test_plain_frames_larger_than_a_read_chunk(self) -> None:
        frames = [F(0x50, i + 1, i, i, i, bytes([i]) * (150_000 + i * 7919)) for i in range(30)]
        got, truncated, _ = self.read(enc.build_file("{}", frames))
        self.assert_frames(got, frames)
        self.assertFalse(truncated)


class RecordsTest(unittest.TestCase):
    def test_type_table(self) -> None:
        self.assertEqual(len(RECORD_TYPES), 27)
        self.assertEqual(RECORD_TYPES[0x01], "STATS")
        self.assertEqual(RECORD_TYPES[0x14], "CLOCK")
        self.assertEqual(RECORD_TYPES[0x16], "SESSION_INFO")
        self.assertEqual(RECORD_TYPES[0x45], "ATTACK_RESULT")
        self.assertEqual(RECORD_TYPES[0x54], "PKT_APPLY_END")
        # Retired ids have no name.
        self.assertNotIn(0x35, RECORD_TYPES)
        self.assertNotIn(0x52, RECORD_TYPES)
        self.assertEqual(len(set(RECORD_TYPES.values())), len(RECORD_TYPES))
        self.assertEqual(META_TYPES, frozenset({0x01, 0x02}))
        self.assertIsInstance(META_TYPES, frozenset)

    def test_type_name(self) -> None:
        self.assertEqual(type_name(0x12), "MARKER")
        self.assertEqual(type_name(0x7E), "UNKNOWN_0x7E")
        self.assertEqual(type_name(0x00), "UNKNOWN_0x00")
        self.assertEqual(type_name(0x0A), "UNKNOWN_0x0A")
        self.assertEqual(type_name(0x35), "UNKNOWN_0x35")
        self.assertEqual(type_name(0x52), "UNKNOWN_0x52")

    def test_is_meta(self) -> None:
        self.assertEqual([t for t in range(256) if is_meta(t)], list(range(0x01, 0x10)))
        self.assertTrue(all(is_meta(t) for t in META_TYPES))

    def test_types_without_a_decoder(self) -> None:
        for type_id in (0x00, 0x35, 0x52, 0x7E, 0xFF):
            self.assertIsNone(decode_payload(type_id, b"\x01\x02"))

    def decode_error(self, type_id: int, payload: bytes) -> tuple[dict, str]:
        out: Optional[dict] = decode_payload(type_id, payload)
        assert out is not None
        self.assertIn("_error", out)
        error = out.pop("_error")
        self.assertIsInstance(error, str)
        return out, error

    def test_short_payload_keeps_the_fields_read(self) -> None:
        stats = enc.stats_payload(3, 17, 1, 12, 4, 77, 123456)
        fields, error = self.decode_error(0x01, stats[:4])
        self.assertEqual(fields, {"queueDepth": 3, "maxQueueDepth": 17, "droppedRecords": 1,
                                  "droppedBytes": 12})
        self.assertIn("recordsWritten", error)
        self.assertEqual(self.decode_error(0x01, b"")[0], {})
        fields, error = self.decode_error(0x02, enc.str_("stopped") + b"\x05")
        self.assertEqual(fields, {"reason": "stopped", "recordsWritten": 5})
        self.assertIn("droppedRecords", error)
        self.assertEqual(self.decode_error(0x12, b"\x05sta")[0], {})
        self.assertEqual(self.decode_error(0x14, bytes(7))[0], {})

    def test_every_cut_of_every_golden_payload(self) -> None:
        for frame, full in zip(enc.GOLDEN_FRAMES, enc.GOLDEN_DECODED):
            if full is None:
                continue
            for cut in range(len(frame.payload)):
                with self.subTest(type=type_name(frame.type_id), cut=cut):
                    fields, _ = self.decode_error(frame.type_id, frame.payload[:cut])
                    self.assertEqual(list(fields.items()), list(full.items())[:len(fields)])

    def test_unread_bytes(self) -> None:
        fields, error = self.decode_error(0x14, enc.i64(42) + b"\x00\x00")
        self.assertEqual(fields, {"unixMs": 42})
        self.assertIn("2 unread", error)
        fields, error = self.decode_error(0x12, enc.str_("x") + b"\x00")
        self.assertEqual(fields, {"text": "x"})

    def test_invalid_data(self) -> None:
        fields, error = self.decode_error(0x13, b"\x02\xff\xfe")
        self.assertEqual(fields, {})
        self.assertIn("UTF-8", error)
        fields, error = self.decode_error(0x01, b"\x01" + b"\x80" * 10 + b"\x01")
        self.assertEqual(fields, {"queueDepth": 1})

    def test_clock_is_signed(self) -> None:
        self.assertEqual(decode_payload(0x14, enc.i64(-1)), {"unixMs": -1})


if __name__ == "__main__":
    unittest.main()
