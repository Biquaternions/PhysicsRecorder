"""Record type table and payload decoders (docs/FORMAT.md sections 5 to 8)."""

from __future__ import annotations

import json
from typing import Any, Callable, NamedTuple, Optional

from .packets import packet_name, read_packet_id
from .primitives import ByteReader

# Ids 0x35 and 0x52 are retired: they have no name, and a file that contains them shows them as
# unknown types.
RECORD_TYPES: dict[int, str] = {
    0x01: "STATS",
    0x02: "END",
    0x10: "SELF_INFO",
    0x11: "WORLD",
    0x12: "MARKER",
    0x13: "SCENARIO",
    0x14: "CLOCK",
    0x15: "AUTO_INPUT",
    0x16: "SESSION_INFO",
    0x20: "FRAME",
    0x21: "TICK_START",
    0x22: "TICK_END",
    0x30: "PLAYER_PRE",
    0x31: "PLAYER_POST",
    0x32: "OTHER_PLAYER",
    0x33: "PROJECTILE",
    0x34: "ENTITY_JOIN",
    0x40: "KEY",
    0x41: "MOUSE_BUTTON",
    0x42: "LOOK_DELTA",
    0x43: "CLICK",
    0x44: "ATTACK",
    0x45: "ATTACK_RESULT",
    0x50: "NET_RX",
    0x51: "NET_TX",
    0x53: "PKT_APPLY_BEGIN",
    0x54: "PKT_APPLY_END",
}

TYPE_IDS: dict[str, int] = {name: type_id for type_id, name in RECORD_TYPES.items()}

STATS = 0x01
END = 0x02
TICK_START = 0x21
FRAME = 0x20
NET_RX = 0x50
NET_TX = 0x51
PKT_APPLY_BEGIN = 0x53
PKT_APPLY_END = 0x54

META_TYPES: frozenset[int] = frozenset({STATS, END})


def is_meta(type_id: int) -> bool:
    """True for the whole range FORMAT.md reserves for meta records, known or not.

    Meta records repeat the seq of the last data record, so an unknown one must not be counted
    as a data record.
    """
    return 0x01 <= type_id <= 0x0F


def type_name(type_id: int) -> str:
    name = RECORD_TYPES.get(type_id)
    return name if name is not None else f"UNKNOWN_0x{type_id:02X}"


class Decoder(NamedTuple):
    """A payload decoder and the names of the fields it can put in its result.

    `names` lists every key `decode` can emit, in any of its results, except "_error". The
    dump merges the decoded fields into the keys of the frame itself, so the names are checked
    against those by a test (tests/test_field_names.py), which also runs each decoder to see
    that it emits nothing it does not declare. A field holding `bytes` is written by the dump
    as hex under its name plus "Hex".
    """
    names: tuple[str, ...]
    decode: Callable[[ByteReader], dict[str, Any]]
    # (field name, type text) in wire order, for --schema; a group of fields that only some
    # payloads have is a name starting with "[" and an empty type text, like "[event 1 KEY]".
    layout: tuple[tuple[str, str], ...] = ()


def describe_reader(read: Callable[..., Any]) -> str:
    """Type text of a field reader, for --schema."""
    desc = getattr(read, "desc", None)
    if desc is not None:
        return desc
    name = getattr(read, "__name__", "?")
    return {"str_": "str", "bytes_": "bytes"}.get(name, name)


def _fields(*spec: tuple[str, Callable[[ByteReader], Any]]) -> Decoder:
    """Decoder for a payload that is a fixed sequence of fields.

    Stops at the first field that cannot be read and reports it under "_error", keeping the
    fields before it.
    """
    def decode(r: ByteReader) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for name, read in spec:
            try:
                out[name] = read(r)
            except ValueError as e:  # Truncated or FormatError
                out["_error"] = f"{name}: {e}"
                break
        return out
    return Decoder(tuple(name for name, _ in spec), decode,
                   tuple((name, describe_reader(read)) for name, read in spec))


_FLAG_CUT = 0x01
_FLAG_WITHHELD = 0x02
_TX_THREADS = {0: "client", 1: "network", 2: "other"}


def _packet(direction: str, has_thread: bool) -> Decoder:
    """Decoder for NET_RX (direction "S") and NET_TX ("C", with the thread byte).

    A complete payload gives packetId and packet first, then the fields in payload order.
    packetId and packet are None when data is empty or ends inside the id. A payload that is
    cut short gives the fields before the cut, without packetId and packet.
    """
    def decode(r: ByteReader) -> dict[str, Any]:
        out: dict[str, Any] = {}
        name = "flags"
        try:
            flags = r.u8()
            out["cut"] = bool(flags & _FLAG_CUT)
            out["withheld"] = bool(flags & _FLAG_WITHHELD)
            if has_thread:
                name = "thread"
                thread = r.u8()
                out["thread"] = _TX_THREADS.get(thread, thread)
            name = "originalLength"
            out["originalLength"] = r.uvarint()
            name = "data"
            data = r.bytes_()
        except ValueError as e:  # Truncated or FormatError
            out["_error"] = f"{name}: {e}"
            return out
        packet_id = read_packet_id(data)
        out = {
            "packetId": packet_id,
            "packet": None if packet_id is None else packet_name(direction, packet_id),
            **out,
            "data": data,
        }
        unknown = flags & ~(_FLAG_CUT | _FLAG_WITHHELD)
        if unknown:
            # Not dropped silently: the dump shows no other trace of the flags byte.
            out["_error"] = f"flags: unknown bits 0x{unknown:02X}"
        return out

    thread_name = ("thread",) if has_thread else ()
    layout = (("flags", "u8: bit 0 CUT, bit 1 WITHHELD (shown as cut, withheld)"),
              *((("thread", "u8: 0 client, 1 network, 2 other"),) if has_thread else ()),
              ("originalLength", "uvarint"), ("data", "bytes: packet id, then the packet body "
                                                      "(decoded by prc/protocol47.py)"))
    return Decoder(("packetId", "packet", "cut", "withheld", *thread_name, "originalLength", "data"),
                   decode, layout)


_uvarint = ByteReader.uvarint
_str = ByteReader.str_
_i64 = ByteReader.i64

# Later phases add their record types here.
DECODERS: dict[int, Decoder] = {
    STATS: _fields(
        ("queueDepth", _uvarint),
        ("maxQueueDepth", _uvarint),
        ("droppedRecords", _uvarint),
        ("droppedBytes", _uvarint),
        ("recordsWritten", _uvarint),
        ("bytesWritten", _uvarint),
        ("oldestAgeNanos", _uvarint),
    ),
    END: _fields(
        ("reason", _str),
        ("recordsWritten", _uvarint),
        ("droppedRecords", _uvarint),
    ),
    0x12: _fields(("text", _str)),
    0x13: _fields(("name", _str)),
    0x14: _fields(("unixMs", _i64)),
    NET_RX: _packet("S", has_thread=False),
    NET_TX: _packet("C", has_thread=True),
    PKT_APPLY_BEGIN: _fields(("rxSeq", _uvarint)),
    PKT_APPLY_END: _fields(("rxSeq", _uvarint)),
}


# Records of FORMAT.md sections 9 and 10. All of them start with a u8 version.

Reader = Callable[[ByteReader], Any]
Spec = list[tuple[str, Reader]]


def _flags(*bit_names: str) -> Reader:
    """Reader for a uvarint bit set: the names of the set bits in bit order; "bit<N>" if unnamed."""
    def read(r: ByteReader) -> list[str]:
        value = r.uvarint()
        return [bit_names[i] if i < len(bit_names) else f"bit{i}"
                for i in range(value.bit_length()) if value >> i & 1]
    read.desc = "uvarint flags: " + ", ".join(f"{i} {n}" for i, n in enumerate(bit_names))  # type: ignore[attr-defined]
    return read


def _enum(table: dict[int, str], read: Reader = ByteReader.u8) -> Reader:
    """Reader for an enumeration: the name of the value, or the number if it is not listed."""
    def read_enum(r: ByteReader) -> Any:
        value = read(r)
        return table.get(value, value)
    read_enum.desc = (describe_reader(read) + " enum: "  # type: ignore[attr-defined]
                      + ", ".join(f"{k} {v}" for k, v in table.items()))
    return read_enum


def _list(*item: tuple[str, Reader]) -> Reader:
    """Reader for a uvarint count followed by that many groups, as a list of dicts."""
    def read(r: ByteReader) -> list[dict[str, Any]]:
        return [{name: read_field(r) for name, read_field in item} for _ in range(r.uvarint())]
    read.desc = ("uvarint count, then per item: "  # type: ignore[attr-defined]
                 + ", ".join(f"{n} {describe_reader(f)}" for n, f in item))
    return read


def _names(prefix: str, *suffixes: str, read: Reader) -> Spec:
    """Fields like posX, posY, posZ that are read the same way."""
    return [(prefix + suffix, read) for suffix in suffixes]


def _snapshot(*spec: tuple[str, Reader]) -> Decoder:
    """Decoder for a versioned record: `u8 version`, then the version 1 fields.

    Version 0 is invalid. A higher version has the version 1 fields first and may have more
    after them: those are ignored. A payload that is cut short gives the fields read so far
    plus "_error", like `_fields`.
    """
    def decode(r: ByteReader) -> dict[str, Any]:
        out: dict[str, Any] = {}
        try:
            version = r.u8()
        except ValueError as e:
            out["_error"] = f"version: {e}"
            return out
        out["version"] = version
        if version == 0:
            out["_error"] = "version: 0 is not a valid version"
            return out
        for name, read in spec:
            try:
                out[name] = read(r)
            except ValueError as e:  # Truncated or FormatError
                out["_error"] = f"{name}: {e}"
                return out
        if version > 1:
            r.skip_rest()
        return out
    return Decoder(("version", *(name for name, _ in spec)), decode,
                   (("version", "u8"), *((name, describe_reader(read)) for name, read in spec)))


def _session_info(r: ByteReader) -> dict[str, Any]:
    out: dict[str, Any] = {}
    try:
        version = r.u8()
        out["version"] = version
    except ValueError as e:
        return {"_error": f"version: {e}"}
    if version == 0:
        out["_error"] = "version: 0 is not a valid version"
        return out
    try:
        text = r.str_()
    except ValueError as e:
        out["_error"] = f"json: {e}"
        return out
    try:
        out["info"] = json.loads(text)
    except (ValueError, RecursionError) as e:
        out["infoText"] = text
        out["_error"] = f"json: not valid JSON: {e}"
    if version > 1:
        r.skip_rest()
    return out


_f32 = ByteReader.f32
_f64 = ByteReader.f64
_svarint = ByteReader.svarint
_u8 = ByteReader.u8
_u16 = ByteReader.u16
_bool = ByteReader.bool
_XYZ = ("X", "Y", "Z")

GAME_TYPES = {0: "survival", 1: "creative", 2: "adventure", 3: "spectator", 255: "notSet"}
BINDINGS = {0: "none", 1: "forward", 2: "back", 3: "left", 4: "right", 5: "jump", 6: "sneak",
            7: "sprint", 8: "attack", 9: "use", 10: "pickBlock", 11: "drop", 12: "inventory",
            **{12 + n: f"hotbar{n}" for n in range(1, 10)}}
PROJECTILE_KINDS = {0: "other", 1: "arrow", 2: "snowball", 3: "egg", 4: "enderPearl",
                    5: "fishingHook", 6: "potion", 7: "fireball", 8: "primedTnt"}
CLICK_BUTTONS = {0: "left", 1: "right"}
HIT_TYPES = {0: "none", 1: "miss", 2: "block", 3: "entity"}
TARGET_KINDS = {0: "other", 1: "player", 2: "livingOther"}

_tick_fields: Spec = [
    ("flags", _flags("paused", "screenOpen", "hasFocus", "worldPresent", "playerPresent",
                     "windowActive")),
    ("elapsedTicks", _uvarint),
    ("renderPartialTicks", _f32),
    ("timerSpeed", _f32),
]

# The player state block, shared by PLAYER_PRE and PLAYER_POST.
_PLAYER_BLOCK: Spec = [
    ("entityId", _svarint),
    *_names("pos", *_XYZ, read=_f64),
    *_names("prevPos", *_XYZ, read=_f64),
    *_names("motion", *_XYZ, read=_f64),
    ("yaw", _f32), ("pitch", _f32), ("yawHead", _f32),
    ("prevYaw", _f32), ("prevPitch", _f32),
    ("flags", _flags("onGround", "collidedHorizontally", "collidedVertically", "sprinting",
                     "sneaking", "isAirBorne", "inWater", "onLadder", "inWeb", "usingItem",
                     "blocking", "flying", "riding", "swingInProgress", "isJumping", "dead",
                     "inLava", "sleeping", "allowFlying")),
    ("fallDistance", _f32),
    ("health", _f32),
    ("hurtTime", _uvarint),
    ("maxHurtTime", _uvarint),
    ("hurtResistantTime", _uvarint),
    ("jumpTicks", _svarint),
    ("moveForward", _f32),
    ("moveStrafing", _f32),
]

_PLAYER_POST_EXTRA: Spec = [
    ("inputForward", _f32),
    ("inputStrafe", _f32),
    ("inputFlags", _flags("jump", "sneak", "sprintKey")),
    ("sprintToggleTimer", _svarint),
    ("sprintingTicksLeft", _svarint),
    ("jumpMovementFactor", _f32),
    ("landMovementFactor", _f32),
    ("movementSpeed", _f64),
    ("knockbackResistance", _f64),
    ("foodLevel", _svarint),
    ("stepHeight", _f32),
    ("bbMinY", _f64),
    ("groundBlock", _uvarint),
    ("groundSlipperiness", _f32),
    ("feetBlock", _uvarint),
    ("headBlock", _uvarint),
    ("hotbarSlot", _u8),
    ("heldItemId", _svarint),
    ("heldItemDamage", _svarint),
    ("enchantments", _list(("id", _svarint), ("level", _svarint))),
    ("potionEffects", _list(("id", _u8), ("amplifier", _svarint), ("duration", _uvarint))),
    ("positionUpdateTicks", _svarint),
    *_names("lastReported", *_XYZ, read=_f64),
    ("lastReportedYaw", _f32),
    ("lastReportedPitch", _f32),
    ("serverFlags", _flags("serverSprintState", "serverSneakState")),
    ("ridingEntityId", _svarint),
]

_BINDING = _enum(BINDINGS)

DECODERS.update({
    0x16: Decoder(("version", "info", "infoText"), _session_info,
                  (("version", "u8"), ("json", "str, parsed into info (infoText if it is not valid JSON)"))),
    0x10: _snapshot(
        ("entityId", _svarint), ("uuidMost", _i64), ("uuidLeast", _i64), ("name", _str),
        ("gameType", _enum(GAME_TYPES)), ("dimension", _svarint), ("difficulty", _u8)),
    0x11: _snapshot(("present", _bool), ("dimension", _svarint)),
    0x34: _snapshot(("entityId", _svarint), ("uuidMost", _i64), ("uuidLeast", _i64), ("name", _str)),
    0x21: _snapshot(*_tick_fields),
    0x22: _snapshot(*_tick_fields),
    0x20: _snapshot(("renderPartialTicks", _f32), ("elapsedTicks", _uvarint), ("fps", _uvarint)),
    0x30: _snapshot(*_PLAYER_BLOCK),
    0x31: _snapshot(*_PLAYER_BLOCK, *_PLAYER_POST_EXTRA),
    0x32: _snapshot(
        ("entityId", _svarint),
        *_names("pos", *_XYZ, read=_f64),
        *_names("prevPos", *_XYZ, read=_f64),
        ("yaw", _f32), ("pitch", _f32), ("yawHead", _f32),
        *_names("target", *_XYZ, read=_f64),
        ("targetYaw", _f32), ("targetPitch", _f32),
        ("incrementsLeft", _uvarint),
        *_names("serverPos", *_XYZ, read=_svarint),
        *_names("motion", *_XYZ, read=_f64),
        ("flags", _flags("onGround", "sprinting", "sneaking", "usingItem", "blocking",
                         "swingInProgress", "invisible", "burning", "dead", "underCrosshair")),
        ("hurtTime", _uvarint),
        ("health", _f32),
        ("heldItemId", _svarint),
        ("distance", _f32)),
    0x33: _snapshot(
        ("entityId", _svarint), ("kind", _enum(PROJECTILE_KINDS)),
        *_names("pos", *_XYZ, read=_f64),
        *_names("motion", *_XYZ, read=_f64),
        ("ownerId", _svarint)),
    0x40: _snapshot(
        ("keyCode", _svarint), ("pressed", _bool), ("repeat", _bool), ("character", _u16),
        ("eventNanos", _i64), ("binding", _BINDING)),
    0x41: _snapshot(
        ("button", _svarint), ("pressed", _bool), ("dwheel", _svarint), ("eventNanos", _i64),
        ("binding", _BINDING)),
    0x42: _snapshot(("dx", _svarint), ("dy", _svarint), ("yaw", _f32), ("pitch", _f32)),
    0x43: _snapshot(
        ("button", _enum(CLICK_BUTTONS)),
        ("flags", _flags("actedOn", "usingItem", "extendedReach")),
        ("leftClickCounter", _svarint), ("rightClickDelayTimer", _svarint),
        ("hitType", _enum(HIT_TYPES)), ("hitEntityId", _svarint),
        *_names("block", *_XYZ, read=_svarint),
        ("blockSide", _u8),
        *_names("hit", *_XYZ, read=_f64),
        *_names("eye", *_XYZ, read=_f64),
        ("yawHead", _f32), ("yaw", _f32), ("pitch", _f32), ("reach", _f32)),
    0x44: _snapshot(
        ("targetId", _svarint), ("targetKind", _enum(TARGET_KINDS)),
        ("flags", _flags("sprinting", "onGround", "inWater", "onLadder", "riding", "blind",
                         "criticalConditions", "serverSprintState")),
        *_names("motion", *_XYZ, read=_f64),
        ("fallDistance", _f32), ("yaw", _f32), ("pitch", _f32),
        ("heldItemId", _svarint), ("heldItemDamage", _svarint),
        ("knockbackLevel", _svarint), ("fireAspectLevel", _svarint),
        ("attackDamage", _f32), ("enchantDamage", _f32),
        *_names("target", *_XYZ, read=_f64),
        *_names("targetPrev", *_XYZ, read=_f64),
        *_names("targetGoal", *_XYZ, read=_f64),
        ("targetIncrementsLeft", _uvarint), ("targetHurtTime", _uvarint),
        ("targetHurtResistantTime", _uvarint), ("targetHealth", _f32),
        *_names("hit", *_XYZ, read=_f64),
        ("distance", _f64)),
    0x45: _snapshot(
        ("targetId", _svarint),
        *_names("motion", *_XYZ, read=_f64),
        ("flags", _flags("sprinting"))),
})


# AUTO_INPUT (FORMAT.md section 7): the fields after runId depend on the event.

AUTO_EVENTS = {0: "RUN_START", 1: "KEY", 2: "AIM", 3: "RUN_END"}
AUTO_KEY_ACTIONS = {0: "released", 1: "pressed", 2: "click", 3: "returned"}
AUTO_AIM_MODES = {0: "keep", 1: "lock", 2: "offset"}
AUTO_SPRINT_MODES = {0: "off", 1: "hold", 2: "reset"}

_AUTO_SPECS: dict[int, Spec] = {
    0: [("count", _uvarint), ("cadenceTicks", _uvarint), ("startTicks", _uvarint),
        ("aimMode", _enum(AUTO_AIM_MODES)), ("aimOffsetDeg", _f32),
        ("sprintMode", _enum(AUTO_SPRINT_MODES)), ("resetLeadTicks", _uvarint),
        ("targetId", _svarint)],
    1: [("binding", _BINDING), ("action", _enum(AUTO_KEY_ACTIONS)), ("clickIndex", _uvarint)],
    2: [("targetId", _svarint), ("yaw", _f32), ("pitch", _f32), ("fromYaw", _f32),
        ("fromPitch", _f32)],
    3: [("clicksDone", _uvarint), ("reason", _str)],
}


def _auto_input(r: ByteReader) -> dict[str, Any]:
    """version, event, runId, then the event's fields. An event this reader does not know gives
    the rest of the payload as `rest` (bytes); a later version's extra fields are skipped."""
    out: dict[str, Any] = {}
    stage = "version"
    try:
        out["version"] = version = r.u8()
        if version == 0:
            out["_error"] = "version: 0 is not a valid version"
            return out
        stage = "event"
        event = r.u8()
        out["event"] = AUTO_EVENTS.get(event, event)
        stage = "runId"
        out["runId"] = r.uvarint()
    except ValueError as e:
        out["_error"] = f"{stage}: {e}"
        return out
    spec = _AUTO_SPECS.get(event)
    if spec is None:
        out["rest"] = r.rest()
        return out
    for name, read in spec:
        try:
            out[name] = read(r)
        except ValueError as e:
            out["_error"] = f"{name}: {e}"
            return out
    if version > 1:
        r.skip_rest()
    return out


def _auto_layout() -> tuple[tuple[str, str], ...]:
    rows: list[tuple[str, str]] = [("version", "u8"), ("event", "u8 enum: " + ", ".join(
        f"{k} {v}" for k, v in AUTO_EVENTS.items())), ("runId", "uvarint")]
    for event, spec in _AUTO_SPECS.items():
        rows.append((f"[event {event} {AUTO_EVENTS[event]}]", ""))
        rows.extend((name, describe_reader(read)) for name, read in spec)
    rows.append(("[any other event]", ""))
    rows.append(("rest", "bytes: the rest of the payload, unread"))
    return tuple(rows)


_AUTO_NAMES = ("version", "event", "runId", *dict.fromkeys(
    name for spec in _AUTO_SPECS.values() for name, _ in spec), "rest")
DECODERS[0x15] = Decoder(_AUTO_NAMES, _auto_input, _auto_layout())


def decode_payload(type_id: int, payload: bytes) -> Optional[dict[str, Any]]:
    """Decodes a payload into named fields; None for a type without a decoder.

    Never raises for bad data: a payload that is too short, invalid or longer than its layout
    gives the fields read so far plus "_error".
    """
    decoder = DECODERS.get(type_id)
    if decoder is None:
        return None
    r = ByteReader(payload)
    try:
        out = decoder.decode(r)
    except ValueError as e:  # a decoder that does not catch its own errors
        return {"_error": str(e)}
    if "_error" not in out and not r.at_end():
        out["_error"] = f"{r.remaining()} unread byte(s) after the last field"
    return out
