"""Tiers 2 and 3 of the regression (PLAN.md 16.5, 16.6): analysis/regimes.py, analysis/terms.py,
analysis/features.py, against synthetic formulas written here (not the reference modules).

Tiers 2 and 3 need numpy only, so these tests also run without scipy (tier 1 is not run here).
The reference self-test with every tier runs only with PRC_FIT_FULL=1.
"""

from __future__ import annotations

import importlib.util
import math
import os
import types
import unittest

import numpy as np

from analysis import features as F
from analysis import fit, hits, synth
from analysis.reference import REFERENCES
from analysis.reference.types import HitOutput
from analysis.reference.wire import s12_encode

HAVE_SCIPY = importlib.util.find_spec("scipy") is not None
FULL = os.environ.get("PRC_FIT_FULL") == "1"
_CACHE = {}


def module_of(fn, name):
    """A formula in the reference-module form, double arithmetic, Math.sin of the yaw."""
    m = types.ModuleType(name)
    m.NAME = name
    m.DEFAULTS = {}
    m.server_yaw = REFERENCES["spigot_1_8_8"].server_yaw

    def apply(hit, params=None):
        vx, vy, vz = fn(hit)
        return HitOutput(velocity=(vx, vy, vz), s12=s12_encode(vx, vy, vz), packet_sent=True,
                         victim_motion_after=hit.victim_motion, attacker_motion_multiplier=1.0,
                         attacker_sprint_cleared=False, base_applied=True, extra_applied=False)

    m.apply = apply
    return m


def geometry(hit):
    dx, dz = hit.attacker_x - hit.victim_x, hit.attacker_z - hit.victim_z
    dist = math.sqrt(dx * dx + dz * dz)
    a = hit.attacker_yaw * 0.017453292519943295
    return dx / dist, dz / dist, dist, -math.sin(a), math.cos(a)


def vanilla_vertical(hit):
    p = hit.knockback_level + (1 if hit.attacker_sprinting else 0)
    return min(hit.victim_motion_y / 2.0 + 0.4, 0.4) + (0.1 if p > 0 else 0.0)


def dist_regime(hit):
    hx, hz, dist, lx, lz = geometry(hit)
    h = 0.4 if dist <= 2.5 else 0.25
    p = hit.knockback_level + (1 if hit.attacker_sprinting else 0)
    return (hit.victim_motion_x / 2.0 - h * hx + 0.5 * p * lx, vanilla_vertical(hit),
            hit.victim_motion_z / 2.0 - h * hz + 0.5 * p * lz)


def yaw_vector(hit):
    hx, hz, dist, lx, lz = geometry(hit)
    return (hit.victim_motion_x / 2.0 - 0.2 * hx + 0.3 * lx, 0.35, hit.victim_motion_z / 2.0 - 0.2 * hz + 0.3 * lz)


def vertical_on_ground(hit):
    hx, hz, dist, lx, lz = geometry(hit)
    p = hit.knockback_level + (1 if hit.attacker_sprinting else 0)
    vy = min(hit.victim_motion_y / 2.0 + 0.4, 0.4) if hit.victim_on_ground else hit.victim_motion_y
    return (hit.victim_motion_x / 2.0 - 0.4 * hx + 0.5 * p * lx, vy, hit.victim_motion_z / 2.0 - 0.4 * hz + 0.5 * p * lz)


def distance_ramp(hit):
    hx, hz, dist, lx, lz = geometry(hit)
    h = 0.4 - 0.1 * max(dist - 2.0, 0.0)
    p = hit.knockback_level + (1 if hit.attacker_sprinting else 0)
    return (hit.victim_motion_x / 2.0 - h * hx + 0.5 * p * lx, vanilla_vertical(hit),
            hit.victim_motion_z / 2.0 - h * hz + 0.5 * p * lz)


def chained(hit):
    """Base knockback, then on sprint hits a second step on its result (halved, plus a look push)."""
    hx, hz, dist, lx, lz = geometry(hit)
    bx = hit.victim_motion_x / 2.0 - 0.4 * hx
    bz = hit.victim_motion_z / 2.0 - 0.4 * hz
    if hit.attacker_sprinting:
        bx, bz = bx / 2.0 + 0.6 * lx, bz / 2.0 + 0.6 * lz
    return bx, vanilla_vertical(hit), bz


def table_of(fn, n=400, seed=3, levels=(0, 1, 2)):
    key = (fn.__name__, n, seed, levels)
    if key not in _CACHE:
        cfg = synth.SamplerConfig(knockback_levels=levels)
        mod = module_of(fn, fn.__name__)
        _CACHE[key] = hits.from_oracle(synth.oracle_table(mod, {}, n, seed, cfg), name=fn.__name__)
    return _CACHE[key]


def run(table, tier):
    opts = fit.FitOptions(hypotheses=("legacy",), bootstrap=0, cv_folds=0, seed=3)
    return fit.TIERS[tier].fit(table, opts, {"results": []})


class Features(unittest.TestCase):
    def test_look_vector_flavours(self):
        table = table_of(yaw_vector, n=50)
        d = fit.Design(table, "legacy")
        idx = np.arange(d.n)
        ex = F.build(d, idx, d.prior_choice, "exact")
        lg = F.build(d, idx, d.prior_choice, "legacy")
        a = np.radians(table.column("attacker_yaw"))
        self.assertTrue(np.allclose(ex.vec["look"][0], -np.sin(a), atol=1e-12))
        self.assertTrue(np.allclose(lg.vec["look"][0], -np.sin(a), atol=2e-4))
        self.assertTrue(np.allclose(np.hypot(*ex.vec["dh"]), 1.0))

    def test_snap_values_and_fmt(self):
        self.assertIn(1.0 / 1.7, F.snap_values(0.58823, 1e-3)[:3])
        self.assertEqual(F.snap_values(0.39999, 1e-3)[0], 0.4)
        self.assertEqual(F.fmt_num(0.25), "0.25")
        self.assertEqual(F.fmt_num(1.0 / 1.7), "(1/1.7)")
        self.assertEqual(F.fmt_num(float(np.float32(0.4))), "0.4F")

    def test_capped_vertical_fit(self):
        table = table_of(dist_regime)
        d = fit.Design(table, "legacy")
        rows = F.build(d, np.arange(d.n), d.prior_choice, "exact")
        m = F.fit_group(rows, F.BASE_V_PRE, "V", "trunc", post_terms=F.BASE_V_POST, cap="auto", iters=12)
        F.snap_models([m], [rows], "trunc")
        self.assertEqual(m.cap, 0.4)
        self.assertEqual(F.exact_group(m, rows, "V", "trunc").mean(), 1.0)
        self.assertIn("min(", m.formula())


class SpawnCandidate(unittest.TestCase):
    def test_hit_before_first_move_is_reproduced(self):
        # pair.py adds the spawn position when the server had processed no movement packet of the
        # victim; its residual is the standing motion, and vanilla reproduces the hit with it
        from analysis import fitcheck, models
        table, _ = fitcheck.level2_table("spigot_1_8_8", None, 11, duration_ticks=600)
        d = fit.Design(table, "legacy")
        rows = [i for i, c in enumerate(table.candidates) if c[d.prior_choice[i]].get("kind") == "spawn"]
        self.assertTrue(rows)
        x = d.inputs(d.prior_choice, np.array(rows))
        pred = models.predict_ints(x, models.VANILLA, "legacy", "trunc")
        self.assertTrue((pred == d.target[rows]).all())


class Tier2(unittest.TestCase):
    def test_regime_switch_on_distance(self):
        r = run(table_of(dist_regime), "2")
        self.assertTrue(r.ok, fit.format_result(r))
        self.assertGreaterEqual(r.exact_test, 0.99)
        cases = r.structure["regimes"]["horizontal"]["cases"]
        self.assertEqual(len(cases), 2, fit.format_result(r))
        self.assertIn("distance |d|", cases[0]["when"])
        thr = float(cases[0]["when"].split("<=")[1])
        self.assertAlmostEqual(thr, 2.5, delta=0.2)
        self.assertEqual(r.structure["flavour"], "exact")
        # one vertical regime: the distance does not switch the vertical constants
        self.assertEqual(len(r.structure["regimes"]["vertical"]["cases"]), 1)
        self.assertIn("factored", r.details["text"])

    def test_yaw_rotated_fixed_vector(self):
        r = run(table_of(yaw_vector), "2")
        self.assertTrue(r.ok, fit.format_result(r))
        h = r.structure["regimes"]["horizontal"]["cases"]
        self.assertEqual(len(h), 1)
        self.assertIn("0.3*look", h[0]["formula"])
        self.assertIn("0.35", r.structure["regimes"]["vertical"]["cases"][0]["formula"])

    def test_vertical_only_on_ground(self):
        r = run(table_of(vertical_on_ground), "2")
        self.assertTrue(r.ok, fit.format_result(r))
        v = r.structure["regimes"]["vertical"]["cases"]
        self.assertGreaterEqual(len(v), 2)
        self.assertTrue(any("ground" in c["when"] or "airborne" in c["when"] for c in v), v)
        self.assertTrue(any(c["formula"].replace(" ", "") == "v_y=1*r.y" for c in v), v)
        self.assertEqual(len(r.structure["regimes"]["horizontal"]["cases"]), 1)

    def test_predict_and_report(self):
        table = table_of(yaw_vector)
        r = run(table, "2")
        pred = r.predict(table, None)
        self.assertEqual(pred.shape, (len(table), 3))
        self.assertGreaterEqual(float((pred == fit.Design(table, "legacy").target).all(axis=1).mean()), 0.99)
        self.assertIn("horizontal regimes", fit.format_result(r))


class Tier3(unittest.TestCase):
    def test_distance_ramp_term(self):
        r = run(table_of(distance_ramp), "3")
        self.assertTrue(r.ok, fit.format_result(r))
        self.assertIn("relu(dist-2)*d^", r.structure["horizontal"])
        self.assertIn("min(", r.structure["vertical"])

    def test_composition(self):
        r = run(table_of(chained), "3")
        self.assertTrue(r.ok, fit.format_result(r))
        self.assertIn("then if [sprinting]", r.structure["horizontal"], r.structure["horizontal"])
        self.assertIn("0.5*v_h_prev", r.structure["horizontal"])
        self.assertIn("symbolic", r.details["text"])


@unittest.skipUnless(HAVE_SCIPY, "scipy not installed")
class Escalation(unittest.TestCase):
    def test_run_stops_at_first_success(self):
        table = table_of(dist_regime, n=300)
        res = fit.run(table, ("1", "2", "3"), fit.FitOptions(hypotheses=("legacy",), bootstrap=0, cv_folds=0))
        self.assertEqual([r.tier for r in res], ["1", "2"])
        self.assertFalse(res[0].ok)
        self.assertTrue(res[1].ok)


@unittest.skipUnless(HAVE_SCIPY and FULL, "full self-test with every tier: set PRC_FIT_FULL=1")
class FullTiers(unittest.TestCase):
    def test_modern_with_tiers(self):
        from analysis import fitcheck
        for level in (1, 2):
            c = fitcheck.run_case("modern", "selenium_modern", None, level, tiers=("all",), bootstrap=0, cv_folds=0)
            self.assertIsNotNone(c.result, c.error)
            self.assertGreaterEqual(c.result.exact_test, 0.97, fitcheck.format_tiers([c]))


if __name__ == "__main__":
    unittest.main()
