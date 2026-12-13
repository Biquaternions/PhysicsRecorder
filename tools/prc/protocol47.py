"""Table-driven decoders of the play packets of protocol 47 (Minecraft 1.8.x), both directions.

A packet is a list of (field name, type) pairs in wire order. One small interpreter runs the
list against the bytes, so the decoder and `--schema` read the same tables. The wire layouts
come from docs/validation/network.md section J and, where that is silent, from the 1.8.8 server
classes (`Packet*.java`, `PacketDataSerializer`, `DataWatcher`).

Everything on the wire is big-endian. `decode_packet` never raises: a packet that cannot be
decoded gives the fields read so far plus "_error".

Conventions of the result:
  * fixed-point values give the derived number under the field's name and the wire integer
    under name + "Raw": x/xRaw (block position, int / 32), dx/dxRaw (relative move, byte / 32),
    vx/vxRaw (velocity, short / 8000), yaw/yawRaw (angle, signed byte * 360 / 256 degrees, as the
    client computes it);
  * a block position is {"x", "y", "z"}; a UUID is a lowercase hyphenated string;
  * an item stack is None (empty) or {"id", "count", "damage", "nbt"};
  * entity metadata is a list of {"index", "type", "value"} in wire order;
  * chat components are parsed JSON where the text is valid JSON, the raw string otherwise;
  * enumerations: the Java constant name under the field's name and the number under name + "Id";
  * large opaque parts (chunk data, map pixels) are skipped and only their length is kept.
"""

from __future__ import annotations

import json
import re
import struct
import uuid as _uuid
from typing import Any, Callable, Optional, Sequence, Union

from . import nbt
from .packets import CLIENTBOUND, SERVERBOUND
from .primitives import Buffer, FormatError, Truncated

# ---------------------------------------------------------------------------------------------
# Reader

_I16 = struct.Struct(">h")
_U16 = struct.Struct(">H")
_I32 = struct.Struct(">i")
_I64 = struct.Struct(">q")
_F32 = struct.Struct(">f")
_F64 = struct.Struct(">d")


def _signed(value: int, bits: int) -> int:
    value &= (1 << bits) - 1
    return value - (1 << bits) if value >> (bits - 1) else value


class WireReader:
    """Sequential big-endian reader of one packet frame. A failed read changes nothing."""

    __slots__ = ("buf", "pos", "end")

    def __init__(self, data: Buffer, pos: int = 0, end: Optional[int] = None) -> None:
        self.buf = data
        self.pos = pos
        self.end = len(data) if end is None else end

    def remaining(self) -> int:
        return self.end - self.pos

    def at_end(self) -> bool:
        return self.pos >= self.end

    def _take(self, n: int) -> int:
        pos = self.pos
        if n < 0 or n > self.end - pos:
            raise Truncated(f"need {n} byte(s) at offset {pos}, have {self.end - pos}")
        self.pos = pos + n
        return pos

    def skip(self, n: int) -> None:
        self._take(n)

    def u8(self) -> int:
        return self.buf[self._take(1)]

    def i8(self) -> int:
        b = self.buf[self._take(1)]
        return b - 256 if b > 127 else b

    def u16(self) -> int:
        return _U16.unpack_from(self.buf, self._take(2))[0]

    def i16(self) -> int:
        return _I16.unpack_from(self.buf, self._take(2))[0]

    def i32(self) -> int:
        return _I32.unpack_from(self.buf, self._take(4))[0]

    def i64(self) -> int:
        return _I64.unpack_from(self.buf, self._take(8))[0]

    def f32(self) -> float:
        return _F32.unpack_from(self.buf, self._take(4))[0]

    def f64(self) -> float:
        return _F64.unpack_from(self.buf, self._take(8))[0]

    def bool(self) -> bool:
        """The game's `readBoolean`: any non-zero byte is true."""
        return self.buf[self._take(1)] != 0

    def _varint(self, max_bytes: int, bits: int) -> int:
        buf, pos, end = self.buf, self.pos, self.end
        value = 0
        for i in range(max_bytes):
            if pos >= end:
                raise Truncated(f"varint at offset {self.pos} is cut after {pos - self.pos} byte(s)")
            b = buf[pos]
            pos += 1
            value |= (b & 0x7F) << (7 * i)
            if b < 0x80:
                self.pos = pos
                return _signed(value, bits)
        raise FormatError(f"varint at offset {self.pos} is longer than {max_bytes} bytes")

    def varint(self) -> int:
        """A protocol VarInt as the signed 32-bit value the game reads."""
        return self._varint(5, 32)

    def varlong(self) -> int:
        return self._varint(10, 64)

    def count(self, value: int, what: str = "count") -> int:
        """Checks a list length: not negative and not more than the bytes left (each item is at
        least one byte), so that a damaged length cannot make the decoder loop for long."""
        if value < 0:
            raise FormatError(f"negative {what} {value}")
        if value > self.end - self.pos:
            raise Truncated(f"{what} {value} is more than the {self.end - self.pos} byte(s) left")
        return value

    def string(self, max_chars: int = 32767) -> str:
        start = self.pos
        n = self.varint()
        if n < 0 or n > max_chars * 4:
            self.pos = start
            raise FormatError(f"string length {n} is over the limit of {max_chars * 4} bytes")
        if n > self.end - self.pos:
            self.pos = start
            raise Truncated(f"string of {n} byte(s) at offset {start} is cut")
        p = self.pos
        text = str(self.buf[p:p + n], "utf-8", "replace")
        # Java's String.length() counts UTF-16 units: a character above U+FFFF counts twice.
        units = len(text)
        if units * 2 > max_chars and not text.isascii():
            units = len(text.encode("utf-16-le", "surrogatepass")) // 2
        if units > max_chars:
            self.pos = start
            raise FormatError(f"string of {units} characters is over the limit of {max_chars}")
        self.pos = p + n
        return text

    def take(self, n: int) -> bytes:
        p = self._take(n)
        return bytes(self.buf[p:p + n])

    def rest(self) -> bytes:
        p = self.pos
        self.pos = self.end
        return bytes(self.buf[p:self.end])

    def position(self) -> dict[str, int]:
        v = self.i64()
        return {"x": _signed(v >> 38, 26), "y": _signed(v >> 26, 12), "z": _signed(v, 26)}

    def uuid(self) -> str:
        p = self._take(16)
        return str(_uuid.UUID(bytes=bytes(self.buf[p:p + 16])))

    def slot(self) -> Optional[dict[str, Any]]:
        """An item stack: None if empty (any negative item id)."""
        start = self.pos
        try:
            item = self.i16()
            if item < 0:
                return None
            count = self.i8()
            damage = self.i16()
            tag, self.pos = nbt.read_network_nbt(self.buf, self.pos, self.end)
        except ValueError:
            self.pos = start
            raise
        return {"id": item, "count": count, "damage": damage, "nbt": tag}

    def nbt(self) -> Optional[dict]:
        tag, self.pos = nbt.read_network_nbt(self.buf, self.pos, self.end)
        return tag

    def metadata(self) -> list[dict[str, Any]]:
        """A DataWatcher list: entries until the terminator byte 0x7F."""
        out: list[dict[str, Any]] = []
        start = self.pos
        try:
            while True:
                header = self.u8()
                if header == 0x7F:
                    return out
                kind = header >> 5
                index = header & 0x1F
                reader = _META_READERS[kind]
                out.append({"index": index, "type": _META_NAMES[kind], "value": reader(self)})
        except ValueError:
            self.pos = start
            raise


_META_NAMES = ("byte", "short", "int", "float", "string", "slot", "position", "rotation")
_META_READERS: tuple[Callable[[WireReader], Any], ...] = (
    WireReader.i8,
    WireReader.i16,
    WireReader.i32,
    WireReader.f32,
    WireReader.string,
    WireReader.slot,
    lambda r: [r.i32(), r.i32(), r.i32()],
    lambda r: [r.f32(), r.f32(), r.f32()],
)


# ---------------------------------------------------------------------------------------------
# Field types

Fields = Sequence[tuple[str, "Type"]]
Pred = Callable[[dict, dict], bool]


class Type:
    """One entry of a packet layout. `run` reads it from the reader into `out` (the dict of the
    enclosing group); `top` is the dict of the whole packet."""

    def run(self, r: WireReader, name: str, out: dict, top: dict) -> None:
        raise NotImplementedError

    def describe(self) -> str:
        raise NotImplementedError

    def children(self) -> Sequence[tuple[str, "Type"]]:
        return ()


class Prim(Type):
    """A value read by one reader method; `convert` can post-process it."""

    def __init__(self, desc: str, read: Callable[[WireReader], Any]) -> None:
        self.desc = desc
        self.read = read

    def run(self, r: WireReader, name: str, out: dict, top: dict) -> None:
        out[name] = self.read(r)

    def describe(self) -> str:
        return self.desc


def _str(max_chars: int) -> Prim:
    return Prim(f"string(max {max_chars})", lambda r: r.string(max_chars))


def _chat_value(text: str) -> Any:
    try:
        return json.loads(text)
    except (ValueError, RecursionError):
        return text


def chat_text(component: Any) -> str:
    """Plain text of a chat component (parsed JSON); formatting is dropped. Translations show
    their key and arguments."""
    if component is None:
        return ""
    if isinstance(component, str):
        return component
    if isinstance(component, (int, float, bool)):
        return str(component)
    if isinstance(component, list):
        return "".join(chat_text(c) for c in component)
    if isinstance(component, dict):
        parts = []
        if "text" in component:
            parts.append(chat_text(component["text"]))
        elif "translate" in component:
            args = component.get("with") or []
            parts.append(str(component["translate"]) + ("(" + ", ".join(chat_text(a) for a in args) + ")"
                                                         if args else ""))
        elif "score" in component and isinstance(component["score"], dict):
            parts.append(str(component["score"].get("value", "")))
        elif "selector" in component:
            parts.append(str(component["selector"]))
        parts.append(chat_text(component.get("extra", [])))
        return "".join(parts)
    return str(component)


VARINT = Prim("varint", WireReader.varint)
VARLONG = Prim("varlong", WireReader.varlong)
I8 = Prim("i8", WireReader.i8)
U8 = Prim("u8", WireReader.u8)
I16 = Prim("i16", WireReader.i16)
U16 = Prim("u16", WireReader.u16)
I32 = Prim("i32", WireReader.i32)
I64 = Prim("i64", WireReader.i64)
F32 = Prim("f32", WireReader.f32)
F64 = Prim("f64", WireReader.f64)
BOOL = Prim("bool", WireReader.bool)
UUID = Prim("uuid", WireReader.uuid)
POSITION = Prim("position (x 26, y 12, z 26 bits)", WireReader.position)
SLOT = Prim("slot (i16 item, -1 empty; i8 count, i16 damage, nbt)", WireReader.slot)
NBT = Prim("nbt (0x00 = none, else a named compound)", WireReader.nbt)
METADATA = Prim("metadata (DataWatcher list, ends with 0x7F)", WireReader.metadata)
CHAT = Prim("chat (string holding JSON)", lambda r: _chat_value(r.string(32767)))
STRING = _str(32767)
# PacketPlayInUpdateSign reads each line with a limit of 384 characters, not 32767.
SIGN_LINE = Prim("chat (string(max 384) holding JSON)", lambda r: _chat_value(r.string(384)))


class Merge(Type):
    """A value read by `prim` that produces several fields: fn(value, name) -> dict."""

    def __init__(self, desc: str, prim: Prim, fn: Callable[[Any, str], dict[str, Any]]) -> None:
        self.desc = desc
        self.prim = prim
        self.fn = fn

    def run(self, r: WireReader, name: str, out: dict, top: dict) -> None:
        out.update(self.fn(self.prim.read(r), name))

    def describe(self) -> str:
        return self.desc


CHAT_TEXT = Merge("chat (string holding JSON; also <name>Text, the plain text)", CHAT,
                  lambda v, n: {n: v, n + "Text": chat_text(v)})


def _fixed(prim: Prim, divisor: float, what: str) -> Merge:
    return Merge(f"{prim.desc} / {divisor:g} {what} (and <name>Raw)", prim,
                 lambda v, n: {n: v / divisor, n + "Raw": v})


POS32 = _fixed(I32, 32, "blocks")
POS8 = _fixed(I32, 8, "blocks")
REL8 = _fixed(I8, 32, "blocks")
VEL = _fixed(I16, 8000, "blocks per tick")
SOUND_PITCH = _fixed(U8, 63, "")
CURSOR = _fixed(U8, 16, "of a block")
ANGLE = Merge("i8 * 360 / 256 degrees (and <name>Raw)", I8, lambda v, n: {n: v * 360 / 256, n + "Raw": v})


def _enum(prim: Prim, labels: Sequence[str]) -> Merge:
    def fn(v: int, n: str) -> dict[str, Any]:
        return {n: labels[v] if 0 <= v < len(labels) else v, n + "Id": v}
    return Merge(f"{prim.desc} enum ({', '.join(f'{i} {s}' for i, s in enumerate(labels))}); "
                 f"also <name>Id", prim, fn)


def _bits(prim: Prim, names: Sequence[str]) -> Merge:
    """A flags value: <name> as read, and one bool per named bit."""
    def fn(v: int, n: str) -> dict[str, Any]:
        out: dict[str, Any] = {n: v}
        for i, label in enumerate(names):
            out[label] = bool(v >> i & 1)
        return out
    return Merge(f"{prim.desc} flags (bit {', bit '.join(f'{i} {s}' for i, s in enumerate(names))}); "
                 f"also one bool per bit", prim, fn)


def _block_state(v: int, n: str) -> dict[str, Any]:
    return {n: v, n + "Id": v >> 4 & 0xFFF, n + "Meta": v & 15}


BLOCK_STATE = Merge("varint id << 4 | meta (and <name>Id, <name>Meta)", VARINT, _block_state)
GAMEMODE = Merge("u8: bit 3 hardcore, rest game type", U8,
                 lambda v, n: {"gameMode": v & ~8, "hardcore": bool(v & 8)})
RELATIVE = Merge("u8 flags: 0x01 x, 0x02 y, 0x04 z, 0x08 yaw, 0x10 pitch are relative", U8,
                 lambda v, n: {n: v, "relative": [c for bit, c in
                                                  ((1, "x"), (2, "y"), (4, "z"), (8, "yaw"), (16, "pitch"))
                                                  if v & bit]})
MAP_ICON = Merge("i8: high nibble type, low nibble rotation", I8,
                 lambda v, n: {"type": (v & 0xFF) >> 4, "rotation": v & 15})
CHUNK_POS = Merge("u16: x << 12 | z << 8 | y", U16,
                  lambda v, n: {"x": v >> 12 & 15, "z": v >> 8 & 15, "y": v & 255})


class Arr(Type):
    """A count (read as `count_prim`) followed by that many items: a list of dicts (item is a
    field list) or of values (item is a Prim/Merge-free single type)."""

    def __init__(self, count: Prim, item: Union[Fields, Type],
                 post: Optional[Callable[[dict, dict], None]] = None) -> None:
        self.count = count
        self.item = item
        self.post = post

    def run(self, r: WireReader, name: str, out: dict, top: dict) -> None:
        n = r.count(self.count.read(r), name)
        items: list[Any] = []
        out[name] = items
        for _ in range(n):
            if isinstance(self.item, Type):
                holder: dict[str, Any] = {}
                self.item.run(r, "v", holder, top)
                items.append(holder["v"])
            else:
                entry: dict[str, Any] = {}
                items.append(entry)
                run_fields(r, self.item, entry, top)
                if self.post is not None:
                    self.post(entry, top)

    def describe(self) -> str:
        return f"list: {self.count.desc} count, then items"

    def children(self) -> Sequence[tuple[str, Type]]:
        return (("[item]", self.item),) if isinstance(self.item, Type) else tuple(self.item)


class Opt(Type):
    """Fields present only if pred(current group, packet) holds."""

    def __init__(self, cond: str, pred: Pred, fields: Fields) -> None:
        self.cond = cond
        self.pred = pred
        self.fields = fields

    def run(self, r: WireReader, name: str, out: dict, top: dict) -> None:
        if self.pred(out, top):
            run_fields(r, self.fields, out, top)

    def describe(self) -> str:
        return f"only if {self.cond}"

    def children(self) -> Sequence[tuple[str, Type]]:
        return tuple(self.fields)


class Switch(Type):
    """Fields chosen by the value of an earlier field (`key`, looked up in the packet when
    `top` is true, in the current group otherwise)."""

    def __init__(self, key: str, cases: dict[int, tuple[str, Fields]], top: bool = False) -> None:
        self.key = key
        self.cases = cases
        self.top = top

    def run(self, r: WireReader, name: str, out: dict, top: dict) -> None:
        value = (top if self.top else out)[self.key]
        case = self.cases.get(value)
        if case is None:
            raise FormatError(f"{self.key} {value} is not a known value")
        run_fields(r, case[1], out, top)

    def describe(self) -> str:
        return f"depends on {self.key}"

    def children(self) -> Sequence[tuple[str, Type]]:
        out: list[tuple[str, Type]] = []
        for value, (label, fields) in self.cases.items():
            out.append((f"[{self.key} = {value} {label}]", Opt("", lambda c, t: True, fields)))
        return out


class Custom(Type):
    """A part with its own reader: fn(r, name, out, top) fills `out`."""

    def __init__(self, desc: str, fn: Callable[[WireReader, str, dict, dict], None]) -> None:
        self.desc = desc
        self.fn = fn

    def run(self, r: WireReader, name: str, out: dict, top: dict) -> None:
        self.fn(r, name, out, top)

    def describe(self) -> str:
        return self.desc


def run_fields(r: WireReader, fields: Fields, out: dict, top: dict) -> None:
    for name, kind in fields:
        kind.run(r, name, out, top)


# Special parts -------------------------------------------------------------------------------

def _skip_sized(length_field: str, what: str) -> Custom:
    def fn(r: WireReader, name: str, out: dict, top: dict) -> None:
        size = out[length_field]
        r.skip(r.count(size, what))
    return Custom(f"{length_field} bytes, skipped (not kept)", fn)


def _bytes_skipped(prim: Prim = VARINT) -> Custom:
    """varint length + bytes, kept as <name>Length only."""
    def fn(r: WireReader, name: str, out: dict, top: dict) -> None:
        n = r.count(prim.read(r), name)
        r.skip(n)
        out[name + "Length"] = n
    return Custom("varint length, then bytes (only <name>Length is kept)", fn)


def _rest_hex(r: WireReader, name: str, out: dict, top: dict) -> None:
    data = r.rest()
    out[name + "Length"] = len(data)
    out[name + "Hex"] = data.hex()
    if top.get("channel") == "MC|Brand":
        try:
            brand = WireReader(data)
            out["brand"] = brand.string(32767)
        except ValueError:
            pass


REST = Custom("all remaining bytes (<name>Length and <name>Hex; the brand as text for MC|Brand)",
              _rest_hex)


def _map_chunk_bulk_data(r: WireReader, name: str, out: dict, top: dict) -> None:
    sky = out["skyLight"]
    sizes: list[int] = []
    out["dataLengths"] = sizes
    for chunk in out["chunks"]:
        sections = bin(chunk["primaryBitMask"]).count("1")
        size = sections * 8192 + sections * 2048 + (sections * 2048 if sky else 0) + 256
        r.skip(size)
        sizes.append(size)


MAP_CHUNK_BULK_DATA = Custom("per chunk: sections * 8192 + sections * 2048 [+ sections * 2048 if skyLight]"
                             " + 256 bytes, skipped (dataLengths)", _map_chunk_bulk_data)

# Particle ids that carry extra varints (EnumParticle: ITEM_CRACK 2, BLOCK_CRACK 1, BLOCK_DUST 1).
PARTICLE_ARGS = {36: 2, 37: 1, 38: 1}


def _particle_data(r: WireReader, name: str, out: dict, top: dict) -> None:
    n = PARTICLE_ARGS.get(out["particleId"], 0)
    out[name] = [r.varint() for _ in range(n)]


PARTICLE_DATA = Custom("varint x n; n = 2 for particle 36, 1 for 37 and 38, else 0", _particle_data)


def java_d2i(value: float) -> int:
    """Java's (int) cast of a double: toward zero, NaN gives 0, out of range clamps."""
    if value != value:
        return 0
    if value >= 2**31 - 1:
        return 2**31 - 1
    if value <= -2**31:
        return -2**31
    return int(value)


def _explosion_post(entry: dict, top: dict) -> None:
    # PacketPlayOutExplosion.a: each offset (a signed byte) is added in int arithmetic to
    # (int) of the position, i.e. truncated toward zero, not floored.
    for axis, offset in (("x", "dx"), ("y", "dy"), ("z", "dz")):
        entry["block" + axis.upper()] = _signed(java_d2i(top[axis]) + entry[offset], 32)


# ---------------------------------------------------------------------------------------------
# Packet tables


def _xyz(kind: Type, *names: str) -> list[tuple[str, Type]]:
    return [(n, kind) for n in names]


_XYZ32 = _xyz(POS32, "x", "y", "z")
_VEL3 = _xyz(VEL, "vx", "vy", "vz")
_EID = [("entityId", VARINT)]
_ON_GROUND = [("onGround", BOOL)]

_USE_ACTIONS = ("INTERACT", "ATTACK", "INTERACT_AT")
_DIG = ("START_DESTROY_BLOCK", "ABORT_DESTROY_BLOCK", "STOP_DESTROY_BLOCK", "DROP_ALL_ITEMS",
        "DROP_ITEM", "RELEASE_USE_ITEM")
_ENTITY_ACTION = ("START_SNEAKING", "STOP_SNEAKING", "STOP_SLEEPING", "START_SPRINTING",
                  "STOP_SPRINTING", "RIDING_JUMP", "OPEN_INVENTORY")
_CLIENT_STATUS = ("PERFORM_RESPAWN", "REQUEST_STATS", "OPEN_INVENTORY_ACHIEVEMENT")
_PACK_STATUS = ("SUCCESSFULLY_LOADED", "DECLINED", "FAILED_DOWNLOAD", "ACCEPTED")
_PLAYER_INFO = ("ADD_PLAYER", "UPDATE_GAME_MODE", "UPDATE_LATENCY", "UPDATE_DISPLAY_NAME", "REMOVE_PLAYER")
_COMBAT = ("ENTER_COMBAT", "END_COMBAT", "ENTITY_DIED")
_BORDER = ("SET_SIZE", "LERP_SIZE", "SET_CENTER", "INITIALIZE", "SET_WARNING_TIME", "SET_WARNING_BLOCKS")
_TITLE = ("TITLE", "SUBTITLE", "TIMES", "CLEAR", "RESET")
_SCORE = ("CHANGE", "REMOVE")
_ABILITY_BITS = ("invulnerable", "flying", "allowFlying", "creative")

_PLAYER_ADD = [
    ("name", _str(16)),
    ("properties", Arr(VARINT, [
        ("name", STRING), ("value", STRING), ("signed", BOOL),
        ("", Opt("signed", lambda c, t: c["signed"], [("signature", STRING)]))])),
    ("gameMode", VARINT),
    ("ping", VARINT),
    ("hasDisplayName", BOOL),
    ("", Opt("hasDisplayName", lambda c, t: c["hasDisplayName"], [("displayName", CHAT)])),
]

CLIENTBOUND_FIELDS: dict[int, Fields] = {
    0x00: [("keepAliveId", VARINT)],
    0x01: [("entityId", I32), ("gameMode", GAMEMODE), ("dimension", I8), ("difficulty", U8),
           ("maxPlayers", U8), ("levelType", _str(16)), ("reducedDebugInfo", BOOL)],
    0x02: [("message", CHAT_TEXT), ("position", I8)],
    0x03: [("worldAge", I64), ("timeOfDay", I64)],
    0x04: [*_EID, ("slot", I16), ("item", SLOT)],
    0x05: [("position", POSITION)],
    0x06: [("health", F32), ("food", VARINT), ("saturation", F32)],
    0x07: [("dimension", I32), ("difficulty", U8), ("gameMode", U8), ("levelType", _str(16))],
    0x08: [("x", F64), ("y", F64), ("z", F64), ("yaw", F32), ("pitch", F32), ("flags", RELATIVE)],
    0x09: [("slot", I8)],
    0x0A: [*_EID, ("position", POSITION)],
    0x0B: [*_EID, ("animation", U8)],
    0x0C: [*_EID, ("uuid", UUID), *_XYZ32, ("yaw", ANGLE), ("pitch", ANGLE), ("currentItem", I16),
           ("metadata", METADATA)],
    0x0D: [("collectedEntityId", VARINT), ("collectorEntityId", VARINT)],
    0x0E: [*_EID, ("type", I8), *_XYZ32, ("pitch", ANGLE), ("yaw", ANGLE), ("data", I32),
           ("", Opt("data > 0", lambda c, t: c["data"] > 0, _VEL3))],
    0x0F: [*_EID, ("type", U8), *_XYZ32, ("yaw", ANGLE), ("pitch", ANGLE), ("headYaw", ANGLE),
           *_VEL3, ("metadata", METADATA)],
    0x10: [*_EID, ("title", _str(13)), ("position", POSITION), ("direction", U8)],
    0x11: [*_EID, *_XYZ32, ("count", I16)],
    0x12: [*_EID, *_VEL3],
    0x13: [("entityIds", Arr(VARINT, VARINT))],
    0x14: [*_EID],
    0x15: [*_EID, *_xyz(REL8, "dx", "dy", "dz"), *_ON_GROUND],
    0x16: [*_EID, ("yaw", ANGLE), ("pitch", ANGLE), *_ON_GROUND],
    0x17: [*_EID, *_xyz(REL8, "dx", "dy", "dz"), ("yaw", ANGLE), ("pitch", ANGLE), *_ON_GROUND],
    0x18: [*_EID, *_XYZ32, ("yaw", ANGLE), ("pitch", ANGLE), *_ON_GROUND],
    0x19: [*_EID, ("headYaw", ANGLE)],
    0x1A: [("entityId", I32), ("status", I8)],
    0x1B: [("entityId", I32), ("vehicleId", I32), ("leash", U8)],
    0x1C: [*_EID, ("metadata", METADATA)],
    0x1D: [*_EID, ("effectId", I8), ("amplifier", I8), ("duration", VARINT), ("hideParticles", I8)],
    0x1E: [*_EID, ("effectId", U8)],
    0x1F: [("experienceBar", F32), ("level", VARINT), ("totalExperience", VARINT)],
    0x20: [*_EID, ("properties", Arr(I32, [
        ("key", _str(64)), ("value", F64),
        ("modifiers", Arr(VARINT, [("uuid", UUID), ("amount", F64), ("operation", I8)]))]))],
    0x21: [("chunkX", I32), ("chunkZ", I32), ("groundUpContinuous", BOOL), ("primaryBitMask", U16),
           ("size", VARINT), ("data", _skip_sized("size", "chunk data size"))],
    0x22: [("chunkX", I32), ("chunkZ", I32), ("records", Arr(VARINT, [
        ("", CHUNK_POS), ("blockState", BLOCK_STATE)]))],
    0x23: [("position", POSITION), ("blockState", BLOCK_STATE)],
    0x24: [("position", POSITION), ("byte1", U8), ("byte2", U8), ("blockType", VARINT)],
    0x25: [("breakerId", VARINT), ("position", POSITION), ("stage", U8)],
    0x26: [("skyLight", BOOL), ("chunks", Arr(VARINT, [("chunkX", I32), ("chunkZ", I32),
                                                       ("primaryBitMask", U16)])),
           ("data", MAP_CHUNK_BULK_DATA)],
    0x27: [("x", F32), ("y", F32), ("z", F32), ("radius", F32),
           ("records", Arr(I32, [("dx", I8), ("dy", I8), ("dz", I8)], post=_explosion_post)),
           ("playerMotionX", F32), ("playerMotionY", F32), ("playerMotionZ", F32)],
    0x28: [("effectId", I32), ("position", POSITION), ("data", I32), ("disableRelativeVolume", BOOL)],
    0x29: [("soundName", _str(256)), *_xyz(POS8, "x", "y", "z"), ("volume", F32),
           ("pitch", SOUND_PITCH)],
    0x2A: [("particleId", I32), ("longDistance", BOOL), ("x", F32), ("y", F32), ("z", F32),
           ("offsetX", F32), ("offsetY", F32), ("offsetZ", F32), ("speed", F32), ("count", I32),
           ("data", PARTICLE_DATA)],
    0x2B: [("reason", U8), ("value", F32)],
    0x2C: [*_EID, ("type", I8), *_XYZ32],
    0x2D: [("windowId", U8), ("windowType", _str(32)), ("title", CHAT), ("slotCount", U8),
           ("", Opt("windowType is EntityHorse", lambda c, t: c["windowType"] == "EntityHorse",
                    [("entityId", I32)]))],
    0x2E: [("windowId", U8)],
    0x2F: [("windowId", I8), ("slot", I16), ("item", SLOT)],
    0x30: [("windowId", U8), ("items", Arr(I16, SLOT))],
    0x31: [("windowId", U8), ("property", I16), ("value", I16)],
    0x32: [("windowId", U8), ("actionNumber", I16), ("accepted", BOOL)],
    0x33: [("position", POSITION), ("line1", CHAT), ("line2", CHAT), ("line3", CHAT), ("line4", CHAT)],
    0x34: [("mapId", VARINT), ("scale", I8), ("icons", Arr(VARINT, [("", MAP_ICON), ("x", I8), ("y", I8)])),
           ("columns", U8),
           ("", Opt("columns > 0", lambda c, t: c["columns"] > 0,
                    [("rows", U8), ("x", U8), ("y", U8), ("data", _bytes_skipped())]))],
    0x35: [("position", POSITION), ("action", U8), ("nbt", NBT)],
    0x36: [("position", POSITION)],
    0x37: [("statistics", Arr(VARINT, [("name", STRING), ("value", VARINT)]))],
    0x38: [("action", _enum(VARINT, _PLAYER_INFO)),
           ("players", Arr(VARINT, [("uuid", UUID), ("", Switch("actionId", {
               0: ("ADD_PLAYER", _PLAYER_ADD),
               1: ("UPDATE_GAME_MODE", [("gameMode", VARINT)]),
               2: ("UPDATE_LATENCY", [("ping", VARINT)]),
               3: ("UPDATE_DISPLAY_NAME", [
                   ("hasDisplayName", BOOL),
                   ("", Opt("hasDisplayName", lambda c, t: c["hasDisplayName"], [("displayName", CHAT)]))]),
               4: ("REMOVE_PLAYER", []),
           }, top=True))]))],
    0x39: [("flags", _bits(I8, _ABILITY_BITS)), ("flySpeed", F32), ("walkSpeed", F32)],
    0x3A: [("matches", Arr(VARINT, STRING))],
    0x3B: [("name", _str(16)), ("mode", I8),
           ("", Opt("mode is 0 or 2", lambda c, t: c["mode"] in (0, 2),
                    [("displayName", _str(32)), ("renderType", _str(16))]))],
    0x3C: [("name", _str(40)), ("action", _enum(VARINT, _SCORE)), ("objective", _str(16)),
           ("", Opt("action is not REMOVE", lambda c, t: c["actionId"] != 1, [("value", VARINT)]))],
    0x3D: [("position", I8), ("name", _str(16))],
    0x3E: [("name", _str(16)), ("mode", I8),
           ("", Opt("mode is 0 or 2", lambda c, t: c["mode"] in (0, 2), [
               ("displayName", _str(32)), ("prefix", _str(16)), ("suffix", _str(16)),
               ("friendlyFlags", I8), ("nameTagVisibility", _str(32)), ("color", I8)])),
           ("", Opt("mode is 0, 3 or 4", lambda c, t: c["mode"] in (0, 3, 4),
                    [("players", Arr(VARINT, _str(40)))]))],
    0x3F: [("channel", _str(20)), ("payload", REST)],
    0x40: [("reason", CHAT_TEXT)],
    0x41: [("difficulty", U8)],
    0x42: [("event", _enum(VARINT, _COMBAT)),
           ("", Switch("eventId", {
               0: ("ENTER_COMBAT", []),
               1: ("END_COMBAT", [("duration", VARINT), ("entityId", I32)]),
               2: ("ENTITY_DIED", [("playerId", VARINT), ("entityId", I32), ("message", STRING)]),
           }))],
    0x43: [("entityId", VARINT)],
    0x44: [("action", _enum(VARINT, _BORDER)),
           ("", Switch("actionId", {
               0: ("SET_SIZE", [("diameter", F64)]),
               1: ("LERP_SIZE", [("oldDiameter", F64), ("newDiameter", F64), ("speed", VARLONG)]),
               2: ("SET_CENTER", [("centerX", F64), ("centerZ", F64)]),
               3: ("INITIALIZE", [("centerX", F64), ("centerZ", F64), ("oldDiameter", F64),
                                  ("newDiameter", F64), ("speed", VARLONG),
                                  ("portalTeleportBoundary", VARINT), ("warningBlocks", VARINT),
                                  ("warningTime", VARINT)]),
               4: ("SET_WARNING_TIME", [("warningTime", VARINT)]),
               5: ("SET_WARNING_BLOCKS", [("warningBlocks", VARINT)]),
           }))],
    0x45: [("action", _enum(VARINT, _TITLE)),
           ("", Switch("actionId", {
               0: ("TITLE", [("text", CHAT_TEXT)]),
               1: ("SUBTITLE", [("text", CHAT_TEXT)]),
               2: ("TIMES", [("fadeIn", I32), ("stay", I32), ("fadeOut", I32)]),
               3: ("CLEAR", []),
               4: ("RESET", []),
           }))],
    0x46: [("threshold", VARINT)],
    0x47: [("header", CHAT), ("footer", CHAT)],
    0x48: [("url", STRING), ("hash", _str(40))],
    0x49: [*_EID, ("nbt", NBT)],
}

SERVERBOUND_FIELDS: dict[int, Fields] = {
    0x00: [("keepAliveId", VARINT)],
    0x01: [("message", _str(100))],
    0x02: [("entityId", VARINT), ("action", _enum(VARINT, _USE_ACTIONS)),
           ("", Opt("action is INTERACT_AT", lambda c, t: c["actionId"] == 2,
                    [("x", F32), ("y", F32), ("z", F32)]))],
    0x03: [("onGround", BOOL)],
    0x04: [("x", F64), ("y", F64), ("z", F64), *_ON_GROUND],
    0x05: [("yaw", F32), ("pitch", F32), *_ON_GROUND],
    0x06: [("x", F64), ("y", F64), ("z", F64), ("yaw", F32), ("pitch", F32), *_ON_GROUND],
    0x07: [("status", _enum(VARINT, _DIG)), ("position", POSITION), ("face", U8)],
    0x08: [("position", POSITION), ("face", U8), ("heldItem", SLOT),
           *_xyz(CURSOR, "cursorX", "cursorY", "cursorZ")],
    0x09: [("slot", I16)],
    0x0A: [],
    0x0B: [*_EID, ("action", _enum(VARINT, _ENTITY_ACTION)), ("jumpBoost", VARINT)],
    0x0C: [("sideways", F32), ("forward", F32), ("flags", _bits(I8, ("jump", "sneak")))],
    0x0D: [("windowId", I8)],
    0x0E: [("windowId", I8), ("slot", I16), ("button", I8), ("actionNumber", I16), ("mode", I8),
           ("item", SLOT)],
    0x0F: [("windowId", I8), ("actionNumber", I16), ("accepted", BOOL)],
    0x10: [("slot", I16), ("item", SLOT)],
    0x11: [("windowId", I8), ("enchantment", I8)],
    0x12: [("position", POSITION), ("line1", SIGN_LINE), ("line2", SIGN_LINE), ("line3", SIGN_LINE),
           ("line4", SIGN_LINE)],
    0x13: [("flags", _bits(I8, _ABILITY_BITS)), ("flySpeed", F32), ("walkSpeed", F32)],
    0x14: [("text", STRING), ("hasPosition", BOOL),
           ("", Opt("hasPosition", lambda c, t: c["hasPosition"], [("lookedAt", POSITION)]))],
    0x15: [("locale", _str(7)), ("viewDistance", I8), ("chatMode", I8), ("chatColors", BOOL),
           ("skinParts", U8)],
    0x16: [("action", _enum(VARINT, _CLIENT_STATUS))],
    0x17: [("channel", _str(20)), ("payload", REST)],
    0x18: [("target", UUID)],
    0x19: [("hash", _str(40)), ("result", _enum(VARINT, _PACK_STATUS))],
}

TABLES: dict[str, dict[int, Fields]] = {"S": CLIENTBOUND_FIELDS, "C": SERVERBOUND_FIELDS}

# Fields that hold entity ids, per packet: the basis of prcdump's --entity filter. A field can be
# an int or a list of ints. Packets that always concern the local player (S06, S08, S1F, ...)
# have no entry.
ENTITY_ID_FIELDS: dict[tuple[str, int], tuple[str, ...]] = {
    ("S", 0x01): ("entityId",), ("S", 0x04): ("entityId",), ("S", 0x0A): ("entityId",),
    ("S", 0x0B): ("entityId",), ("S", 0x0C): ("entityId",),
    ("S", 0x0D): ("collectedEntityId", "collectorEntityId"),
    ("S", 0x0E): ("entityId",), ("S", 0x0F): ("entityId",), ("S", 0x10): ("entityId",),
    ("S", 0x11): ("entityId",), ("S", 0x12): ("entityId",), ("S", 0x13): ("entityIds",),
    ("S", 0x14): ("entityId",), ("S", 0x15): ("entityId",), ("S", 0x16): ("entityId",),
    ("S", 0x17): ("entityId",), ("S", 0x18): ("entityId",), ("S", 0x19): ("entityId",),
    ("S", 0x1A): ("entityId",), ("S", 0x1B): ("entityId", "vehicleId"),
    ("S", 0x1C): ("entityId",), ("S", 0x1D): ("entityId",), ("S", 0x1E): ("entityId",),
    ("S", 0x20): ("entityId",), ("S", 0x25): ("breakerId",), ("S", 0x2C): ("entityId",),
    ("S", 0x2D): ("entityId",), ("S", 0x42): ("playerId", "entityId"),
    ("S", 0x43): ("entityId",), ("S", 0x49): ("entityId",),
    ("C", 0x02): ("entityId",), ("C", 0x0B): ("entityId",),
}

# Packet categories of PLAN section 10, as (direction, id) pairs. "misc" is everything else.
_CATEGORY_SPEC: dict[str, tuple[tuple[str, int], ...]] = {
    "movement": (*(("C", i) for i in range(0x03, 0x07)), ("S", 0x08),
                 *(("S", i) for i in range(0x14, 0x1A))),
    "velocity": (("S", 0x12), ("S", 0x27)),
    "combat": (("C", 0x02), ("C", 0x0A), ("S", 0x0B), ("S", 0x1A), ("S", 0x06), ("S", 0x42), ("S", 0x29)),
    "state": (("S", 0x1C), ("S", 0x20), ("S", 0x1D), ("S", 0x1E), ("S", 0x04), ("S", 0x09), ("S", 0x2F),
              ("S", 0x30), ("C", 0x09), ("C", 0x0B)),
    "clock": (("S", 0x00), ("C", 0x00), ("S", 0x03), ("S", 0x32), ("C", 0x0F)),
    "lifecycle": (("S", 0x01), ("S", 0x07), ("S", 0x0C), ("S", 0x0E), ("S", 0x13), ("S", 0x38), ("S", 0x40)),
}


def _build_categories() -> dict[str, frozenset[tuple[str, int]]]:
    cats = {name: frozenset(pairs) for name, pairs in _CATEGORY_SPEC.items()}
    named = frozenset().union(*cats.values())
    everything = frozenset([("S", i) for i in CLIENTBOUND] + [("C", i) for i in SERVERBOUND])
    cats["misc"] = everything - named
    return cats


CATEGORIES: dict[str, frozenset[tuple[str, int]]] = _build_categories()


def has_codec(direction: str, packet_id: int) -> bool:
    return packet_id in TABLES[direction]


def entity_ids(direction: str, packet_id: int, fields: dict[str, Any]) -> list[int]:
    """The entity ids a decoded packet mentions (see ENTITY_ID_FIELDS)."""
    out: list[int] = []
    for name in ENTITY_ID_FIELDS.get((direction, packet_id), ()):
        value = fields.get(name)
        if isinstance(value, list):
            out.extend(v for v in value if isinstance(v, int))
        elif isinstance(value, int) and not isinstance(value, bool):
            out.append(value)
    return out


# ---------------------------------------------------------------------------------------------
# Entry point


def decode_packet(direction: str, data: bytes, *, cut: bool = False, withheld: bool = False
                  ) -> dict[str, Any]:
    """Decodes a protocol frame (packet id, then the body) into named fields.

    direction is "S" (clientbound, NET_RX) or "C" (serverbound, NET_TX). Never raises. The
    result has "_error" if the frame cannot be decoded or does not end where the layout does.
    A frame that was cut or withheld is decoded as far as it goes and has "truncated": true
    (and "withheld": true), and a cut-off end is not an error.
    """
    table = TABLES[direction]
    out: dict[str, Any] = {}
    if withheld:
        out["truncated"] = True
        out["withheld"] = True
        return out
    r = WireReader(data)
    try:
        packet_id = r.varint()
    except ValueError as e:
        out["_error"] = f"packet id: {e}"
        if cut:
            out["truncated"] = True
        return out
    fields = table.get(packet_id)
    if fields is None:
        out["_error"] = f"no codec for packet id 0x{packet_id & 0xFFFFFFFF:02X}"
        if cut:
            out["truncated"] = True
        return out
    try:
        run_fields(r, fields, out, out)
    except Truncated as e:
        if cut:
            out["truncated"] = True
        else:
            out["_error"] = f"truncated: {e}"
        return _clean(out)
    except ValueError as e:  # FormatError, or a UUID/other value error
        out["_error"] = str(e)
        if cut:
            out["truncated"] = True
        return _clean(out)
    except (KeyError, IndexError, OverflowError) as e:  # a layout bug must not kill the dump
        out["_error"] = f"internal error: {type(e).__name__}: {e}"
        return _clean(out)
    if cut:
        out["truncated"] = True
    elif not r.at_end():
        out["_error"] = f"{r.remaining()} unread byte(s) after the last field"
    return _clean(out)


def _clean(out: dict[str, Any]) -> dict[str, Any]:
    out.pop("", None)  # the placeholder name of groups that only merge their fields
    return out


# ---------------------------------------------------------------------------------------------
# Schema


def schema_lines(direction: Optional[str] = None) -> list[str]:
    """The layouts as text, from the tables the decoder runs."""
    lines: list[str] = []
    for d in ("S", "C") if direction is None else (direction,):
        names = CLIENTBOUND if d == "S" else SERVERBOUND
        lines.append(f"{'clientbound (NET_RX)' if d == 'S' else 'serverbound (NET_TX)'} packets:")
        for packet_id in sorted(names):
            lines.append(f"  0x{packet_id:02X} {names[packet_id]}")
            fields = TABLES[d].get(packet_id)
            if fields is None:
                lines.append("      (no codec)")
                continue
            if not fields:
                lines.append("      (empty)")
            lines.extend(_describe_fields(fields, 6))
    return lines


def _describe_fields(fields: Fields, indent: int) -> list[str]:
    lines = []
    pad = " " * indent
    for name, kind in fields:
        if name == "" and isinstance(kind, (Opt, Switch)):
            lines.append(f"{pad}{kind.describe()}:")
            lines.extend(_describe_children(kind, indent + 2))
        else:
            lines.append(f"{pad}{name}: {kind.describe()}")
            lines.extend(_describe_children(kind, indent + 2))
    return lines


def _describe_children(kind: Type, indent: int) -> list[str]:
    if isinstance(kind, Switch):
        lines = []
        for label, child in kind.children():
            lines.append(f"{' ' * indent}{label}")
            assert isinstance(child, Opt)
            lines.extend(_describe_fields(child.fields, indent + 2))
        return lines
    if isinstance(kind, Opt):
        return _describe_fields(kind.fields, indent)
    if isinstance(kind, Arr):
        if isinstance(kind.item, Type):
            return [f"{' ' * indent}each: {kind.item.describe()}"]
        return _describe_fields(kind.item, indent)
    return []
