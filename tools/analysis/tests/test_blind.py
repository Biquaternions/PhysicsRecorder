"""Blind set: sanity over sampled hits and one hand-computed case per formula (ANSWERS.md)."""

import math
import unittest

from analysis import synth
from analysis.reference import HitInputs
from analysis.reference.blind import BLIND

GROUND_Y = -0.0784000015258789


def hit(**changes) -> HitInputs:
    """Attacker at the origin, yaw 0, victim 3 blocks along +Z, standing on the ground."""
    values = dict(
        attacker_x=0.0, attacker_y=64.0, attacker_z=0.0, attacker_yaw=0.0,
        attacker_sprinting=False, knockback_level=0,
        victim_x=0.0, victim_y=64.0, victim_z=3.0,
        victim_motion_x=0.0, victim_motion_y=GROUND_Y, victim_motion_z=0.0,
        victim_on_ground=True,
    )
    values.update(changes)
    return HitInputs(**values)


class SampledTests(unittest.TestCase):
    def test_all_formulas_over_samples(self):
        samples = synth.sample_hits(20000, seed=7)
        for name, module in BLIND.items():
            self.assertEqual(module.NAME, name)
            self.assertEqual(module.SOURCE, "blind set")
            for sample in samples:
                out = module.apply(sample.hit)
                again = module.apply(sample.hit)
                self.assertEqual(out, again)
                for value in out.velocity:
                    self.assertTrue(math.isfinite(value), name)
                for value in out.s12:
                    self.assertIsInstance(value, int)
                    self.assertTrue(-32768 <= value <= 32767, name)
                for value in out.victim_motion_after:
                    self.assertTrue(math.isfinite(value), name)
                self.assertTrue(math.isfinite(out.attacker_motion_multiplier))


class HandTests(unittest.TestCase):
    def check(self, name, h, expected):
        out = BLIND[name].apply(h)
        self.assertEqual(out.velocity, expected)
        self.assertEqual(out.s12, tuple(int(v * 8000.0) for v in expected))
        self.assertTrue(out.packet_sent)
        self.assertEqual(out.victim_motion_after, h.victim_motion)
        return out

    def test_01(self):
        out = self.check("blind_01", hit(knockback_level=1),
                         (0.0 / 1.6 + 0.0 + 0.0 * 1 * 0.6,
                          min(GROUND_Y / 3.0 + 0.36, 0.38) + 0.12,
                          0.0 / 1.6 + 1.0 * 0.35 + 1.0 * 1 * 0.6))
        self.assertEqual(out.attacker_motion_multiplier, 0.6)
        self.assertTrue(out.attacker_sprint_cleared and out.extra_applied)

    def test_02(self):
        # dist 3 -> s = 1 - 0.25*(3-2) = 0.75
        self.check("blind_02", hit(), (0.0, min(GROUND_Y / 2.0 + 0.4, 0.4), 0.0 / 2.0 + 1.0 * 0.4 * 0.75))

    def test_03(self):
        self.check("blind_03", hit(), (0.0, min(GROUND_Y / 2.0 + 0.38, 0.4), 1.0 * 0.42))
        air = hit(victim_on_ground=False, victim_motion_x=0.1, victim_motion_y=0.2, victim_motion_z=-0.1)
        out = self.check("blind_03", air, (0.1 / 2.0 + 0.0, 0.32, -0.1 / 2.0 + 1.0 * 0.30))
        self.assertEqual(out.attacker_motion_multiplier, 1.0)

    def test_04(self):
        out = self.check("blind_04", hit(attacker_sprinting=True, victim_motion_x=5.0),
                         (0.0 * 0.52 + 0.0, 0.36 + 0.08, 1.0 * 0.52 + 1.0 * 1 * 0.35))
        self.assertEqual(out.attacker_motion_multiplier, 0.8)
        self.assertTrue(out.attacker_sprint_cleared)

    def test_05(self):
        # yaw 90 (float32-exact), victim along +Z: yawdir = (-1, cos 90deg), u = (0, 1)
        h = hit(attacker_yaw=90.0)
        rad = math.radians(90.0)
        yx, yz = -math.sin(rad), math.cos(rad)
        dx = 0.35 * yx + 0.65 * 0.0
        dz = 0.35 * yz + 0.65 * 1.0
        n = math.sqrt(dx * dx + dz * dz)
        self.check("blind_05", h, (0.0 / 2.0 + dx / n * 0.4, min(GROUND_Y / 2.0 + 0.4, 0.4),
                                   0.0 / 2.0 + dz / n * 0.4))

    def test_06(self):
        k = min(max(1.0 - 0.6 * GROUND_Y, 0.6), 1.5)
        self.check("blind_06", hit(), (0.0, min(GROUND_Y / 2.0 + 0.4, 0.4), 0.0 / 2.5 + 1.0 * 0.4 * k))

    def test_07(self):
        # i = 3 (level 2 + sprint): h = (0, 0.4 + 1.5) = 1.9 -> capped to 0.9; y = 0.4 + 0.1 -> 0.42
        s = math.sqrt(0.0 * 0.0 + (1.0 * 0.4 + 1.0 * 3 * 0.5) ** 2)
        z = (1.0 * 0.4 + 1.0 * 3 * 0.5)
        f = 0.9 / s
        self.check("blind_07", hit(knockback_level=2, attacker_sprinting=True), (0.0 * f, 0.42, z * f))
        # residual toward the attacker: h = (0, -0.7/2 + 0.4) = 0.05 -> scaled up to 0.25
        low = hit(victim_on_ground=False, victim_motion_y=0.0, victim_motion_z=-0.7)
        z = -0.7 / 2.0 + 1.0 * 0.4
        f = 0.25 / math.sqrt(z * z)
        self.check("blind_07", low, (0.0, 0.4, z * f))

    def test_08(self):
        cz = 0.0 / 2.0 + 1.0 * 0.45
        so = 0.8 * math.tanh((math.sqrt(cz * cz) / 0.8) ** 1.3)
        raw = GROUND_Y / 2.0 + 0.4
        y = 0.5 * math.tanh(raw / 0.5) / (1.0 + 0.3 * so * so)
        self.check("blind_08", hit(), (0.0, y, cz / math.sqrt(cz * cz) * so))


if __name__ == "__main__":
    unittest.main()
