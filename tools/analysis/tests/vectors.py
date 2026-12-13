"""Reader and checker for the Java-generated test vectors in tests/data/.

File format (text, tab-separated). Header lines start with ``#``:

    #formula <reference name>
    #java <java.version of the JVM that produced the file>
    #legacy_sin_table_sha256 / #modern_sin_table_sha256 <hex digest of the 65536 floats, big-endian>
    #legacy_sin_probes / #modern_sin_probes <index>:<float bits> ...
    #deg_to_rad <float bits>                      (Selenium files)
    #params <index> <name>=<double bits or true/false>,...
    #columns <column names>

Every other line is one hit. Doubles are the 16 hex digits of Double.doubleToRawLongBits, the
yaw is the 8 hex digits of Float.floatToRawIntBits, ``-`` is "not supplied".

    tag params | ax ay az yaw sprint level vx vy vz mx my mz ground res draw1 draw2 akb deg
    | sent base extra ox oy oz sx sy sz rx ry rz amul cleared lp

``deg`` is the comma-separated list of degenerate draws. ``lp`` (Selenium files) is
``scale,x,y,z`` of LpVec3.write, the three doubles LpVec3.read gives back, and the three shorts
ViaBackwards makes of them.
"""

from __future__ import annotations

import hashlib
import os
from typing import Dict, Iterator, List, Mapping, Optional, Tuple

from analysis import javamath as jm
from analysis.reference import REFERENCES, HitInputs, HitOutput
from analysis.reference import wire

DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")

COLUMNS = (
    "tag params ax ay az yaw sprint level vx vy vz mx my mz ground res draw1 draw2 akb deg "
    "sent base extra ox oy oz sx sy sz rx ry rz amul cleared lp"
).split()


def _double(text: str) -> float:
    if len(text) != 16:
        raise ValueError("not a double: %r" % text)
    return jm.double_from_bits(int(text, 16))


def _optional_double(text: str) -> Optional[float]:
    return None if text == "-" else _double(text)


class VectorFile:
    def __init__(self, path: str) -> None:
        self.path = path
        self.header: Dict[str, List[str]] = {}
        self.params: Dict[int, Dict[str, object]] = {}
        self.rows: List[List[str]] = []
        with open(path, "r", encoding="ascii") as handle:
            for line in handle:
                line = line.rstrip("\n")
                if not line:
                    continue
                fields = line.split("\t")
                if fields[0] == "#params":
                    self.params[int(fields[1])] = self._parse_params(fields[2] if len(fields) > 2 else "")
                elif fields[0].startswith("#"):
                    self.header[fields[0][1:]] = fields[1:]
                else:
                    if len(fields) != len(COLUMNS):
                        raise ValueError("%s: %d columns, expected %d" % (path, len(fields), len(COLUMNS)))
                    self.rows.append(fields)
        if self.header.get("columns") != list(COLUMNS):
            raise ValueError("%s: unexpected column list" % path)
        self.formula = self.header["formula"][0]
        self.module = REFERENCES[self.formula]

    @staticmethod
    def _parse_params(text: str) -> Dict[str, object]:
        params: Dict[str, object] = {}
        for item in filter(None, text.split(",")):
            name, value = item.split("=")
            params[name] = (value == "true") if value in ("true", "false") else _double(value)
        return params

    def cases(self) -> Iterator[Tuple[int, str, HitInputs, Mapping[str, object], Dict[str, str]]]:
        for number, fields in enumerate(self.rows):
            row = dict(zip(COLUMNS, fields))
            deg = () if row["deg"] == "-" else tuple(_double(d) for d in row["deg"].split(","))
            hit = HitInputs(
                attacker_x=_double(row["ax"]), attacker_y=_double(row["ay"]), attacker_z=_double(row["az"]),
                attacker_yaw=float(jm.float_from_bits(int(row["yaw"], 16))),
                attacker_sprinting=row["sprint"] == "1",
                knockback_level=int(row["level"]),
                victim_x=_double(row["vx"]), victim_y=_double(row["vy"]), victim_z=_double(row["vz"]),
                victim_motion_x=_double(row["mx"]), victim_motion_y=_double(row["my"]),
                victim_motion_z=_double(row["mz"]),
                victim_on_ground=row["ground"] == "1",
                knockback_resistance=_double(row["res"]),
                velocity_changed_draw=_optional_double(row["draw1"]),
                knockback_draw=_optional_double(row["draw2"]),
                degenerate_draws=deg,
                attack_knockback=_double(row["akb"]),
            )
            yield number, row["tag"], hit, self.params[int(row["params"])], row


def _bits(values) -> Tuple[int, ...]:
    return tuple(jm.double_bits(float(v)) for v in values)


def mismatches(row: Mapping[str, str], out: HitOutput) -> List[str]:
    """Names of the stored outputs that ``out`` does not reproduce exactly."""
    bad = []

    def check(name: str, actual, expected) -> None:
        if actual != expected:
            bad.append("%s: got %r, expected %r" % (name, actual, expected))

    check("packet_sent", out.packet_sent, row["sent"] == "1")
    check("base_applied", out.base_applied, row["base"] == "1")
    check("extra_applied", out.extra_applied, row["extra"] == "1")
    check("velocity", _bits(out.velocity), tuple(int(row[k], 16) for k in ("ox", "oy", "oz")))
    check("s12", tuple(out.s12), tuple(int(row[k]) for k in ("sx", "sy", "sz")))
    check("victim_motion_after", _bits(out.victim_motion_after), tuple(int(row[k], 16) for k in ("rx", "ry", "rz")))
    check("attacker_motion_multiplier", jm.double_bits(out.attacker_motion_multiplier), int(row["amul"], 16))
    check("attacker_sprint_cleared", out.attacker_sprint_cleared, row["cleared"] == "1")
    if row["lp"] == "-":
        check("lp_vec3", out.lp_vec3, None)
    else:
        lp = row["lp"].split(",")
        packed = tuple(int(v) for v in lp[0:4])
        check("lp_vec3", out.lp_vec3, packed)
        check("lp_vec3_unpack", _bits(wire.lp_vec3_unpack(packed)), tuple(int(v, 16) for v in lp[4:7]))
        check("via_backwards_s12", wire.via_backwards_s12(packed), tuple(int(v) for v in lp[7:10]))
    return bad


def check_file(path: str) -> Tuple[int, List[str]]:
    """Runs every case of a vector file; returns (number of cases, failure descriptions)."""
    vectors = VectorFile(path)
    failures: List[str] = []
    count = 0
    for number, tag, hit, params, row in vectors.cases():
        count += 1
        out = vectors.module.apply(hit, params)
        for problem in mismatches(row, out):
            failures.append("%s case %d (%s): %s" % (os.path.basename(path), number, tag, problem))
    return count, failures


def table_digest(table) -> str:
    return hashlib.sha256(table.astype(">f4").tobytes()).hexdigest()


def check_header(path: str) -> List[str]:
    """Compares the sine tables and constants recorded by the JVM with javamath."""
    vectors = VectorFile(path)
    problems: List[str] = []
    for kind, table in (("legacy", jm.legacy_sin_table), ("modern", jm.modern_sin_table)):
        digest = vectors.header.get(kind + "_sin_table_sha256")
        if digest is not None and digest[0] != table_digest(table()):
            problems.append("%s sine table digest differs" % kind)
        for probe in vectors.header.get(kind + "_sin_probes", []):
            index, bits = probe.split(":")
            if jm.float_bits(table()[int(index)]) != int(bits, 16):
                problems.append("%s sine table entry %s differs" % (kind, index))
    deg = vectors.header.get("deg_to_rad")
    if deg is not None and jm.float_bits(jm.MODERN_DEG_TO_RAD) != int(deg[0], 16):
        problems.append("DEG_TO_RAD differs")
    return problems


if __name__ == "__main__":  # python3 -m analysis.tests.vectors FILE... (run from tools/)
    import sys

    status = 0
    for name in sys.argv[1:]:
        problems = check_header(name)
        total, failed = check_file(name)
        problems.extend(failed)
        print("%s: %d cases, %d problems" % (name, total, len(problems)))
        for problem in problems[:20]:
            print("  " + problem)
        status |= bool(problems)
    sys.exit(status)
