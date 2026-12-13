import math
import unittest

import numpy as np

from analysis import javamath as jm
from analysis import synth
from analysis.reference import REFERENCES
from analysis.synth import SamplerConfig


def only(regime: str, **changes) -> SamplerConfig:
    return SamplerConfig(regimes=(regime,), **changes)


class Determinism(unittest.TestCase):
    def test_same_seed_same_hits(self):
        self.assertEqual(synth.sample_hits(200, 42), synth.sample_hits(200, 42))
        self.assertNotEqual(synth.sample_hits(200, 42), synth.sample_hits(200, 43))

    def test_a_longer_run_extends_a_shorter_one(self):
        self.assertEqual(synth.sample_hits(300, 5)[:100], synth.sample_hits(100, 5))

    def test_known_first_hit(self):
        # Pins the stream: the sampler must not start drawing differently between versions.
        sample = synth.sample_hits(1, 2026)[0]
        hit = sample.hit
        self.assertEqual((sample.regime, sample.packets), ("fall", 18))
        self.assertEqual((hit.attacker_sprinting, hit.knockback_level, hit.victim_on_ground), (False, 1, False))
        self.assertAlmostEqual(hit.attacker_x, -380.8801150360369, places=9)
        self.assertAlmostEqual(hit.attacker_z, 11.822712773071032, places=9)
        self.assertAlmostEqual(hit.victim_x, -378.3067928555567, places=9)
        self.assertAlmostEqual(hit.victim_y, 101.66294169535908, places=9)
        self.assertAlmostEqual(hit.attacker_yaw, -47.999202728271484, places=4)
        self.assertAlmostEqual(hit.victim_motion_y, -1.1950697113837683, places=12)

    def test_geometry_does_not_depend_on_the_regime_settings(self):
        mixed = synth.sample_hits(100, 9)
        ground = synth.sample_hits(100, 9, only("ground"))
        for a, b in zip(mixed, ground):
            for name in ("attacker_x", "attacker_y", "attacker_z", "attacker_yaw", "attacker_sprinting",
                         "knockback_level", "victim_x", "victim_y", "victim_z"):
                self.assertEqual(getattr(a.hit, name), getattr(b.hit, name))

    def test_oracle_table_is_deterministic(self):
        a = synth.oracle_table("selenium_detailed", None, 150, 3)
        b = synth.oracle_table(REFERENCES["selenium_detailed"], dict(REFERENCES["selenium_detailed"].DEFAULTS), 150, 3)
        self.assertEqual(sorted(a), sorted(b))
        for name in a:
            self.assertTrue(np.array_equal(a[name], b[name], equal_nan=a[name].dtype.kind == "f"), name)


class Coverage(unittest.TestCase):
    def setUp(self):
        self.samples = synth.sample_hits(3000, 1)

    def test_distance_bearing_and_height(self):
        bearings = []
        for sample in self.samples:
            hit = sample.hit
            dx = hit.victim_x - hit.attacker_x
            dz = hit.victim_z - hit.attacker_z
            distance = math.hypot(dx, dz)
            self.assertGreaterEqual(distance, 1.5 - 1e-9)
            self.assertLessEqual(distance, 3.5 + 1e-9)
            self.assertLessEqual(abs(hit.victim_y - hit.attacker_y), 1.5)
            bearings.append(math.atan2(dz, dx))
        distances = [math.hypot(s.hit.victim_x - s.hit.attacker_x, s.hit.victim_z - s.hit.attacker_z) for s in self.samples]
        self.assertLess(min(distances), 1.6)
        self.assertGreater(max(distances), 3.4)
        for quadrant in range(4):   # any bearing
            low = -math.pi + quadrant * math.pi / 2
            self.assertGreater(sum(low <= b < low + math.pi / 2 for b in bearings), 500)
        offsets = [s.hit.victim_y - s.hit.attacker_y for s in self.samples]
        self.assertLess(min(offsets), -1.4)
        self.assertGreater(max(offsets), 1.4)

    def test_yaw_faces_the_victim_within_the_spread(self):
        errors = []
        for sample in self.samples:
            hit = sample.hit
            facing = math.degrees(math.atan2(-(hit.victim_x - hit.attacker_x), hit.victim_z - hit.attacker_z))
            error = (hit.attacker_yaw - facing + 180.0) % 360.0 - 180.0
            self.assertLessEqual(abs(error), 25.0 + 1e-3)
            errors.append(error)
            # a value the 1.8.8 server can hold: a float32 in (-360, 360)
            self.assertEqual(hit.attacker_yaw, float(np.float32(hit.attacker_yaw)))
            self.assertLess(abs(hit.attacker_yaw), 360.0)
        self.assertLess(min(errors), -20.0)
        self.assertGreater(max(errors), 20.0)

    def test_yaw_follows_the_server_rule(self):
        modern = synth.sample_hits(500, 1, server_yaw=REFERENCES["selenium_legacy"].server_yaw)
        self.assertTrue(all(-180.0 <= s.hit.attacker_yaw < 180.0 for s in modern))
        legacy = synth.sample_hits(500, 1)
        self.assertTrue(any(abs(s.hit.attacker_yaw) >= 180.0 for s in legacy))
        for a, b in zip(legacy, modern):
            self.assertEqual(float(jm.modern_server_yaw(a.hit.attacker_yaw)), b.hit.attacker_yaw)

    def test_sprint_levels_and_regimes(self):
        sprinting = sum(s.hit.attacker_sprinting for s in self.samples)
        self.assertGreater(sprinting, 1300)
        self.assertLess(sprinting, 1700)
        self.assertEqual({s.hit.knockback_level for s in self.samples}, {0, 1, 2})
        self.assertEqual({s.regime for s in self.samples}, set(synth.DEFAULT_REGIMES))
        for sample in self.samples:
            self.assertEqual(sample.hit.knockback_resistance, 0.0)
            self.assertIsNone(sample.hit.knockback_draw)
            self.assertEqual(sample.hit.degenerate_draws, ())

    def test_options(self):
        config = SamplerConfig(sprint_probability=1.0, knockback_levels=(2,), distance=(3.0, 3.0),
                               height_offset=(0.0, 0.0), yaw_spread=0.0, yaw_turns=0,
                               resistances=(0.0, 0.4), resistance_weights=(1.0, 1.0))
        hits = synth.sample_hits(400, 8, config)
        self.assertTrue(all(s.hit.attacker_sprinting and s.hit.knockback_level == 2 for s in hits))
        self.assertTrue(all(s.hit.victim_y == s.hit.attacker_y for s in hits))
        with_resistance = [s for s in hits if s.hit.knockback_resistance == 0.4]
        self.assertGreater(len(with_resistance), 120)
        self.assertLess(len(with_resistance), 280)
        for s in with_resistance:
            self.assertTrue(0.0 <= s.hit.velocity_changed_draw < 1.0)
            self.assertTrue(0.0 <= s.hit.knockback_draw < 1.0)
        with self.assertRaises(ValueError):
            SamplerConfig(regimes=("swimming",))
        with self.assertRaises(ValueError):
            SamplerConfig(regimes=())
        with self.assertRaises(ValueError):
            SamplerConfig(regime_weights=(1.0,))


class Regimes(unittest.TestCase):
    def motions(self, regime: str, n: int = 400, **changes):
        samples = synth.sample_hits(n, 77, only(regime, **changes))
        self.assertTrue(all(s.regime == regime for s in samples))
        return samples

    def test_ground(self):
        for sample in self.motions("ground"):
            self.assertEqual(sample.hit.victim_motion, (0.0, -0.0784000015258789, 0.0))
            self.assertTrue(sample.hit.victim_on_ground)
        self.assertEqual(synth.GROUND_MOTION_Y, -0.0784000015258789)

    def test_zero(self):
        for sample in self.motions("zero"):
            self.assertEqual(sample.hit.victim_motion, (0.0, 0.0, 0.0))
            self.assertTrue(sample.hit.victim_on_ground)

    def test_jump_follows_the_gravity_sequence(self):
        # v <- (v - 0.08) * 0.98F from 0.42F, with the 0.005 cutoff applied before each step
        sequence = [0.41999998688697815]
        for _ in range(11):
            v = sequence[-1]
            if abs(v) < 0.005:
                v = 0.0
            sequence.append((v - 0.08) * 0.9800000190734863)
        self.assertEqual(sequence[1], 0.33319999363422365)
        self.assertEqual(sequence[2], 0.24813599859094576)
        seen = set()
        for sample in self.motions("jump"):
            x, y, z = sample.hit.victim_motion
            self.assertEqual((x, z), (0.0, 0.0))
            self.assertEqual(y, sequence[sample.packets])
            self.assertFalse(sample.hit.victim_on_ground)
            seen.add(sample.packets)
        self.assertEqual(seen, set(range(12)))

    def test_sprint_jump_adds_the_horizontal_impulse(self):
        for sample in self.motions("sprint_jump"):
            x, y, z = sample.hit.victim_motion
            # 0.2 along the victim's yaw, times 0.91F per packet; a component that drops below
            # 0.005 is zeroed by the server, so the length can only fall short of that
            expected = 0.2 * 0.9100000262260437 ** sample.packets
            self.assertLessEqual(math.hypot(x, z), expected + 2e-5)
            self.assertGreaterEqual(math.hypot(x, z), expected - 0.005)
            self.assertFalse(sample.hit.victim_on_ground)
        # yaw -45 looks along (+X, +Z): both components stay above the cutoff
        for packets in (1, 5, 11):
            x, _, z = synth.residual_motion("sprint_jump", packets, yaw=-45.0)[0]
            self.assertGreater(x, 0.0)
            self.assertAlmostEqual(math.hypot(x, z), 0.2 * 0.9100000262260437 ** packets, delta=2e-5)
        vertical = {s.packets: s.hit.victim_motion_y for s in self.motions("jump")}
        for sample in self.motions("sprint_jump"):
            self.assertEqual(sample.hit.victim_motion_y, vertical[sample.packets])
        # yaw 0 faces +Z: the impulse is (-sin, cos) * 0.2F = (0, 0.2F)
        self.assertEqual(synth.residual_motion("sprint_jump", 0, yaw=0.0)[0],
                         (0.0, 0.41999998688697815, 0.20000000298023224))

    def test_fall(self):
        self.assertEqual(synth.residual_motion("fall", 1)[0], (0.0, -0.0784000015258789, 0.0))
        # second packet: (-0.0784000015258789 - 0.08) * 0.98F
        self.assertEqual(synth.residual_motion("fall", 2)[0][1], (-0.0784000015258789 - 0.08) * 0.9800000190734863)
        previous = {}
        for sample in self.motions("fall"):
            x, y, z = sample.hit.victim_motion
            self.assertEqual((x, z), (0.0, 0.0))
            self.assertLessEqual(y, -0.0784000015258789)
            self.assertGreater(y, -3.92)             # terminal velocity
            self.assertFalse(sample.hit.victim_on_ground)
            previous[sample.packets] = y
        packets = sorted(previous)
        self.assertEqual((packets[0], packets[-1]), (1, 30))
        self.assertTrue(all(previous[a] > previous[b] for a, b in zip(packets, packets[1:])))
        # deep falls are fast enough that the vertical cap of the baseline cannot apply
        self.assertLess(previous[30], -1.0)

    def test_residual_of_an_unrestored_knockback(self):
        for sample in self.motions("residual"):
            x, y, z = sample.hit.victim_motion
            self.assertGreaterEqual(sample.packets, 1)
            self.assertLessEqual(sample.packets, 10)
            expected = 0.4000000059604645 * 0.9100000262260437 ** sample.packets
            self.assertLessEqual(math.hypot(x, z), expected + 1e-9)
            self.assertGreaterEqual(math.hypot(x, z), expected - 0.005)   # per-axis 0.005 cutoff
            self.assertLess(y, 0.36080000519752503)
            self.assertFalse(sample.hit.victim_on_ground)
        for packets in (1, 4, 10):
            x, y, z = synth.residual_motion("residual", packets, knockback_bearing=math.pi / 4)[0]
            self.assertAlmostEqual(math.hypot(x, z), 0.4000000059604645 * 0.9100000262260437 ** packets, delta=1e-9)
        # the vertical part after one packet: (0.36080000519752503 - 0.08) * 0.98F
        self.assertEqual(synth.residual_motion("residual", 1)[0][1],
                         (0.36080000519752503 - 0.08) * 0.9800000190734863)
        motion, on_ground = synth.residual_motion("residual", 0, knockback_bearing=0.0)
        self.assertEqual(motion, (0.4000000059604645, 0.36080000519752503, 0.0))
        self.assertFalse(on_ground)

    def test_unknown_regime(self):
        with self.assertRaises(ValueError):
            synth.residual_motion("swimming", 1)


class OracleTable(unittest.TestCase):
    def test_columns_and_agreement_with_the_reference(self):
        for name, module in REFERENCES.items():
            table = synth.oracle_table(name, None, 120, 21)
            pairs = synth.oracle_pairs(name, None, 120, 21)
            lengths = {len(column) for column in table.values()}
            self.assertEqual(lengths, {120}, name)
            self.assertEqual(table["velocity_x"].dtype, np.float64)
            self.assertEqual(table["s12_x"].dtype, np.int64)
            self.assertEqual(table["attacker_sprinting"].dtype, np.bool_)
            self.assertEqual("lp_scale" in table, name != "spigot_1_8_8")
            for row, (sample, out) in enumerate(pairs):
                self.assertEqual(out, module.apply(sample.hit))
                self.assertEqual(
                    (table["velocity_x"][row], table["velocity_y"][row], table["velocity_z"][row]), out.velocity)
                self.assertEqual((table["s12_x"][row], table["s12_y"][row], table["s12_z"][row]), out.s12)
                self.assertEqual(table["attacker_yaw"][row], sample.hit.attacker_yaw)
                self.assertEqual(table["regime"][row], sample.regime)
                self.assertEqual(table["victim_motion_after_y"][row], out.victim_motion_after[1])

    def test_parameters_reach_the_reference(self):
        module = REFERENCES["selenium_legacy"]
        params = dict(module.DEFAULTS, horizontal=0.3, attackerSlowdown=0.9)
        config = SamplerConfig(regimes=("zero",), sprint_probability=1.0)
        table = synth.oracle_table(module, params, 50, 4, config)
        self.assertTrue(np.all(table["attacker_motion_multiplier"] == 0.9))
        default = synth.oracle_table(module, None, 50, 4, config)
        self.assertFalse(np.array_equal(table["velocity_x"], default["velocity_x"]))

    def test_a_controlled_scenario_recovers_the_vanilla_constants(self):
        # Standing victims, no extra knockback: velocity = -0.4F * unit(d) horizontally, 0.3608 up.
        config = SamplerConfig(regimes=("ground",), sprint_probability=0.0, knockback_levels=(0,))
        table = synth.oracle_table("spigot_1_8_8", None, 300, 6, config)
        dx = table["attacker_x"] - table["victim_x"]
        dz = table["attacker_z"] - table["victim_z"]
        length = np.hypot(dx, dz)
        design = np.concatenate([dx / length, dz / length])
        target = np.concatenate([table["velocity_x"], table["velocity_z"]])
        slope = float(design @ target / (design @ design))
        self.assertAlmostEqual(slope, -0.4000000059604645, places=7)
        self.assertTrue(np.all(table["s12_y"] == 2886))
        self.assertTrue(np.all(table["packet_sent"]))

    def test_unknown_reference(self):
        with self.assertRaises(ValueError):
            synth.oracle_table("craftbukkit_1_7", None, 1, 1)


if __name__ == "__main__":
    unittest.main()
