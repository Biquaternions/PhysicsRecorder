"""Regression toolkit, phase 9b part A (PLAN.md 16.1-16.4, 16.7): shadow.py, hits.py, models.py,
fit.py, fitcheck.py, prcfit.py.

The model and shadow tests need numpy only; the fitting tests need scipy and skip without it.
The full self-test with the degradation grid runs only with PRC_FIT_FULL=1.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import math
import os
import shutil
import tempfile
import unittest

import numpy as np

from analysis import hits, models, shadow, synth
from analysis.reference import REFERENCES
from analysis.reference.wire import lp_vec3_pack, s12_encode, via_backwards_s12

HAVE_SCIPY = importlib.util.find_spec("scipy") is not None
HAVE_PANDAS = importlib.util.find_spec("pandas") is not None
FULL = os.environ.get("PRC_FIT_FULL") == "1"

LEGACY_A = {"horizontal": 0.36, "vertical": 0.33, "verticalLimit": 0.37, "horizontalFriction": 2.5,
            "verticalFriction": 1.7, "extraHorizontal": 0.45, "extraVertical": 0.085, "sprintExtraPower": 1.2}
DETAILED_A = {"horizontal": 0.42, "groundHorizontal": 0.9, "groundVertical": 1.1, "sprintHorizontal": 1.3,
              "sprintVertical": 0.8}

_TMP = None
_CACHE = {}


def setUpModule():
    global _TMP
    _TMP = tempfile.mkdtemp(prefix="prcfit-test-")


def tearDownModule():
    shutil.rmtree(_TMP, ignore_errors=True)


def oracle(ref, params=None, n=400, seed=7):
    key = ("oracle", ref, repr(params), n, seed)
    if key not in _CACHE:
        p = dict(REFERENCES[ref].DEFAULTS)
        p.update(params or {})
        _CACHE[key] = (hits.from_oracle(synth.oracle_table(ref, p, n, seed=seed)), p)
    return _CACHE[key]


def inputs_of(table):
    c = table.column
    return models.Inputs(
        attacker_x=c("attacker_x"), attacker_z=c("attacker_z"), victim_x=c("victim_x"), victim_z=c("victim_z"),
        yaw=c("attacker_yaw").astype(np.float32), sprint=c("attacker_sprint", bool), level=c("knockback_level", int),
        r_x=c("r_legacy_x"), r_y=c("r_legacy_y"), r_z=c("r_legacy_z"), on_ground=c("victim_on_ground", bool),
        resistance=c("knockback_resistance"))


def targets(table):
    return np.stack([table.column("s12_" + a, int) for a in "xyz"], axis=1)


def level2(ref, params=None, seed=11, duration=1800):
    key = ("l2", ref, repr(params), seed, duration)
    if key not in _CACHE:
        from analysis import fitcheck
        d = os.path.join(_TMP, "l2_%d" % len(_CACHE))
        _CACHE[key] = fitcheck.level2_table(ref, params, seed, duration, out_dir=d)
    return _CACHE[key]


# ------------------------------------------------------------------------------- models

class ModelArithmetic(unittest.TestCase):
    """The vectorized vanilla-family model is bit-identical to the reference formulas."""

    def check(self, ref, params, flavour, quant):
        table, p = oracle(ref, params, n=600)
        got = models.predict_ints(inputs_of(table), models.params_from_reference(ref, p), flavour, quant)
        self.assertTrue((got == targets(table)).all(), "%s %s/%s: %d mismatches" % (
            ref, flavour, quant, int((got != targets(table)).any(axis=1).sum())))

    def test_spigot_exact(self):
        self.check("spigot_1_8_8", None, "legacy", "trunc")

    def test_selenium_legacy_default_and_custom(self):
        self.check("selenium_legacy", None, "modern", "lp_round")
        self.check("selenium_legacy", dict(LEGACY_A, enchantmentFriction=1.5), "modern", "lp_round")

    def test_selenium_detailed(self):
        self.check("selenium_detailed", DETAILED_A, "modern", "lp_round")

    def test_wrong_flavour_is_detectably_wrong(self):
        table, p = oracle("spigot_1_8_8", None, n=600)
        got = models.predict_ints(inputs_of(table), models.VANILLA, "modern", "trunc")
        rate = (got == targets(table)).all(axis=1).mean()
        self.assertLess(rate, 0.9)  # the 26.4 sine table and double arithmetic differ on many hits

    def test_quantize_matches_wire(self):
        rng = np.random.default_rng(3)
        v = rng.uniform(-4.5, 4.5, size=(3000, 3)) * rng.choice([1e-4, 1e-2, 1.0], size=(3000, 1))
        tr = models.quantize(v[:, 0], v[:, 1], v[:, 2], "trunc")
        lp = models.quantize(v[:, 0], v[:, 1], v[:, 2], "lp_round")
        for i in range(len(v)):
            self.assertEqual(tuple(tr[i]), s12_encode(*v[i]))
            self.assertEqual(tuple(lp[i]), via_backwards_s12(lp_vec3_pack(*v[i])))

    def test_server_yaw(self):
        from analysis import javamath as jm
        yaws = np.array([-725.3, -360.0, -180.0, -179.99, 0.0, 179.5, 180.0, 359.9, 900.25], dtype=np.float32)
        leg = models.server_yaw(yaws, "legacy")
        mod = models.server_yaw(yaws, "modern")
        for i, y in enumerate(yaws):
            self.assertEqual(leg[i], jm.legacy_server_yaw(float(y)))
            self.assertEqual(mod[i], jm.modern_server_yaw(float(y)))


# ------------------------------------------------------------------------------- shadow

def _movement_table(ys, grounds, yaw=0.0):
    n = len(ys)
    return {"seq": list(range(1, n + 1)), "x": [0.0] * n, "y": ys, "z": [0.0] * n, "yaw": [yaw] * n,
            "onGround": grounds, "has_pos": [True] * n, "processing_tick": list(range(n)),
            "groundSlipperiness": [0.6] * n, "collidedHorizontally": [False] * n, "jump_boost": [0] * n}


class Shadow(unittest.TestCase):
    def test_standing(self):
        s = shadow.replay_legacy(_movement_table([4.0] * 5, [True] * 5))
        self.assertEqual(tuple(s.legacy[-1]), (0.0, synth.GROUND_MOTION_Y, 0.0))

    def test_jump_matches_level1_physics(self):
        # client positions of a jump on flat ground: the server's motion after the k-th airborne
        # packet must equal synth.residual_motion("jump", k - 1) (level 1 is written separately)
        ys, grounds, y, vy = [4.0, 4.0], [True, True], 4.0, 0.42
        for _ in range(8):
            y += vy
            vy = (vy - 0.08) * 0.98
            ys.append(y)
            grounds.append(False)
        s = shadow.replay_legacy(_movement_table(ys, grounds))
        for k in range(1, 8):
            want, _ = synth.residual_motion("jump", k - 1)
            self.assertEqual(tuple(s.legacy[1 + k]), want, "packet %d after the jump" % k)

    def test_sprint_jump_impulse(self):
        mv = _movement_table([4.0, 4.0, 4.42, 4.75], [True, True, False, False], yaw=-45.0)
        ev = [shadow.Event("seq", 0, "sprint", True)]
        s = shadow.replay_legacy(mv, ev)
        want, _ = synth.residual_motion("sprint_jump", 0, yaw=-45.0)
        self.assertEqual(tuple(s.legacy[2]), want)

    def test_external_knockback_marks_uncertain(self):
        mv = _movement_table([4.0] * 30, [True] * 30)
        s = shadow.replay_legacy(mv, [shadow.Event("tick", 3.5, "set_motion", (0.4, 0.2, 0.0))])
        self.assertTrue(s.uncertain[4])
        self.assertFalse(s.uncertain[-1])  # zeroed by friction + threshold, reset on the ground

    def test_level2_truth(self):
        """The shadow model reproduces the simulated server's motion for every hit whose residual
        is not marked uncertain (non-restored knockback is known to one quantization step)."""
        from analysis import pair
        from analysis.synth_pair import PairSimConfig, simulate_pair
        d = os.path.join(_TMP, "shadow")
        r = simulate_pair(PairSimConfig(seed=4, duration_ticks=2400, jump_probability=0.1), d)
        doc = pair.pair_paths(r.paths["A"], r.paths["B"])
        streams = shadow.shadow_for_pair(doc)
        ok = n = 0
        for t in r.truth["hits"]:
            if not t["accepted"] or t["victim_last_move_seq"] is None:
                continue
            v = t["victim"]
            idx = doc["streams"][v]["movement"]["seq"].index(t["victim_last_move_seq"])
            if streams[v].uncertain[idx]:
                continue
            hi = t["hit_inputs"]
            n += 1
            ok += streams[v].at("legacy", idx) == (hi["victim_motion_x"], hi["victim_motion_y"], hi["victim_motion_z"])
        self.assertGreater(n, 50)
        self.assertEqual(ok, n)


# --------------------------------------------------------------------------------- hits

class HitTableShape(unittest.TestCase):
    def test_same_columns_for_oracle_and_pair(self):
        table, _ = oracle("spigot_1_8_8", None, n=50)
        for row in table.rows:
            self.assertTrue(set(hits.COLUMNS) <= set(row) | {"r_uncertain", "external_kb_age"}, set(hits.COLUMNS) - set(row))
        from analysis import pair
        from analysis.synth_pair import PairSimConfig, simulate_pair
        r = simulate_pair(PairSimConfig(seed=2, duration_ticks=600), os.path.join(_TMP, "shape"))
        pt = hits.from_pair(pair.pair_paths(r.paths["A"], r.paths["B"]))
        self.assertGreater(len(pt), 10)
        for row in pt.rows:
            self.assertTrue(set(hits.COLUMNS) <= set(row), set(hits.COLUMNS) - set(row))
        for c in pt.candidates:
            self.assertTrue(c and all(set(x["r"]) == set(shadow.HYPOTHESES) for x in c))
        # targets: raw shorts and blocks per tick, d = attacker - victim
        row = pt.rows[0]
        self.assertEqual(row["v_x"], row["s12_x"] / 8000.0)
        self.assertAlmostEqual(row["d_x"], row["attacker_x"] - row["victim_x"])

    def test_scenario_and_auto_from_file(self):
        from tests import prc_encoder as enc
        path = os.path.join(_TMP, "golden.prc")
        with open(path, "wb") as fh:
            fh.write(enc.build_file(enc.GOLDEN_HEADER, enc.GOLDEN_FRAMES))
        ann = hits._file_annotations(path)
        self.assertEqual(ann["scenarios"], [(3, "scenario-1 ünï")])
        self.assertIn(41, ann["auto_click_ticks"])
        self.assertEqual(hits._scenario_at(ann["scenarios"], 10), "scenario-1 ünï")

    @unittest.skipUnless(HAVE_PANDAS, "pandas not installed")
    def test_frame_and_csv(self):
        table, _ = oracle("spigot_1_8_8", None, n=20)
        df = table.to_frame()
        self.assertEqual(len(df), 20)
        out = os.path.join(_TMP, "hits.csv")
        table.write(out)
        self.assertTrue(os.path.getsize(out) > 0)


# ---------------------------------------------------------------------------------- fit

@unittest.skipUnless(HAVE_SCIPY, "scipy not installed")
class Tier1Level1(unittest.TestCase):
    def run_fit(self, ref, params, n=400, **kw):
        from analysis import fit, fitcheck
        table, p = oracle(ref, params, n=n, seed=11)
        opts = fit.FitOptions(hypotheses=("legacy", "zero"), bootstrap=0, cv_folds=0, truth=fitcheck.truth_params(ref, params), **kw)
        return fit.run(table, ("1",), opts)[0]

    def test_spigot_recovered(self):
        r = self.run_fit("spigot_1_8_8", None)
        self.assertEqual(r.exact_test, 1.0)
        self.assertEqual(r.structure["flavour"], "legacy")
        self.assertEqual(r.structure["quantization"], "trunc")
        self.assertEqual(r.structure["hypothesis"], "legacy")
        sm = r.details["truth"]["_summary"]
        self.assertTrue(sm["jointly_equivalent"])
        for k in ("horizontalFriction", "verticalFriction", "extraHorizontal", "extraVertical"):
            self.assertEqual(r.params[k], models.VANILLA[k])
        for k in ("horizontal", "vertical", "verticalLimit"):
            self.assertAlmostEqual(r.params[k], 0.4, delta=1e-8)  # 0.4 or 0.4F: indistinguishable
        self.assertEqual(sm["exact_set_coverage"], 1.0)

    def test_selenium_legacy_custom_sets(self):
        from analysis import fitcheck
        for params in (fitcheck.SELENIUM_LEGACY_A, fitcheck.SELENIUM_LEGACY_B):
            r = self.run_fit("selenium_legacy", params)
            self.assertEqual(r.exact_test, 1.0, params)
            self.assertEqual(r.structure["quantization"], "lp_round")
            self.assertTrue(r.details["truth"]["_summary"]["jointly_equivalent"], params)
            for k, (fitted, true) in r.details["truth"]["_combinations"].items():
                self.assertAlmostEqual(fitted, true, delta=1e-9, msg=k)

    def test_selenium_detailed_multipliers(self):
        r = self.run_fit("selenium_detailed", DETAILED_A)
        self.assertEqual(r.exact_test, 1.0)
        for k in ("groundHorizontal", "sprintHorizontal", "sprintVertical", "horizontal"):
            self.assertEqual(r.params[k], DETAILED_A[k], k)

    def test_selenium_modern_fails_honestly(self):
        r = self.run_fit("selenium_modern", None)
        self.assertFalse(r.ok)
        self.assertLess(r.exact_test, 0.5)

    def test_aliasing_reported(self):
        from analysis import fit
        table, _ = oracle("spigot_1_8_8", None, n=200, seed=3)
        r = fit.run(table, ("1",), fit.FitOptions(hypotheses=("legacy",), bootstrap=0, cv_folds=0))[0]
        # every hit has knockback level and sprint varying: kbDiv is aliased with eH and sprintPower
        self.assertIn("knockbackDivisor", r.structure["dropped"])

    def test_bootstrap_and_cv(self):
        from analysis import fit
        table, _ = oracle("spigot_1_8_8", None, n=200, seed=5)
        r = fit.run(table, ("1",), fit.FitOptions(hypotheses=("legacy",), bootstrap=8, cv_folds=3))[0]
        lo, hi = r.intervals["horizontal"]
        self.assertLess(lo, 0.40001)
        self.assertGreater(hi, 0.39999)
        self.assertEqual(r.details["cv"]["exact_mean"], 1.0)

    def test_tier_registry(self):
        from analysis import fit
        self.assertIn("1", fit.TIERS)
        self.assertIn("2", fit.TIERS)
        self.assertIn("3", fit.TIERS)
        table, _ = oracle("selenium_modern", None, n=120)
        res = fit.run(table, ("all",), fit.FitOptions(hypotheses=("legacy",), bootstrap=0, cv_folds=0))
        self.assertEqual([r.tier for r in res], ["1", "2", "3"])


@unittest.skipUnless(HAVE_SCIPY, "scipy not installed")
class CandidateTier(unittest.TestCase):
    def test_reference_as_candidate(self):
        from analysis import fit
        table, _ = oracle("selenium_legacy", {"horizontal": 0.36, "vertical": 0.33, "extraHorizontal": 0.45}, n=200, seed=2)
        r = fit.fit_candidate(table, fit.FitOptions(candidate="selenium_legacy", hypotheses=("legacy",)), {})
        self.assertTrue(r.ok)
        self.assertEqual(r.params["horizontal"], 0.36)
        self.assertEqual(r.params["extraHorizontal"], 0.45)
        # "is this server just Spigot?" is a one-line check: no
        r2 = fit.fit_candidate(table, fit.FitOptions(candidate="spigot_1_8_8", hypotheses=("legacy",)), {})
        self.assertFalse(r2.ok)

    def test_candidate_file(self):
        from analysis import fit
        path = os.path.join(_TMP, "cand.py")
        with open(path, "w") as fh:
            fh.write("from analysis.reference import spigot_1_8_8 as s\n"
                     "NAME = 'wrapped'\nDEFAULTS = {}\nWIRE = 'trunc'\nserver_yaw = s.server_yaw\n"
                     "def apply(hit, params):\n    return s.apply(hit, {})\n")
        table, _ = oracle("spigot_1_8_8", None, n=120)
        r = fit.fit_candidate(table, fit.FitOptions(candidate=path, hypotheses=("legacy",)), {})
        self.assertTrue(r.ok)
        self.assertEqual(r.exact_test, 1.0)


@unittest.skipUnless(HAVE_SCIPY, "scipy not installed")
class Tier1Level2(unittest.TestCase):
    """Synthetic paired recordings through the pairing, the shadow model and the latent."""

    def run_fit(self, ref, params):
        from analysis import fit, fitcheck
        table, _ = level2(ref, params)
        opts = fit.FitOptions(bootstrap=0, cv_folds=0, seed=11, truth=fitcheck.truth_params(ref, params))
        return fit.run(table, ("1",), opts)[0]

    def test_spigot(self):
        r = self.run_fit("spigot_1_8_8", None)
        self.assertGreaterEqual(r.exact_test, 0.99)
        self.assertEqual(r.structure["hypothesis"], "legacy")
        self.assertTrue(r.details["truth"]["_summary"]["jointly_equivalent"])

    def test_selenium_legacy_custom(self):
        r = self.run_fit("selenium_legacy", LEGACY_A)
        self.assertGreaterEqual(r.exact_test, 0.99)
        self.assertEqual(r.structure["quantization"], "lp_round")
        self.assertTrue(r.details["truth"]["_summary"]["jointly_equivalent"])

    def test_selenium_detailed_custom(self):
        r = self.run_fit("selenium_detailed", DETAILED_A)
        self.assertGreaterEqual(r.exact_test, 0.99)
        self.assertTrue(r.details["truth"]["_summary"]["jointly_equivalent"])

    def test_prcfit_cli(self):
        import prcfit
        _, doc = level2("spigot_1_8_8", None)
        path = os.path.join(_TMP, "pair.json")
        with open(path, "w") as fh:
            json.dump(doc, fh)
        rep = os.path.join(_TMP, "report")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = prcfit.main([path, "--bootstrap", "0", "--cv", "0", "--coverage", "--report", rep]
                               + (["--hits-out", os.path.join(_TMP, "h.csv")] if HAVE_PANDAS else []))
        self.assertEqual(code, 0, buf.getvalue())
        self.assertIn("RECOVERED", buf.getvalue())
        with open(os.path.join(rep, "result.json")) as fh:
            res = json.load(fh)
        self.assertEqual(res[0]["structure"]["quantization"], "trunc")


@unittest.skipUnless(HAVE_SCIPY, "scipy not installed")
class ByName(unittest.TestCase):
    def test_reference_by_dotted_name(self):
        """Any reference module can be run by name (how the blind set is scored)."""
        from analysis import fitcheck
        from analysis.synth_pair import resolve_reference
        self.assertIs(resolve_reference("analysis.reference.spigot_1_8_8"), REFERENCES["spigot_1_8_8"])
        with self.assertRaises(ValueError):
            resolve_reference("no_such_reference_module")
        c = fitcheck.run_case("x", "analysis.reference.spigot_1_8_8", None, 1, n=120, bootstrap=0, cv_folds=0)
        self.assertEqual(c.summary()["exact_test"], 1.0)


@unittest.skipUnless(HAVE_SCIPY and FULL, "full self-test: set PRC_FIT_FULL=1")
class FullSelftest(unittest.TestCase):
    def test_selftest(self):
        import prcfit
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = prcfit.selftest(quick=False, grid=True)
        print(buf.getvalue())
        self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main()
