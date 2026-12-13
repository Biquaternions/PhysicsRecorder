"""Pairing (analysis/clock.py, analysis/pair.py, prcpair.py) against synthetic paired recordings
(analysis/synth_pair.py, PLAN.md 16.1 level 2) with known ground truth."""

from __future__ import annotations

import contextlib
import glob
import io
import json
import os
import shutil
import tempfile
import unittest

import numpy as np

from analysis import clock, pair, recording
from analysis.synth import PairSimConfig, simulate_pair

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
DEV_RECORDINGS = os.path.join(REPO, "run", "physicsrecorder", "recordings")

_TMP = None
_CACHE = {}


def setUpModule():
    global _TMP
    _TMP = tempfile.mkdtemp(prefix="prcpair-test-")


def tearDownModule():
    shutil.rmtree(_TMP, ignore_errors=True)


def sim(**kw):
    """A simulation (cached per configuration) written into its own directory."""
    cfg = PairSimConfig(**kw)
    key = repr(cfg)
    if key not in _CACHE:
        d = os.path.join(_TMP, "sim%d" % len(_CACHE))
        _CACHE[key] = simulate_pair(cfg, d)
    return _CACHE[key]


def paired(r, **kw):
    k = ("pair", id(r), tuple(sorted(kw.items())))
    if k not in _CACHE:
        _CACHE[k] = pair.pair_paths(r.paths["A"], r.paths["B"], streams=False, **kw)
    return _CACHE[k]


def score(r, doc):
    """(tp, fp, fn) of matched hits against the truth, and the victim-candidate hit rate."""
    truth = {(h["attacker"], h["c02_seq"]): h for h in r.truth["hits"]}
    tp = fp = 0
    found = set()
    cand_ok = cand_n = 0
    for h in doc["hits"]:
        att = h.get("attacker") or {}
        if not att.get("file") or not h["label"].startswith("matched"):
            continue
        t = truth[(att["file"], att["c02_seq"])]
        if t["accepted"] and h["velocity"].get("seq") == t.get("s12_seq"):
            tp += 1
            found.add((att["file"], att["c02_seq"]))
            if t["victim_last_move_seq"] is not None:
                cand_n += 1
                if t["victim_last_move_seq"] in [c["seq"] for c in h["victim_position"]["candidates"]]:
                    cand_ok += 1
        else:
            fp += 1
    fn = sum(1 for key, t in truth.items() if t["accepted"] and key not in found)
    return tp, fp, fn, (cand_ok / cand_n if cand_n else 1.0)


class ClockAccuracy(unittest.TestCase):
    def check(self, jitter, rx_exact, tx_within_one, s32=False):
        r = sim(seed=21, jitter_ms=(jitter, jitter), s32_per_tick=s32)
        for k in "AB":
            rec = recording.load(r.paths[k])
            c = clock.estimate_clock(rec)
            truth_rx = r.truth["rx_send_tick"][k]
            err = np.array([c.rx_tick[p.seq] - truth_rx[p.seq] for p in rec.rx])
            self.assertGreaterEqual((err == 0).mean(), rx_exact, (k, jitter))
            self.assertTrue((np.abs(err) <= 1).all(), (k, jitter))
            truth_tx = r.truth["tx_processing_tick"][k]
            e2 = np.array([c.processing_tick(p.t_ns) - truth_tx[p.seq] for p in rec.tx
                           if truth_tx.get(p.seq) is not None])
            self.assertGreaterEqual((np.abs(e2) <= 1).mean(), tx_within_one, (k, jitter))
            self.assertEqual(c.anchors.get("S03"), 60)
            self.assertTrue(c.absolute)
            self.assertEqual(c.ping.source, "s38")
            self.assertTrue(c.ping.keepalive_rate_ok)
            if s32:
                self.assertGreater(c.anchors.get("S32", 0), 1000)

    def test_low_jitter(self):
        self.check(1.0, 0.999, 1.0)

    def test_medium_jitter(self):
        self.check(10.0, 0.99, 0.99)

    def test_high_jitter_with_s32(self):
        self.check(20.0, 0.9, 0.97, s32=True)

    def test_rtt_estimate_close(self):
        r = sim(seed=21, jitter_ms=(1.0, 1.0))
        for k in "AB":
            c = clock.estimate_clock(recording.load(r.paths[k]))
            self.assertLess(abs(c.ping.rtt_ms - r.truth["rtt_ms"][k]), 8.0)


class SessionCheck(unittest.TestCase):
    def test_same_session(self):
        r = sim(seed=22)
        doc = paired(r)
        s = doc["session"]
        self.assertTrue(s["same_session"], s)
        self.assertTrue(s["a_self_seen_in_b"] and s["b_self_seen_in_a"])
        self.assertGreater(s["wall_clock_overlap_s"], 30)

    def test_other_server_and_time(self):
        r1 = sim(seed=22)
        r2 = sim(seed=23, server_address="10.0.0.9:25566", wall_clock_ms=1_900_000_000_000)
        doc = pair.pair_paths(r1.paths["A"], r2.paths["B"], streams=False)
        self.assertFalse(doc["session"]["same_session"])
        self.assertIn("different server addresses", doc["session"]["reasons"])
        self.assertIn("wall-clock ranges do not overlap", doc["session"]["reasons"])
        self.assertEqual(doc["hits"], [])
        self.assertIn("error", doc["summary"])
        forced = pair.pair_paths(r1.paths["A"], r2.paths["B"], streams=False, force=True)
        self.assertNotIn("error", forced["summary"])

    def test_same_player_twice(self):
        r = sim(seed=22)
        doc = pair.pair_paths(r.paths["A"], r.paths["A"], streams=False)
        self.assertFalse(doc["session"]["same_session"])
        self.assertFalse(doc["session"]["distinct_players"])

    def test_shared_events_agree(self):
        doc = paired(sim(seed=22))
        sh = doc["alignment"]["shared_events"]
        self.assertGreater(sh["count"], 50)
        self.assertGreater(sh["same_tick_fraction"], 0.99)
        self.assertLess(abs(sh["median_offset_ticks"]), 0.1)


class HitMatching(unittest.TestCase):
    def check(self, jitter, precision, recall, cand, seed=31, **kw):
        r = sim(seed=seed, jitter_ms=(jitter, jitter), **kw)
        doc = paired(r)
        tp, fp, fn, cand_rate = score(r, doc)
        self.assertGreater(tp, 40)
        self.assertGreaterEqual(tp / (tp + fp), precision, (tp, fp, fn))
        self.assertGreaterEqual(tp / (tp + fn), recall, (tp, fp, fn))
        self.assertGreaterEqual(cand_rate, cand)
        return r, doc

    def test_low_jitter(self):
        self.check(2.0, 1.0, 1.0, 1.0)

    def test_medium_jitter(self):
        self.check(10.0, 0.98, 0.98, 0.98)

    def test_high_jitter(self):
        self.check(30.0, 0.95, 0.95, 0.95)

    def test_knockback_and_wtap(self):
        r, doc = self.check(5.0, 1.0, 1.0, 1.0, seed=32, sprint=("wtap", "hold"), knockback_level=(1, 0))
        truth = {(h["attacker"], h["c02_seq"]): h for h in r.truth["hits"]}
        for h in doc["hits"]:
            if h["label"] == "matched":
                t = truth[(h["attacker"]["file"], h["attacker"]["c02_seq"])]
                hi = t["hit_inputs"]
                self.assertEqual(h["attacker"]["sprint"]["server"], t["server_sprint"])
                self.assertEqual(h["attacker"]["knockback_level"], hi["knockback_level"])
                p = h["attacker"]["position"]
                self.assertEqual((p["x"], p["y"], p["z"]), (hi["attacker_x"], hi["attacker_y"], hi["attacker_z"]))
                self.assertEqual(h["velocity"]["raw"], t["s12"])

    def test_no_damage_labels(self):
        r = sim(seed=31, jitter_ms=(2.0, 2.0))
        doc = paired(r)
        truth = {(h["attacker"], h["c02_seq"]): h for h in r.truth["hits"]}
        rejected = [t for t in truth.values() if t["accepted"] is False]
        self.assertGreater(len(rejected), 10)
        labels = {}
        for h in doc["hits"]:
            att = h.get("attacker") or {}
            if att.get("file"):
                labels[(att["file"], att["c02_seq"])] = h
        invulnerable_hint = 0
        melee_rejected = 0
        for t in rejected:
            h = labels[(t["attacker"], t["c02_seq"])]
            self.assertEqual(h["label"], "no_damage")
            # A projectile / explosion hit also starts the invulnerability window, so only hits
            # rejected without such an event shortly before must follow a melee hit closely.
            if any(0 <= t["server_tick"] - e["server_tick"] <= 10 for e in r.truth["other_velocity"]):
                continue
            melee_rejected += 1
            invulnerable_hint += h["reason_hint"] == "invulnerable"
            self.assertLessEqual(h["ticks_since_previous_hit"], 12)
        self.assertGreater(invulnerable_hint / melee_rejected, 0.9)

    def test_unmatched_velocity_causes(self):
        r = sim(seed=31, jitter_ms=(2.0, 2.0))
        doc = paired(r)
        got = {h["velocity"]["seq"]: h["cause"] for h in doc["hits"] if h["label"] == "unmatched_velocity"}
        for ev in r.truth["other_velocity"]:
            self.assertIn(ev["s12_seq"], got)
            want = {"snowball": "snowball", "fishing_rod": "fishing_rod", "explosion": "explosion"}[ev["cause"]]
            self.assertEqual(got[ev["s12_seq"]], want)

    def test_selenium_needs_sync_follow_up(self):
        r = sim(seed=33, reference="selenium_legacy", jitter_ms=(3.0, 3.0), jump_probability=0.1)
        doc = paired(r)
        tp, fp, fn, _ = score(r, doc)
        self.assertEqual((fp, fn), (0, 0))
        truth = {(h["attacker"], h["c02_seq"]): h for h in r.truth["hits"]}
        want = got = 0
        for h in doc["hits"]:
            if h["label"] != "matched":
                continue
            t = truth[(h["attacker"]["file"], h["attacker"]["c02_seq"])]
            w = {(role, seq) for f in t.get("follow_ups", []) for role, seq in f["seqs"].items()}
            g = {(f["observer"], f["seq"]) for f in h["velocity"]["follow_ups"]}
            self.assertEqual(g, w)
            want += len(w)
            got += len(g)
        self.assertGreater(want, 20)
        # no follow-up is left over as an unmatched velocity
        self.assertFalse([h for h in doc["hits"] if h["label"] == "unmatched_velocity" and h["cause"] == "unknown"])

    def test_needs_sync_from_module_output(self):
        # A module given by name (outside REFERENCES) gets the follow-ups when its output carries
        # an LpVec3 (a 26.4-based server), whatever its name; without one, none.
        import sys
        import types
        from analysis.reference import REFERENCES
        for alias, ref, want in (("prctest_wrapped_a", "selenium_legacy", True), ("prctest_wrapped_b", "spigot_1_8_8", False)):
            m = types.ModuleType(alias)
            src = REFERENCES[ref]
            for k in ("NAME", "DEFAULTS", "apply", "server_yaw"):
                setattr(m, k, getattr(src, k))
            sys.modules[alias] = m
            r = sim(seed=33, reference=alias, jitter_ms=(3.0, 3.0), jump_probability=0.1)
            n = sum(len(t.get("follow_ups", [])) for t in r.truth["hits"])
            self.assertEqual(n > 20, want, (alias, n))
            doc = paired(r)
            tp, fp, fn, _ = score(r, doc)
            self.assertEqual((fp, fn), (0, 0), alias)
            self.assertFalse([h for h in doc["hits"] if h["label"] == "unmatched_velocity" and h["cause"] == "unknown"])

    def test_hit_before_first_processed_move(self):
        # The first hit of a session can land before the server processed any movement packet of
        # the victim: the spawn position is then a candidate (the moves before it have prob 0).
        found = 0
        for seed in (11, 5):
            r = sim(seed=seed, jitter_ms=(3.0, 3.0))
            doc = paired(r)
            for h in doc["hits"]:
                vp = h.get("victim_position") or {}
                if h["label"] != "matched" or vp.get("k") is not None:
                    continue
                kinds = [c.get("kind", "move") for c in vp["candidates"]]
                self.assertIn("spawn", kinds)
                sp = vp["candidates"][kinds.index("spawn")]
                self.assertGreater(sp["prob"], 0.5)
                self.assertIsNone(sp["move_index"])
                found += 1
        self.assertGreater(found, 0)

    def test_selenium_detailed_and_modern_run(self):
        for ref in ("selenium_detailed", "selenium_modern"):
            r = sim(seed=34, reference=ref, jitter_ms=(3.0, 3.0))
            tp, fp, fn, cand = score(r, paired(r))
            self.assertEqual((fp, fn), (0, 0), ref)

    def test_extra_server_delay(self):
        # Attacks handled only every other tick (as seen on the dev server): lags of 0 and 1.
        r = sim(seed=35, jitter_ms=(3.0, 3.0), attack_tick_modulo=2)
        tp, fp, fn, _ = score(r, paired(r))
        self.assertEqual(fp, 0)
        self.assertGreaterEqual(tp / (tp + fn), 0.9)


class SingleFile(unittest.TestCase):
    def test_victim_and_attacker_only(self):
        r = sim(seed=36, jitter_ms=(5.0, 5.0))
        for k in "AB":
            doc = pair.pair_paths(r.paths[k], None, streams=False)
            self.assertEqual(doc["mode"], "single")
            melee = {h["s12_seq"] for h in r.truth["hits"] if h["victim"] == k and h["accepted"]}
            got = {h["velocity"]["seq"] for h in doc["hits"]
                   if h.get("single_file") == "victim" and h["label"] == "matched"}
            self.assertEqual(got, melee)
            for h in doc["hits"]:
                if h.get("single_file") == "victim":
                    self.assertEqual(h["attacker"]["source"], "victim_tracked")
                    self.assertEqual(h["attacker"]["position"]["precision_blocks"], 1 / 32)
            accepted = {h["c02_seq"]: h["accepted"] for h in r.truth["hits"] if h["attacker"] == k}
            tp = fp = fn = 0
            for h in doc["hits"]:
                if h.get("single_file") != "attacker":
                    continue
                a = accepted[h["attacker"]["c02_seq"]]
                if h["label"] == "registered":
                    tp += a
                    fp += not a
                    self.assertTrue(h["velocity"]["available"])
                else:
                    fn += a
            self.assertGreaterEqual(tp / max(1, tp + fp), 0.97)
            self.assertGreaterEqual(tp / max(1, tp + fn), 0.97)


class Synthetic(unittest.TestCase):
    def test_deterministic(self):
        d1 = os.path.join(_TMP, "det1")
        d2 = os.path.join(_TMP, "det2")
        a = simulate_pair(PairSimConfig(seed=5, duration_ticks=300), d1)
        b = simulate_pair(PairSimConfig(seed=5, duration_ticks=300), d2)
        for k in "AB":
            with open(a.paths[k], "rb") as f1, open(b.paths[k], "rb") as f2:
                self.assertEqual(f1.read(), f2.read())

    def test_files_decode_cleanly(self):
        from prc import PrcFile, decode_payload, protocol47
        r = sim(seed=22)
        for k in "AB":
            with PrcFile.open(r.paths[k]) as f:
                for fr in f.frames():
                    d = decode_payload(fr.type_id, fr.payload)
                    if d is None:
                        continue
                    self.assertNotIn("_error", d, (k, fr.seq, fr.type_id))
                    if fr.type_id in (0x50, 0x51):
                        p = protocol47.decode_packet("S" if fr.type_id == 0x50 else "C", d["data"])
                        self.assertNotIn("_error", p, (k, fr.seq, d["packet"]))
                self.assertTrue(f.clean_end)

    def test_applied_velocity_is_s12(self):
        doc = paired(sim(seed=22))
        n = 0
        for h in doc["hits"]:
            v = h.get("velocity") or {}
            if h["label"] == "matched" and v.get("applied") and v["applied"]["next_pre_motion"]:
                self.assertEqual(v["applied"]["next_pre_motion"], v["blocks_per_tick"])
                n += 1
        self.assertGreater(n, 20)


class Cli(unittest.TestCase):
    def test_prcpair_out_and_report(self):
        import prcpair
        r = sim(seed=22)
        out = os.path.join(_TMP, "pair.json")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = prcpair.main([r.paths["A"], r.paths["B"], "--out", out, "--report"])
        self.assertEqual(rc, 0)
        text = buf.getvalue()
        self.assertIn("same session", text)
        self.assertIn("shared events", text)
        self.assertIn("matched", text)
        self.assertIn("no_damage", text)
        with open(out) as fh:
            doc = json.load(fh)
        self.assertEqual((doc["format"], doc["version"]), ("prc-pair", 1))
        self.assertIn("streams", doc)
        mv = doc["streams"]["A"]["movement"]
        self.assertEqual(len({len(v) for v in mv.values()}), 1)
        for h in doc["hits"]:
            vp = h.get("victim_position")
            if vp and vp["k"] is not None:
                self.assertEqual(mv["seq"][vp["k"]] if h["velocity"]["file"] == "A"
                                 else doc["streams"]["B"]["movement"]["seq"][vp["k"]],
                                 [c["seq"] for c in vp["candidates"] if c["offset"] == 0][0])

    def test_prcpair_stdout_single(self):
        import prcpair
        r = sim(seed=22)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = prcpair.main([r.paths["B"], "--no-streams"])
        self.assertEqual(rc, 0)
        doc = json.loads(buf.getvalue())
        self.assertEqual(doc["mode"], "single")
        self.assertNotIn("streams", doc)

    def test_prcpair_bad_file(self):
        import prcpair
        bad = os.path.join(_TMP, "bad.prc")
        with open(bad, "wb") as fh:
            fh.write(b"nope")
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(prcpair.main([bad]), 2)


@unittest.skipUnless(glob.glob(os.path.join(DEV_RECORDINGS, "*.prc")), "no dev recordings")
class DevRecordings(unittest.TestCase):
    """Single-file mode on the real dev recordings (no paired real capture exists yet)."""

    def test_single_file_runs(self):
        n_hits = 0
        for path in sorted(glob.glob(os.path.join(DEV_RECORDINGS, "*.prc"))):
            try:
                doc = pair.pair_paths(path, None, streams=False)
            except Exception as e:  # a file the reader itself rejects is not a pairing failure
                from prc.primitives import FormatError
                if isinstance(e, FormatError):
                    continue
                raise
            json.dumps(doc, allow_nan=False)
            for h in doc["hits"]:
                n_hits += 1
                if h["label"] == "matched" and h["velocity"].get("applied") and \
                        h["velocity"]["applied"]["next_pre_motion"]:
                    # HANDOFF 8: the next PLAYER_PRE motion equals S12/8000 exactly
                    self.assertEqual(h["velocity"]["applied"]["next_pre_motion"], h["velocity"]["blocks_per_tick"])
        self.assertGreaterEqual(n_hits, 0)


if __name__ == "__main__":
    unittest.main()
