"""Primitive decoders of the .prc format (docs/FORMAT.md section 1)."""

from __future__ import annotations

import struct
from typing import Optional, Union

Buffer = Union[bytes, bytearray, memoryview]

U64_MAX = (1 << 64) - 1

_U16 = struct.Struct("<H")
_I32 = struct.Struct("<i")
_I64 = struct.Struct("<q")
_F32 = struct.Struct("<f")
_F64 = struct.Struct("<d")


class Truncated(ValueError):
    """The data ended before the value was complete."""


class FormatError(ValueError):
    """The data is present but invalid."""


class ByteReader:
    """Sequential reader over a bytes-like object.

    A read that raises leaves the position where it was before the call.
    """

    __slots__ = ("_buf", "_pos", "_end")

    def __init__(self, data: Buffer, pos: int = 0, end: Optional[int] = None) -> None:
        if isinstance(data, memoryview) and data.format != "B":
            data = data.cast("B")  # so that indexing yields ints
        size = len(data)
        if end is None:
            end = size
        if not 0 <= pos <= end <= size:
            raise ValueError(f"invalid range {pos}..{end} for {size} byte(s)")
        self._buf = data
        self._pos = pos
        self._end = end

    @property
    def pos(self) -> int:
        return self._pos

    def remaining(self) -> int:
        return self._end - self._pos

    def at_end(self) -> bool:
        return self._pos >= self._end

    def _take(self, n: int) -> int:
        """Advances by n bytes and returns the position they start at."""
        pos = self._pos
        if n > self._end - pos:
            raise Truncated(f"need {n} byte(s) at offset {pos}, have {self._end - pos}")
        self._pos = pos + n
        return pos

    def skip_rest(self) -> None:
        """Moves to the end of the data (the unknown tail of a record of a newer version)."""
        self._pos = self._end

    def rest(self) -> bytes:
        """The bytes from here to the end of the data; moves to the end."""
        pos = self._pos
        self._pos = self._end
        return bytes(self._buf[pos:self._end])

    def u8(self) -> int:
        return self._buf[self._take(1)]

    def u16(self) -> int:
        return _U16.unpack_from(self._buf, self._take(2))[0]

    def i32(self) -> int:
        return _I32.unpack_from(self._buf, self._take(4))[0]

    def i64(self) -> int:
        return _I64.unpack_from(self._buf, self._take(8))[0]

    def f32(self) -> float:
        return _F32.unpack_from(self._buf, self._take(4))[0]

    def f64(self) -> float:
        return _F64.unpack_from(self._buf, self._take(8))[0]

    def uvarint(self) -> int:
        buf = self._buf
        pos = self._pos
        end = self._end
        value = 0
        shift = 0
        while True:
            if pos >= end:
                raise Truncated(f"varint at offset {self._pos} is cut after {pos - self._pos} byte(s)")
            b = buf[pos]
            pos += 1
            value |= (b & 0x7F) << shift
            if b < 0x80:
                break
            shift += 7
            if shift > 63:
                raise FormatError(f"varint at offset {self._pos} is longer than 10 bytes")
        if value > U64_MAX:
            raise FormatError(f"varint at offset {self._pos} exceeds 64 bits")
        self._pos = pos
        return value

    def svarint(self) -> int:
        z = self.uvarint()
        return (z >> 1) ^ -(z & 1)

    def bytes_(self) -> bytes:
        start = self._pos
        n = self.uvarint()
        pos = self._pos
        if n > self._end - pos:
            self._pos = start
            raise Truncated(f"need {n} byte(s) at offset {pos}, have {self._end - pos}")
        self._pos = pos + n
        return bytes(self._buf[pos:pos + n])

    def str_(self) -> str:
        start = self._pos
        n = self.uvarint()
        pos = self._pos
        if n > self._end - pos:
            self._pos = start
            raise Truncated(f"need {n} byte(s) at offset {pos}, have {self._end - pos}")
        try:
            text = str(self._buf[pos:pos + n], "utf-8")
        except UnicodeDecodeError as e:
            self._pos = start
            raise FormatError(f"string at offset {start} is not valid UTF-8: {e.reason}") from None
        self._pos = pos + n
        return text

    # Defined last: inside the class body the name `bool` means this method from here on.
    def bool(self) -> bool:
        pos = self._take(1)
        b = self._buf[pos]
        if b > 1:
            self._pos = pos
            raise FormatError(f"bool at offset {pos} is {b}, expected 0 or 1")
        return b == 1
