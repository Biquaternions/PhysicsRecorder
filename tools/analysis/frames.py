"""pandas DataFrames from a .prc file (PLAN.md phase 7).

    from analysis import frames
    t = frames.ticks("a.prc")                        # one row per client tick
    p = frames.packets("a.prc", ids=["S12"])         # decoded NET_RX / NET_TX rows
    o = frames.other_players("a.prc")
    r = frames.records("a.prc", "CLICK")             # any record type, decoded
    f = frames.frames("a.prc")                       # the render frames (FRAME records)

Conventions shared by every function:

  * seq, tick, frame are the ints of the frame header; t_ns is the absolute time in integer
    nanoseconds (the running sum of dtNanos, int64), t_s the same in seconds (float64).
  * Raw integer fields stay ints (int64, or pandas Int64 when some rows have none). Flag sets
    (fields whose name ends in "flags") give the names of the set bits joined with "|" in the
    column itself plus one boolean column per bit named <column>_<bit>.
  * Nested dicts are flattened with "_" ({"a": {"b": 1}} gives a_b); lists stay Python lists.
  * "version" fields are dropped; a decoding problem is kept as text in an "error" column.

pandas is imported on first use, so importing this module (or tools/prc) needs none.
"""

from __future__ import annotations

from typing import Any, Iterable, Optional, Union

from prc import protocol47
from prc.container import Frame, PrcFile
from prc.entities import EntityTracker
from prc.records import TYPE_IDS, decode_payload, type_name

__all__ = ["ticks", "other_players", "packets", "records", "frames", "header"]

TICK_START, TICK_END, PLAYER_PRE, PLAYER_POST = 0x21, 0x22, 0x30, 0x31
OTHER_PLAYER, FRAME_REC, NET_RX, NET_TX = 0x32, 0x20, 0x50, 0x51

_I64_MIN, _I64_MAX = -(1 << 63), (1 << 63) - 1


def _pd() -> Any:
    try:
        import pandas
    except ImportError as e:  # pragma: no cover
        raise ImportError("analysis.frames needs pandas (pip install -r "
                          "tools/requirements-analysis.txt)") from e
    return pandas


# ---------------------------------------------------------------------------------------------
# Row building

def _flatten(prefix: str, fields: dict[str, Any], out: dict[str, Any], flag_keys: set[str],
             skip: Iterable[str] = ()) -> None:
    for name, value in fields.items():
        if name == "version" or name in skip:
            continue
        key = prefix + ("error" if name == "_error" else name)
        if isinstance(value, dict):
            _flatten(key + "_", value, out, flag_keys)
        elif (name.lower().endswith("flags") and isinstance(value, list)
              and all(isinstance(v, str) for v in value)):
            flag_keys.add(key)
            out[key] = value
        else:
            out[key] = value


def _column(pd: Any, values: list[Any]) -> Any:
    """A Series with the narrowest faithful dtype; None is missing."""
    present = [v for v in values if v is not None]
    if present and all(isinstance(v, bool) for v in present):
        return pd.array(values, dtype="boolean")
    if present and all(isinstance(v, int) and not isinstance(v, bool) for v in present):
        if all(_I64_MIN <= v <= _I64_MAX for v in present):
            return pd.array(values, dtype="Int64" if len(present) < len(values) else "int64")
        return pd.Series(values, dtype=object)
    if present and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in present):
        return pd.array([float("nan") if v is None else v for v in values], dtype="float64")
    return pd.Series(values, dtype=object)


def _dataframe(rows: list[dict[str, Any]], flag_keys: set[str], first: tuple[str, ...] = ()) -> Any:
    pd = _pd()
    names: dict[str, None] = dict.fromkeys(first)
    for row in rows:
        names.update(dict.fromkeys(row))
    bits: dict[str, list[str]] = {}
    for key in flag_keys:
        seen: dict[str, None] = {}
        for row in rows:
            seen.update(dict.fromkeys(row.get(key) or ()))
        bits[key] = sorted(seen)
    data: dict[str, Any] = {}
    for name in names:
        values = [row.get(name) for row in rows]
        if name in flag_keys:
            for bit in bits[name]:
                data[f"{name}_{bit}"] = pd.array(
                    [None if v is None else bit in v for v in values], dtype="boolean")
            data[name] = pd.Series(["|".join(v) if v is not None else None for v in values],
                                   dtype=object)
        else:
            data[name] = _column(pd, values)
    # Flag columns of a bit set follow their summary column, in a stable order.
    ordered: list[str] = []
    for name in names:
        ordered.append(name)
        ordered.extend(f"{name}_{b}" for b in bits.get(name, ()))
    return pd.DataFrame({k: data[k] for k in ordered if k in data})


def _head(frame: Frame, extra: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    row: dict[str, Any] = {"seq": frame.seq, "t_ns": frame.t_ns, "t_s": frame.t_ns / 1e9,
                           "tick": frame.tick, "frame": frame.frame}
    if extra:
        row.update(extra)
    return row


_HEAD = ("seq", "t_ns", "t_s", "tick", "frame")


def _iter(path: Any) -> Iterable[Frame]:
    with PrcFile.open(path) as prc:
        yield from prc.frames()


def _resolve(type_arg: Union[int, str]) -> int:
    if isinstance(type_arg, int):
        return type_arg
    name = type_arg.upper()
    if name in TYPE_IDS:
        return TYPE_IDS[name]
    if name.startswith("UNKNOWN_0X"):
        return int(name[10:], 16)
    raise ValueError(f"unknown record type {type_arg!r}")


# ---------------------------------------------------------------------------------------------
# Public API

def header(path: Any) -> dict[str, Any]:
    """The JSON header of the file."""
    with PrcFile.open(path) as prc:
        return prc.header


def records(path: Any, type: Union[int, str], *, prefix: str = "") -> Any:
    """Every record of one type, decoded, one row per record.

    type is a name ("CLICK") or an id. Columns: seq, t_ns, t_s, tick, frame, then the decoded
    fields (with `prefix` in front). A type without a decoder gives a bytes column "payload".
    """
    type_id = _resolve(type)
    rows: list[dict[str, Any]] = []
    flag_keys: set[str] = set()
    for fr in _iter(path):
        if fr.type_id != type_id:
            continue
        row = _head(fr)
        fields = decode_payload(type_id, fr.payload)
        if fields is None:
            row["payload"] = fr.payload
        else:
            _flatten(prefix, fields, row, flag_keys)
        rows.append(row)
    return _dataframe(rows, flag_keys, _HEAD)


def frames(path: Any) -> Any:
    """The FRAME records (one per rendered frame): renderPartialTicks, elapsedTicks, fps."""
    return records(path, FRAME_REC)


def ticks(path: Any) -> Any:
    """One row per client tick.

    Columns: tick, seq, t_ns / t_s (TICK_START), end_t_ns / end_t_s (TICK_END), the TICK_START
    fields as start_*, TICK_END as end_*, PLAYER_PRE as pre_*, PLAYER_POST as post_*. A tick
    that lacks a record has missing values in its columns. If a record repeats within a tick,
    the first START/PRE and the last END/POST are kept. Rows are sorted by tick.
    """
    spec = {TICK_START: ("start_", False), TICK_END: ("end_", True),
            PLAYER_PRE: ("pre_", False), PLAYER_POST: ("post_", True)}
    by_tick: dict[int, dict[str, Any]] = {}
    flag_keys: set[str] = set()
    for fr in _iter(path):
        entry = spec.get(fr.type_id)
        if entry is None:
            continue
        prefix, keep_last = entry
        row = by_tick.get(fr.tick)
        if row is None:
            row = by_tick[fr.tick] = {"tick": fr.tick, "seq": fr.seq, "t_ns": fr.t_ns,
                                      "t_s": fr.t_ns / 1e9, "_seen": set()}
        if prefix in row["_seen"] and not keep_last:
            continue
        row["_seen"].add(prefix)
        if fr.type_id == TICK_START:
            row.update(seq=fr.seq, t_ns=fr.t_ns, t_s=fr.t_ns / 1e9)
        elif fr.type_id == TICK_END:
            row["end_t_ns"] = fr.t_ns
            row["end_t_s"] = fr.t_ns / 1e9
        fields = decode_payload(fr.type_id, fr.payload) or {}
        # A repeated record replaces the earlier one entirely.
        for key in [k for k in row if k.startswith(prefix) and k != "end_t_ns" and k != "end_t_s"]:
            del row[key]
        _flatten(prefix, fields, row, flag_keys)
    rows = [by_tick[t] for t in sorted(by_tick)]
    for row in rows:
        del row["_seen"]
    return _dataframe(rows, flag_keys, ("tick", "seq", "t_ns", "t_s", "end_t_ns", "end_t_s"))


def other_players(path: Any) -> Any:
    """OTHER_PLAYER rows (the other players in render range, one record each per tick).

    Columns: seq, t_ns, t_s, tick, frame, name, uuid (None while unknown), then the decoded
    fields (entityId, pos*, prevPos*, yaw, ..., flags with its bit columns).
    """
    tracker = EntityTracker()
    known: dict[int, tuple[Optional[str], Optional[str]]] = {}  # last (name, uuid) per entity id
    rows: list[dict[str, Any]] = []
    flag_keys: set[str] = set()
    for fr in _iter(path):
        tracker.feed_frame(fr)
        if fr.type_id != OTHER_PLAYER:
            continue
        fields = decode_payload(fr.type_id, fr.payload) or {}
        eid = fields.get("entityId")
        name = uuid = None
        if eid is not None:
            # Remembered per id, so a player whose despawn packet came first keeps its name.
            old = known.get(eid, (None, None))
            name = tracker.name_of(eid) or old[0]
            uuid = tracker.uuid_of(eid) or old[1]
            known[eid] = (name, uuid)
        row = _head(fr, {"name": name, "uuid": uuid})
        _flatten("", fields, row, flag_keys)
        rows.append(row)
    return _dataframe(rows, flag_keys, (*_HEAD, "name", "uuid"))


def _packet_filter(ids: Optional[Iterable[Any]]) -> Optional[Any]:
    """ids: ints (either direction), "S12" / "C03" style tags, packet names ("S12
    EntityVelocity") or (direction, id) pairs."""
    if ids is None:
        return None
    if isinstance(ids, (int, str)):
        ids = [ids]
    any_dir: set[int] = set()
    exact: set[tuple[str, int]] = set()
    for item in ids:
        if isinstance(item, int):
            any_dir.add(item)
        elif isinstance(item, tuple):
            exact.add((item[0].upper(), int(item[1])))
        else:
            tag = str(item).split()[0].upper()
            if len(tag) < 2 or tag[0] not in "SC":
                raise ValueError(f"bad packet selector {item!r}")
            exact.add((tag[0], int(tag[1:], 16)))
    return lambda d, i: i in any_dir or (d, i) in exact


def _entity_cols(direction: str, packet_id: int, decoded: dict[str, Any],
                 tracker: EntityTracker, before: dict[int, tuple[Optional[str], Optional[str]]]
                 ) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name in protocol47.ENTITY_ID_FIELDS.get((direction, packet_id), ()):
        value = decoded.get(name)

        def look(i: int) -> tuple[Optional[str], Optional[str]]:
            name_, type_ = tracker.name_of(i), tracker.type_of(i)
            old = before.get(i, (None, None))
            return (name_ if name_ is not None else old[0], type_ if type_ is not None else old[1])
        if isinstance(value, list):
            looked = [look(v) for v in value if isinstance(v, int)]
            out[f"{name}_name"] = [n for n, _ in looked]
            out[f"{name}_type"] = [t for _, t in looked]
        elif isinstance(value, int) and not isinstance(value, bool):
            out[f"{name}_name"], out[f"{name}_type"] = look(value)
    return out


def packets(path: Any, ids: Optional[Iterable[Any]] = None, decode: bool = True, *,
            prefix: str = "d_", raw: bool = False) -> Any:
    """NET_RX / NET_TX rows, in file order.

    ids selects packets: ints (either direction), tags like "S12" or "C03" (hex), packet names
    or (direction, id) pairs; None keeps all. Columns: seq, t_ns, t_s, tick, frame, record
    ("NET_RX" / "NET_TX"), dir ("S" clientbound / "C" serverbound), packetId, packet (name),
    cut, withheld, thread (NET_TX only), originalLength, size, then, with decode=True, the
    decoded fields with `prefix` ("d_") and, for each entity id field X, X_name / X_type
    resolved from the stream at that point (the state after the packet, or before it for a
    packet that removes the entity). error holds a decoding problem. raw=True adds the
    undecoded bytes as "data".
    """
    keep = _packet_filter(ids)
    tracker = EntityTracker()
    rows: list[dict[str, Any]] = []
    flag_keys: set[str] = set()
    for fr in _iter(path):
        if fr.type_id not in (NET_RX, NET_TX):
            tracker.feed_frame(fr)
            continue
        direction = "S" if fr.type_id == NET_RX else "C"
        fields = decode_payload(fr.type_id, fr.payload) or {}
        pid = fields.get("packetId")
        wanted = keep is None or (pid is not None and keep(direction, pid))
        decoded: Optional[dict[str, Any]] = None
        before: dict[int, tuple[Optional[str], Optional[str]]] = {}
        if wanted and decode and "data" in fields and pid is not None:
            decoded = protocol47.decode_packet(direction, fields["data"], cut=fields["cut"],
                                               withheld=fields["withheld"])
            if direction == "S" and pid in (0x01, 0x07, 0x13):
                for eid in list(tracker.entities):
                    before[eid] = (tracker.name_of(eid), tracker.type_of(eid))
        if direction == "S":
            tracker.feed_frame(fr)
        if not wanted:
            continue
        data = fields.get("data")
        row = _head(fr, {"record": type_name(fr.type_id), "dir": direction, "packetId": pid,
                         "packet": fields.get("packet"), "cut": fields.get("cut"),
                         "withheld": fields.get("withheld")})
        if direction == "C":
            row["thread"] = fields.get("thread")
        row["originalLength"] = fields.get("originalLength")
        row["size"] = None if data is None else len(data)
        if "_error" in fields:
            row["error"] = fields["_error"]
        if decoded is not None:
            if "_error" in decoded:
                row["error"] = decoded["_error"] if "error" not in row else row["error"]
            _flatten(prefix, {k: v for k, v in decoded.items() if k != "_error"}, row, flag_keys)
            row.update({prefix + k: v for k, v in
                        _entity_cols(direction, pid, decoded, tracker, before).items()})
        if raw:
            row["data"] = data
        rows.append(row)
    return _dataframe(rows, flag_keys, (*_HEAD, "record", "dir", "packetId", "packet", "cut",
                                        "withheld", "thread", "originalLength", "size", "error"))
