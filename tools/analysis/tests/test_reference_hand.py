"""Hand-computed cases. The arithmetic is written out in plain doubles next to each case; the
literal results were also printed by a JVM evaluating the same Java expressions."""

import unittest

from analysis.reference import REFERENCES, DrawsExhausted, HitInputs
from analysis.reference import wire

SPIGOT = REFERENCES["spigot_1_8_8"]
LEGACY = REFERENCES["selenium_legacy"]
DETAILED = REFERENCES["selenium_detailed"]
MODERN = REFERENCES["selenium_modern"]

F04 = 0.4000000059604645        # (double) 0.4F
GROUND_Y = -0.0784000015258789  # (0 - 0.08) * 0.9800000190734863


def straight_on(**changes) -> HitInputs:
    """Attacker at the origin looking along +Z (yaw 0) at a victim standing 3 blocks away."""
    values = dict(
        attacker_x=0.0, attacker_y=64.0, attacker_z=0.0, attacker_yaw=0.0,
        attacker_sprinting=False, knockback_level=0,
        victim_x=0.0, victim_y=64.0, victim_z=3.0,
        victim_motion_x=0.0, victim_motion_y=GROUND_Y, victim_motion_z=0.0,
        victim_on_ground=True,
    )
    values.update(changes)
    return HitInputs(**values)


class SpigotBaseline(unittest.TestCase):
    def test_standing_victim_no_sprint(self):
        out = SPIGOT.apply(straight_on())
        # d0 = 0 - 0 = 0, d1 = 0 - 3 = -3, f1 = (float) sqrt(9) = 3
        # motX = 0 / 2 - 0 / 3 * 0.4F              = 0
        # motY = -0.0784000015258789 / 2 + 0.4F     = 0.36080000519752503  (below the 0.4F cap)
        # motZ = 0 / 2 - (-3 / 3 * 0.4F)            = 0.4000000059604645
        self.assertEqual(GROUND_Y / 2.0 + F04, 0.36080000519752503)
        self.assertEqual(out.velocity, (0.0, 0.36080000519752503, F04))
        # * 8000: (0, 2886.4000415802, 3200.000047683716), truncated
        self.assertEqual(out.s12, (0, 2886, 3200))
        self.assertTrue(out.packet_sent)
        self.assertTrue(out.base_applied)
        self.assertFalse(out.extra_applied)
        self.assertEqual(out.victim_motion_after, (0.0, GROUND_Y, 0.0))   # restored
        self.assertEqual(out.attacker_motion_multiplier, 1.0)
        self.assertFalse(out.attacker_sprint_cleared)
        self.assertIsNone(out.lp_vec3)

    def test_standing_victim_sprinting_attacker(self):
        out = SPIGOT.apply(straight_on(attacker_sprinting=True))
        # i = 1. yaw 0: sin = table[0] = 0, cos = table[16384] = 1
        # extra = (-0F * 1F * 0.5F, 0.1, 1F * 1F * 0.5F) = (-0.0, 0.1, 0.5)
        # motY = 0.36080000519752503 + 0.1 = 0.46080000519752506
        # motZ = 0.4000000059604645 + 0.5  = 0.9000000059604645
        self.assertEqual(0.36080000519752503 + 0.1, 0.46080000519752506)
        self.assertEqual(out.velocity, (0.0, 0.46080000519752506, 0.9000000059604645))
        # * 8000: (0, 3686.4000415802007, 7200.000047683716)
        self.assertEqual(out.s12, (0, 3686, 7200))
        self.assertTrue(out.extra_applied)
        self.assertEqual(out.attacker_motion_multiplier, 0.6)
        self.assertTrue(out.attacker_sprint_cleared)
        self.assertEqual(out.victim_motion_after, (0.0, GROUND_Y, 0.0))

    def test_sprint_hit_with_knockback_two(self):
        out = SPIGOT.apply(straight_on(attacker_sprinting=True, knockback_level=2))
        # i = 3: extra = (-0.0, 0.1, 1F * 3F * 0.5F = 1.5); the vertical extra does not scale with i
        # motZ = 0.4000000059604645 + 1.5 = 1.9000000059604645
        self.assertEqual(out.velocity, (0.0, 0.46080000519752506, 1.9000000059604645))
        # * 8000: (0, 3686.4000415802007, 15200.000047683716)
        self.assertEqual(out.s12, (0, 3686, 15200))

    def test_knockback_enchantment_without_sprint(self):
        out = SPIGOT.apply(straight_on(knockback_level=1))
        self.assertEqual(out.velocity, (0.0, 0.46080000519752506, 0.9000000059604645))
        self.assertTrue(out.attacker_sprint_cleared)   # setSprinting(false) whenever i > 0
        self.assertEqual(out.attacker_motion_multiplier, 0.6)

    def test_falling_victim_below_the_vertical_cap(self):
        out = SPIGOT.apply(straight_on(victim_motion_y=-1.5, victim_on_ground=False))
        # motY = -1.5 / 2 + 0.4F = -0.3499999940395355: far below the cap, the fall is only halved
        self.assertEqual(-1.5 / 2.0 + F04, -0.3499999940395355)
        self.assertEqual(out.velocity, (0.0, -0.3499999940395355, F04))
        # * 8000 = -2799.999952316284: truncation toward zero gives -2799, not -2800
        self.assertEqual(out.s12, (0, -2799, 3200))

    def test_rising_victim_hits_the_vertical_cap(self):
        out = SPIGOT.apply(straight_on(victim_motion_y=0.3, victim_on_ground=False))
        # motY = 0.3 / 2 + 0.4F = 0.5500000059604645 > 0.4000000059604645 -> capped
        self.assertEqual(out.velocity[1], 0.4000000059604645)
        self.assertEqual(out.s12[1], 3200)
        sprint = SPIGOT.apply(straight_on(victim_motion_y=0.3, victim_on_ground=False, attacker_sprinting=True))
        # the extra 0.1 is added after the cap: 0.5000000059604645 -> 4000.000047683716
        self.assertEqual(sprint.velocity[1], 0.5000000059604645)
        self.assertEqual(sprint.s12[1], 4000)

    def test_yaw_ninety_has_a_non_zero_cosine(self):
        # Attacker looking along -X (yaw 90) at a victim 3 blocks away in that direction.
        out = SPIGOT.apply(straight_on(attacker_yaw=90.0, victim_x=-3.0, victim_z=0.0, attacker_sprinting=True))
        # d0 = 3, d1 = 0: motX = -(3 / 3 * 0.4F) = -0.4000000059604645, then - 1F * 1F * 0.5F
        # cos is table[32768] = (float) Math.sin(Math.PI) = 1.2246469E-16F, so
        # motZ = 1.2246469E-16F * 1F * 0.5F = 6.123234262925839E-17, not 0
        self.assertEqual(out.velocity, (-0.9000000059604645, 0.46080000519752506, 6.123234262925839e-17))
        self.assertEqual(out.s12, (-7200, 3686, 0))

    def test_clamp_at_3_9(self):
        out = SPIGOT.apply(straight_on(victim_motion_x=10.0, victim_motion_y=-9.0, victim_motion_z=-12.0,
                                       victim_on_ground=False))
        # (10 / 2, -9 / 2 + 0.4F, -12 / 2 + 0.4F) = (5, -4.0999999940395355, -5.5999999940395355)
        self.assertEqual(out.velocity, (5.0, -4.0999999940395355, -5.5999999940395355))
        # each component is clamped to +-3.9 before * 8000
        self.assertEqual(out.s12, (31200, -31200, -31200))
        self.assertEqual(out.victim_motion_after, (10.0, -9.0, -12.0))


class SpigotResistance(unittest.TestCase):
    def test_draws_are_required_only_with_resistance(self):
        SPIGOT.apply(straight_on())
        with self.assertRaises(ValueError):
            SPIGOT.apply(straight_on(knockback_resistance=0.5))
        with self.assertRaises(ValueError):
            SPIGOT.apply(straight_on(knockback_resistance=0.5, velocity_changed_draw=0.7))

    def test_base_suppressed_packet_still_sent(self):
        # ac(): 0.7 >= 0.5 -> velocityChanged; a(): 0.2 >= 0.5 is false -> no base knockback
        out = SPIGOT.apply(straight_on(knockback_resistance=0.5, velocity_changed_draw=0.7, knockback_draw=0.2,
                                       attacker_sprinting=True))
        self.assertFalse(out.base_applied)
        self.assertTrue(out.packet_sent)
        # only the extra part, on the motion that was not halved: (0 - 0, -0.0784... + 0.1, 0 + 0.5)
        self.assertEqual(out.velocity, (0.0, GROUND_Y + 0.1, 0.5))
        self.assertEqual(out.s12, (0, 172, 4000))
        self.assertEqual(out.victim_motion_after, (0.0, GROUND_Y, 0.0))

    def test_no_packet_keeps_the_knockback_in_the_motion(self):
        # ac(): 0.2 >= 0.5 is false -> no packet from EntityHuman.attack and no restore;
        # a(): 0.7 >= 0.5 -> the base knockback is applied to the server-side motion
        out = SPIGOT.apply(straight_on(knockback_resistance=0.5, velocity_changed_draw=0.2, knockback_draw=0.7))
        self.assertTrue(out.base_applied)
        self.assertFalse(out.packet_sent)
        self.assertEqual(out.velocity, (0.0, 0.36080000519752503, F04))
        self.assertEqual(out.victim_motion_after, out.velocity)

    def test_full_resistance(self):
        out = SPIGOT.apply(straight_on(knockback_resistance=1.0, velocity_changed_draw=0.999, knockback_draw=0.999))
        self.assertFalse(out.base_applied)
        self.assertFalse(out.packet_sent)
        self.assertEqual(out.velocity, (0.0, GROUND_Y, 0.0))
        self.assertEqual(out.victim_motion_after, (0.0, GROUND_Y, 0.0))
        # no draw in [0, 1) is >= 1: the outcome is certain and needs no draw
        self.assertEqual(SPIGOT.apply(straight_on(knockback_resistance=1.0)), out)

    def test_draws_must_be_unit_interval_values(self):
        for draw in (1.0, -0.1, float("nan")):
            with self.assertRaises(ValueError):
                SPIGOT.apply(straight_on(knockback_resistance=0.5, velocity_changed_draw=draw, knockback_draw=0.5))
            with self.assertRaises(ValueError):
                LEGACY.apply(straight_on(knockback_resistance=0.5, knockback_draw=draw))


class DegenerateDirection(unittest.TestCase):
    def test_same_position_needs_draws(self):
        for module in (SPIGOT, LEGACY, DETAILED, MODERN):
            with self.assertRaises(DrawsExhausted):
                module.apply(straight_on(victim_z=0.0))
            with self.assertRaises(DrawsExhausted):
                # the first attempt (0.005, -0.005) is still shorter than 0.01
                module.apply(straight_on(victim_z=0.0, degenerate_draws=(0.75, 0.25, 0.25, 0.75)))

    def test_direction_from_draws(self):
        # d0 = (0.9 - 0.1) * 0.01 = 0.008, d1 = (0.2 - 0.95) * 0.01 = -0.0075:
        # 0.008^2 + 0.0075^2 = 1.2025E-4 >= 1.0E-4, so one attempt is enough
        out = SPIGOT.apply(straight_on(victim_z=0.0, degenerate_draws=(0.9, 0.1, 0.2, 0.95)))
        self.assertLess(out.velocity[0], 0.0)      # pushed away from +X
        self.assertGreater(out.velocity[2], 0.0)   # and away from -Z
        self.assertAlmostEqual(out.velocity[0] ** 2 + out.velocity[2] ** 2, F04 ** 2, places=7)


class SeleniumLegacyDefaults(unittest.TestCase):
    def test_standing_victim_no_sprint(self):
        out = LEGACY.apply(straight_on())
        # the base power is the double 0.4, not 0.4F:
        # y = -0.0784000015258789 / 2 + 0.4 = 0.3607999992370606, z = -(-3 / 3 * 0.4) = 0.4
        self.assertEqual(GROUND_Y / 2.0 + 0.4, 0.3607999992370606)
        self.assertEqual(out.velocity, (0.0, 0.3607999992370606, 0.4))
        self.assertEqual(out.s12, (0, 2886, 3200))     # the same integers as 1.8.8 here
        self.assertNotEqual(out.velocity, SPIGOT.apply(straight_on()).velocity)
        self.assertTrue(out.packet_sent)
        self.assertEqual(out.victim_motion_after, (0.0, GROUND_Y, 0.0))
        # LpVec3: scale 1, round((v * 0.5 + 0.5) * 32766) = (16383, 22294, 22936)
        self.assertEqual(out.lp_vec3, (1, 16383, 22294, 22936))
        self.assertEqual(wire.via_backwards_s12(out.lp_vec3), (0, 2886, 3200))

    def test_falling_victim_differs_from_spigot_by_one(self):
        hit = straight_on(victim_motion_y=-1.5, victim_on_ground=False)
        out = LEGACY.apply(hit)
        # y = -1.5 / 2 + 0.4 = -0.35 from the formula; the knockback events then compute
        # -1.5 + ((-1.5 + (-0.35 - -1.5)) - -1.5) = -0.3500000000000001
        self.assertEqual(-1.5 + ((-1.5 + (-0.35 - -1.5)) - -1.5), -0.3500000000000001)
        self.assertEqual(out.velocity, (0.0, -0.3500000000000001, 0.4))
        self.assertEqual(out.s12, (0, -2800, 3200))
        self.assertEqual(SPIGOT.apply(hit).s12, (0, -2799, 3200))

    def test_sprint_hit(self):
        out = LEGACY.apply(straight_on(attacker_sprinting=True))
        # power = 0 / 1F + 1F = 1; extra = (-(0F * 0.5), 0.1, 1F * 0.5)
        self.assertEqual(out.velocity, (0.0, 0.3607999992370606 + 0.1, 0.9))
        self.assertEqual(out.attacker_motion_multiplier, 0.6)
        self.assertTrue(out.attacker_sprint_cleared)

    def test_rules(self):
        hit = straight_on(attacker_sprinting=True)
        out = LEGACY.apply(hit, dict(LEGACY.DEFAULTS, resetsSprint=False, attackerSlowdown=0.8))
        self.assertEqual(out.attacker_motion_multiplier, 0.8)
        self.assertFalse(out.attacker_sprint_cleared)
        # no extra power: no slowdown and no sprint reset, whatever the rules say
        out = LEGACY.apply(straight_on())
        self.assertEqual(out.attacker_motion_multiplier, 1.0)
        self.assertFalse(out.attacker_sprint_cleared)
        # sprintExtraPower 0 and no enchantment: the sprint flag alone gives no extra knockback
        out = LEGACY.apply(hit, dict(LEGACY.DEFAULTS, sprintExtraPower=0.0))
        self.assertFalse(out.extra_applied)
        self.assertFalse(out.attacker_sprint_cleared)

    def test_resistance_is_one_draw_and_the_packet_is_always_sent(self):
        out = LEGACY.apply(straight_on(knockback_resistance=0.5, knockback_draw=0.2, attacker_sprinting=True))
        self.assertFalse(out.base_applied)
        self.assertTrue(out.packet_sent)
        self.assertEqual(out.velocity, (0.0, GROUND_Y + 0.1, 0.5))
        out = LEGACY.apply(straight_on(knockback_resistance=0.5, knockback_draw=0.7))
        self.assertTrue(out.base_applied)
        # resistance 1 (or more, clamped to 1): always suppressed, no draw needed, packet still sent
        for resistance in (1.0, 1.5):
            out = LEGACY.apply(straight_on(knockback_resistance=resistance))
            self.assertFalse(out.base_applied)
            self.assertTrue(out.packet_sent)
            self.assertEqual(out.velocity, (0.0, GROUND_Y, 0.0))

    def test_detailed_defaults_equal_legacy(self):
        for changes in ({}, {"attacker_sprinting": True}, {"knockback_level": 2, "victim_on_ground": False},
                        {"attacker_yaw": 37.5, "attacker_sprinting": True, "victim_x": 1.25}):
            hit = straight_on(**changes)
            self.assertEqual(DETAILED.apply(hit), LEGACY.apply(hit))


class SeleniumDetailed(unittest.TestCase):
    PARAMS = dict(DETAILED.DEFAULTS, groundHorizontal=1.25, groundVertical=0.5, sprintHorizontal=2.0, sprintVertical=3.0)

    def test_ground_multipliers(self):
        out = DETAILED.apply(straight_on(), self.PARAMS)
        # on the ground: horizontal 0.4 * 1.25 = 0.5, vertical 0.4 * 0.5 = 0.2
        self.assertEqual(out.velocity, (0.0, GROUND_Y / 2.0 + 0.2, 0.5))
        out = DETAILED.apply(straight_on(victim_on_ground=False), self.PARAMS)
        self.assertEqual(out.velocity, (0.0, 0.3607999992370606, 0.4))

    def test_sprint_multipliers(self):
        air = dict(victim_on_ground=False)
        out = DETAILED.apply(straight_on(attacker_sprinting=True, **air), self.PARAMS)
        # sprinting: extra horizontal 0.5 * 2 = 1.0, extra vertical 0.1 * 3 = 0.30000000000000004
        self.assertEqual(out.velocity, (0.0, 0.3607999992370606 + 0.1 * 3.0, 0.4 + 1.0))
        # Knockback I without sprint: the same power, no multipliers
        out = DETAILED.apply(straight_on(knockback_level=1, **air), self.PARAMS)
        self.assertEqual(out.velocity, (0.0, 0.3607999992370606 + 0.1, 0.9))


class SeleniumModern(unittest.TestCase):
    def test_standing_victim(self):
        out = MODERN.apply(straight_on())
        # min(0.4, -0.0784000015258789 / 2 + 0.4) = 0.3607999992370606
        self.assertEqual(out.velocity, (0.0, 0.3607999992370606, 0.4))

    def test_airborne_victim_keeps_its_vertical_motion(self):
        out = MODERN.apply(straight_on(victim_motion_y=-0.3, victim_on_ground=False))
        self.assertEqual(out.velocity, (0.0, -0.3, 0.4))

    def test_sprint_hit_runs_the_base_computation_twice(self):
        out = MODERN.apply(straight_on(attacker_sprinting=True))
        # power = 0 / 2F + 0.5F = 0.5; the extra step works on the knocked-back velocity:
        # z = 0.4 / 2 - (-1 * 0.5) = 0.7
        # y = min(0.4, 0.3607999992370606 / 2 + 0.5) = 0.4
        self.assertEqual(0.4 / 2.0 + 0.5, 0.7)
        self.assertEqual(out.velocity, (0.0, 0.4, 0.7))
        self.assertEqual(out.s12, (0, 3200, 5600))

    def test_resistance_scales_the_power(self):
        out = MODERN.apply(straight_on(knockback_resistance=0.25))   # no draw needed
        # horizontal 0.4 * 0.75 = 0.30000000000000004, vertical the same
        self.assertEqual(out.velocity, (0.0, GROUND_Y / 2.0 + 0.4 * 0.75, 0.4 * 0.75))
        self.assertTrue(out.base_applied)


class Wire(unittest.TestCase):
    def test_s12(self):
        self.assertEqual(wire.s12_encode(0.36080000519752503, -0.3499999940395355, 3.9), (2886, -2799, 31200))
        self.assertEqual(wire.s12_encode(4.0, -4.0, float("nan")), (31200, -31200, 0))
        self.assertEqual(wire.s12_encode(0.000124, -0.000124, 0.000125), (0, 0, 1))

    def test_lp_vec3(self):
        self.assertEqual(wire.lp_vec3_pack(0.0, 0.0, 0.0), (0, 0, 0, 0))
        self.assertEqual(wire.lp_vec3_pack(3.0e-5, 0.0, -3.0e-5), (0, 0, 0, 0))     # below 3.05E-5
        self.assertEqual(wire.lp_vec3_unpack((0, 0, 0, 0)), (0.0, 0.0, 0.0))
        packed = wire.lp_vec3_pack(0.0, 0.3607999992370606, 0.4)
        self.assertEqual(packed, (1, 16383, 22294, 22936))
        # unpack(22936) = 22936 * 2 / 32766 - 1 = 0.39998779222364655
        self.assertEqual(wire.lp_vec3_unpack(packed)[2], 0.39998779222364655)
        # a component above 1 raises the scale: ceil(1.9) = 2
        self.assertEqual(wire.lp_vec3_pack(0.0, 0.46, 1.9)[0], 2)

    def test_via_backwards_rounds(self):
        self.assertEqual(wire.via_backwards_legacy_velocity(0.39998779222364655), 3200)   # 3199.90 rounds up
        self.assertEqual(wire.via_backwards_legacy_velocity(-0.35), -2800)
        self.assertEqual(wire.via_backwards_legacy_velocity(10.0), 32767)                 # short range, no 3.9 clamp
        self.assertEqual(wire.via_backwards_legacy_velocity(-10.0), -32768)


if __name__ == "__main__":
    unittest.main()
