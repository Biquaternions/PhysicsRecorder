"""Minimal reader for Minecraft's NBT (big-endian, uncompressed), as the 1.8 protocol sends it.

The wire form of a compound in a packet is `0x0A`, the root name (u16 length + modified UTF-8,
empty in practice), the compound's entries, `0x00`. A single `0x00` byte instead means "no tag"
(`read_network_nbt` returns None). The limits follow the game's `NBTTagCompound.load`,
`NBTTagList.load` (nesting deeper than 512 is an error) and `NBTReadLimiter(2097152)`: every tag
charges its estimated memory size (`SIZE_COSTS`, in bits, added as bits / 8) and a total above
2097152 is an error. `read_tag` also stops at `max_bytes` bytes of input.

Values are plain Python objects, not tag objects, so the type of a number is not kept:

    byte, short, int, long -> int         float, double -> float        string -> str
    byte array, int array  -> list of int list -> list              compound -> dict

A reader that needs the exact tag type can use `read_tag(..., typed=True)`, which wraps every
value as `(tag type id, value)` (a list as `(9, (element type id, [values]))`).
"""

from __future__ import annotations

import struct
from typing import Any, Optional, Union

from .primitives import Buffer, FormatError, Truncated

MAX_DEPTH = 512
MAX_BYTES = 2 * 1024 * 1024
SIZE_LIMIT = 2097152  # PacketDataSerializer.h: new NBTReadLimiter(2097152L)

TAG_END, TAG_BYTE, TAG_SHORT, TAG_INT, TAG_LONG, TAG_FLOAT, TAG_DOUBLE = range(7)
TAG_BYTE_ARRAY, TAG_STRING, TAG_LIST, TAG_COMPOUND, TAG_INT_ARRAY = 7, 8, 9, 10, 11

TAG_NAMES = ("End", "Byte", "Short", "Int", "Long", "Float", "Double", "ByteArray", "String",
             "List", "Compound", "IntArray")

_SCALARS: dict[int, struct.Struct] = {
    TAG_BYTE: struct.Struct(">b"), TAG_SHORT: struct.Struct(">h"), TAG_INT: struct.Struct(">i"),
    TAG_LONG: struct.Struct(">q"), TAG_FLOAT: struct.Struct(">f"), TAG_DOUBLE: struct.Struct(">d"),
}
_U16 = struct.Struct(">H")
_I32 = struct.Struct(">i")

# What each tag's `load` charges the NBTReadLimiter, in bits (the limiter adds bits / 8; every
# cost here is a multiple of 8). Extra per-element costs are charged where they are read.
SIZE_COSTS = {
    TAG_BYTE: 72, TAG_SHORT: 80, TAG_INT: 96, TAG_LONG: 128, TAG_FLOAT: 96, TAG_DOUBLE: 128,
    TAG_BYTE_ARRAY: 192,  # + 8 per byte
    TAG_STRING: 288,      # + 16 per UTF-16 unit
    TAG_LIST: 296,        # + 32 per element
    TAG_COMPOUND: 384,    # + 224 + 16 per UTF-16 unit of each key, + 288 per repeated key
    TAG_INT_ARRAY: 192,   # + 32 per int
}


def _java_length(text: str) -> int:
    """Java's String.length(): UTF-16 units."""
    return len(text.encode("utf-16-le", "surrogatepass")) // 2


def decode_modified_utf8(raw: bytes) -> str:
    """Java's modified UTF-8 (`DataInput.readUTF`): NUL as C0 80, supplementary characters as
    two three-byte surrogates. Malformed bytes become U+FFFD, as nothing here may raise."""
    try:
        text = raw.decode("utf-8")
        if "\x00" not in text:
            return text
    except UnicodeDecodeError:
        pass
    # C0 80 is not valid UTF-8; surrogatepass accepts the three-byte surrogate halves.
    fixed = raw.replace(b"\xc0\x80", b"\x00")
    try:
        text = fixed.decode("utf-8", "surrogatepass")
    except UnicodeDecodeError:
        return fixed.decode("utf-8", "replace")
    try:
        # Pairs of surrogates become the supplementary characters they stand for.
        return text.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")
    except UnicodeError:
        return fixed.decode("utf-8", "replace")


class _Parser:
    """Reads tags from buf[pos:end]. Iterative, so that the depth limit is the only limit."""

    def __init__(self, buf: Buffer, pos: int, end: int, typed: bool,
                 size_limit: Optional[int] = SIZE_LIMIT) -> None:
        self.buf = buf
        self.pos = pos
        self.end = end
        self.typed = typed
        self.size_limit = size_limit
        self.size = 0

    def charge(self, bits: int) -> None:
        """NBTReadLimiter.a: adds bits / 8 and fails once the total is above the limit."""
        self.size += bits // 8
        if self.size_limit is not None and self.size > self.size_limit:
            raise FormatError(f"NBT: estimated size {self.size} is over the limit of {self.size_limit}")

    def need(self, n: int) -> int:
        pos = self.pos
        if n < 0 or n > self.end - pos:
            raise Truncated(f"NBT: need {n} byte(s) at offset {pos}, have {self.end - pos}")
        self.pos = pos + n
        return pos

    def u8(self) -> int:
        return self.buf[self.need(1)]

    def i32(self) -> int:
        return _I32.unpack_from(self.buf, self.need(4))[0]

    def string(self) -> str:
        n = _U16.unpack_from(self.buf, self.need(2))[0]
        start = self.need(n)
        return decode_modified_utf8(bytes(self.buf[start:start + n]))

    def scalar(self, tag: int) -> Any:
        """Value of a tag that is not a compound or a list."""
        if tag in _SCALARS:
            self.charge(SIZE_COSTS[tag])
            st = _SCALARS[tag]
            return st.unpack_from(self.buf, self.need(st.size))[0]
        if tag == TAG_STRING:
            self.charge(SIZE_COSTS[TAG_STRING])
            text = self.string()
            self.charge(16 * _java_length(text))
            return text
        if tag == TAG_BYTE_ARRAY:
            self.charge(SIZE_COSTS[TAG_BYTE_ARRAY])
            n = self.i32()
            if n < 0:
                raise FormatError(f"NBT: negative byte array length {n}")
            self.charge(8 * n)
            start = self.need(n)
            return [b - 256 if b > 127 else b for b in self.buf[start:start + n]]
        if tag == TAG_INT_ARRAY:
            self.charge(SIZE_COSTS[TAG_INT_ARRAY])
            n = self.i32()
            if n < 0:
                raise FormatError(f"NBT: negative int array length {n}")
            self.charge(32 * n)
            start = self.need(4 * n)
            return list(struct.unpack_from(f">{n}i", self.buf, start))
        raise FormatError(f"NBT: invalid tag type {tag}")

    def tag(self, tag: int) -> Any:
        """Reads the payload of a tag of type `tag` (the tag type and name are already read).

        Returns the value, or with `typed` the pair (tag type, value).
        """
        typed = self.typed
        # Stack entries are the containers being filled:
        #   [TAG_COMPOUND, dict, key of the entry being read]
        #   [TAG_LIST, list, element type, elements still to read]
        stack: list[list[Any]] = []
        while True:
            # Begin a value of type `tag`: finished at once (scalar, empty list) or a container
            # is pushed and finished by the loop below.
            finished = True
            value: Any = None
            if tag == TAG_COMPOUND:
                self.charge(SIZE_COSTS[TAG_COMPOUND])
                if len(stack) > MAX_DEPTH:
                    raise FormatError(f"NBT: nesting deeper than {MAX_DEPTH}")
                stack.append([TAG_COMPOUND, {}, None])
                finished = False
            elif tag == TAG_LIST:
                # NBTTagList.load, in its order: charge, depth, type and length, charge per
                # element, allocate (a negative length throws), then create each element (an
                # unknown element type fails only there, so an empty list of it is accepted).
                self.charge(SIZE_COSTS[TAG_LIST])
                if len(stack) > MAX_DEPTH:
                    raise FormatError(f"NBT: nesting deeper than {MAX_DEPTH}")
                elem = self.u8()
                n = self.i32()
                if elem == TAG_END and n > 0:
                    raise FormatError("NBT: list of end tags with a positive length")
                self.charge(32 * n)
                if n < 0:
                    raise FormatError(f"NBT: negative list length {n}")
                if elem > TAG_INT_ARRAY and n > 0:
                    raise FormatError(f"NBT: invalid list element type {elem}")
                if n > self.end - self.pos:  # every element takes at least one byte
                    raise Truncated(f"NBT: list of {n} element(s) does not fit")
                if n > 0:
                    stack.append([TAG_LIST, [], elem, n])
                    finished = False
                else:
                    value = (elem, []) if typed else []
            else:
                value = self.scalar(tag)
            # Attach finished values to their container and move on to the next entry.
            while True:
                if finished:
                    if not stack:
                        return (tag, value) if typed else value
                    top = stack[-1]
                    if top[0] == TAG_COMPOUND:
                        if top[2] in top[1]:
                            self.charge(288)  # a repeated key
                        top[1][top[2]] = (tag, value) if typed else value
                    else:
                        top[1].append(value)
                        top[3] -= 1
                    finished = False
                top = stack[-1]
                if top[0] == TAG_COMPOUND:
                    tag = self.u8()
                    if tag == TAG_END:
                        stack.pop()
                        value = top[1]
                        tag = TAG_COMPOUND
                        finished = True
                        continue
                    if tag > TAG_INT_ARRAY:
                        raise FormatError(f"NBT: invalid tag type {tag}")
                    top[2] = self.string()
                    self.charge(224 + 16 * _java_length(top[2]))
                    break
                if top[3] <= 0:
                    stack.pop()
                    value = (top[2], top[1]) if typed else top[1]
                    tag = TAG_LIST
                    finished = True
                    continue
                tag = top[2]
                break


def read_tag(buf: Buffer, pos: int = 0, end: Optional[int] = None, *, typed: bool = False,
             max_bytes: int = MAX_BYTES, size_limit: Optional[int] = SIZE_LIMIT) -> tuple[str, Any, int]:
    """Reads one named root tag at buf[pos:end]: returns (name, value, position after it).

    Raises Truncated if the data ends inside the tag, FormatError if it is invalid or over a
    limit. A root other than a compound is accepted (the game requires a compound).
    """
    if end is None:
        end = len(buf)
    end = min(end, pos + max_bytes)
    p = _Parser(buf, pos, end, typed, size_limit)
    tag = p.u8()
    if tag == TAG_END:
        raise FormatError("NBT: the root is an end tag")
    if tag > TAG_INT_ARRAY:
        raise FormatError(f"NBT: invalid root tag type {tag}")
    name = p.string()
    value = p.tag(tag)
    return name, value, p.pos


def read_network_nbt(buf: Buffer, pos: int = 0, end: Optional[int] = None, *, typed: bool = False
                     ) -> tuple[Union[dict, None, tuple], int]:
    """Reads the optional compound of a packet (`PacketBuffer.readNBTTagCompoundFromBuffer`).

    Returns (value, position after it). A first byte 0 gives (None, pos + 1). The root must be a
    compound (type 10), as the game demands; its name is read and dropped.
    """
    if end is None:
        end = len(buf)
    if pos >= end:
        raise Truncated(f"NBT: need 1 byte at offset {pos}, have 0")
    if buf[pos] == TAG_END:
        return None, pos + 1
    if buf[pos] != TAG_COMPOUND:
        raise FormatError(f"NBT: the root tag is type {buf[pos]}, not a compound")
    _, value, new_pos = read_tag(buf, pos, end, typed=typed)
    return value, new_pos
