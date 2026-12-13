"""Reader for the .prc container: file header and frames (docs/FORMAT.md sections 2 to 4)."""

from __future__ import annotations

import io
import json
import os
import struct
import zlib
from dataclasses import dataclass
from typing import Any, BinaryIO, Iterator, Union

from .primitives import U64_MAX, ByteReader, FormatError, Truncated

MAGIC = b"PRC1"
FORMAT_VERSION = 1
FLAG_COMPRESSED = 0x0001
MAX_BODY_LENGTH = 16 * 1024 * 1024
MIN_BODY_LENGTH = 5  # type byte and four varints of at least one byte each
END_TYPE = 0x02

_OVERLONG = 1 << 70  # stands for a varint of more than 10 bytes; above U64_MAX on purpose

_READ_CHUNK = 64 * 1024
_INFLATE_CHUNK = 1024 * 1024  # bound on the output of one inflate call, whatever the ratio


# Not frozen: a frozen dataclass costs about a quarter of the decode time. Treat as read-only.
@dataclass(slots=True)
class Frame:
    type_id: int
    seq: int
    t_ns: int  # absolute: running sum of dtNanos
    tick: int
    frame: int
    payload: bytes
    offset: int  # byte offset of the frame's length prefix within the (uncompressed) body


def _inflate_until_error(inflater: Any, data: bytes) -> bytes:
    """Inflates as much of `data` as is valid, feeding it byte by byte (slow, error path only)."""
    out = []
    try:
        for i in range(len(data)):
            out.append(inflater.decompress(data[i:i + 1]))
    except zlib.error:
        pass
    return b"".join(out)


class PrcFile:
    """One .prc file. Create with PrcFile.open(path)."""

    def __init__(self, fh: BinaryIO, path: str, format_version: int, flags: int,
                 header_raw: str, header: dict[str, Any], body_offset: int) -> None:
        self._fh = fh
        self.path = path
        self.format_version = format_version
        self.flags = flags
        self.compressed = bool(flags & FLAG_COMPRESSED)
        self.header_raw = header_raw
        self.header = header
        self.body_offset = body_offset  # file offset of the first body byte
        # Valid once an iteration of frames() has run to its end.
        self.truncated = False
        self.clean_end = False

    @classmethod
    def open(cls, path: Union[str, "os.PathLike[str]"]) -> "PrcFile":
        fh = io.open(path, "rb")
        try:
            size = os.fstat(fh.fileno()).st_size
            head = fh.read(_READ_CHUNK)
            if head[:4] != MAGIC:
                raise FormatError(f"bad magic {head[:4]!r}, expected {MAGIC!r}")
            if len(head) < 8:
                raise FormatError("file ends inside the fixed header")
            version, flags = struct.unpack_from("<HH", head, 4)
            if version != FORMAT_VERSION:
                raise FormatError(f"unsupported format version {version}")
            if flags & ~FLAG_COMPRESSED:
                raise FormatError(f"unknown flag bits 0x{flags:04X}")
            reader = ByteReader(head, 8)
            try:
                header_len = reader.uvarint()
            except Truncated:
                raise FormatError("file ends inside the header length") from None
            start = reader.pos
            body_offset = start + header_len
            # Checked against the size first: a corrupt length must not turn into a huge read.
            if body_offset > size:
                raise FormatError(
                    f"header length {header_len} goes beyond the file ({size} bytes)")
            raw = head[start:body_offset]
            if len(raw) < header_len:
                fh.seek(start)
                raw = fh.read(header_len)
                if len(raw) < header_len:
                    raise FormatError("file ends inside the header")
            try:
                header_raw = raw.decode("utf-8")
            except UnicodeDecodeError as e:
                raise FormatError(f"header is not valid UTF-8: {e.reason}") from None
            try:
                header = json.loads(header_raw)
            except ValueError as e:
                raise FormatError(f"header is not valid JSON: {e}") from None
            if not isinstance(header, dict):
                raise FormatError("header JSON is not an object")
            return cls(fh, os.fspath(path), version, flags, header_raw, header, body_offset)
        except BaseException:
            fh.close()
            raise

    def close(self) -> None:
        self._fh.close()

    def __enter__(self) -> "PrcFile":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _body_chunks(self, status: dict[str, bool]) -> Iterator[bytes]:
        """Yields the uncompressed body piece by piece.

        Sets status["zlib_cut"] when the zlib stream ends without its final block and trailer.
        """
        fh = self._fh
        file_pos = self.body_offset
        inflater = zlib.decompressobj() if self.compressed else None
        while True:
            # Seek every time: the handle is shared by all iterations of frames().
            fh.seek(file_pos)
            raw = fh.read(_READ_CHUNK)
            if not raw:
                break
            file_pos += len(raw)
            if inflater is None:
                yield raw
                continue
            if inflater.eof:
                raise FormatError("data after the end of the zlib stream")
            while True:
                # decompress() gives no output when it fails, not even for the good data in
                # front of the bad byte; the copy allows going back for it.
                before = inflater.copy()
                try:
                    out = inflater.decompress(raw, _INFLATE_CHUNK)
                except zlib.error as e:
                    good = _inflate_until_error(before, raw)
                    if good:
                        yield good
                    raise FormatError(f"corrupt zlib stream: {e}") from None
                if out:
                    yield out
                if inflater.eof:
                    if inflater.unused_data:
                        raise FormatError("data after the end of the zlib stream")
                    break
                raw = inflater.unconsumed_tail
                # A full output chunk can leave more output pending even with no input left.
                if not raw and len(out) < _INFLATE_CHUNK:
                    break
        if inflater is not None and not inflater.eof:
            status["zlib_cut"] = True

    def frames(self) -> Iterator[Frame]:
        """Yields the frames in file order, reading the file as it goes.

        Stops silently at the first incomplete frame (truncation); raises FormatError for a
        corrupt frame or zlib stream, after the frames before it. `truncated` and `clean_end`
        are set when the iteration ends normally.
        """
        self.truncated = False
        self.clean_end = False
        status: dict[str, bool] = {}
        parts: list[bytes] = []  # undecoded tail of the previous chunks, while a frame spans chunks
        need = 0  # bytes still missing before the frame in `parts` can be complete
        base = 0  # body offset of buf[0]
        t = 0
        type_id = -1
        for buf in self._body_chunks(status):
            if parts:
                parts.append(buf)
                need -= len(buf)
                if need > 0:
                    continue
                buf = b"".join(parts)
                parts = []
            n = len(buf)
            pos = 0
            # The varint decoding is written out in place: this loop runs once per frame and a
            # function call per field would cost more than the decoding itself.
            while pos < n:
                start = pos
                body_len = buf[pos]
                pos += 1
                if body_len >= 0x80:
                    body_len &= 0x7F
                    shift = 7
                    while True:
                        if pos == n:
                            body_len = -1  # the length prefix itself is cut
                            break
                        b = buf[pos]
                        pos += 1
                        body_len |= (b & 0x7F) << shift
                        if b < 0x80:
                            break
                        shift += 7
                        if shift > 63:
                            raise FormatError(
                                f"frame at body offset {base + start}: length prefix is longer "
                                "than 10 bytes")
                    if body_len < 0:
                        pos = start
                        need = 1
                        break
                if body_len > MAX_BODY_LENGTH or body_len < MIN_BODY_LENGTH:
                    raise FormatError(
                        f"frame at body offset {base + start}: bodyLength {body_len} is outside "
                        f"{MIN_BODY_LENGTH}..{MAX_BODY_LENGTH}")
                end = pos + body_len
                if end > n:
                    need = end - n
                    pos = start
                    break
                try:
                    type_id = buf[pos]
                    pos += 1

                    seq = buf[pos]
                    pos += 1
                    if seq >= 0x80:
                        seq &= 0x7F
                        shift = 7
                        while True:
                            b = buf[pos]
                            pos += 1
                            seq |= (b & 0x7F) << shift
                            if b < 0x80:
                                break
                            shift += 7
                            if shift > 63:
                                seq = _OVERLONG
                                break

                    dt = buf[pos]
                    pos += 1
                    if dt >= 0x80:
                        dt &= 0x7F
                        shift = 7
                        while True:
                            b = buf[pos]
                            pos += 1
                            dt |= (b & 0x7F) << shift
                            if b < 0x80:
                                break
                            shift += 7
                            if shift > 63:
                                dt = _OVERLONG
                                break

                    tick = buf[pos]
                    pos += 1
                    if tick >= 0x80:
                        tick &= 0x7F
                        shift = 7
                        while True:
                            b = buf[pos]
                            pos += 1
                            tick |= (b & 0x7F) << shift
                            if b < 0x80:
                                break
                            shift += 7
                            if shift > 63:
                                tick = _OVERLONG
                                break

                    frame = buf[pos]
                    pos += 1
                    if frame >= 0x80:
                        frame &= 0x7F
                        shift = 7
                        while True:
                            b = buf[pos]
                            pos += 1
                            frame |= (b & 0x7F) << shift
                            if b < 0x80:
                                break
                            shift += 7
                            if shift > 63:
                                frame = _OVERLONG
                                break
                except IndexError:
                    # Only possible when the fields run past the end of the last complete frame.
                    pos = end + 1
                if pos > end:
                    raise FormatError(
                        f"frame at body offset {base + start}: bodyLength {body_len} is smaller "
                        "than the frame's fixed fields")
                if seq > U64_MAX or dt > U64_MAX or tick > U64_MAX or frame > U64_MAX:
                    raise FormatError(
                        f"frame at body offset {base + start}: a varint field is longer than "
                        "10 bytes or exceeds 64 bits")
                t += (dt >> 1) ^ -(dt & 1)
                yield Frame(type_id, seq, t, tick, frame, buf[pos:end], base + start)
                pos = end
            base += pos
            if pos < n:
                parts.append(buf[pos:])
        self.truncated = bool(parts) or status.get("zlib_cut", False)
        self.clean_end = type_id == END_TYPE
