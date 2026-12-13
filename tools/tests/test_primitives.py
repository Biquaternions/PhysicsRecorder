from __future__ import annotations

import math
import struct
import unittest

from prc.primitives import ByteReader, FormatError, Truncated

from . import prc_encoder as enc

UVARINT_CASES = {
    0: "00",
    127: "7f",
    128: "8001",
    300: "ac02",
    2**32: "8080808010",
    2**63 - 1: "ffffffffffffffff7f",
    2**64 - 1: "ffffffffffffffffff01",
}

SVARINT_CASES = {
    0: "00",
    -1: "01",
    1: "02",
    -2: "03",
    -2**63: "ffffffffffffffffff01",
    2**63 - 1: "feffffffffffffffff01",
}


class FixedWidthTest(unittest.TestCase):
    def test_integers(self) -> None:
        r = ByteReader(bytes.fromhex("ff" "3412" "feffffff" "0000008000000000" "0000000000000080"))
        self.assertEqual(r.u8(), 255)
        self.assertEqual(r.u16(), 0x1234)
        self.assertEqual(r.i32(), -2)
        self.assertEqual(r.i64(), 2**31)
        self.assertEqual(r.i64(), -2**63)
        self.assertTrue(r.at_end())
        self.assertEqual(r.remaining(), 0)

    def test_integer_extremes(self) -> None:
        r = ByteReader(struct.pack("<HHiiqq", 0, 0xFFFF, -2**31, 2**31 - 1, -2**63, 2**63 - 1))
        self.assertEqual([r.u16(), r.u16(), r.i32(), r.i32(), r.i64(), r.i64()],
                         [0, 0xFFFF, -2**31, 2**31 - 1, -2**63, 2**63 - 1])

    def test_floats(self) -> None:
        r = ByteReader(bytes.fromhex("0000c03f" "182d4454fb210940" "000080ff" "000000000000f87f"))
        self.assertEqual(r.f32(), 1.5)
        self.assertEqual(r.f64(), math.pi)
        self.assertEqual(r.f32(), -math.inf)
        self.assertTrue(math.isnan(r.f64()))
        self.assertTrue(r.at_end())

    def test_bool(self) -> None:
        r = ByteReader(b"\x00\x01\x02")
        self.assertIs(r.bool(), False)
        self.assertIs(r.bool(), True)
        with self.assertRaises(FormatError):
            r.bool()
        self.assertEqual(r.remaining(), 1)  # the failed read consumed nothing

    def test_remaining_and_at_end(self) -> None:
        r = ByteReader(b"\x01\x02\x03")
        self.assertEqual(r.remaining(), 3)
        self.assertFalse(r.at_end())
        r.u16()
        self.assertEqual((r.remaining(), r.pos), (1, 2))
        r.u8()
        self.assertTrue(r.at_end())

    def test_sub_range(self) -> None:
        r = ByteReader(b"\xaa\x01\x02\xbb", 1, 3)
        self.assertEqual(r.u16(), 0x0201)
        self.assertTrue(r.at_end())
        with self.assertRaises(Truncated):
            r.u8()  # the byte after `end` is not ours

    def test_memoryview_and_bytearray(self) -> None:
        data = bytes.fromhex("ac02" "0668c3a96c6c6f" "0000c03f" "03616263")
        for buf in (memoryview(data), bytearray(data), memoryview(bytearray(data))):
            r = ByteReader(buf)
            self.assertEqual(r.uvarint(), 300)
            self.assertEqual(r.str_(), "héllo")
            self.assertEqual(r.f32(), 1.5)
            value = r.bytes_()
            self.assertEqual(value, b"abc")
            self.assertIs(type(value), bytes)
            self.assertTrue(r.at_end())


class VarintTest(unittest.TestCase):
    def test_uvarint_values(self) -> None:
        for value, hex_ in UVARINT_CASES.items():
            with self.subTest(value=value):
                r = ByteReader(bytes.fromhex(hex_))
                self.assertEqual(r.uvarint(), value)
                self.assertTrue(r.at_end())

    def test_svarint_values(self) -> None:
        for value, hex_ in SVARINT_CASES.items():
            with self.subTest(value=value):
                r = ByteReader(bytes.fromhex(hex_))
                self.assertEqual(r.svarint(), value)
                self.assertTrue(r.at_end())

    def test_test_encoder_agrees_with_the_tables(self) -> None:
        # Guards the encoder the other tests are built on.
        for value, hex_ in UVARINT_CASES.items():
            self.assertEqual(enc.uvarint(value).hex(), hex_)
        for value, hex_ in SVARINT_CASES.items():
            self.assertEqual(enc.svarint(value).hex(), hex_)

    def test_varints_in_sequence(self) -> None:
        values = [0, 1, 127, 128, 16383, 16384, 2**21, 2**35 + 5, 2**64 - 1]
        r = ByteReader(b"".join(enc.uvarint(v) for v in values))
        self.assertEqual([r.uvarint() for _ in values], values)
        self.assertTrue(r.at_end())
        signed = [0, -1, 1, -64, 63, 64, -65, -10**12, 10**12, -2**63, 2**63 - 1]
        r = ByteReader(b"".join(enc.svarint(v) for v in signed))
        self.assertEqual([r.svarint() for _ in signed], signed)
        self.assertTrue(r.at_end())

    def test_non_minimal_encoding_is_accepted(self) -> None:
        self.assertEqual(ByteReader(bytes.fromhex("8000")).uvarint(), 0)
        self.assertEqual(ByteReader(bytes.fromhex("ff808000")).uvarint(), 127)

    def test_eleven_byte_varint(self) -> None:
        for hex_ in ("80" * 10 + "01", "ff" * 10 + "00", "80" * 10):
            with self.subTest(hex=hex_):
                r = ByteReader(bytes.fromhex(hex_))
                with self.assertRaises(FormatError):
                    r.uvarint()
                self.assertEqual(r.pos, 0)
                with self.assertRaises(FormatError):
                    r.svarint()

    def test_ten_byte_varint_above_64_bits(self) -> None:
        with self.assertRaises(FormatError):
            ByteReader(bytes.fromhex("ff" * 9 + "02")).uvarint()
        with self.assertRaises(FormatError):
            ByteReader(bytes.fromhex("80" * 9 + "7f")).uvarint()

    def test_cut_varint(self) -> None:
        for hex_ in ("", "80", "ffff", "ff" * 9):
            with self.subTest(hex=hex_):
                r = ByteReader(bytes.fromhex(hex_))
                with self.assertRaises(Truncated):
                    r.uvarint()
                self.assertEqual(r.pos, 0)
                with self.assertRaises(Truncated):
                    r.svarint()


class TruncatedTest(unittest.TestCase):
    def test_every_fixed_width_read(self) -> None:
        widths = {"u8": 1, "u16": 2, "i32": 4, "i64": 8, "f32": 4, "f64": 8, "bool": 1}
        for name, width in widths.items():
            for have in range(width):
                with self.subTest(read=name, have=have):
                    r = ByteReader(bytes(have))
                    with self.assertRaises(Truncated):
                        getattr(r, name)()
                    self.assertEqual(r.pos, 0)

    def test_bytes_and_str(self) -> None:
        for data in (b"", b"\x05abcd", b"\x80"):
            with self.subTest(data=data):
                r = ByteReader(data)
                with self.assertRaises(Truncated):
                    r.bytes_()
                self.assertEqual(r.pos, 0)
                with self.assertRaises(Truncated):
                    r.str_()
                self.assertEqual(r.pos, 0)

    def test_exception_hierarchy(self) -> None:
        self.assertTrue(issubclass(Truncated, ValueError))
        self.assertTrue(issubclass(FormatError, ValueError))
        self.assertFalse(issubclass(Truncated, FormatError))
        self.assertFalse(issubclass(FormatError, Truncated))


class BytesAndStrTest(unittest.TestCase):
    def test_bytes(self) -> None:
        blob = bytes(range(256)) * 2
        r = ByteReader(enc.bytes_(b"") + enc.bytes_(b"\x00\xff") + enc.bytes_(blob) + b"\x07")
        self.assertEqual(r.bytes_(), b"")
        self.assertEqual(r.bytes_(), b"\x00\xff")
        self.assertEqual(r.bytes_(), blob)  # two-byte length prefix
        self.assertEqual(r.u8(), 7)
        self.assertTrue(r.at_end())

    def test_str_multi_byte(self) -> None:
        texts = ["", "plain", "scenario-1 ünï", "€uro", "日本語", "😀 emoji", "a\x00b"]
        r = ByteReader(b"".join(enc.str_(t) for t in texts))
        self.assertEqual([r.str_() for _ in texts], texts)
        self.assertTrue(r.at_end())

    def test_str_length_counts_bytes_not_characters(self) -> None:
        r = ByteReader(bytes.fromhex("04f09f9880" "41"))  # 4 bytes, 1 character
        self.assertEqual(r.str_(), "😀")
        self.assertEqual(r.u8(), 0x41)

    def test_str_invalid_utf8(self) -> None:
        for data in (b"\x02\xff\xfe", b"\x02\xc3\x28", b"\x01\xc3", b"\x03\xed\xa0\x80"):
            with self.subTest(data=data):
                r = ByteReader(data)
                with self.assertRaises(FormatError):
                    r.str_()
                self.assertEqual(r.pos, 0)


if __name__ == "__main__":
    unittest.main()
