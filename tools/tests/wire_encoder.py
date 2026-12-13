"""Test-only encoder of Minecraft 1.8 packet bodies (protocol 47, big-endian).

Written from the server sources (PacketDataSerializer, DataWatcher, NBT*), not from tools/prc: a
mistake in the decoder must not be mirrored here. Every function returns bytes.
"""

from __future__ import annotations

import struct
from typing import Iterable, Optional, Sequence


def varint(value: int) -> bytes:
    """PacketDataSerializer.b: the value as unsigned 32 bit, 7 bits per byte."""
    value &= 0xFFFFFFFF
    out = bytearray()
    while True:
        if value & ~0x7F == 0:
            out.append(value)
            return bytes(out)
        out.append(value & 0x7F | 0x80)
        value >>= 7


def varlong(value: int) -> bytes:
    value &= 0xFFFFFFFFFFFFFFFF
    out = bytearray()
    while True:
        if value & ~0x7F == 0:
            out.append(value)
            return bytes(out)
        out.append(value & 0x7F | 0x80)
        value >>= 7


def b(value: int) -> bytes:
    return struct.pack(">b", value)


def ub(value: int) -> bytes:
    return struct.pack(">B", value)


def short(value: int) -> bytes:
    return struct.pack(">h", value)


def ushort(value: int) -> bytes:
    return struct.pack(">H", value)


def i32(value: int) -> bytes:
    return struct.pack(">i", value)


def i64(value: int) -> bytes:
    return struct.pack(">q", value)


def f32(value: float) -> bytes:
    return struct.pack(">f", value)


def f64(value: float) -> bytes:
    return struct.pack(">d", value)


def boolean(value: bool) -> bytes:
    return b"\x01" if value else b"\x00"


def string(text: str) -> bytes:
    raw = text.encode("utf-8")
    return varint(len(raw)) + raw


def uuid_bytes(most: int, least: int) -> bytes:
    return struct.pack(">qq", most, least)


def block_pos(x: int, y: int, z: int) -> bytes:
    """BlockPosition.asLong: x 26 bits at 38, y 12 bits at 26, z 26 bits at 0."""
    value = ((x & 0x3FFFFFF) << 38) | ((y & 0xFFF) << 26) | (z & 0x3FFFFFF)
    return struct.pack(">Q", value)


# NBT -----------------------------------------------------------------------------------------

def nbt_utf(text: str) -> bytes:
    raw = text.encode("utf-8")
    return ushort(len(raw)) + raw


def named(tag_type: int, name: str, payload: bytes) -> bytes:
    return ub(tag_type) + nbt_utf(name) + payload


def nbt_compound(entries: Iterable[bytes], root_name: str = "") -> bytes:
    """A network compound: type 10, root name, the entries (each from `named`), end tag."""
    return ub(10) + nbt_utf(root_name) + b"".join(entries) + b"\x00"


def nbt_list_payload(element_type: int, payloads: Sequence[bytes]) -> bytes:
    return ub(element_type) + i32(len(payloads)) + b"".join(payloads)


# Item stacks, metadata -----------------------------------------------------------------------

def slot(item: int = -1, count: int = 1, damage: int = 0, nbt: Optional[bytes] = None) -> bytes:
    """PacketDataSerializer.a(ItemStack): short id (-1 empty), byte count, short damage, nbt."""
    if item < 0:
        return short(-1)
    return short(item) + b(count) + short(damage) + (nbt if nbt is not None else b"\x00")


def meta_entry(kind: int, index: int, payload: bytes) -> bytes:
    return ub((kind << 5 | index & 31) & 0xFF) + payload


def meta(*entries: bytes) -> bytes:
    return b"".join(entries) + b"\x7f"
