"""Accuracy of the regression against reference formulas with known answers (PLAN.md 16.1).

Level 1: oracle hit tables (synth.oracle_table -> hits.from_oracle -> fit).
Level 2: synthetic paired recordings (synth_pair.simulate_pair -> pair.pair_paths ->
hits.from_pair -> fit), which also exercises pairing, the shadow model and the victim-position
latent.

    rows = fitcheck.accuracy_table(levels=(1, 2))
    print(fitcheck.format_table(rows))

Used by ``prcfit.py --selftest`` and by the tests. Blind formulas are not run here: they are
scored by the lead (``run_case`` takes any reference module name; the code under
reference/blind/ is not read by this module).
"""

from __future__ import annotations

import math
import os
import shutil
import tempfile
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from . import fit, hits, models

# Non-default constant sets (PLAN 12, row 9b).
SELENIUM_LEGACY_A = {"horizontal": 0.36, "vertical": 0.33, "verticalLimit": 0.37, "horizontalFriction": 2.5,
                     "verticalFriction": 1.7, "extraHorizontal": 0.45, "extraVertical": 0.085,
                     "sprintExtraPower": 1.2}
SELENIUM_LEGACY_B = {"horizontal": 0.45, "vertical": 0.38, "verticalLimit": 0.42, "horizontalFriction": 1.6,
                     "verticalFriction": 2.4, "extraHorizontal": 0.55, "extraVertical": 0.12,
                     "enchantmentFriction": 2.0}
SELENIUM_DETAILED_A = {"horizontal": 0.42, "groundHorizontal": 0.9, "groundVertical": 1.1,
                       "sprintHorizontal": 1.3, "sprintVertical": 0.8}

CASES: Tuple[Tuple[str, str, Optional[Dict[str, float]]], ...] = (
    ("spigot", "spigot_1_8_8", None),
    ("legacy-A", "selenium_legacy", SELENIUM_LEGACY_A),
    ("legacy-B", "selenium_legacy", SELENIUM_LEGACY_B),
    ("detailed-A", "selenium_detailed", SELENIUM_DETAILED_A),
    ("modern", "selenium_modern", None),
)
IN_FAMILY = {"spigot_1_8_8", "selenium_legacy", "selenium_detailed"}


@dataclass
class CaseResult:
    label: str
    reference: str
    level: int
    n_hits: int
    result: Optional[fit.TierResult]
    seconds: float
    setting: Dict[str, Any] = field(default_factory=dict)
    error: Optional[str] = None
    results: List[fit.TierResult] = field(default_factory=list)   # every tier that ran, in order

    def summary(self) -> Dict[str, Any]:
        r = self.result
        out: Dict[str, Any] = {"case": self.label, "reference": self.reference, "level": self.level,
                               "hits": self.n_hits, "seconds": round(self.seconds, 1), **self.setting}
        if r is None:
            out["error"] = self.error
            return out
        out.update({
            "tier": r.tier, "tiers_run": [t.tier for t in self.results] or [r.tier],
            "exact_train": r.exact_train, "exact_test": r.exact_test, "exact_test_prior": r.exact_test_prior,
            "n_train": r.n_train, "n_test": r.n_test,
            "hypothesis": r.structure.get("hypothesis"), "flavour": r.structure.get("flavour"),
            "quantization": r.structure.get("quantization"),
            "cv": (r.details.get("cv") or {}).get("exact_mean"),
        })
        t = r.details.get("truth")
        if t:
            sm = t["_summary"]
            out.update({"constants_exact": sm["all_exact"], "equivalent": sm.get("jointly_equivalent"),
                        "all_equivalent": sm["all_equivalent"], "max_param_error": sm["max_abs_error"],
                        "exact_set_coverage": sm["exact_set_coverage"], "ci_coverage": sm["coverage"],
                        "held": sm.get("held")})
        return out


def level1_table(reference: str, params: Optional[Mapping[str, object]], n: int, seed: int) -> hits.HitTable:
    from . import synth
    from .synth_pair import resolve_reference
    module = resolve_reference(reference)
    p = dict(module.DEFAULTS)
    p.update(params or {})
    return hits.from_oracle(synth.oracle_table(module, p, n, seed=seed), name="%s-l1" % reference)


def level2_table(reference: str, params: Optional[Mapping[str, object]], seed: int, duration_ticks: int = 3000,
                 jitter_ms: float = 2.0, out_dir: Optional[str] = None, **sim) -> Tuple[hits.HitTable, Dict[str, Any]]:
    """Simulates a paired session, pairs it and builds the hit table."""
    from . import pair
    from .synth_pair import PairSimConfig, resolve_reference, simulate_pair
    p = None
    if params:
        p = dict(resolve_reference(reference).DEFAULTS)
        p.update(params)
    kw = dict(seed=seed, reference=reference, params=p, duration_ticks=duration_ticks,
              jitter_ms=(jitter_ms, jitter_ms), jump_probability=0.08, knockback_level=(1, 0),
              sprint=("hold", "hold"))
    kw.update(sim)
    cfg = PairSimConfig(**kw)
    tmp = out_dir or tempfile.mkdtemp(prefix="prcfit-l2-")
    try:
        r = simulate_pair(cfg, tmp)
        doc = pair.pair_paths(r.paths["A"], r.paths["B"])
        table = hits.from_pair(doc, name="%s-l2-seed%d" % (reference, seed), read_files=False)
    finally:
        if out_dir is None:
            shutil.rmtree(tmp, ignore_errors=True)
    return table, doc


def truth_params(reference: str, params: Optional[Mapping[str, object]]) -> Optional[Dict[str, float]]:
    if reference not in IN_FAMILY:
        return None
    from .reference import REFERENCES
    p = dict(REFERENCES[reference].DEFAULTS)
    p.update(params or {})
    return models.params_from_reference(reference, p)


def best_result(results: Sequence[fit.TierResult]) -> Optional[fit.TierResult]:
    """The first tier that recovered the formula (held-out exact >= 99%), else the tier with the
    highest held-out exact rate (ties: the earlier, simpler tier)."""
    results = [r for r in results if r.n_train]
    if not results:
        return None
    for r in results:
        if r.ok:
            return r
    return max(results, key=lambda r: (_nz(r.exact_test), _nz(r.exact_train), -int(r.tier) if r.tier.isdigit() else 0))


def _nz(v: float) -> float:
    return -1.0 if v is None or (isinstance(v, float) and math.isnan(v)) else v


def run_case(label: str, reference: str, params: Optional[Mapping[str, object]], level: int, *,
             n: int = 600, seed: int = 11, duration_ticks: int = 3000, jitter_ms: float = 2.0,
             bootstrap: int = 30, cv_folds: int = 3, opts: Optional[fit.FitOptions] = None,
             tiers: Sequence[str] = ("1",)) -> CaseResult:
    t0 = time.time()
    setting: Dict[str, Any] = {}
    try:
        if level == 1:
            table = level1_table(reference, params, n, seed)
            setting["n"] = n
            hyps: Tuple[str, ...] = ("legacy", "zero")  # level 1 has no client velocity
        else:
            table, _ = level2_table(reference, params, seed, duration_ticks, jitter_ms)
            setting.update({"duration_ticks": duration_ticks, "jitter_ms": jitter_ms})
            hyps = ("legacy", "client", "zero")
        o = opts or fit.FitOptions(hypotheses=hyps, bootstrap=bootstrap, cv_folds=cv_folds, seed=seed)
        o.truth = truth_params(reference, params)
        results = fit.run(table, tuple(tiers), o)
        res = best_result(results) or results[0]
        return CaseResult(label, reference, level, len(table), res, time.time() - t0, setting, results=results)
    except Exception as e:  # report, do not hide: a crash is a result too
        import traceback
        return CaseResult(label, reference, level, 0, None, time.time() - t0, setting,
                          error="%s: %s\n%s" % (type(e).__name__, e, traceback.format_exc()))


def accuracy_table(levels: Sequence[int] = (1, 2), cases=CASES, **kw) -> List[CaseResult]:
    out = []
    for level in levels:
        for label, ref, params in cases:
            out.append(run_case(label, ref, params, level, **kw))
    return out


def degradation_grid(references=(("spigot", "spigot_1_8_8", None), ("detailed-A", "selenium_detailed", SELENIUM_DETAILED_A)),
                     level1_sizes: Sequence[int] = (40, 120, 600), level2: Sequence[Tuple[int, float]] = ((1200, 2.0), (3000, 2.0), (3000, 15.0), (3000, 35.0)),
                     seed: int = 5) -> List[CaseResult]:
    """How the results degrade with fewer hits (level 1 sizes, level 2 durations) and more jitter."""
    out = []
    for label, ref, params in references:
        for n in level1_sizes:
            out.append(run_case(label, ref, params, 1, n=n, seed=seed, bootstrap=10, cv_folds=0))
        for dur, jit in level2:
            out.append(run_case(label, ref, params, 2, seed=seed, duration_ticks=dur, jitter_ms=jit,
                                bootstrap=10, cv_folds=0))
    return out


def _pct(v: Any) -> str:
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return "-"
    return "%.1f" % (100.0 * v)


def format_table(rows: Sequence[CaseResult]) -> str:
    head = ("case", "ref", "L", "hits", "setting", "tier", "structure", "train%", "test%", "prior%", "cv%",
            "consts", "maxerr", "exset%", "ci%", "s")
    lines = []
    data = []
    for c in rows:
        s = c.summary()
        setting = ("n=%d" % s["n"]) if "n" in s else ("%dt %gms" % (s.get("duration_ticks", 0), s.get("jitter_ms", 0)))
        if c.result is None:
            data.append((c.label, c.reference, str(c.level), "-", setting, "-", "ERROR " + (c.error or "").splitlines()[0],
                         "", "", "", "", "", "", "", "", "%.0f" % c.seconds))
            continue
        consts = "-"
        if "constants_exact" in s:
            consts = "exact" if s["constants_exact"] else ("equiv" if s["all_equivalent"] or s.get("equivalent") else "WRONG")
            if s.get("held"):
                consts += "*"
        data.append((
            c.label, c.reference, str(c.level), "%d/%d" % (s["n_train"], s["n_test"]), setting,
            s["tier"] + ("" if c.result.ok else "?"),
            "%s/%s/%s" % (s["hypothesis"], s["flavour"], s["quantization"]),
            _pct(s["exact_train"]), _pct(s["exact_test"]), _pct(s["exact_test_prior"]), _pct(s.get("cv")),
            consts, ("%.2g" % s["max_param_error"]) if "max_param_error" in s else "-",
            _pct(s.get("exact_set_coverage")), _pct(s.get("ci_coverage")), "%.0f" % c.seconds))
    widths = [max(len(str(r[i])) for r in [head] + data) for i in range(len(head))]
    fmt = "  ".join("%%-%ds" % w for w in widths)
    lines.append(fmt % head)
    for r in data:
        lines.append(fmt % r)
    lines.append("")
    lines.append("tier: the first tier that reproduced >= 99% of the held-out hits (\"?\": none did; the tier "
                 "with the best held-out rate is shown).")
    lines.append("train%/test%: exact reproduction (all three integers) on fitted / held-out hits, victim position "
                 "chosen per hit by best explanation; prior%: held-out with the prior (most likely) position; cv%: "
                 "k-fold. consts: exact = every constant equal to the truth; equiv = differences the data cannot see "
                 "(e.g. 0.4 vs 0.4F); * = some parameters aliased and held (identified combinations equal the truth). "
                 "exset%: true values inside the exact-set intervals; ci%: inside the bootstrap 95% intervals.")
    return "\n".join(lines)


def format_tiers(rows: Sequence[CaseResult]) -> str:
    """One line per case and tier that ran: exact reproduction train / held-out / prior."""
    head = ("case", "L", "tier", "ok", "train%", "test%", "prior%", "hyp/flavour/quant", "s")
    data = []
    for c in rows:
        if c.result is None:
            data.append((c.label, str(c.level), "-", "ERROR", "", "", "", (c.error or "").splitlines()[0], "%.0f" % c.seconds))
            continue
        for r in c.results or [c.result]:
            st = r.structure
            data.append((c.label, str(c.level), r.tier, "yes" if r.ok else "no", _pct(r.exact_train), _pct(r.exact_test),
                         _pct(r.exact_test_prior), "%s/%s/%s" % (st.get("hypothesis"), st.get("flavour"), st.get("quantization")),
                         "%s" % (r.details.get("seconds", "") if r.tier != "1" else "")))
    widths = [max(len(str(x[i])) for x in [head] + data) for i in range(len(head))]
    fmt = "  ".join("%%-%ds" % w for w in widths)
    return "\n".join([fmt % head] + [fmt % d for d in data])


__all__ = ["format_tiers", "best_result", "CASES", "SELENIUM_LEGACY_A", "SELENIUM_LEGACY_B", "SELENIUM_DETAILED_A", "CaseResult", "level1_table",
           "level2_table", "truth_params", "run_case", "accuracy_table", "degradation_grid", "format_table"]
