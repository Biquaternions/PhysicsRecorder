#!/usr/bin/env python3
"""Dump and summarise .prc recording files (format: docs/FORMAT.md)."""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from typing import Any, Callable, Iterator, Optional, Sequence, TextIO, Union

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)  # so that `prc` is found from any working directory

from prc import protocol47  # noqa: E402
from prc.container import Frame, PrcFile  # noqa: E402
from prc.entities import EntityTracker  # noqa: E402
from prc.packets import CLIENTBOUND, NETWORK_THREAD_IDS, SERVERBOUND, packet_name  # noqa: E402
from prc.primitives import FormatError  # noqa: E402
from prc.records import (  # noqa: E402
    END, FRAME, NET_RX, NET_TX, PKT_APPLY_BEGIN, PKT_APPLY_END, RECORD_TYPES, STATS, TICK_START,
    TYPE_IDS, DECODERS, decode_payload, is_meta, type_name)

# (low, high), both inclusive; infinities stand for an open end.
Range = tuple[float, float]

_INT = r"\d+"
_DECIMAL = r"\d+(?:\.\d*)?|\.\d+"
_TABLE_HEX_BYTES = 32  # bytes of a hex value shown in the table unless --raw-hex is given
_SECOND_NS = 10**9

_EPILOG = """\
packet filter:
  --packets selects the NET_RX and NET_TX records by their packet and replaces --types for
  these two record types: with --packets, a NET_RX or NET_TX record is shown if and only if
  its packet is listed, whether --types names the type or not. A packet can also be given
  by its full name as the dump prints it ("S12 EntityVelocity"). A record whose data holds
  no packet id is never listed.
  --with-apply does the same for PKT_APPLY_BEGIN and PKT_APPLY_END: such a record is shown
  if and only if its rxSeq is the seq of a listed NET_RX earlier in the file that has not
  had its PKT_APPLY_END yet. Without --with-apply these two types are ordinary record types.
  All other record types are shown if --types names them. Without --types, --packets shows
  the records described above and nothing else.
  --seq, --tick and --time then apply to each record on its own: an apply record inside the
  range is shown even if its NET_RX lies outside of it.

  A --packets item is a packet id (S12, C02: S clientbound, C serverbound, id in hex), the
  packet's name (EntityVelocity: every direction that has it; "S12 EntityVelocity" as printed),
  or a category: movement (C03-C06, S08, S14-S19), velocity (S12, S27), combat (C02, C0A, S0B,
  S1A, S06, S42, S29), state (S1C, S20, S1D, S1E, S04, S09, S2F, S30, C09, C0B), clock (S00, C00,
  S03, S32, C0F), lifecycle (S01, S07, S0C, S0E, S13, S38, S40), misc (every other packet).

packet output:
  NET_RX and NET_TX records carry the decoded packet under "data" (field layouts: --schema).
  A packet that is cut, withheld, undecodable or has no codec also carries "dataHex" (the
  frame's bytes); --raw-hex adds it to every packet, --no-payload leaves out "data" and
  "dataHex" (the packet's header fields stay). A decode problem is "_error" inside "data".

entity filter:
  --entity ID, --entity self and --entity-name NAME keep the records that concern that entity:
  packets with one of its ids in a field that holds an entity id (S12 entityId, S0D collector,
  S1B vehicle, C02 target, ...; see ENTITY_ID_FIELDS in prc/protocol47.py), and records with
  its id in entityId, ownerId, hitEntityId, targetId or ridingEntityId. Packets without an
  entity id (S06, S08, C03, ...) are never matched, so use --packets for them. A name is
  resolved through S0C/S38/ENTITY_JOIN/SELF_INFO at the point of each record, so a
  player who left and returned under another id is followed. The PKT_APPLY records of a kept
  clientbound packet are kept too.

csv format:
  one flat table: the frame keys seq, t, tNs, tick, frame, type first, then every other key
  that occurs in the selected records, in order of first appearance. Nested objects are
  flattened to dotted columns (data.entityId), lists are JSON text, empty means the record has
  no such key. Select one record type with --types for a tidy table; --parquet DIR writes
  one file per record type instead.

causal chains (--causal):
  attack chain, per ATTACK: CLICK -> C0A -> ATTACK -> [C09] -> C02 -> ATTACK_RESULT -> the player
  tick (the order verified live), own motion before/after (x0.6 and sprint reset), then the
  target's first S1A status 2 / S0B animation 1 / S29 hurt sound / S1C after the C02 (the first
  hurt gives the attack RTT), the target's S15/S17/S18 moves (1/32 blocks) and S12 over the
  10 ticks from the hurt, and the own S1C sprint echo with S20. Acted-on left clicks without
  ATTACK are misses; a C02 ATTACK without ATTACK record (older files) gets a chain too.
  own-S12 chain: RX -> PKT_APPLY_BEGIN/END -> PLAYER_PRE motion (== S12/8000?) -> C04/C06 of the
  next 10 ticks -> S08 corrections, plus the attacker (a swinging player in the hurt burst).
  ndjson: one chain per line ("chain": "attack" or "s12"); table: one block per chain and a
  summary. Ticks are counted by position in the stream (exact for network-thread records too).

examples:
  --packets S12,C02                           velocity packets received, attacks sent
  --packets S12 --with-apply                  ... and when each velocity packet was applied
  --packets S08 --types PLAYER_PRE,MARKER     these record types plus the S08 packets
"""


def _split_range(text: str, number: str) -> tuple[Optional[str], Optional[str]]:
    """Splits "A-B", "A-", "-B" or "A" into its two ends; a single number is both ends."""
    m = re.fullmatch(rf"({number})?(-)?({number})?", text.strip())
    if m is None or (m.group(1) is None and m.group(3) is None):
        raise argparse.ArgumentTypeError(f"invalid range {text!r}, expected A-B, A-, -B or A")
    low, dash, high = m.groups()
    if not dash:
        high = low
    if low is not None and high is not None and Decimal(low) > Decimal(high):
        raise argparse.ArgumentTypeError(f"empty range {text!r}")
    return low, high


def _int_range(text: str) -> Range:
    low, high = _split_range(text, _INT)
    return (int(low) if low is not None else float("-inf"),
            int(high) if high is not None else float("inf"))


def _time_range(text: str) -> Range:
    """A range in seconds, returned in whole nanoseconds (the bounds rounded inwards)."""
    low, high = _split_range(text, _DECIMAL)

    def to_ns(seconds: str, rounding: str) -> int:
        # Decimal, not float: 0.1 s must be exactly 100 000 000 ns.
        return int((Decimal(seconds) * 10**9).to_integral_value(rounding))

    return (to_ns(low, ROUND_CEILING) if low is not None else float("-inf"),
            to_ns(high, ROUND_FLOOR) if high is not None else float("inf"))


def _type_set(text: str) -> frozenset[int]:
    ids = set()
    for item in text.split(","):
        name = item.strip().upper()
        if name in TYPE_IDS:
            ids.add(TYPE_IDS[name])
            continue
        if name.startswith("UNKNOWN_"):  # the way the dump prints a type without a name
            name = name[len("UNKNOWN_"):]
        try:
            type_id = int(name, 0)
        except ValueError:
            raise argparse.ArgumentTypeError(
                f"unknown record type {item.strip()!r}; known: {', '.join(RECORD_TYPES.values())}") from None
        if not 0 <= type_id <= 0xFF:
            raise argparse.ArgumentTypeError(f"record type id {item.strip()!r} is outside 0..255")
        ids.add(type_id)
    return frozenset(ids)


def _packet_names() -> dict[str, list[tuple[int, int]]]:
    """Lower-case class name (without the id) -> the (record type, packet id) pairs that have it."""
    names: dict[str, list[tuple[int, int]]] = {}
    for table, type_id in ((CLIENTBOUND, NET_RX), (SERVERBOUND, NET_TX)):
        for packet_id, name in table.items():
            names.setdefault(name.split(" ", 1)[1].lower(), []).append((type_id, packet_id))
    return names


def _packet_set(text: str) -> frozenset[tuple[int, int]]:
    """Parses --packets into (record type id, packet id) pairs: S is NET_RX, C is NET_TX."""
    keys: set[tuple[int, int]] = set()
    by_name = _packet_names()
    for item in text.split(","):
        item = item.strip()
        category = protocol47.CATEGORIES.get(item.lower())
        if category is not None:
            keys.update((NET_RX if d == "S" else NET_TX, i) for d, i in category)
            continue
        m = re.fullmatch(r"([SC])([0-9A-F]{1,2})(?:\s+(\S+))?", item, re.IGNORECASE)
        if m is None:
            named = by_name.get(item.lower())
            if named is None:
                raise argparse.ArgumentTypeError(
                    f"invalid packet {item!r}, expected S or C and the id in hex, like S12 or C0A, "
                    f"a packet name, or a category ({', '.join(protocol47.CATEGORIES)})")
            keys.update(named)
            continue
        direction = m.group(1).upper()
        packet_id = int(m.group(2), 16)
        if m.group(3) is not None:
            # A full name is accepted the way the dump prints it; its id decides, but a name
            # that belongs to another id is more likely a mistake than a choice.
            name = packet_name(direction, packet_id)
            if name.split(" ", 1)[1].upper() != m.group(3).upper():
                raise argparse.ArgumentTypeError(f"packet {item!r}: the name of that id is {name!r}")
        keys.add((NET_RX if direction == "S" else NET_TX, packet_id))
    return frozenset(keys)


def _entity_arg(text: str) -> Union[int, str]:
    if text.lower() == "self":
        return "self"
    try:
        return int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"invalid entity {text!r}, expected an entity id or 'self'") from None


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="prcdump.py", description="Dump the frames of a .prc recording, or summarise it.",
        epilog=_EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("file", metavar="FILE", help="the .prc file")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--summary", action="store_true", help="print a summary instead of the frames")
    mode.add_argument("--header", action="store_true", help="print the header JSON, pretty-printed")
    mode.add_argument("--schema", action="store_true",
                      help="print the field layout of every record type and play packet, for this "
                           "file's version, from the tables the decoder uses")
    mode.add_argument("--causal", action="store_true",
                      help="print the causal chains instead of the frames: per attack (CLICK, C0A, "
                           "ATTACK, C02, ATTACK_RESULT, the target's hurt and movement, the own "
                           "sprint echo) and per own S12 (apply, next PLAYER_PRE, positions, S08); "
                           "--format ndjson (one chain per line) or table; see below")
    p.add_argument("--attack", type=int, metavar="N",
                   help="with --causal: only attack chain N (numbered from 1 in stream order; "
                        "misses are numbered with the attacks)")
    p.add_argument("--hit", type=int, metavar="N",
                   help="with --causal: only own-S12 chain N (numbered from 1)")
    p.add_argument("--format", choices=("ndjson", "csv", "table"), default=None,
                   help="dump format (default: ndjson); csv is one flat table, see below")
    p.add_argument("--types", type=_type_set, metavar="NAME[,NAME...]",
                   help="only these record types; names are case-insensitive, ids like 0x7E work too")
    p.add_argument("--seq", type=_int_range, metavar="A-B", help="only this seq range (inclusive)")
    p.add_argument("--tick", type=_int_range, metavar="A-B", help="only this tick range (inclusive)")
    p.add_argument("--time", type=_time_range, metavar="A-B",
                   help="only this time range, in seconds since session start (inclusive)")
    p.add_argument("--packets", type=_packet_set, metavar="ITEM[,ITEM...]",
                   help="only these packets among the NET_RX and NET_TX records: ids (S12,C02: S "
                        "clientbound, C serverbound, id in hex), names (EntityVelocity) or "
                        "categories (movement, velocity, combat, state, clock, lifecycle, misc); "
                        "see below for how it combines with --types")
    p.add_argument("--entity", type=_entity_arg, metavar="ID|self",
                   help="only records that concern this entity id, or the local player; see below")
    p.add_argument("--entity-name", metavar="NAME",
                   help="only records that concern the player of this name (can be combined with "
                        "--entity: a record matching either is kept)")
    p.add_argument("--no-payload", action="store_true",
                   help="leave out the packet contents (data, dataHex) of NET_RX and NET_TX")
    p.add_argument("--parquet", metavar="DIR",
                   help="write one parquet file per record type into DIR instead of a dump "
                        "(needs pandas and pyarrow)")
    p.add_argument("--with-apply", action="store_true",
                   help="with --packets: also show the PKT_APPLY_BEGIN and PKT_APPLY_END records of "
                        "the listed clientbound packets")
    p.add_argument("--raw-hex", action="store_true",
                   help='add the payload as hex ("payloadHex") to decoded records too, and the '
                        'packet bytes ("dataHex") to every packet; in the table, do not shorten '
                        "hex values")
    p.add_argument("--out", metavar="PATH", help="write to this file instead of stdout")
    return p


def _frame_object(f: Frame, raw_hex: bool, fields: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """The frame as the dump shows it. `fields` is the decoded payload if the caller has it."""
    obj: dict[str, Any] = {
        "seq": f.seq,
        "t": round(f.t_ns / 1e9, 9),
        "tNs": f.t_ns,
        "tick": f.tick,
        "frame": f.frame,
        "type": type_name(f.type_id),
    }
    if fields is None:
        fields = decode_payload(f.type_id, f.payload)
    if fields is None:
        obj["payloadHex"] = f.payload.hex()
        obj["payloadLen"] = len(f.payload)
    else:
        for key, value in fields.items():
            if isinstance(value, bytes):
                obj[key + "Hex"] = value.hex()  # e.g. "data" becomes "dataHex"
            else:
                obj[key] = value
        # A payload that did not decode cleanly is shown raw as well: it is what one needs then.
        if raw_hex or "_error" in fields:
            obj["payloadHex"] = f.payload.hex()
    if is_meta(f.type_id):
        obj["meta"] = True
    return obj


_FIXED_KEYS = ("seq", "t", "tNs", "tick", "frame", "type")
# Every key the dump itself puts into a frame object. The decoded fields are merged into the
# same object, so no decoder may use one of these names (checked by tests/test_field_names.py).
FRAME_KEYS = _FIXED_KEYS + ("payloadHex", "payloadLen", "meta")
_TABLE_ROW = "{:>10} {:>14} {:>8} {:>9}  {:<16} {}\n"


def _num(value: Any, digits: int = 3) -> str:
    if isinstance(value, float) and abs(value) < 1e9:  # not inf or NaN either: those compare false
        return f"{value:.{digits}f}"
    return f"{value:g}" if isinstance(value, float) else str(value)


def _vec(obj: dict[str, Any], prefix: str, digits: int = 3) -> str:
    """The triple prefixX, prefixY, prefixZ as "(x, y, z)"."""
    return "(" + ", ".join(_num(obj[prefix + axis], digits) for axis in "XYZ") + ")"


def _flag_text(value: Any) -> str:
    return ",".join(value) if value else "-"


def _player_summary(obj: dict[str, Any]) -> str:
    text = (f"entity={obj['entityId']} pos={_vec(obj, 'pos')} motion={_vec(obj, 'motion', 4)} "
            f"yaw={_num(obj['yaw'], 2)} pitch={_num(obj['pitch'], 2)} flags={_flag_text(obj['flags'])}")
    if "inputForward" in obj:  # PLAYER_POST
        text += (f" input=({_num(obj['inputForward'], 2)}, {_num(obj['inputStrafe'], 2)})"
                 f" inputFlags={_flag_text(obj['inputFlags'])}")
    return text


def _other_player_summary(obj: dict[str, Any]) -> str:
    return (f"entity={obj['entityId']} pos={_vec(obj, 'pos')} yaw={_num(obj['yaw'], 2)} "
            f"flags={_flag_text(obj['flags'])} distance={_num(obj['distance'], 2)}")


def _click_summary(obj: dict[str, Any]) -> str:
    return (f"button={obj['button']} hitType={obj['hitType']} hitEntityId={obj['hitEntityId']} "
            f"flags={_flag_text(obj['flags'])} yaw={_num(obj['yaw'], 2)} pitch={_num(obj['pitch'], 2)} "
            f"reach={_num(obj['reach'], 2)}")


def _attack_summary(obj: dict[str, Any]) -> str:
    return (f"target={obj['targetId']} kind={obj['targetKind']} flags={_flag_text(obj['flags'])} "
            f"target pos={_vec(obj, 'target')} distance={_num(obj['distance'], 3)}")


def _session_info_summary(obj: dict[str, Any]) -> str:
    info = obj["info"]
    if not isinstance(info, dict):
        return f"info={json.dumps(info, ensure_ascii=False)}"
    return (f"username={json.dumps(info.get('username'), ensure_ascii=False)} "
            f"keys={sorted(info)} (--format ndjson for the whole object)")


# Compact table text of the big records, by type name. A formatter gets the frame object of a
# record that decoded without error and returns the text of the details column; a record with
# "_error" is shown with all its fields. NDJSON is never abbreviated. Later types add one entry.
_TABLE_FORMATTERS: dict[str, Callable[[dict[str, Any]], str]] = {
    "SESSION_INFO": _session_info_summary,
    "PLAYER_PRE": _player_summary,
    "PLAYER_POST": _player_summary,
    "OTHER_PLAYER": _other_player_summary,
    "CLICK": _click_summary,
    "ATTACK": _attack_summary,
}


def _table_details(obj: dict[str, Any], raw_hex: bool) -> str:
    formatter = _TABLE_FORMATTERS.get(obj["type"])
    parts = []
    summarised = formatter is not None and "_error" not in obj
    if formatter is not None and summarised:
        if obj.get("version") != 1:
            parts.append(f"version={obj.get('version')}")
        parts.append(formatter(obj))
    for key, value in obj.items():
        if key in _FIXED_KEYS or key == "meta":
            continue
        if key.endswith("Hex"):  # payloadHex and the bytes fields; no other key ends like that
            if not raw_hex and len(value) > 2 * _TABLE_HEX_BYTES:
                value = value[:2 * _TABLE_HEX_BYTES] + "..."
            parts.append(f"{key}={value}")
        elif not summarised:
            parts.append(f"{key}={json.dumps(value, ensure_ascii=False)}")
    return " ".join(parts)


# Fields of the records (not packets) that hold an entity id, for the entity filter.
_RECORD_ENTITY_FIELDS: dict[int, tuple[str, ...]] = {
    0x10: ("entityId",),  # SELF_INFO
    0x34: ("entityId",),  # ENTITY_JOIN
    0x30: ("entityId",),  # PLAYER_PRE
    0x31: ("entityId", "ridingEntityId"),  # PLAYER_POST
    0x32: ("entityId",),  # OTHER_PLAYER
    0x33: ("entityId", "ownerId"),  # PROJECTILE
    0x43: ("hitEntityId",),  # CLICK
    0x44: ("targetId",),  # ATTACK
    0x45: ("targetId",),  # ATTACK_RESULT
    0x15: ("targetId",),  # AUTO_INPUT
}


def _record_entity_ids(type_id: int, fields: dict[str, Any]) -> list[int]:
    return [v for name in _RECORD_ENTITY_FIELDS.get(type_id, ())
            if isinstance(v := fields.get(name), int) and not isinstance(v, bool) and v >= 0]


def _decode_net(type_id: int, fields: dict[str, Any]) -> Optional[dict[str, Any]]:
    """The decoded packet of a NET_RX/NET_TX record's fields; None if it holds no packet id."""
    if "_error" in fields or fields.get("packetId") is None:
        return None
    return protocol47.decode_packet("S" if type_id == NET_RX else "C", fields["data"],
                                    cut=fields["cut"], withheld=fields["withheld"])


def _with_packet(obj: dict[str, Any], decoded: Optional[dict[str, Any]], fields: dict[str, Any],
                 raw_hex: bool, no_payload: bool) -> dict[str, Any]:
    """Puts the decoded packet in the place of "dataHex" (see the epilog)."""
    if no_payload:
        return {k: v for k, v in obj.items() if k not in ("dataHex", "payloadHex")}
    if decoded is None:
        return obj
    keep_hex = raw_hex or fields["cut"] or fields["withheld"] or "_error" in decoded
    out: dict[str, Any] = {}
    for key, value in obj.items():
        if key == "dataHex":
            out["data"] = decoded
            if keep_hex:
                out[key] = value
        else:
            out[key] = value
    return out


def _select(prc: PrcFile, args: argparse.Namespace) -> Iterator[tuple[Frame, dict[str, Any]]]:
    """The frames the options select, as (frame, the object the dump shows)."""
    everything = (float("-inf"), float("inf"))
    types: Optional[frozenset[int]] = args.types
    seq_low, seq_high = args.seq or everything
    tick_low, tick_high = args.tick or everything
    t_low, t_high = args.time or everything
    raw_hex: bool = args.raw_hex
    packets: Optional[frozenset[tuple[int, int]]] = args.packets
    with_apply: bool = args.with_apply
    entity_filter = args.entity is not None or args.entity_name is not None
    tracker = EntityTracker() if entity_filter else None
    matched_rx: set[int] = set()  # NET_RX seqs that concern the entity, until their apply ended
    # Seqs of the listed NET_RX records whose PKT_APPLY_END has not come yet (--with-apply).
    listed_rx: set[int] = set()

    def targets() -> set[int]:
        assert tracker is not None
        ids: set[int] = set()
        if args.entity == "self":
            if tracker.self_id is not None:
                ids.add(tracker.self_id)
        elif args.entity is not None:
            ids.add(args.entity)
        if args.entity_name is not None:
            ids |= tracker.ids_for_name(args.entity_name)
        return ids

    for f in prc.frames():
        type_id = f.type_id
        fields: Optional[dict[str, Any]] = None
        decoded: Optional[dict[str, Any]] = None
        concerned = True
        if tracker is not None:
            before = targets()
            tracker.feed_frame(f)  # also this frame: a spawn packet concerns the new entity
            ids = before | targets()
            if type_id == NET_RX or type_id == NET_TX:
                fields = decode_payload(type_id, f.payload)
                assert fields is not None
                decoded = _decode_net(type_id, fields)
                concerned = bool(decoded is not None and ids.intersection(protocol47.entity_ids(
                    "S" if type_id == NET_RX else "C", fields["packetId"], decoded)))
                if concerned and type_id == NET_RX:
                    matched_rx.add(f.seq)
            elif type_id == PKT_APPLY_BEGIN or type_id == PKT_APPLY_END:
                fields = decode_payload(type_id, f.payload)
                rx_seq = fields.get("rxSeq") if fields is not None else None
                concerned = rx_seq in matched_rx
                if type_id == PKT_APPLY_END:
                    matched_rx.discard(rx_seq)
            elif type_id in _RECORD_ENTITY_FIELDS:
                fields = decode_payload(type_id, f.payload)
                concerned = fields is not None and bool(ids.intersection(_record_entity_ids(type_id, fields)))
            else:
                concerned = False
        # The packet filter comes before the ranges: an apply record inside a range can belong
        # to a NET_RX outside of it.
        if packets is not None and (type_id == NET_RX or type_id == NET_TX):
            if fields is None:
                fields = decode_payload(type_id, f.payload)
            if fields is None or (type_id, fields.get("packetId")) not in packets:
                continue
            if with_apply and type_id == NET_RX:
                listed_rx.add(f.seq)
        elif with_apply and (type_id == PKT_APPLY_BEGIN or type_id == PKT_APPLY_END):
            if fields is None:
                fields = decode_payload(type_id, f.payload)
            rx_seq = fields.get("rxSeq") if fields is not None else None
            if rx_seq not in listed_rx:
                continue
            if type_id == PKT_APPLY_END:
                listed_rx.discard(rx_seq)
        elif types is None:
            if packets is not None:
                continue
        elif type_id not in types:
            continue
        if not concerned:
            continue
        if not (seq_low <= f.seq <= seq_high and tick_low <= f.tick <= tick_high
                and t_low <= f.t_ns <= t_high):
            continue
        obj = _frame_object(f, raw_hex, fields)
        if type_id == NET_RX or type_id == NET_TX:
            if fields is None:
                fields = decode_payload(type_id, f.payload)
            if decoded is None and fields is not None and not args.no_payload:
                decoded = _decode_net(type_id, fields)
            if fields is not None:
                obj = _with_packet(obj, decoded, fields, raw_hex, args.no_payload)
        yield f, obj


def _dump(prc: PrcFile, args: argparse.Namespace, out: TextIO) -> None:
    table = args.format == "table"
    encode = json.JSONEncoder(ensure_ascii=False, separators=(",", ":")).encode
    write = out.write
    if table:
        write(_TABLE_ROW.format("seq", "t", "tick", "frame", "type", "details"))
    for f, obj in _select(prc, args):
        if table:
            write(_TABLE_ROW.format(f.seq, f"{f.t_ns / 1e9:.6f}", f.tick, f.frame, obj["type"],
                                    _table_details(obj, args.raw_hex)).rstrip() + "\n")
        else:
            write(encode(obj) + "\n")


def _flatten(obj: dict[str, Any], prefix: str = "") -> dict[str, Any]:
    """Nested dicts become dotted keys; lists and other values are kept (lists as JSON text)."""
    flat: dict[str, Any] = {}
    for key, value in obj.items():
        if isinstance(value, dict):
            flat.update(_flatten(value, f"{prefix}{key}."))
        elif isinstance(value, list):
            flat[prefix + key] = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        else:
            flat[prefix + key] = value
    return flat


def _dump_csv(prc: PrcFile, args: argparse.Namespace, out: TextIO) -> None:
    columns: dict[str, None] = dict.fromkeys(_FIXED_KEYS)
    for _, obj in _select(prc, args):  # first pass: the columns
        columns.update(dict.fromkeys(_flatten(obj)))
    writer = csv.DictWriter(out, fieldnames=list(columns), restval="", lineterminator="\n")
    writer.writeheader()
    for _, obj in _select(prc, args):
        row = {k: (str(v).lower() if isinstance(v, bool) else v) for k, v in _flatten(obj).items()}
        writer.writerow(row)


def _dump_parquet(prc: PrcFile, args: argparse.Namespace, directory: str) -> list[str]:
    """One file per record type; returns the paths written."""
    import pandas  # imported by the caller first, for the message  # noqa: F401

    rows: dict[str, list[dict[str, Any]]] = {}
    for _, obj in _select(prc, args):
        rows.setdefault(obj["type"], []).append(_flatten(obj))
    os.makedirs(directory, exist_ok=True)
    paths = []
    for name, items in rows.items():
        path = os.path.join(directory, f"{name}.parquet")
        pandas.DataFrame(_parquet_columns(items)).to_parquet(path, index=False)
        paths.append(path)
    return paths


_INT64 = (-(2**63), 2**63 - 1)


def _parquet_text(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).hex()
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return str(value)


def _parquet_columns(items: list[dict[str, Any]]) -> dict[str, list[Any]]:
    """The rows as typed columns that pyarrow accepts.

    A column keeps its values if they are all bool, all numbers (int and float may mix; ints
    within 64 bits), all str or all bytes (None is a missing value). Any other column, e.g. an
    enum holding names and the raw int of an unknown value, becomes text: bools as true/false,
    bytes as hex, lists and dicts as JSON.
    """
    names: dict[str, None] = {}
    for row in items:
        names.update(dict.fromkeys(row))
    columns: dict[str, list[Any]] = {}
    for name in names:
        values = [row.get(name) for row in items]
        kinds = set()
        for v in values:
            if v is None:
                continue
            if isinstance(v, bool):
                kinds.add("bool")
            elif isinstance(v, int):
                kinds.add("num" if _INT64[0] <= v <= _INT64[1] else "big")
            elif isinstance(v, float):
                kinds.add("num")
            elif isinstance(v, str):
                kinds.add("str")
            elif isinstance(v, (bytes, bytearray)):
                kinds.add("bytes")
            else:
                kinds.add("other")
        if len(kinds) <= 1 and kinds <= {"bool", "num", "str", "bytes"}:
            columns[name] = values
        else:
            columns[name] = [_parquet_text(v) for v in values]
    return columns


def _schema(prc: PrcFile, out: TextIO) -> None:
    out.write(f"file: {prc.path}\n")
    out.write(f"format version: {prc.format_version}\n")
    for key in ("recordSchema", "mcVersion", "protocol", "modVersion"):
        if key in prc.header:
            out.write(f"{key}: {json.dumps(prc.header[key], ensure_ascii=False)}\n")
    out.write("\nevery frame: seq (uvarint), t (seconds, from dtNanos), tick, frame; the record "
              "fields below follow\n")
    out.write("\nrecord types (docs/FORMAT.md; a field named flags or an enum shows names):\n")
    for type_id in sorted(RECORD_TYPES):
        decoder = DECODERS.get(type_id)
        out.write(f"  0x{type_id:02X} {RECORD_TYPES[type_id]}\n")
        if decoder is None:
            out.write("      (no decoder: shown as payloadHex)\n")
            continue
        for name, kind in decoder.layout:
            if name.startswith("["):
                out.write(f"    {name}\n")
            else:
                out.write(f"      {name}: {kind}\n")
    out.write("\n")
    out.write("\n".join(protocol47.schema_lines()) + "\n")


class _PacketSummary:
    """Packet counts and apply accounting for --summary (FORMAT.md section 8)."""

    def __init__(self) -> None:
        self.seen = False  # the file has a packet record of any of the four types
        # (record type id, packet id) -> [records, sum of originalLength, cut, withheld]
        self.packets: dict[tuple[int, Optional[int]], list[int]] = {}
        self.first_rx: Optional[str] = None
        self.begins = 0
        self.ends = 0
        self.begin_without_end = 0
        self.end_without_begin = 0
        self.end_mismatch = 0
        self.no_waiting_rx = 0  # apply records whose rxSeq is not in `waiting`
        self.by_design = 0  # NET_RX records of packets that never get an apply
        # seq -> (packet id, t) of the NET_RX records no apply record has named yet. Smaller
        # than the set of all NET_RX seqs: an entry leaves at its first apply record. What
        # never gets one stays to the end; that is little in a regular file, but every NET_RX
        # in a file that was written without apply records.
        self.waiting: dict[int, tuple[Optional[int], int]] = {}
        self.is_open = False  # a BEGIN has come whose END has not
        self.open_rx: Optional[int] = None  # its rxSeq
        self.open_had_rx = False  # whether that rxSeq was in `waiting`

    def add(self, f: Frame) -> None:
        self.seen = True
        fields = decode_payload(f.type_id, f.payload) or {}
        if f.type_id == NET_RX or f.type_id == NET_TX:
            packet_id: Optional[int] = fields.get("packetId")
            entry = self.packets.get((f.type_id, packet_id))
            if entry is None:
                entry = self.packets[(f.type_id, packet_id)] = [0, 0, 0, 0]
            entry[0] += 1
            entry[1] += fields.get("originalLength", 0)
            entry[2] += fields.get("cut", False)
            entry[3] += fields.get("withheld", False)
            if f.type_id == NET_RX:
                if self.first_rx is None:
                    self.first_rx = f"{self._name(NET_RX, packet_id)} (seq {f.seq})"
                if packet_id in NETWORK_THREAD_IDS:
                    self.by_design += 1
                else:
                    self.waiting[f.seq] = (packet_id, f.t_ns)
            return
        rx_seq: Optional[int] = fields.get("rxSeq")  # None if the payload is damaged
        if f.type_id == PKT_APPLY_BEGIN:
            self.begins += 1
            if self.is_open:
                self.begin_without_end += 1  # apply records never nest
            self.is_open = True
            self.open_rx = rx_seq
            self.open_had_rx = had_rx = self.waiting.pop(rx_seq, None) is not None
        else:
            self.ends += 1
            if self.is_open and rx_seq == self.open_rx:
                self.is_open = False
                had_rx = self.open_had_rx
            else:
                # An END that does not match leaves the BEGIN open: its own END may follow.
                if self.is_open:
                    self.end_mismatch += 1
                else:
                    self.end_without_begin += 1
                had_rx = self.waiting.pop(rx_seq, None) is not None
        if not had_rx:
            self.no_waiting_rx += 1

    @staticmethod
    def _name(type_id: int, packet_id: Optional[int]) -> str:
        if packet_id is None:
            return "(no packet id)"
        return packet_name("S" if type_id == NET_RX else "C", packet_id)

    def write(self, out: TextIO, line: Callable[[str, object], None], last_t: int) -> None:
        def records(type_id: int) -> int:
            return sum(entry[0] for key, entry in self.packets.items() if key[0] == type_id)

        def detail(label: str, value: object, indent: str = "  ") -> None:
            out.write(f"{indent}{label + ':':<{44 - len(indent)}} {value}\n")

        line("packets", f"{records(NET_RX)} received (NET_RX), {records(NET_TX)} sent (NET_TX)")
        if self.packets:
            row = "  {:<7} {:<5} {:<28} {:>9} {:>12} {:>9} {:>9}\n"
            out.write(row.format("record", "id", "packet", "count", "origBytes", "cut", "withheld"))
            for key in sorted(self.packets, key=lambda k: (k[0], k[1] is None, k[1] or 0)):
                type_id, packet_id = key
                out.write(row.format(type_name(type_id), "-" if packet_id is None else f"0x{packet_id:02X}",
                                     self._name(type_id, packet_id), *self.packets[key]))
        line("first packet received",
             self.first_rx if self.first_rx is not None else "none (no NET_RX record)")
        line("packet apply", f"{self.begins} PKT_APPLY_BEGIN, {self.ends} PKT_APPLY_END")
        begin_without_end = self.begin_without_end + self.is_open
        detail("BEGIN without END", str(begin_without_end)
               + (" (the last BEGIN is still open at the end of the file)" if self.is_open else ""))
        detail("END without BEGIN", self.end_without_begin)
        detail("END not matching the open BEGIN", self.end_mismatch)
        detail("rxSeq without a waiting NET_RX", str(self.no_waiting_rx)
               + (" apply record(s): no earlier NET_RX has that seq, or it had its apply already"
                  if self.no_waiting_rx else ""))
        late = 0  # received within the last second of the file: normally still waiting
        earlier: dict[str, int] = {}
        for packet_id, t in self.waiting.values():
            if t >= last_t - _SECOND_NS:
                late += 1
            else:
                name = self._name(NET_RX, packet_id)
                earlier[name] = earlier.get(name, 0) + 1
        detail("NET_RX without apply", self.by_design + len(self.waiting))
        design_ids = ", ".join(f"S{packet_id:02X}" for packet_id in sorted(NETWORK_THREAD_IDS))
        detail("by design", f"{self.by_design} ({design_ids}: handled on the network thread)", "    ")
        detail("others", f"{len(self.waiting)} ({late} of them within the last second of the file)", "    ")
        if earlier:
            detail("others before the last second", ", ".join(
                f"{count} {name}" for name, count in sorted(earlier.items())), "    ")


AUTO_INPUT = 0x15
_INPUT_TYPES = (0x40, 0x41, 0x42, 0x43, 0x44)  # KEY, MOUSE_BUTTON, LOOK_DELTA, CLICK, ATTACK


def _median(values: list[int]) -> float:
    """Median of a sorted list."""
    mid = len(values) // 2
    return float(values[mid]) if len(values) % 2 else (values[mid - 1] + values[mid]) / 2


_PACKET_RECORDS = frozenset({NET_RX, NET_TX, PKT_APPLY_BEGIN, PKT_APPLY_END})


def _summary(prc: PrcFile, out: TextIO) -> Optional[FormatError]:
    """Prints the summary. Returns the error if the body turned out to be corrupt part-way."""
    packets = _PacketSummary()
    counts: dict[int, list[int]] = {}  # type id -> [frames, payload bytes]
    total = 0
    data_records = 0
    first_seq: Optional[int] = None
    last_seq = 0
    gaps = 0  # seq values missing between data records, counted from seq 1
    out_of_order = 0
    reported: Optional[int] = None  # droppedRecords of the last STATS or END
    reported_by = ""
    gaps_when_reported = 0
    max_queue: Optional[int] = None
    end_reason: Optional[str] = None
    tick_range: Optional[list[int]] = None
    frame_range: Optional[list[int]] = None
    last_t = 0
    ticks = 0
    rendered = 0
    frames_in_tick: list[int] = []  # FRAME records between consecutive TICK_STARTs
    frames_since_tick: Optional[int] = None  # None before the first TICK_START
    error: Optional[FormatError] = None
    tracker = EntityTracker()
    auto_runs = 0  # AUTO_INPUT RUN_START records
    auto_clicks = 0  # clicksDone of the RUN_END records
    auto_ends: dict[Any, int] = {}  # RUN_END reason -> count
    try:
        for f in prc.frames():
            total += 1
            tracker.feed_frame(f)
            if f.type_id == AUTO_INPUT:
                auto = decode_payload(f.type_id, f.payload) or {}
                if auto.get("event") == "RUN_START":
                    auto_runs += 1
                elif auto.get("event") == "RUN_END":
                    auto_clicks += auto.get("clicksDone", 0)
                    auto_ends[auto.get("reason")] = auto_ends.get(auto.get("reason"), 0) + 1
            last_t = f.t_ns
            entry = counts.get(f.type_id)
            if entry is None:
                entry = counts[f.type_id] = [0, 0]
            entry[0] += 1
            entry[1] += len(f.payload)
            if f.type_id == TICK_START:
                ticks += 1
                if frames_since_tick is not None:
                    frames_in_tick.append(frames_since_tick)
                frames_since_tick = 0
            elif f.type_id == FRAME:
                rendered += 1
                if frames_since_tick is not None:
                    frames_since_tick += 1
            if tick_range is None or frame_range is None:
                tick_range = [f.tick, f.tick]
                frame_range = [f.frame, f.frame]
            else:
                if f.tick < tick_range[0]:
                    tick_range[0] = f.tick
                elif f.tick > tick_range[1]:
                    tick_range[1] = f.tick
                if f.frame < frame_range[0]:
                    frame_range[0] = f.frame
                elif f.frame > frame_range[1]:
                    frame_range[1] = f.frame
            if not is_meta(f.type_id):
                data_records += 1
                if first_seq is None:
                    first_seq = f.seq
                if f.seq > last_seq:
                    gaps += f.seq - last_seq - 1
                    last_seq = f.seq
                else:
                    out_of_order += 1
                if f.type_id in _PACKET_RECORDS:
                    packets.add(f)
            elif f.type_id == STATS or f.type_id == END:
                fields = decode_payload(f.type_id, f.payload) or {}
                if "droppedRecords" in fields:
                    reported = fields["droppedRecords"]
                    reported_by = f"{type_name(f.type_id)} at seq {f.seq}"
                    gaps_when_reported = gaps
                if f.type_id == STATS:
                    for key in ("queueDepth", "maxQueueDepth"):
                        if key in fields and (max_queue is None or fields[key] > max_queue):
                            max_queue = fields[key]
                else:
                    end_reason = fields.get("reason")
    except FormatError as e:
        error = e

    def line(label: str, value: object) -> None:
        out.write(f"{label + ':':<17} {value}\n")

    line("file", f"{prc.path} ({os.path.getsize(prc.path)} bytes)")
    line("format version", prc.format_version)
    line("compressed", "yes (zlib)" if prc.compressed else "no")
    out.write("header:\n")
    for key, value in prc.header.items():
        out.write(f"  {key}: {json.dumps(value, ensure_ascii=False)}\n")
    if "previousRecordingId" in prc.header:
        line("continues", f"the file of recording {prc.header['previousRecordingId']} (rotated)")
    line("duration", f"{last_t / 1e9:.6f} s (t of the last frame)")
    line("frames", f"{total} ({data_records} data records, {total - data_records} meta records)")
    if counts:
        out.write(f"  {'id':<5} {'type':<16} {'frames':>10} {'payload bytes':>14}\n")
        for type_id in sorted(counts):
            n, size = counts[type_id]
            out.write(f"  0x{type_id:02X}  {type_name(type_id):<16} {n:>10} {size:>14}\n")
    line("seq", f"{first_seq}..{last_seq} (data records)" if first_seq is not None else "no data records")
    if out_of_order:
        line("seq order", f"{out_of_order} data record(s) with a seq not above the one before: "
                          "the file violates the format")
    line("dropped records", f"{gaps} (missing seq values among the data records)")
    if reported is None:
        line("reported dropped", "nothing (no STATS or END record)")
    elif reported == gaps_when_reported:
        line("reported dropped", f"{reported} ({reported_by})")
    elif reported > gaps_when_reported:
        # Not an error: a drop is counted when it happens, but a gap only shows once a later
        # record is written, and drops after the last written record never show.
        line("reported dropped", f"{reported} ({reported_by}); {reported - gaps_when_reported} of "
                                 "them not visible as seq gaps up to that record")
    else:
        line("reported dropped", f"{reported} ({reported_by}) MISMATCH: the seq gaps up to that "
                                 f"record give {gaps_when_reported}")
    line("max queue depth", max_queue if max_queue is not None else "unknown (no STATS record)")
    line("tick range", f"{tick_range[0]}..{tick_range[1]}" if tick_range else "-")
    line("frame range", f"{frame_range[0]}..{frame_range[1]}" if frame_range else "-")
    if ticks:
        line("ticks", f"{ticks} (TICK_START)")
    if rendered:
        line("rendered frames", f"{rendered} (FRAME)")
    if frames_in_tick:
        frames_in_tick.sort()
        line("frames per tick", f"min {frames_in_tick[0]}, median {_median(frames_in_tick):g}, "
                                f"max {frames_in_tick[-1]} (FRAME records between TICK_STARTs)")
    present = [f"{RECORD_TYPES[t]} {counts[t][0]}" for t in _INPUT_TYPES if t in counts]
    if present:
        line("input records", ", ".join(present))
    if auto_runs or AUTO_INPUT in counts:
        reasons = ", ".join(f"{count} {json.dumps(reason, ensure_ascii=False)}"
                            for reason, count in sorted(auto_ends.items(), key=lambda kv: str(kv[0])))
        line("auto runs", f"{auto_runs} started (AUTO_INPUT RUN_START), {sum(auto_ends.values())} ended"
                          f" ({reasons or 'none'}), {auto_clicks} clicks done")
    if tracker.names_by_uuid:
        names = sorted(set(tracker.names_by_uuid.values()), key=str.lower)
        shown = ", ".join(names[:30]) + (f", ... ({len(names)} in all)" if len(names) > 30 else "")
        own = f"; the local player is {tracker.self_name}" if tracker.self_name else ""
        line("players seen", f"{len(names)}: {shown}{own}")
    if packets.seen:
        packets.write(out, line, last_t)
    if error is not None:
        end = f"CORRUPT after {total} frame(s): {error}"
    else:
        if prc.clean_end:
            end = f"clean (END, reason {json.dumps(end_reason, ensure_ascii=False)})"
        elif END in counts:
            end = "not clean: the END record is not the last frame"
        else:
            end = "not clean: no END record"
        if prc.truncated:
            end += ("; TRUNCATED: " + ("the zlib stream has no final block" if prc.compressed
                                       else "the file ends inside a frame"))
    line("end", end)
    return error


def _causal(prc: PrcFile, args: argparse.Namespace, out: TextIO) -> bool:
    """--causal; False if the chain asked for by --attack/--hit does not exist."""
    from analysis import causal  # only needed here

    stream = causal.load(prc)
    attacks = causal.attack_chains(stream)
    hits = causal.s12_chains(stream)
    if args.attack is not None or args.hit is not None:
        kind, n, pool = (("attack", args.attack, attacks) if args.attack is not None
                         else ("hit", args.hit, hits))
        if not 1 <= n <= len(pool):
            print(f"prcdump.py: no {kind} chain {n} (the file has {len(pool)})", file=sys.stderr)
            return False
        chains = [pool[n - 1]]
    else:
        chains = sorted(attacks + hits, key=lambda c: c["seq"])
    if args.format == "table":
        for c in chains:
            out.write(causal.format_table(c) + "\n\n")
        if args.attack is None and args.hit is None:
            out.write(causal.format_summary(causal.summarize(attacks, hits)) + "\n")
    else:
        for c in chains:
            out.write(json.dumps(c, ensure_ascii=False, separators=(",", ":")) + "\n")
    return True


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.summary or args.header or args.schema:
        for option in ("format", "types", "packets", "with_apply", "seq", "tick", "time", "raw_hex",
                       "entity", "entity_name", "no_payload", "parquet"):
            if getattr(args, option):
                parser.error(f"--{option.replace('_', '-')} only applies to the frame dump, "
                             "not to --summary, --header or --schema")
    if (args.attack is not None or args.hit is not None) and not args.causal:
        parser.error("--attack and --hit need --causal")
    if args.attack is not None and args.hit is not None:
        parser.error("--attack and --hit cannot be combined")
    if args.causal:
        for option in ("types", "packets", "with_apply", "seq", "tick", "time", "raw_hex",
                       "entity", "entity_name", "no_payload", "parquet"):
            if getattr(args, option):
                parser.error(f"--{option.replace('_', '-')} does not apply to --causal")
        if args.format == "csv":
            parser.error("--causal writes ndjson or table, not csv")
    if args.with_apply and args.packets is None:
        parser.error("--with-apply needs --packets")
    if args.parquet is not None:
        if args.format is not None:
            parser.error("--parquet writes files and takes no --format")
        if args.out is not None:
            parser.error("--parquet writes into its directory and takes no --out")
        try:
            import pandas  # noqa: F401
            import pyarrow  # noqa: F401
        except ImportError as e:
            print(f"prcdump.py: --parquet needs the optional packages pandas and pyarrow "
                  f"({e.name or e}); install them (pip install pandas pyarrow) or use --format "
                  f"csv", file=sys.stderr)
            return 1
    if (args.out is not None and os.path.exists(args.out) and os.path.exists(args.file)
            and os.path.samefile(args.out, args.file)):
        parser.error("--out is the input file; writing to it would destroy the recording")
    out: TextIO = sys.stdout
    try:
        with PrcFile.open(args.file) as prc:
            # UTF-8 whatever the locale says. backslashreplace: a lone surrogate from a \uD800
            # escape in the header cannot be encoded, and its escape is valid JSON again.
            if args.out is not None:
                out = open(args.out, "w", encoding="utf-8", errors="backslashreplace", newline="\n")
            elif hasattr(out, "reconfigure"):
                out.reconfigure(encoding="utf-8", errors="backslashreplace")
            try:
                if args.header:
                    out.write(json.dumps(prc.header, indent=2, ensure_ascii=False) + "\n")
                elif args.schema:
                    _schema(prc, out)
                elif args.causal:
                    if not _causal(prc, args, out):
                        return 1
                elif args.summary:
                    error = _summary(prc, out)
                    if error is not None:
                        raise error
                elif args.parquet is not None:
                    for path in _dump_parquet(prc, args, args.parquet):
                        print(path, file=sys.stderr)
                elif args.format == "csv":
                    _dump_csv(prc, args, out)
                else:
                    _dump(prc, args, out)
            finally:
                # Before any message on stderr, so the two do not interleave out of order.
                if args.out is not None:
                    out.close()
                else:
                    out.flush()
    except BrokenPipeError:
        # The reader of stdout went away (`| head`). Point stdout at /dev/null so that the
        # interpreter's flush at exit does not fail a second time.
        try:
            devnull = os.open(os.devnull, os.O_WRONLY)
            os.dup2(devnull, sys.stdout.fileno())
            os.close(devnull)
        except (OSError, ValueError, AttributeError):
            pass
        return 0
    except (FormatError, OSError) as e:
        print(f"prcdump.py: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
