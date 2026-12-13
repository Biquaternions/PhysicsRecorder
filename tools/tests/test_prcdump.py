from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from typing import Sequence

import prcdump

from . import prc_encoder as enc
from .prc_encoder import F

PRCDUMP = os.path.abspath(prcdump.__file__)

GOLDEN_NDJSON = [
    '{"seq":1,"t":1e-06,"tNs":1000,"tick":0,"frame":0,"type":"MARKER","text":"start"}',
    '{"seq":2,"t":2.5e-06,"tNs":2500,"tick":0,"frame":1,"type":"CLOCK","unixMs":1700000000123}',
    '{"seq":3,"t":2.4e-06,"tNs":2400,"tick":1,"frame":1,"type":"SCENARIO","name":"scenario-1 ünï"}',
    '{"seq":5,"t":1.0,"tNs":1000000000,"tick":20,"frame":300,"type":"UNKNOWN_0x7E",'
    '"payloadHex":"000102ff","payloadLen":4}',
    '{"seq":5,"t":1.0000005,"tNs":1000000500,"tick":20,"frame":300,"type":"STATS","queueDepth":3,'
    '"maxQueueDepth":17,"droppedRecords":1,"droppedBytes":12,"recordsWritten":4,"bytesWritten":77,'
    '"oldestAgeNanos":123456,"meta":true}',
    '{"seq":6,"t":2.0,"tNs":2000000000,"tick":21,"frame":310,"type":"AUTO_INPUT","version":1,'
    '"event":"RUN_START","runId":1,"count":2,"cadenceTicks":12,"startTicks":20,"aimMode":"lock",'
    '"aimOffsetDeg":0.0,"sprintMode":"reset","resetLeadTicks":2,"targetId":300}',
    '{"seq":7,"t":2.0000001,"tNs":2000000100,"tick":21,"frame":310,"type":"AUTO_INPUT","version":1,'
    '"event":"KEY","runId":1,"binding":"forward","action":"released","clickIndex":1}',
    '{"seq":8,"t":2.0000002,"tNs":2000000200,"tick":21,"frame":310,"type":"AUTO_INPUT","version":1,'
    '"event":"KEY","runId":1,"binding":"sprint","action":"pressed","clickIndex":1}',
    '{"seq":9,"t":2.0000003,"tNs":2000000300,"tick":22,"frame":311,"type":"AUTO_INPUT","version":1,'
    '"event":"AIM","runId":1,"targetId":300,"yaw":-90.5,"pitch":12.25,"fromYaw":720.0,'
    '"fromPitch":-1.5}',
    '{"seq":10,"t":3.0,"tNs":3000000000,"tick":41,"frame":600,"type":"AUTO_INPUT","version":1,'
    '"event":"KEY","runId":1,"binding":"attack","action":"click","clickIndex":1}',
    '{"seq":11,"t":4.0,"tNs":4000000000,"tick":54,"frame":800,"type":"AUTO_INPUT","version":1,'
    '"event":"RUN_END","runId":1,"clicksDone":2,"reason":"recording stopped"}',
    '{"seq":12,"t":5.0,"tNs":5000000000,"tick":100,"frame":6000,"type":"MARKER","text":""}',
    '{"seq":12,"t":5.0000001,"tNs":5000000100,"tick":100,"frame":6000,"type":"END","reason":"stopped",'
    '"recordsWritten":11,"droppedRecords":1,"meta":true}',
]


class CliTest(unittest.TestCase):
    _dir: tempfile.TemporaryDirectory

    @classmethod
    def setUpClass(cls) -> None:
        cls._dir = tempfile.TemporaryDirectory(prefix="prcdump-test-")
        cls.plain = cls.write("golden-plain.prc", enc.golden_plain())
        cls.deflate = cls.write("golden-deflate.prc", enc.golden_deflate())

    @classmethod
    def tearDownClass(cls) -> None:
        cls._dir.cleanup()

    @classmethod
    def write(cls, name: str, data: bytes) -> str:
        path = os.path.join(cls._dir.name, name)
        with open(path, "wb") as fh:
            fh.write(data)
        return path

    def run_cli(self, *argv: str) -> tuple[int, str, str]:
        """Runs main() in-process; returns (exit code, stdout, stderr)."""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = prcdump.main(list(argv))
            except SystemExit as e:  # argparse
                code = e.code
        self.assertIsInstance(code, int)
        self.assertNotIn("Traceback", err.getvalue())
        return code, out.getvalue(), err.getvalue()

    def dump(self, *argv: str) -> list[str]:
        code, out, err = self.run_cli(*argv)
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(out == "" or out.endswith("\n"))
        return out.splitlines()

    def seqs_and_types(self, lines: Sequence[str]) -> list[tuple[int, str]]:
        return [(o["seq"], o["type"]) for o in map(json.loads, lines)]

    def summary(self, path: str, code: int = 0) -> dict[str, str]:
        """Runs --summary and returns its `label: value` lines as a dict."""
        actual, out, err = self.run_cli(path, "--summary")
        self.assertEqual(actual, code)
        if code == 0:
            self.assertEqual(err, "")
        self.text = out
        result = {}
        for line in out.splitlines():
            label, sep, value = line.partition(":")
            if sep and not line.startswith(" "):
                result[label] = value.strip()
        return result


class DumpTest(CliTest):
    def test_golden_ndjson(self) -> None:
        self.assertEqual(self.dump(self.plain), GOLDEN_NDJSON)
        self.assertEqual(self.dump(self.deflate), GOLDEN_NDJSON)
        self.assertEqual(self.dump(self.plain, "--format", "ndjson"), GOLDEN_NDJSON)

    def test_lines_are_json_with_the_documented_key_order(self) -> None:
        for line in self.dump(self.plain):
            obj = json.loads(line)
            self.assertEqual(list(obj)[:6], ["seq", "t", "tNs", "tick", "frame", "type"])
            self.assertEqual(obj["t"], round(obj["tNs"] / 1e9, 9))
            self.assertEqual("meta" in obj, obj["type"] in ("STATS", "END"))

    def test_raw_hex(self) -> None:
        lines = [json.loads(line) for line in self.dump(self.plain, "--raw-hex")]
        self.assertEqual([o["payloadHex"] for o in lines],
                         [f.payload.hex() for f in enc.GOLDEN_FRAMES])
        self.assertEqual(lines[0], {"seq": 1, "t": 1e-06, "tNs": 1000, "tick": 0, "frame": 0,
                                    "type": "MARKER", "text": "start", "payloadHex": "057374617274"})
        # payloadLen stays a property of undecoded records.
        self.assertEqual(["payloadLen" in o for o in lines], [False, False, False, True] + [False] * 9)

    def test_types_filter(self) -> None:
        def types(arg: str) -> list[tuple[int, str]]:
            return self.seqs_and_types(self.dump(self.plain, "--types", arg))

        self.assertEqual(types("MARKER"), [(1, "MARKER"), (12, "MARKER")])
        self.assertEqual(types("marker,Clock"), [(1, "MARKER"), (2, "CLOCK"), (12, "MARKER")])
        self.assertEqual(types("0x7E"), [(5, "UNKNOWN_0x7E")])
        self.assertEqual(types("126"), [(5, "UNKNOWN_0x7E")])
        self.assertEqual(types("unknown_0x7e"), [(5, "UNKNOWN_0x7E")])
        self.assertEqual(types("END, 0x01"), [(5, "STATS"), (12, "END")])
        self.assertEqual(types("0x12"), [(1, "MARKER"), (12, "MARKER")])
        self.assertEqual(types("auto_input"), [(s, "AUTO_INPUT") for s in range(6, 12)])
        self.assertEqual(types("0x15,0x01"), [(5, "STATS")] + [(s, "AUTO_INPUT") for s in range(6, 12)])
        self.assertEqual(types("TICK_START"), [])

    def test_seq_filter(self) -> None:
        def seqs(arg: str) -> list[int]:
            return [s for s, _ in self.seqs_and_types(self.dump(self.plain, "--seq", arg))]

        self.assertEqual(seqs("2-5"), [2, 3, 5, 5])
        self.assertEqual(seqs("3-"), [3, 5, 5, 6, 7, 8, 9, 10, 11, 12, 12])
        self.assertEqual(seqs("-2"), [1, 2])
        self.assertEqual(seqs("5"), [5, 5])
        self.assertEqual(seqs("4"), [])
        self.assertEqual(seqs("0-100"), [1, 2, 3, 5, 5, 6, 7, 8, 9, 10, 11, 12, 12])
        self.assertEqual(seqs("6-6"), [6])
        self.assertEqual(seqs("12"), [12, 12])

    def test_tick_filter(self) -> None:
        def ticks(arg: str) -> list[int]:
            return [json.loads(line)["tick"] for line in self.dump(self.plain, "--tick", arg)]

        self.assertEqual(ticks("0"), [0, 0])
        self.assertEqual(ticks("1-20"), [1, 20, 20])
        self.assertEqual(ticks("21-"), [21, 21, 21, 22, 41, 54, 100, 100])
        self.assertEqual(ticks("-1"), [0, 0, 1])

    def test_time_filter(self) -> None:
        def times(arg: str) -> list[int]:
            return [json.loads(line)["tNs"] for line in self.dump(self.plain, "--time", arg)]

        self.assertEqual(times("1-5"), [1000000000, 1000000500, 2000000000, 2000000100, 2000000200,
                                       2000000300, 3000000000, 4000000000, 5000000000])
        self.assertEqual(times("1.0000005-5.0000001"),
                         [1000000500, 2000000000, 2000000100, 2000000200, 2000000300,
                          3000000000, 4000000000, 5000000000, 5000000100])
        self.assertEqual(times("-0.0000024"), [1000, 2400])  # inclusive, and not in file order
        self.assertEqual(times("0.0000025-.5"), [2500])
        self.assertEqual(times("5.-"), [5000000000, 5000000100])
        self.assertEqual(times("1"), [1000000000])
        self.assertEqual(times("0.000001"), [1000])
        self.assertEqual(times("2-4"), [2000000000, 2000000100, 2000000200, 2000000300, 3000000000, 4000000000])
        self.assertEqual(times("2.0000004-2.9"), [])
        self.assertEqual(times("6-"), [])

    def test_time_filter_bounds_finer_than_a_nanosecond(self) -> None:
        frames = [F(0x12, i, i, 0, 0, enc.str_("")) for i in (1, 2, 3)]
        path = self.write("ns.prc", enc.build_file("{}", frames))

        def times(arg: str) -> list[int]:
            return [json.loads(line)["tNs"] for line in self.dump(path, "--time", arg)]

        self.assertEqual(times("0.0000000015-"), [2, 3])
        self.assertEqual(times("-0.0000000025"), [1, 2])
        self.assertEqual(times("0.000000002"), [2])
        self.assertEqual(times("0.0000000021-0.0000000029"), [])

    def test_filters_combine(self) -> None:
        lines = self.dump(self.plain, "--types", "MARKER,STATS,END", "--seq", "5-", "--tick", "-20")
        self.assertEqual(self.seqs_and_types(lines), [(5, "STATS")])

    def test_out_file(self) -> None:
        path = os.path.join(self._dir.name, "out.ndjson")
        code, out, err = self.run_cli(self.plain, "--out", path)
        self.assertEqual((code, out, err), (0, "", ""))
        with open(path, encoding="utf-8") as fh:
            self.assertEqual(fh.read().splitlines(), GOLDEN_NDJSON)

    def test_table_has_one_line_per_frame_after_the_heading(self) -> None:
        lines = self.dump(self.plain, "--format", "table")
        self.assertEqual(len(lines), 1 + len(enc.GOLDEN_FRAMES))
        self.assertEqual(lines[0].split(), ["seq", "t", "tick", "frame", "type", "details"])
        self.assertEqual([line.split()[:5] for line in lines[1:]], [
            ["1", "0.000001", "0", "0", "MARKER"],
            ["2", "0.000003", "0", "1", "CLOCK"],
            ["3", "0.000002", "1", "1", "SCENARIO"],
            ["5", "1.000000", "20", "300", "UNKNOWN_0x7E"],
            ["5", "1.000001", "20", "300", "STATS"],
            ["6", "2.000000", "21", "310", "AUTO_INPUT"],
            ["7", "2.000000", "21", "310", "AUTO_INPUT"],
            ["8", "2.000000", "21", "310", "AUTO_INPUT"],
            ["9", "2.000000", "22", "311", "AUTO_INPUT"],
            ["10", "3.000000", "41", "600", "AUTO_INPUT"],
            ["11", "4.000000", "54", "800", "AUTO_INPUT"],
            ["12", "5.000000", "100", "6000", "MARKER"],
            ["12", "5.000000", "100", "6000", "END"],
        ])
        self.assertTrue(lines[1].endswith('text="start"'))
        self.assertTrue(lines[3].endswith('name="scenario-1 ünï"'))
        self.assertIn("payloadHex=000102ff", lines[4])
        self.assertIn("queueDepth=3 maxQueueDepth=17", lines[5])
        # Aligned: every column starts at the same place in every line.
        type_column = lines[0].index("type")
        self.assertEqual({line[type_column - 1] for line in lines}, {" "})
        self.assertEqual({line[type_column] == " " for line in lines}, {False})
        filtered = self.dump(self.plain, "--format", "table", "--types", "MARKER")
        self.assertEqual(len(filtered), 1 + 2)

    def test_table_shortens_long_undecoded_payloads(self) -> None:
        path = self.write("long.prc", enc.build_file("{}", [F(0x7E, 1, 0, 0, 0, bytes(range(100)))]))
        row = self.dump(path, "--format", "table")[1]
        self.assertIn("payloadHex=" + bytes(range(32)).hex() + "... payloadLen=100", row)
        row = self.dump(path, "--format", "table", "--raw-hex")[1]
        self.assertIn("payloadHex=" + bytes(range(100)).hex() + " payloadLen=100", row)

    def test_damaged_payload_does_not_abort_the_dump(self) -> None:
        frames = [
            F(enc.STATS, 0, 10, 0, 0, enc.stats_payload(1, 2, 3, 4, 5, 6, 7)[:3]),
            F(enc.CLOCK, 1, 20, 0, 0, enc.i64(5) + b"\x09"),
            F(enc.MARKER, 2, 30, 0, 0, enc.str_("ok")),
        ]
        lines = [json.loads(line) for line in self.dump(self.write("damaged.prc", enc.build_file("{}", frames)))]
        self.assertEqual(list(lines[0])[6:], ["queueDepth", "maxQueueDepth", "droppedRecords",
                                              "_error", "payloadHex", "meta"])
        self.assertEqual(lines[0]["payloadHex"], "010203")
        self.assertEqual((lines[1]["unixMs"], lines[1]["payloadHex"]), (5, "050000000000000009"))
        self.assertIn("unread", lines[1]["_error"])
        self.assertEqual(lines[2]["text"], "ok")
        self.assertNotIn("_error", lines[2])

    def test_unknown_meta_type_is_marked_meta(self) -> None:
        path = self.write("meta5.prc", enc.build_file("{}", [F(0x05, 0, 0, 0, 0, b"\x01")]))
        self.assertEqual(json.loads(self.dump(path)[0]), {
            "seq": 0, "t": 0.0, "tNs": 0, "tick": 0, "frame": 0, "type": "UNKNOWN_0x05",
            "payloadHex": "01", "payloadLen": 1, "meta": True})

    def test_negative_time(self) -> None:
        path = self.write("negative.prc", enc.build_file("{}", [F(0x12, 1, -1600, 0, 0, enc.str_(""))]))
        obj = json.loads(self.dump(path)[0])
        self.assertEqual((obj["t"], obj["tNs"]), (-1.6e-06, -1600))
        self.assertEqual(self.dump(path, "--format", "table")[1].split()[1], "-0.000002")


class HeaderAndSummaryTest(CliTest):
    def test_header(self) -> None:
        for path in (self.plain, self.deflate):
            code, out, err = self.run_cli(path, "--header")
            self.assertEqual((code, err), (0, ""))
            self.assertEqual(json.loads(out), json.loads(enc.GOLDEN_HEADER))
            self.assertEqual(out, json.dumps(json.loads(enc.GOLDEN_HEADER), indent=2) + "\n")

    def test_golden_summary(self) -> None:
        for path, compressed in ((self.plain, "no"), (self.deflate, "yes (zlib)")):
            with self.subTest(path=path):
                s = self.summary(path)
                self.assertEqual(s["file"], f"{path} ({os.path.getsize(path)} bytes)")
                self.assertEqual(s["format version"], "1")
                self.assertEqual(s["compressed"], compressed)
                self.assertEqual(s["duration"], "5.000000 s (t of the last frame)")
                self.assertEqual(s["frames"], "13 (11 data records, 2 meta records)")
                self.assertEqual(s["seq"], "1..12 (data records)")
                self.assertEqual(s["dropped records"], "1 (missing seq values among the data records)")
                self.assertEqual(s["reported dropped"], "1 (END at seq 12)")
                self.assertEqual(s["max queue depth"], "17")
                self.assertEqual(s["tick range"], "0..100")
                self.assertEqual(s["frame range"], "0..6000")
                self.assertEqual(s["end"], 'clean (END, reason "stopped")')
                self.assertEqual(s["continues"],
                                 "the file of recording 00000000-0000-4000-8000-000000000000 (rotated)")
                self.assertEqual(s["auto runs"],
                                 '1 started (AUTO_INPUT RUN_START), 1 ended (1 "recording stopped"), 2 clicks done')
                self.assertNotIn("MISMATCH", self.text)
                self.assertNotIn("TRUNCATED", self.text)
                for line in ('  recordingId: "00000000-0000-4000-8000-000000000001"',
                             "  createdUnixMs: 1700000000000",
                             '  modVersion: "golden"',
                             "  recordSchema: 1",
                             '  startReason: "rotated"',
                             '  previousRecordingId: "00000000-0000-4000-8000-000000000000"'):
                    self.assertIn(line + "\n", self.text)
                rows = [line.split() for line in self.text.splitlines() if line.startswith("  0x")]
                self.assertEqual(rows, [
                    ["0x01", "STATS", "1", "9"],
                    ["0x02", "END", "1", "10"],
                    ["0x12", "MARKER", "2", "7"],
                    ["0x13", "SCENARIO", "1", "17"],
                    ["0x14", "CLOCK", "1", "8"],
                    ["0x15", "AUTO_INPUT", "6", "76"],
                    ["0x7E", "UNKNOWN_0x7E", "1", "4"],
                ])

    def drops_file(self, name: str, data_seqs: Sequence[int], *meta: F) -> str:
        frames = [F(0x30, seq, seq * 1000, seq, seq, b"\x00") for seq in data_seqs]
        return self.write(name, enc.build_file("{}", frames + list(meta), compressed=True))

    def test_dropped_records_from_seq_gaps(self) -> None:
        # Missing: 1, 2 | 5, 6 | 8, 9  -> 6 dropped.
        seqs = [3, 4, 7, 10]
        s = self.summary(self.drops_file("gaps-none.prc", seqs))
        self.assertEqual(s["dropped records"].split()[0], "6")
        self.assertEqual(s["reported dropped"], "nothing (no STATS or END record)")
        self.assertEqual(s["seq"], "3..10 (data records)")
        self.assertEqual(s["frames"], "4 (4 data records, 0 meta records)")
        self.assertEqual(s["max queue depth"], "unknown (no STATS record)")
        self.assertEqual(s["end"], "not clean: no END record")

        end = F(enc.END, 10, 20_000, 10, 10, enc.end_payload("disconnect", 4, 6))
        s = self.summary(self.drops_file("gaps-match.prc", seqs, end))
        self.assertEqual(s["dropped records"].split()[0], "6")
        self.assertEqual(s["reported dropped"], "6 (END at seq 10)")
        self.assertEqual(s["end"], 'clean (END, reason "disconnect")')

        end = F(enc.END, 10, 20_000, 10, 10, enc.end_payload("stopped", 4, 5))
        s = self.summary(self.drops_file("gaps-mismatch.prc", seqs, end))
        self.assertEqual(s["dropped records"].split()[0], "6")
        self.assertEqual(s["reported dropped"],
                         "5 (END at seq 10) MISMATCH: the seq gaps up to that record give 6")

        # Records dropped after the last written one leave no gap: more reported than seen is fine.
        end = F(enc.END, 10, 20_000, 10, 10, enc.end_payload("stopped", 4, 8))
        s = self.summary(self.drops_file("gaps-trailing.prc", seqs, end))
        self.assertEqual(s["reported dropped"],
                         "8 (END at seq 10); 2 of them not visible as seq gaps up to that record")

    def test_no_gaps(self) -> None:
        stats = F(enc.STATS, 3, 5000, 3, 3, enc.stats_payload(9, 4, 0, 0, 3, 30, 0))
        s = self.summary(self.drops_file("no-gaps.prc", [1, 2, 3], stats))
        self.assertEqual(s["dropped records"].split()[0], "0")
        self.assertEqual(s["reported dropped"], "0 (STATS at seq 3)")
        self.assertEqual(s["max queue depth"], "9")
        self.assertEqual(s["end"], "not clean: no END record")

    def test_last_stats_or_end_is_compared_with_the_gaps_before_it(self) -> None:
        frames = [
            F(0x30, 1, 100, 0, 0, b""),
            F(0x30, 3, 200, 0, 0, b""),
            F(enc.STATS, 3, 300, 0, 0, enc.stats_payload(0, 40, 0, 0, 2, 20, 0)),  # stale: says 0
            F(0x30, 4, 400, 1, 1, b""),
            F(enc.STATS, 4, 500, 1, 1, enc.stats_payload(0, 12, 1, 5, 3, 30, 0)),  # the last one: 1
            F(0x30, 9, 600, 2, 2, b""),  # 4 more missing after the last report
        ]
        s = self.summary(self.write("stats.prc", enc.build_file("{}", frames)))
        self.assertEqual(s["dropped records"].split()[0], "5")
        self.assertEqual(s["reported dropped"], "1 (STATS at seq 4)")
        self.assertEqual(s["max queue depth"], "40")
        self.assertEqual(s["tick range"], "0..2")

    def test_unknown_meta_records_are_not_data_records(self) -> None:
        frames = [F(0x30, 1, 0, 0, 0, b""), F(0x0F, 1, 0, 0, 0, b"zz"), F(0x30, 2, 0, 0, 0, b"")]
        s = self.summary(self.write("meta.prc", enc.build_file("{}", frames)))
        self.assertEqual(s["frames"], "3 (2 data records, 1 meta records)")
        self.assertEqual(s["dropped records"].split()[0], "0")
        self.assertNotIn("seq order", s)

    def test_seq_not_increasing_is_reported(self) -> None:
        s = self.summary(self.drops_file("order.prc", [1, 2, 2, 5, 4, 6]))
        self.assertEqual(s["seq order"].split()[0], "2")
        self.assertEqual(s["dropped records"].split()[0], "2")

    def test_truncated_files(self) -> None:
        plain = enc.golden_plain()
        s = self.summary(self.write("cut-plain.prc", plain[:-3]))
        self.assertEqual(s["frames"], "12 (11 data records, 1 meta records)")
        self.assertEqual(s["end"], "not clean: no END record; TRUNCATED: the file ends inside a frame")
        self.assertEqual(s["reported dropped"], "1 (STATS at seq 5)")
        s = self.summary(self.write("cut-boundary.prc", plain[:-18]))
        self.assertEqual(s["end"], "not clean: no END record")
        s = self.summary(self.write("cut-deflate.prc", enc.golden_deflate()[:-30]))
        self.assertIn("TRUNCATED: the zlib stream has no final block", s["end"])
        s = self.summary(self.write("empty.prc", enc.file_header("{}")))
        self.assertEqual(s["frames"], "0 (0 data records, 0 meta records)")
        self.assertEqual(s["seq"], "no data records")
        self.assertEqual(s["tick range"], "-")
        # The dump of a truncated file just ends.
        self.assertEqual(self.dump(self.write("cut-plain2.prc", plain[:-3])), GOLDEN_NDJSON[:-1])

    def test_header_with_a_lone_surrogate(self) -> None:
        path = self.write("surrogate.prc", enc.build_file('{"name":"a\\ud800b"}', []))
        result = subprocess.run([sys.executable, PRCDUMP, path, "--header"], capture_output=True, timeout=60)
        self.assertEqual((result.returncode, result.stderr), (0, b""))
        self.assertEqual(json.loads(result.stdout), {"name": "a\ud800b"})
        result = subprocess.run([sys.executable, PRCDUMP, path, "--summary"], capture_output=True, timeout=60)
        self.assertEqual((result.returncode, result.stderr), (0, b""))

    def test_frames_after_end(self) -> None:
        frames = list(enc.GOLDEN_FRAMES) + [F(0x12, 13, 6_000_000_000, 120, 7000, enc.str_("late"))]
        s = self.summary(self.write("after-end.prc", enc.build_file("{}", frames)))
        self.assertEqual(s["end"], "not clean: the END record is not the last frame")

    def test_corrupt_body(self) -> None:
        data = enc.golden_plain()[:-18] + enc.uvarint(17 * 1024 * 1024) + bytes(50)
        path = self.write("corrupt.prc", data)
        s = self.summary(path, code=1)
        self.assertEqual(s["frames"], "12 (11 data records, 1 meta records)")
        self.assertTrue(s["end"].startswith("CORRUPT after 12 frame(s)"))
        code, out, err = self.run_cli(path)
        self.assertEqual(code, 1)
        self.assertEqual(out.splitlines(), GOLDEN_NDJSON[:-1])
        self.assertTrue(err.startswith("prcdump.py: "))
        self.assertEqual(err.count("\n"), 1)


class ExitCodeTest(CliTest):
    def test_ok(self) -> None:
        for extra in ([], ["--summary"], ["--header"], ["--format", "table"]):
            self.assertEqual(self.run_cli(self.plain, *extra)[0], 0)

    def test_unreadable_file(self) -> None:
        for extra in ([], ["--summary"], ["--header"]):
            code, out, err = self.run_cli(os.path.join(self._dir.name, "missing.prc"), *extra)
            self.assertEqual((code, out), (1, ""))
            self.assertIn("missing.prc", err)
            code, out, err = self.run_cli(self._dir.name, *extra)  # a directory
            self.assertEqual((code, out), (1, ""))
            self.assertNotEqual(err, "")

    def test_format_errors(self) -> None:
        bad = {
            "magic.prc": enc.file_header("{}", magic=b"NOPE"),
            "version.prc": enc.file_header("{}", version=2),
            "flags.prc": enc.file_header("{}", flags=4),
            "header.prc": enc.golden_plain()[:40],
            "empty-file.prc": b"",
        }
        for name, data in bad.items():
            for extra in ([], ["--summary"], ["--header"]):
                with self.subTest(file=name, extra=extra):
                    code, out, err = self.run_cli(self.write(name, data), *extra)
                    self.assertEqual((code, out), (1, ""))
                    self.assertTrue(err.startswith("prcdump.py: "))

    def test_unwritable_out(self) -> None:
        code, out, err = self.run_cli(self.plain, "--out", os.path.join(self._dir.name, "no", "dir", "x"))
        self.assertEqual((code, out), (1, ""))
        self.assertNotEqual(err, "")

    def test_out_must_not_be_the_input(self) -> None:
        path = self.write("precious.prc", enc.golden_plain())
        link = os.path.join(self._dir.name, "precious-link.prc")
        os.symlink(path, link)
        for out_path in (path, link):
            code, out, err = self.run_cli(path, "--out", out_path)
            self.assertEqual((code, out), (2, ""))
            self.assertIn("input file", err)
        with open(path, "rb") as fh:
            self.assertEqual(fh.read(), enc.golden_plain())

    def test_bad_arguments(self) -> None:
        bad = [
            [],
            [self.plain, "--types", "NOPE"],
            [self.plain, "--types", "MARKER,"],
            [self.plain, "--types", "0x100"],
            [self.plain, "--seq", "a-b"],
            [self.plain, "--seq", "-"],
            [self.plain, "--seq", ""],
            [self.plain, "--seq", "5-3"],
            [self.plain, "--seq", "1.5"],
            [self.plain, "--seq", "1-2-3"],
            [self.plain, "--tick", "x"],
            [self.plain, "--time", "1,5"],
            [self.plain, "--time", "2-1"],
            [self.plain, "--time", "1e3"],
            [self.plain, "--summary", "--header"],
            [self.plain, "--summary", "--seq", "1-2"],
            [self.plain, "--summary", "--format", "table"],
            [self.plain, "--header", "--types", "MARKER"],
            [self.plain, "--header", "--raw-hex"],
            [self.plain, "--nonsense"],
        ]
        for argv in bad:
            with self.subTest(argv=argv):
                code, out, err = self.run_cli(*argv)
                self.assertEqual((code, out), (2, ""))
                self.assertIn("error:", err)


class ScriptTest(CliTest):
    """The tool as a separate process."""

    def test_runs_from_another_directory(self) -> None:
        result = subprocess.run([sys.executable, PRCDUMP, self.plain], cwd=self._dir.name,
                                capture_output=True, timeout=60)
        self.assertEqual((result.returncode, result.stderr), (0, b""))
        self.assertEqual(result.stdout.decode("utf-8").splitlines(), GOLDEN_NDJSON)

    def test_output_is_utf8_whatever_the_locale(self) -> None:
        env = dict(os.environ, LC_ALL="C", PYTHONUTF8="0", PYTHONIOENCODING="ascii")
        result = subprocess.run([sys.executable, PRCDUMP, self.plain], env=env,
                                capture_output=True, timeout=60)
        self.assertEqual((result.returncode, result.stderr), (0, b""))
        self.assertEqual(result.stdout.decode("utf-8").splitlines(), GOLDEN_NDJSON)

    def test_exit_codes(self) -> None:
        def code(*argv: str) -> int:
            return subprocess.run([sys.executable, PRCDUMP, *argv], capture_output=True, timeout=60).returncode

        self.assertEqual(code(self.plain, "--summary"), 0)
        self.assertEqual(code(os.path.join(self._dir.name, "missing.prc")), 1)
        self.assertEqual(code(self.plain, "--seq", "x"), 2)

    def test_closed_stdout_gives_no_traceback(self) -> None:
        frames = [F(0x12, i + 1, i * 1000, i, i, enc.str_("x" * 50)) for i in range(50_000)]
        path = self.write("many.prc", enc.build_file("{}", frames, compressed=True))
        for extra in ([], ["--format", "table"]):
            with self.subTest(extra=extra):
                proc = subprocess.Popen([sys.executable, PRCDUMP, path, *extra],
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                assert proc.stdout is not None and proc.stderr is not None
                try:
                    first = proc.stdout.readline()
                    proc.stdout.close()  # like `| head -1`
                    stderr = proc.stderr.read()
                    proc.wait(timeout=60)
                finally:
                    proc.stderr.close()
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait()
                self.assertNotEqual(first, b"")
                self.assertEqual(stderr, b"")
                self.assertEqual(proc.returncode, 0)


if __name__ == "__main__":
    unittest.main()
