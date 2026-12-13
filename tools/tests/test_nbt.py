"""prc/nbt.py: the NBT reader, on bytes built by hand (tests/wire_encoder.py)."""

from __future__ import annotations

import struct
import unittest

from prc import nbt
from prc.primitives import FormatError, Truncated

from . import wire_encoder as w


class ReadTest(unittest.TestCase):
    def test_all_tag_types(self) -> None:
        data = w.nbt_compound([
            w.named(1, "byte", w.b(-5)),
            w.named(2, "short", w.short(-300)),
            w.named(3, "int", w.i32(70000)),
            w.named(4, "long", w.i64(-2**40)),
            w.named(5, "float", w.f32(1.5)),
            w.named(6, "double", w.f64(-2.25)),
            w.named(7, "bytes", w.i32(3) + bytes([1, 255, 128])),
            w.named(8, "string", w.nbt_utf("héllo")),
            w.named(9, "list", w.nbt_list_payload(3, [w.i32(1), w.i32(-2)])),
            w.named(10, "compound", w.named(1, "x", w.b(1)) + b"\x00"),
            w.named(11, "ints", w.i32(2) + w.i32(7) + w.i32(-7)),
        ])
        value, end = nbt.read_network_nbt(data + b"tail")
        self.assertEqual(end, len(data))
        self.assertEqual(value, {
            "byte": -5, "short": -300, "int": 70000, "long": -2**40, "float": 1.5, "double": -2.25,
            "bytes": [1, -1, -128], "string": "héllo", "list": [1, -2], "compound": {"x": 1},
            "ints": [7, -7]})
        self.assertEqual(list(value), ["byte", "short", "int", "long", "float", "double", "bytes",
                                       "string", "list", "compound", "ints"])

    def test_no_tag(self) -> None:
        self.assertEqual(nbt.read_network_nbt(b"\x00rest"), (None, 1))

    def test_empty_compound_and_empty_name(self) -> None:
        self.assertEqual(nbt.read_network_nbt(w.nbt_compound([])), ({}, 4))

    def test_root_name_is_read_and_dropped(self) -> None:
        data = w.nbt_compound([w.named(1, "a", w.b(1))], root_name="root")
        self.assertEqual(nbt.read_network_nbt(data)[0], {"a": 1})
        name, value, end = nbt.read_tag(data)
        self.assertEqual((name, value, end), ("root", {"a": 1}, len(data)))

    def test_enchantment_list_as_in_an_item(self) -> None:
        ench = w.nbt_list_payload(10, [
            w.named(2, "id", w.short(19)) + w.named(2, "lvl", w.short(2)) + b"\x00",
            w.named(2, "id", w.short(16)) + w.named(2, "lvl", w.short(5)) + b"\x00"])
        data = w.nbt_compound([w.named(9, "ench", ench)])
        self.assertEqual(nbt.read_network_nbt(data)[0],
                         {"ench": [{"id": 19, "lvl": 2}, {"id": 16, "lvl": 5}]})

    def test_nested_lists_and_empty_lists(self) -> None:
        inner = w.nbt_list_payload(1, [w.b(1), w.b(2)])
        data = w.nbt_compound([
            w.named(9, "outer", w.nbt_list_payload(9, [inner, w.nbt_list_payload(1, [])])),
            w.named(9, "none", w.ub(0) + w.i32(0)),
        ])
        self.assertEqual(nbt.read_network_nbt(data)[0], {"outer": [[1, 2], []], "none": []})

    def test_negative_list_length_is_an_error(self) -> None:
        # NBTTagList.load: Lists.newArrayListWithCapacity(j) throws for j < 0, whatever the type.
        for elem in (0, 1):
            with self.subTest(elem=elem), self.assertRaises(FormatError):
                nbt.read_network_nbt(w.nbt_compound([w.named(9, "l", w.ub(elem) + w.i32(-1))]))

    def test_empty_list_of_unknown_type_is_accepted(self) -> None:
        # NBTTagList.load calls createTag(type) only per element: with 0 elements any type passes.
        data = w.nbt_compound([w.named(9, "l", w.ub(12) + w.i32(0)), w.named(9, "m", w.ub(0xFF) + w.i32(0))])
        self.assertEqual(nbt.read_network_nbt(data)[0], {"l": [], "m": []})
        with self.assertRaises(FormatError):
            nbt.read_network_nbt(w.nbt_compound([w.named(9, "l", w.ub(12) + w.i32(1) + b"\x00")]))

    def test_modified_utf8(self) -> None:
        # NUL as C0 80, and U+1F600 as a surrogate pair of two three-byte sequences.
        raw = b"a\xc0\x80b" + "\ud83d".encode("utf-8", "surrogatepass") + "\ude00".encode("utf-8", "surrogatepass")
        data = w.nbt_compound([w.named(8, "s", w.ushort(len(raw)) + raw)])
        self.assertEqual(nbt.read_network_nbt(data)[0], {"s": "a\x00b\U0001F600"})

    def test_typed_mode(self) -> None:
        data = w.nbt_compound([w.named(2, "id", w.short(3)), w.named(9, "l", w.nbt_list_payload(1, [w.b(4)]))])
        value, _ = nbt.read_network_nbt(data, typed=True)
        self.assertEqual(value, (10, {"id": (2, 3), "l": (9, (1, [4]))}))

    def test_duplicate_key_last_wins(self) -> None:
        data = w.nbt_compound([w.named(1, "a", w.b(1)), w.named(1, "a", w.b(2))])
        self.assertEqual(nbt.read_network_nbt(data)[0], {"a": 2})


class LimitTest(unittest.TestCase):
    def deep(self, levels: int) -> bytes:
        """`levels` compounds inside the root."""
        return (w.ub(10) + w.nbt_utf("") + (w.ub(10) + w.nbt_utf("c")) * levels
                + b"\x00" * (levels + 1))

    def test_depth_limit(self) -> None:
        nbt.read_network_nbt(self.deep(500))  # inside the limit, and not a Python recursion error
        with self.assertRaises(FormatError):
            nbt.read_network_nbt(self.deep(600))

    def test_deep_lists_do_not_recurse(self) -> None:
        payload = w.ub(9) + w.i32(1)
        data = w.nbt_compound([w.named(9, "l", payload * 400 + w.ub(1) + w.i32(0))])
        value, _ = nbt.read_network_nbt(data)
        self.assertEqual(sorted(value), ["l"])
        with self.assertRaises(FormatError):
            nbt.read_network_nbt(w.nbt_compound([w.named(9, "l", payload * 700 + w.ub(1) + w.i32(0))]))

    def test_size_limit(self) -> None:
        data = w.nbt_compound([w.named(7, "big", w.i32(100) + bytes(100))])
        with self.assertRaises(Truncated):
            nbt.read_tag(data, max_bytes=50)
        nbt.read_tag(data, max_bytes=len(data))

    def test_huge_lengths_do_not_allocate(self) -> None:
        # The game charges the NBTReadLimiter for the length before it reads the elements, so a
        # huge length is over the size limit (an error), not a truncation.
        for tag, payload in ((7, w.i32(2**31 - 1)), (11, w.i32(2**31 - 1)), (9, w.ub(1) + w.i32(2**31 - 1))):
            with self.subTest(tag=tag), self.assertRaises(FormatError):
                nbt.read_network_nbt(w.nbt_compound([w.named(tag, "x", payload)]))
        with self.assertRaises(Truncated):  # without the size limit the data is simply missing
            nbt.read_tag(w.nbt_compound([w.named(7, "x", w.i32(2**31 - 1))]), size_limit=None)

    def test_read_limiter_accounting(self) -> None:
        # NBTReadLimiter(2097152) adds bits / 8 per charge. A root compound holding one byte array
        # "b" of n bytes costs (384 + 224 + 16 * 1 + 192 + 8 * n) / 8 = 102 + n.
        limit = 2097152
        ok = w.nbt_compound([w.named(7, "b", w.i32(limit - 102) + bytes(limit - 102))])
        self.assertEqual(len(nbt.read_network_nbt(ok)[0]["b"]), limit - 102)
        over = w.nbt_compound([w.named(7, "b", w.i32(limit - 101) + bytes(limit - 101))])
        with self.assertRaises(FormatError):
            nbt.read_tag(over, max_bytes=len(over))
        # Strings charge 288 + 16 per UTF-16 unit; keys 224 + 16 per unit; a repeated key 288.
        # Root (48) + key "s" (30) + string "ab" (36 + 4) = 118; a second "s": + 30 + 40 + 36 = 224.
        one = w.nbt_compound([w.named(8, "s", w.nbt_utf("ab"))])
        nbt.read_tag(one, size_limit=118)
        with self.assertRaises(FormatError):
            nbt.read_tag(one, size_limit=117)
        two = w.nbt_compound([w.named(8, "s", w.nbt_utf("ab")), w.named(8, "s", w.nbt_utf("ab"))])
        nbt.read_tag(two, size_limit=224)
        with self.assertRaises(FormatError):
            nbt.read_tag(two, size_limit=223)
        # A list of 2 ints: 296 + 64 + 2 * 96 bits = 69; with the root and key "l": 48 + 30 + 69 = 147.
        lst = w.nbt_compound([w.named(9, "l", w.nbt_list_payload(3, [w.i32(1), w.i32(2)]))])
        nbt.read_tag(lst, size_limit=147)
        with self.assertRaises(FormatError):
            nbt.read_tag(lst, size_limit=146)

    def test_negative_array_length(self) -> None:
        with self.assertRaises(FormatError):
            nbt.read_network_nbt(w.nbt_compound([w.named(7, "x", w.i32(-1))]))
        with self.assertRaises(FormatError):
            nbt.read_network_nbt(w.nbt_compound([w.named(11, "x", w.i32(-1))]))


class ErrorTest(unittest.TestCase):
    def test_truncation_at_every_length(self) -> None:
        data = w.nbt_compound([w.named(8, "name", w.nbt_utf("value")),
                               w.named(9, "l", w.nbt_list_payload(3, [w.i32(1)])),
                               w.named(6, "d", w.f64(1.0))])
        for n in range(len(data)):
            with self.subTest(length=n), self.assertRaises(Truncated):
                nbt.read_network_nbt(data[:n])
        nbt.read_network_nbt(data)

    def test_invalid_tags(self) -> None:
        with self.assertRaises(FormatError):
            nbt.read_network_nbt(w.ub(9) + w.nbt_utf(""))  # a network root must be a compound
        with self.assertRaises(FormatError):
            nbt.read_network_nbt(w.ub(10) + w.nbt_utf("") + w.ub(12) + w.nbt_utf("x"))  # type 12
        with self.assertRaises(FormatError):
            nbt.read_network_nbt(w.nbt_compound([w.named(9, "l", w.ub(0) + w.i32(2))]))  # end-tag list
        with self.assertRaises(FormatError):
            nbt.read_network_nbt(w.nbt_compound([w.named(9, "l", w.ub(13) + w.i32(1))]))

    def test_never_raises_anything_but_value_errors(self) -> None:
        import random
        rng = random.Random(7)
        good = w.nbt_compound([w.named(9, "l", w.nbt_list_payload(10, [b"\x00"])), w.named(8, "s", w.nbt_utf("x"))])
        for _ in range(2000):
            data = bytearray(good)
            for _ in range(rng.randint(1, 4)):
                data[rng.randrange(len(data))] = rng.randrange(256)
            try:
                nbt.read_network_nbt(bytes(data))
            except ValueError:
                pass
        struct.pack(">b", 1)  # keep the import used

    def test_modified_utf8_helper_never_raises(self) -> None:
        for raw in (b"\xff\xfe", b"\xed\xa0\x80", b"\xc0", b"\xed\xa0\x80\xed\xb0\x80", b""):
            self.assertIsInstance(nbt.decode_modified_utf8(raw), str)


if __name__ == "__main__":
    unittest.main()
