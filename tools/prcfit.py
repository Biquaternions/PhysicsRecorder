#!/usr/bin/env python3
"""Recover a server's knockback formula from paired recordings (PLAN.md section 16).

    prcfit.py pair.json [more pairs...] [--tier 1|2|3|all] [--candidate FILE.py]
              [--source melee|...] [--scenario NAME,...] [--holdout NAME,...] [--coverage]
              [--hits-out hits.csv] [--report DIR]
    prcfit.py --selftest [--quick] [--grid] [--tier all]
                                                PLAN 16.1 levels 1-2 against the reference formulas
    prcfit.py --reference NAME[,NAME...] [--levels 1,2] [--tier all]
                                                the same accuracy rows for any reference module given
                                                by name (REFERENCES, reference/blind/<name>, or a
                                                dotted module path), e.g. for scoring the blind set

Input: pair.json files from prcpair.py (docs/PAIR_FORMAT.md). Output: per tier the recovered
structure and constants, the exact-reproduction rate on held-out hits (the criterion), parameter
intervals and diagnostics. --candidate fits the free parameters of a hand-written formula with
the reference signature (``apply(hit, params) -> HitOutput``, ``DEFAULTS``), or of a reference
module by name (spigot_1_8_8, selenium_legacy, ...).

Tiers: 1 vanilla family (fit.py), 2 regimes (regimes.py), 3 sparse terms with compositions
(terms.py); later tiers run only if the earlier ones do not reproduce the held-out hits, or all
with --tier all. --symbolic prints tier 3's formula (and runs tier 3). A single-file pair.json
(prcpair.py with one file, PLAN 16.9) is fitted in degraded mode: the attacker as the victim saw
it, exact reproduction not expected, rates within a few units reported.

Needs numpy and scipy (tools/requirements-analysis.txt); pandas for --hits-out / --report.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from typing import Any, Dict, List, Optional

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def _need_scipy() -> Optional[str]:
    try:
        import numpy  # noqa: F401
        import scipy  # noqa: F401
    except ImportError as e:
        return "prcfit.py needs numpy and scipy (%s); install tools/requirements-analysis.txt into a venv" % e
    return None


def _jsonable(o: Any) -> Any:
    import numpy as np
    if isinstance(o, dict):
        return {str(k): _jsonable(v) for k, v in o.items() if not callable(v)}
    if isinstance(o, (list, tuple)):
        return [_jsonable(v) for v in o]
    if isinstance(o, np.ndarray):
        return o.tolist()
    if isinstance(o, (np.floating,)):
        return float(o)
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, np.bool_):
        return bool(o)
    if isinstance(o, float) and not math.isfinite(o):
        return None if math.isnan(o) else ("inf" if o > 0 else "-inf")
    return o


def selftest(quick: bool = False, grid: bool = False, out=None, tiers=("1",)) -> int:
    from analysis import fitcheck
    w = (out or sys.stdout).write
    kw: Dict[str, Any] = {}
    if quick:
        kw.update(n=300, duration_ticks=1800, bootstrap=10, cv_folds=0)
    w("PLAN 16.1 self-test: tiers %s against the reference formulas (levels 1 and 2)\n\n" % ",".join(tiers))
    rows = fitcheck.accuracy_table(levels=(1, 2), tiers=tiers, **kw)
    w(fitcheck.format_table(rows) + "\n")
    if len(tiers) > 1 or "all" in tiers:
        w("\nper tier\n\n" + fitcheck.format_tiers(rows) + "\n")
    failures = []
    for c in rows:
        if c.result is None:
            failures.append("%s level %d crashed: %s" % (c.label, c.level, (c.error or "").splitlines()[0]))
            continue
        if c.reference in fitcheck.IN_FAMILY:
            r1 = c.results[0] if c.results else c.result
            t = r1.details.get("truth", {}).get("_summary", {})
            if not (r1.exact_test >= 0.97 and (t.get("all_exact") or t.get("jointly_equivalent") or t.get("all_equivalent"))):
                failures.append("%s level %d: tier 1 held-out exact %.1f%%, constants %s" % (
                    c.label, c.level, 100 * r1.exact_test, "ok" if t.get("jointly_equivalent") else "not recovered"))
    if grid:
        w("\ndegradation with fewer hits and more jitter\n\n")
        w(fitcheck.format_table(fitcheck.degradation_grid()) + "\n")
    w("\nselenium_modern is outside the vanilla family: tier 1 is expected to fail on it; see tiers 2/3 (--tier all).\n")
    if failures:
        w("\nFAILED:\n  " + "\n  ".join(failures) + "\n")
        return 1
    w("\nall vanilla-family references recovered\n")
    return 0


def near_rates(table, results, opts) -> Dict[str, Dict[str, float]]:
    """Single-file mode: fraction of hits predicted within 1, 10, 50 units (1/8000) per tier."""
    import numpy as np
    out = {}
    tgt = np.stack([table.column("s12_x", int), table.column("s12_y", int), table.column("s12_z", int)], axis=1)
    for r in results:
        if r.predict is None:
            continue
        idx = np.arange(len(table))
        try:
            pred = r.predict(table, idx)
        except Exception:  # pragma: no cover - diagnostics only
            continue
        err = np.abs(pred - tgt).max(axis=1)
        out["tier " + r.tier] = {"within_%d" % k: float((err <= k).mean()) for k in (0, 1, 10, 50)}
    # scale: what unmodified 1.8.8 vanilla gives on the same degraded inputs (prior victim position)
    from analysis import fit, models
    d = fit.Design(table, "legacy")
    pred = models.predict_ints(d.inputs(d.prior_choice, np.arange(d.n)), models.VANILLA, "legacy", "trunc")
    err = np.nan_to_num(np.abs(pred - tgt).max(axis=1), nan=1e18)
    out["1.8.8 vanilla, for scale"] = {"within_%d" % k: float((err <= k).mean()) for k in (0, 1, 10, 50)}
    return out


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Recover the knockback formula from pair.json files (PLAN.md 16).")
    ap.add_argument("pairs", nargs="*", help="pair.json files from prcpair.py")
    ap.add_argument("--tier", default="1,2,3", help="1, 2, 3 (comma-separated) or all; default 1,2,3: a later tier runs only if the earlier ones do not reproduce the held-out hits")
    ap.add_argument("--candidate", help="FILE.py with apply(hit, params)/DEFAULTS, or a reference module name")
    ap.add_argument("--symbolic", action="store_true", help="run tier 3 and print its formula symbolically")
    ap.add_argument("--source", default="melee", help="knockback source to fit (melee only: other sources have no attacker inputs in the hit table)")
    ap.add_argument("--scenario", help="fit only these scenario labels (comma-separated)")
    ap.add_argument("--holdout", help="hold these scenario labels out for validation (comma-separated); default: a random 30%%")
    ap.add_argument("--holdout-fraction", type=float, default=0.3)
    ap.add_argument("--hypotheses", default="legacy,client,zero", help="residual-motion hypotheses to profile")
    ap.add_argument("--bootstrap", type=int, default=40, help="bootstrap resamples for parameter intervals")
    ap.add_argument("--cv", type=int, default=5, help="cross-validation folds (0: off)")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--include-degraded", action="store_true", help="also fit single-file (tracked attacker/victim) rows")
    ap.add_argument("--coverage", action="store_true", help="print what the data covers and which terms it can separate")
    ap.add_argument("--hits-out", help="write the hit table (.csv or .parquet)")
    ap.add_argument("--report", help="directory for report.txt, result.json and hits_predicted.csv")
    ap.add_argument("--selftest", action="store_true", help="run PLAN 16.1 levels 1-2 and print the accuracy table")
    ap.add_argument("--quick", action="store_true", help="with --selftest: smaller data sets")
    ap.add_argument("--grid", action="store_true", help="with --selftest: also the degradation grid (slow)")
    ap.add_argument("--reference", help="run the accuracy rows for these reference modules (comma-separated names)")
    ap.add_argument("--levels", default="1,2", help="with --reference: PLAN 16.1 levels to run (default 1,2)")
    args = ap.parse_args(argv)

    err = _need_scipy()
    if err and (args.selftest or not args.coverage or args.candidate):
        sys.stderr.write(err + "\n")
        return 2
    tiers = ("all",) if args.tier == "all" else tuple(args.tier.split(","))
    if args.selftest:
        return selftest(args.quick, args.grid, tiers=tiers)
    if args.reference:
        from analysis import fitcheck
        rows = []
        for level in (int(v) for v in args.levels.split(",") if v):
            for name in args.reference.split(","):
                kw = dict(n=300, duration_ticks=1800, bootstrap=10, cv_folds=0) if args.quick else {}
                rows.append(fitcheck.run_case(name, name, None, level, seed=args.seed or 11, tiers=tiers, **kw))
        print(fitcheck.format_table(rows))
        print()
        print(fitcheck.format_tiers(rows))
        for c in rows:
            if c.result is not None:
                from analysis import fit as _fit
                print("\n%s, level %d:\n%s" % (c.label, c.level, "\n\n".join(_fit.format_result(r) for r in (c.results or [c.result]))))
            else:
                print("\n%s, level %d: ERROR\n%s" % (c.label, c.level, c.error))
        return 0
    if not args.pairs:
        ap.error("give pair.json files, or --selftest")

    from analysis import fit, hits
    try:
        table = hits.load_pairs(args.pairs)
    except (OSError, ValueError) as e:
        sys.stderr.write("cannot read pair files: %s\n" % e)
        return 1
    if args.source:
        if args.source != "melee":
            sys.stderr.write("--source %s: only melee hits carry the attacker inputs the models need; other sources "
                             "are listed as unmatched_velocity in pair.json (fit them with --candidate)\n" % args.source)
            return 2
        keep = [i for i, r in enumerate(table.rows) if (r.get("cause") or "melee") == args.source]
        table = table.subset(keep)
    single_file = len(table) > 0 and all(r.get("degraded") for r in table.rows)
    print("%d hits from %d pair file(s)%s" % (len(table), len(args.pairs),
                                             " - single-file (degraded) mode, PLAN 16.9: attacker as seen by the victim "
                                             "(1/32 block, 256-step yaw, delayed sprint flag); exact reproduction is not expected"
                                             if single_file else ""))
    if args.hits_out:
        table.write(args.hits_out)
        print("hit table written to %s" % args.hits_out)
    if args.coverage:
        for hyp in ("legacy",):
            print(fit.coverage(table, hyp))
        if not len(table):
            return 1
    if not len(table):
        sys.stderr.write("no matched hits with velocity integers to fit\n")
        return 1
    if err:
        return 0
    opts = fit.FitOptions(
        hypotheses=tuple(h for h in args.hypotheses.split(",") if h),
        holdout_fraction=args.holdout_fraction,
        holdout_scenarios=tuple(args.holdout.split(",")) if args.holdout else None,
        scenarios=tuple(args.scenario.split(",")) if args.scenario else None,
        seed=args.seed, bootstrap=args.bootstrap, cv_folds=args.cv, candidate=args.candidate,
        exclude_degraded=not (args.include_degraded or single_file),
    )
    if args.symbolic and "all" not in tiers and "3" not in tiers:
        tiers = ("all",)
    results = fit.run(table, tiers, opts)
    text = "\n\n".join(fit.format_result(r) for r in results)
    if single_file:
        nr = near_rates(table, results, opts)
        text += "\n\nsingle-file mode: hits within k units (1/8000) on all three axes, all hits:\n" + "\n".join(
            "  %s: %s" % (t, ", ".join("%s %.1f%%" % (k, 100 * v) for k, v in d.items())) for t, d in nr.items())
    if args.symbolic:
        t3 = next((r for r in results if r.tier == "3"), None)
        if t3 is not None and t3.details.get("text"):
            text += "\n\n--symbolic (tier 3):\n" + t3.details["text"]
    print()
    print(text)
    if args.report:
        os.makedirs(args.report, exist_ok=True)
        with open(os.path.join(args.report, "report.txt"), "w") as fh:
            fh.write(text + "\n")
            if args.coverage:
                fh.write("\n" + fit.coverage(table) + "\n")
        doc = [{"tier": r.tier, "name": r.name, "ok": r.ok, "exact_train": r.exact_train, "exact_test": r.exact_test,
                "exact_test_prior": r.exact_test_prior, "n_train": r.n_train, "n_test": r.n_test, "params": r.params,
                "structure": r.structure, "intervals": r.intervals, "notes": r.notes,
                "details": {k: v for k, v in r.details.items() if k not in ("train_idx", "test_idx")}}
               for r in results]
        with open(os.path.join(args.report, "result.json"), "w") as fh:
            json.dump(_jsonable(doc), fh, indent=1)
        best = next((r for r in results if r.predict is not None), None)
        try:
            df = table.to_frame()
            if best is not None:
                pred = best.predict(table, None)
                for k, ax in enumerate("xyz"):
                    df["pred_" + ax] = pred[:, k]
                    df["err_" + ax] = pred[:, k] - df["s12_" + ax]
            df.to_csv(os.path.join(args.report, "hits_predicted.csv"), index=False)
        except ImportError:
            pass
        print("\nreport written to %s" % args.report)
    return 0 if any(r.ok for r in results) else 3


if __name__ == "__main__":
    sys.exit(main())
