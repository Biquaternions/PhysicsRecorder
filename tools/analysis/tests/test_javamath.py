"""javamath against values printed by real JVMs (Temurin 8 and 25); see tests/vectors.py for
the whole-table comparison."""

import math
import unittest

import numpy as np

from analysis import javamath as jm
from analysis.javamath import f32, widen


def bits(value) -> int:
    return jm.float_bits(value)


class Conversions(unittest.TestCase):
    def test_f32_rounds_to_float(self):
        self.assertEqual(widen(f32(0.4)), 0.4000000059604645)
        self.assertEqual(widen(f32(0.1)), 0.10000000149011612)
        self.assertEqual(widen(f32(0.98)), 0.9800000190734863)
        self.assertEqual(bits(f32(3.1415927)), 0x40490FDB)
        self.assertIsInstance(f32(1), np.float32)

    def test_widen_rejects_doubles(self):
        with self.assertRaises(TypeError):
            widen(0.4)
        with self.assertRaises(TypeError):
            jm.f2i(0.4)

    def test_double_to_int_cast(self):
        self.assertEqual(jm.d2i(2886.9999), 2886)
        self.assertEqual(jm.d2i(-2799.999952316284), -2799)   # toward zero, not floor
        self.assertEqual(jm.d2i(-0.999), 0)
        self.assertEqual(jm.d2i(1e300), 2147483647)
        self.assertEqual(jm.d2i(-1e300), -2147483648)
        self.assertEqual(jm.d2i(2147483647.5), 2147483647)
        self.assertEqual(jm.d2i(math.inf), 2147483647)
        self.assertEqual(jm.d2i(-math.inf), -2147483648)
        self.assertEqual(jm.d2i(math.nan), 0)

    def test_float_to_int_and_double_to_long_cast(self):
        self.assertEqual(jm.f2i(f32(-16384.9)), -16384)
        self.assertEqual(jm.f2i(f32(3e12)), 2147483647)
        self.assertEqual(jm.f2i(f32(math.nan)), 0)
        self.assertEqual(jm.d2l(-1.5), -1)
        self.assertEqual(jm.d2l(1e30), 9223372036854775807)
        self.assertEqual(jm.d2l(-1e30), -9223372036854775808)
        self.assertEqual(jm.d2l(math.nan), 0)

    def test_bit_round_trips(self):
        self.assertEqual(jm.double_bits(0.4000000059604645), 0x3FD99999A0000000)
        self.assertEqual(jm.double_from_bits(0x3FD999999999999A), 0.4)
        self.assertEqual(jm.double_bits(-0.0), 0x8000000000000000)
        self.assertEqual(bits(jm.float_from_bits(0x250D3132)), 0x250D3132)


class FloatArithmetic(unittest.TestCase):
    def test_float_product_differs_from_double_product(self):
        # yaw * 3.1415927F / 180.0F for yaw = 45: the float result is not the double result.
        yaw = f32(45.0)
        in_float = yaw * jm.LEGACY_PI_F / jm.LEGACY_180_F
        in_double = 45.0 * 3.1415927 / 180.0
        self.assertIsInstance(in_float, np.float32)
        self.assertEqual(bits(in_float), 0x3F490FDB)
        self.assertNotEqual(widen(in_float), in_double)
        self.assertEqual(widen(in_float), 0.7853981852531433)
        self.assertEqual(in_double, 0.785398175)

    def test_float_sum_is_rounded_to_float(self):
        total = f32(0.1) + f32(0.2)
        self.assertEqual(bits(total), 0x3E99999A)
        self.assertNotEqual(widen(total), 0.1 + 0.2)
        self.assertNotEqual(widen(total), widen(f32(0.1)) + widen(f32(0.2)))

    def test_the_two_degree_conversions_differ(self):
        # 1.8.8 multiplies and divides; 26.4 multiplies by one float constant.
        self.assertEqual(bits(jm.MODERN_DEG_TO_RAD), 0x3C8EFA35)
        yaw = f32(150.0)
        self.assertEqual(bits(jm.legacy_deg_to_rad(yaw)), 0x40278D37)
        self.assertEqual(bits(yaw * jm.MODERN_DEG_TO_RAD), 0x40278D36)
        yaw = f32(100.0)   # and often they agree
        self.assertEqual(bits(jm.legacy_deg_to_rad(yaw)), 0x3FDF66F3)
        self.assertEqual(bits(yaw * jm.MODERN_DEG_TO_RAD), 0x3FDF66F3)

    def test_float_remainder(self):
        self.assertEqual(jm.float_rem(f32(725.5), f32(360.0)), f32(5.5))
        self.assertEqual(jm.float_rem(f32(-725.5), f32(360.0)), f32(-5.5))   # sign of the dividend
        self.assertEqual(jm.float_rem(f32(360.0), f32(360.0)), f32(0.0))
        self.assertTrue(math.isnan(jm.float_rem(f32(1.0), f32(0.0))))


class JavaMath(unittest.TestCase):
    def test_round(self):
        self.assertEqual(jm.java_round(2.5), 3)
        self.assertEqual(jm.java_round(-2.5), -2)
        self.assertEqual(jm.java_round(-2.5000001), -3)
        self.assertEqual(jm.java_round(0.49999999999999994), 0)
        self.assertEqual(jm.java_round(math.nan), 0)
        self.assertEqual(jm.java_round(1e300), 9223372036854775807)

    def test_min_max_clamp(self):
        self.assertEqual(math.copysign(1.0, jm.java_min(0.0, -0.0)), -1.0)
        self.assertEqual(math.copysign(1.0, jm.java_max(-0.0, 0.0)), 1.0)
        self.assertTrue(math.isnan(jm.java_min(1.0, math.nan)))
        self.assertEqual(jm.java_clamp(1.5, 0.0, 1.0), 1.0)
        self.assertEqual(jm.java_clamp(-3.0, 0.0, 1.0), 0.0)
        self.assertTrue(math.isnan(jm.java_clamp(math.nan, 0.0, 1.0)))

    def test_division_by_zero(self):
        self.assertEqual(jm.ddiv(1.0, 0.0), math.inf)
        self.assertEqual(jm.ddiv(-1.0, 0.0), -math.inf)
        self.assertEqual(jm.ddiv(1.0, -0.0), -math.inf)
        self.assertTrue(math.isnan(jm.ddiv(0.0, 0.0)))
        self.assertEqual(jm.ddiv(1.0, 4.0), 0.25)


class LegacyMathHelper(unittest.TestCase):
    def test_table_entries(self):
        table = jm.legacy_sin_table()
        self.assertEqual(table.dtype, np.float32)
        self.assertEqual(len(table), 65536)
        self.assertEqual(bits(table[0]), 0x00000000)
        self.assertEqual(bits(table[1]), 0x38C90FDB)
        self.assertEqual(bits(table[8192]), 0x3F3504F3)       # sin(45 degrees)
        self.assertEqual(bits(table[16384]), 0x3F800000)      # 1.0
        self.assertEqual(bits(table[32768]), 0x250D3132)      # (float) Math.sin(Math.PI), not 0
        self.assertEqual(bits(table[49152]), 0xBF800000)      # -1.0
        self.assertEqual(bits(table[65535]), 0xB8C90FDB)

    def test_sin_cos_index(self):
        table = jm.legacy_sin_table()
        self.assertEqual(jm.legacy_sin(f32(0.0)), f32(0.0))
        self.assertEqual(jm.legacy_cos(f32(0.0)), f32(1.0))
        # The index is truncated toward zero before the mask, so a negative angle rounds up.
        angle = f32(-1.0)
        index = int(float(angle * f32(10430.378)))            # -10430
        self.assertEqual(index, -10430)
        self.assertEqual(jm.legacy_sin(angle), table[index & 65535])
        self.assertEqual(jm.legacy_sin(f32(1.0)), table[10430])
        self.assertEqual(jm.legacy_cos(f32(1.0)), table[10430 + 16384])
        # Yaw 90 degrees: the sine is exactly 1, the cosine is the non-zero entry 32768.
        quarter = jm.legacy_deg_to_rad(f32(90.0))
        self.assertEqual(jm.legacy_sin(quarter), f32(1.0))
        self.assertEqual(bits(jm.legacy_cos(quarter)), 0x250D3132)

    def test_huge_angle_saturates_the_cast(self):
        # (int) of a float beyond the int range is Integer.MAX_VALUE; & 65535 gives 65535.
        self.assertEqual(jm.legacy_sin(f32(1e30)), jm.legacy_sin_table()[65535])
        self.assertEqual(jm.legacy_sin(f32(math.nan)), f32(0.0))

    def test_sqrt_is_float(self):
        root = jm.legacy_sqrt(2.0)
        self.assertIsInstance(root, np.float32)
        self.assertEqual(bits(root), 0x3FB504F3)
        self.assertNotEqual(widen(root), math.sqrt(2.0))

    def test_server_yaw(self):
        self.assertEqual(jm.legacy_server_yaw(725.5), f32(5.5))
        self.assertEqual(jm.legacy_server_yaw(-190.0), f32(-190.0))   # not wrapped to [-180, 180)
        self.assertEqual(jm.legacy_server_yaw(359.0), f32(359.0))
        # CraftBukkit Entity.setYawPitch: NaN and infinities become 0
        for bad in (math.nan, math.inf, -math.inf):
            self.assertEqual(jm.float_bits(jm.legacy_server_yaw(bad)), 0)

    def test_jump_degree_conversion_is_one_float_product(self):
        # EntityLiving.bF: yaw * 0.017453292F. The constant has the same bits as 3.1415927F / 180.0F
        # and as (float) (Math.PI / 180.0) (JVM: 3c8efa35), but one product rounds once where
        # EntityHuman.attack rounds twice: yaw 10 gives 3E32B8C2 here and 3E32B8C3 there.
        self.assertEqual(bits(jm.LEGACY_JUMP_DEG_TO_RAD_F), 0x3C8EFA35)
        self.assertEqual(bits(jm.LEGACY_PI_F / jm.LEGACY_180_F), 0x3C8EFA35)
        self.assertEqual(bits(jm.MODERN_DEG_TO_RAD), 0x3C8EFA35)
        self.assertEqual(bits(f32(10.0) * jm.LEGACY_JUMP_DEG_TO_RAD_F), 0x3E32B8C2)
        self.assertEqual(bits(jm.legacy_deg_to_rad(f32(10.0))), 0x3E32B8C3)


class ModernMth(unittest.TestCase):
    def test_table_entries(self):
        table = jm.modern_sin_table()
        self.assertEqual(bits(table[0]), 0x00000000)
        self.assertEqual(bits(table[1]), 0x38C90FDB)
        self.assertEqual(bits(table[16384]), 0x3F800000)
        self.assertEqual(bits(table[32768]), 0x00000000)      # forced to 0, unlike 1.8.8
        self.assertEqual(bits(table[49152]), 0xBF800000)
        self.assertFalse(np.array_equal(table, jm.legacy_sin_table()))

    def test_sin_rounds_to_nearest_and_is_odd(self):
        table = jm.modern_sin_table()
        # 1.0 rad * 10430.378350470453 = 10430.378...: nearest index 10430; 1.00006 -> 10431
        self.assertEqual(jm.modern_sin(1.0), table[10430])
        self.assertEqual(jm.modern_sin(1.00006), table[10431])
        self.assertEqual(jm.modern_sin(-1.0), -table[10430])
        self.assertEqual(jm.modern_cos(-1.0), jm.modern_cos(1.0))
        self.assertEqual(jm.modern_cos(1.0), table[10430 + 16384])
        self.assertEqual(jm.modern_sin(0.0), f32(0.0))
        self.assertEqual(jm.modern_cos(0.0), f32(1.0))

    def test_differs_from_legacy_lookup(self):
        # 1.8.8 truncates the index, 26.4 rounds it: 0.50005 * 10430.378 = 5215.71 is entry
        # 5215 in 1.8.8 and entry 5216 in 26.4.
        angle = f32(0.50005)
        self.assertEqual(jm.legacy_sin(angle), jm.legacy_sin_table()[5215])
        self.assertEqual(jm.modern_sin(widen(angle)), jm.modern_sin_table()[5216])
        self.assertNotEqual(jm.legacy_sin(angle), jm.modern_sin(widen(angle)))

    def test_wrap_degrees_and_server_yaw(self):
        self.assertEqual(jm.wrap_degrees(f32(190.0)), f32(-170.0))
        self.assertEqual(jm.wrap_degrees(f32(-190.0)), f32(170.0))
        self.assertEqual(jm.wrap_degrees(f32(180.0)), f32(-180.0))
        self.assertEqual(jm.wrap_degrees(f32(-180.0)), f32(-180.0))
        self.assertEqual(jm.wrap_degrees(f32(725.5)), f32(5.5))
        self.assertEqual(jm.modern_server_yaw(359.0), f32(-1.0))
        self.assertEqual(jm.modern_server_yaw(-190.0), f32(170.0))


if __name__ == "__main__":
    unittest.main()
