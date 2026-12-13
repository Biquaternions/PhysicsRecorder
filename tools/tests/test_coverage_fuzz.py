"""Coverage fuzz on real captures: every NET_RX and NET_TX of every .prc file under
run/physicsrecorder/recordings/ (git-ignored development recordings) must decode to exactly its
byte count, unless it is CUT or WITHHELD. The test is skipped if the folder does not exist or
holds no file; set PRC_COVERAGE_DIR to look elsewhere.

`python3 -m tests.test_coverage_fuzz` (from tools/) prints the per-packet-id table.
"""

from __future__ import annotations

import glob
import os
import sys
import unittest
from collections import Counter

from prc import protocol47
from prc.container import PrcFile
from prc.packets import CLIENTBOUND, SERVERBOUND
from prc.records import NET_RX, NET_TX, decode_payload

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RECORDINGS = os.environ.get("PRC_COVERAGE_DIR") or os.path.join(_ROOT, "run", "physicsrecorder", "recordings")


def scan(directory: str = RECORDINGS) -> tuple[Counter, Counter, Counter, dict, list[str]]:
    """Decodes every packet. Returns (ok, errors, partial, first error per key, files);
    keys are (direction, packet id); `partial` counts CUT and WITHHELD packets."""
    ok: Counter = Counter()
    errors: Counter = Counter()
    partial: Counter = Counter()
    first: dict = {}
    files = sorted(glob.glob(os.path.join(directory, "**", "*.prc"), recursive=True))
    for path in files:
        with PrcFile.open(path) as prc:
            for f in prc.frames():
                if f.type_id not in (NET_RX, NET_TX):
                    continue
                fields = decode_payload(f.type_id, f.payload)
                assert fields is not None
                direction = "S" if f.type_id == NET_RX else "C"
                if fields.get("packetId") is None:
                    key = (direction, None)
                    errors[key] += 1
                    first.setdefault(key, (os.path.basename(path), f.seq, "no packet id"))
                    continue
                key = (direction, fields["packetId"])
                result = protocol47.decode_packet(direction, fields["data"], cut=fields["cut"],
                                                  withheld=fields["withheld"])
                if fields["cut"] or fields["withheld"]:
                    partial[key] += 1
                    continue
                if "_error" in result or "truncated" in result:
                    errors[key] += 1
                    first.setdefault(key, (os.path.basename(path), f.seq, result.get("_error")))
                else:
                    ok[key] += 1
    return ok, errors, partial, first, files


class CoverageFuzzTest(unittest.TestCase):
    def test_every_complete_packet_decodes_exactly(self) -> None:
        if not glob.glob(os.path.join(RECORDINGS, "**", "*.prc"), recursive=True):
            self.skipTest(f"no recordings under {RECORDINGS}")
        ok, errors, partial, first, files = scan()
        self.assertEqual(dict(errors), {}, f"first errors (file, seq, error): {first}")
        self.assertGreater(sum(ok.values()), 0)
        self.assertLessEqual(set(k[1] for k in ok), set(CLIENTBOUND) | set(SERVERBOUND))


def main() -> None:
    ok, errors, partial, first, files = scan()
    print(f"{len(files)} file(s) under {RECORDINGS}")
    print(f"{'dir':<4} {'id':<5} {'packet':<30} {'ok':>8} {'errors':>7} {'cut/withheld':>13}")
    keys = sorted(set(ok) | set(errors) | set(partial), key=lambda k: (k[0] != "S", k[1] if k[1] is not None else -1))
    for direction, packet_id in keys:
        name = "(no packet id)" if packet_id is None else (
            CLIENTBOUND if direction == "S" else SERVERBOUND).get(packet_id, "?")
        label = "-" if packet_id is None else f"0x{packet_id:02X}"
        print(f"{direction:<4} {label:<5} {name:<30} {ok[(direction, packet_id)]:>8} "
              f"{errors[(direction, packet_id)]:>7} {partial[(direction, packet_id)]:>13}")
    print(f"total ok {sum(ok.values())}, errors {sum(errors.values())}, cut/withheld {sum(partial.values())}")
    seen = {k for k in ok}
    missing = [f"S{i:02X}" for i in CLIENTBOUND if ("S", i) not in seen] + \
              [f"C{i:02X}" for i in SERVERBOUND if ("C", i) not in seen]
    print("ids without a complete sample in these files:", " ".join(missing))
    if first:
        print("first errors:", first)
    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main()
