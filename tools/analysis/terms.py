"""Tier 3 of PLAN.md 16.6: sparse nonlinear term search with compositions.

Feature library (features.py), per group:

* horizontal: rotation-equivariant 2-vectors ``r_h``, ``d^``, ``d``, ``look``, ``look_perp``,
  ``d^_perp`` times scalar modulators: 1, the discrete conditions (sprinting, extra knockback,
  on ground, airborne, kbLevel, [kbLevel>0], blocking, sneaking) and their pairwise products with
  on-ground/airborne, |d|, 1/|d|, |d|^2, ramps ``relu(|d|-t)`` and clamps ``min(|d|,t)`` on a grid
  of breakpoints, r.y, relative height, combo index, ticks since the previous hit, knockback
  resistance, victim ticks airborne;
* vertical: the same scalars (and r.y times the discrete conditions, |r_h|, r_h.d^, r_h.look) as
  terms of ``min(pre, L) + post`` / ``min(pre + post, L)`` with the cap L profiled.

Selection: forward stepwise selection (screened by correlation with the unexplained part, scored
by the number of hits the model fails to explain on held-out folds, i.e. quantization-aware: a
hit counts as explained when its prediction falls inside the quantization band of the sent
integers), followed by backward elimination; sequentially thresholded least squares (STLSQ) over
the whole library is scored the same way and kept if it does better. Compositions: a second (and
third) stage applied to the output of the first on the hits where a discrete gate holds,
``v <- stage2(prev = v, features)`` (divide by a constant, add a directional term, clamp), as
``selenium_modern`` does with its base and extra knockback. Coefficients are snapped to short
decimals / float32 forms / reciprocals on the exact-reproduction rate, stage by stage. The two
stages of the search are the horizontal and the vertical group.

The result is printed as a formula (``--symbolic``), with the unused library features whose
correlation with the remaining residuals is largest (structure in the residuals = missing term).

Registers itself as tier "3" of fit.py.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from . import features as F
from . import fit

BASES_H = ("r", "dh", "d", "look", "look_perp", "dh_perp")
GATES = ("extra", "sprint", "ground", "air", "lvl_pos", "blocking", "sneaking")
DISCRETE = ("sprint", "extra", "ground", "air", "level", "lvl_pos", "blocking", "sneaking")
CONTINUOUS = ("dist", "inv_dist", "dist2", "ry", "rel_height", "combo", "tsh", "resist", "airticks")
BREAKPOINTS = (1.5, 2.0, 2.5, 3.0, 3.5, 4.0)
POST_MODS = {"extra", "sprint", "level", "lvl_pos"}
GATE_NAMES = {"extra": "[extra]", "sprint": "[sprinting]", "ground": "[on ground]", "air": "[airborne]",
              "lvl_pos": "[kbLevel>0]", "blocking": "[blocking]", "sneaking": "[sneaking]"}


# ------------------------------------------------------------------------------- library

def modulators(rows: F.Rows) -> List[Tuple[str, ...]]:
    """Scalar modulators with some variation in the data."""
    mods: List[Tuple[str, ...]] = [("one",)]
    singles = list(DISCRETE) + list(CONTINUOUS)
    singles += ["relu(dist-%g)" % t for t in BREAKPOINTS] + ["min(dist,%g)" % t for t in BREAKPOINTS]
    for s in singles:
        mods.append((s,))
    for a in ("sprint", "extra", "level", "lvl_pos", "dist", "inv_dist", "combo", "tsh"):
        for g in ("ground", "air"):
            mods.append((a, g))
    mods += [("sprint", "level"), ("level", "level"), ("combo", "combo")]
    def varies(name: str) -> bool:
        v = rows.scalar(name)
        return bool(np.isfinite(v).all() and np.nanstd(v) > 1e-12)

    out = []
    for m in mods:
        if m == ("one",) or all(s != "one" and varies(s) for s in m):
            v = np.ones(rows.n)
            for s in m:
                v = v * rows.scalar(s)
            if m == ("one",) or np.nanstd(v) > 1e-12:
                out.append(m)
    return out


def library(rows: F.Rows, group: str, prev: bool = False) -> List[F.Term]:
    mods = modulators(rows)
    if group == "H":
        # d*(1/|d|) = d^ and d^*|d| = d: left out as duplicates
        lib = [(b, m) for b in BASES_H for m in mods
               if not (b == "d" and "inv_dist" in m) and not (b in ("dh", "dh_perp") and "dist" in m)]
        if prev:
            lib = [("prev", m) for m in mods if len(m) == 1 and (m[0] in DISCRETE or m == ("one",))] + lib
        return lib
    lib = [("", m) for m in mods]
    lib += [("", ("ry",) + m) for m in mods if len(m) == 1 and m[0] in DISCRETE]
    lib += [("", ("rh_len",)), ("", ("r_dot_dh",)), ("", ("r_dot_look",))]
    if prev:
        lib = [("", ("prev",))] + [("", ("prev", g)) for g in ("ground", "air", "sprint", "extra")] + lib
    seen, out = set(), []
    for t in lib:
        if t not in seen:
            seen.add(t)
            out.append(t)
    return out


def _is_post(t: F.Term) -> bool:
    return t[0] == "" and len(t[1]) >= 1 and set(t[1]) <= POST_MODS


def fit_terms(rows: F.Rows, terms: Sequence[F.Term], group: str, quant: str, cap: str = "auto",
              iters: int = 6) -> F.GroupModel:
    if group == "H":
        return F.fit_group(rows, terms, "H", quant, iters=iters)
    pre = [t for t in terms if not _is_post(t)]
    post = [t for t in terms if _is_post(t)]
    return F.fit_group(rows, pre, "V", quant, post_terms=post, cap=cap, iters=iters)


# ----------------------------------------------------------------------------- selection

@dataclass
class Selection:
    terms: List[F.Term]
    cv: int
    method: str


def _score(rows: F.Rows, terms: Sequence[F.Term], group: str, quant: str, folds, cap: str) -> Tuple[int, float]:
    if not terms:
        lo, hi = F.bands(rows, group, quant)
        r = F.band_residual_units(np.zeros_like(lo), lo, hi)
        return rows.n, float(np.sum(np.minimum(np.sqrt(1.0 + r * r) - 1.0, 5000.0)))
    return F.cv_score(rows, lambda r: fit_terms(r, terms, group, quant, cap=cap, iters=3), quant, folds)


def _unexplained(rows: F.Rows, terms: Sequence[F.Term], group: str, quant: str, cap: str) -> np.ndarray:
    lo, hi = F.bands(rows, group, quant)
    if not terms:
        return 0.5 * (lo + hi) * F.UNIT
    m = fit_terms(rows, terms, group, quant, cap=cap, iters=3)
    vals = m.predict(rows)
    pred = np.concatenate([vals[0], vals[1]]) if group == "H" else vals[0]
    return -F.band_residual_units(np.nan_to_num(pred), lo, hi)


def forward(rows: F.Rows, group: str, quant: str, lib: Sequence[F.Term], start: Sequence[F.Term] = (),
            max_terms: int = 8, screen: int = 16, folds=None, cap: str = "auto",
            deadline: Optional[float] = None, keep_start: bool = True, method: str = "forward") -> Selection:
    """Forward stepwise selection with correlation screening (candidates ranked by held-out
    robust cost; a term is kept if it removes held-out misses or clearly lowers the cost), then
    backward elimination on the held-out misses."""
    folds = folds if folds is not None else F.folds_of(rows.n, 3, 0)
    selected = list(start)
    cur = _score(rows, selected, group, quant, folds, cap)
    min_gain = max(2, int(0.01 * rows.n))
    X = F.design_matrix(rows, lib, group)
    norms = np.linalg.norm(X, axis=0)
    while len(selected) < max_terms + (len(start) if not keep_start else 0) and cur[0] > 0:
        if deadline is not None and time.time() > deadline:
            break
        res = _unexplained(rows, selected, group, quant, cap)
        rn = np.linalg.norm(res)
        if rn == 0:
            break
        corr = np.abs(X.T @ res) / np.where(norms > 0, norms, np.inf) / rn
        for k, t in enumerate(lib):
            if t in selected:
                corr[k] = -1.0
        best = None
        for k in np.argsort(-np.round(corr, 9), kind="stable")[:screen]:
            if corr[k] <= 1e-9:
                break
            s = _score(rows, selected + [lib[k]], group, quant, folds, cap)
            if best is None or (s[1], s[0]) < (best[0][1], best[0][0]):
                best = (s, lib[k])
        if best is None:
            break
        s, t = best
        if not (s[0] <= cur[0] - min_gain or (s[0] <= cur[0] and s[1] < 0.97 * cur[1])):
            break
        cur = s
        selected.append(t)
    # backward elimination (start terms stay unless keep_start is False)
    fixed = len(start) if keep_start else 0
    changed = True
    while changed and len(selected) > max(fixed, 1):
        changed = False
        for t in list(selected[fixed:]):
            trial = [u for u in selected if u != t]
            s = _score(rows, trial, group, quant, folds, cap)
            if s[0] < cur[0] or (s[0] <= cur[0] + max(1, int(0.002 * rows.n)) and s[1] <= 1.02 * cur[1] + 1.0):
                selected, cur, changed = trial, s, True
                break
    return Selection(selected, cur[0], method)


def stlsq(rows: F.Rows, group: str, quant: str, lib: Sequence[F.Term], folds, cap: str,
          max_terms: int = 10) -> Optional[Selection]:
    """Sequentially thresholded least squares on normalized columns, sparsity chosen by CV misses."""
    X = F.design_matrix(rows, lib, group)
    keep = F.independent_columns(X, tol=1e-6)
    if not keep:
        return None
    Xk = X[:, keep]
    sc = np.linalg.norm(Xk, axis=0)
    Z = Xk / sc
    lo, hi = F.bands(rows, group, quant)
    beta = F.band_fit(Z, lo, hi, iters=4)
    best: Optional[Selection] = None
    mag = np.abs(beta)
    for lam in np.quantile(mag, np.linspace(0.5, 0.97, 8)):
        active = mag >= lam
        for _ in range(4):
            if active.sum() == 0:
                break
            b = F.band_fit(Z[:, active], lo, hi, iters=3)
            full = np.zeros(len(keep))
            full[active] = b
            new = np.abs(full) >= lam
            if np.array_equal(new, active):
                break
            active = new
        if active.sum() == 0 or active.sum() > max_terms:
            continue
        terms = [lib[keep[k]] for k in np.flatnonzero(active)]
        s = _score(rows, terms, group, quant, folds, cap)[0]
        if best is None or (s, len(terms)) < (best.cv, len(best.terms)):
            best = Selection(terms, s, "stlsq")
    return best


SEED_H: List[F.Term] = [("r", ("one",)), ("dh", ("one",)), ("look", ("sprint",)), ("look", ("level",))]
SEED_V: List[F.Term] = [("", ("one",)), ("", ("ry",)), ("", ("extra",)), ("", ("sprint",)), ("", ("level",))]


def complexity(terms: Sequence[F.Term]) -> int:
    return sum(len([m for m in t[1] if m != "one"]) + (0 if t[0] in ("", "r", "dh", "look", "prev") else 1)
               for t in terms)


def select(rows: F.Rows, group: str, quant: str, folds, start=(), prev: bool = False,
           deadline: Optional[float] = None) -> Selection:
    """Best of: forward selection from the start terms, forward selection seeded with the
    vanilla-family base terms (which backward elimination may drop), and STLSQ; ranked by
    held-out misses, then number of terms, then term complexity."""
    lib = library(rows, group, prev=prev)
    cap = "auto" if group == "V" else "none"
    cands = [forward(rows, group, quant, lib, start=start, folds=folds, cap=cap, deadline=deadline)]
    if deadline is None or time.time() < deadline:
        seed = [t for t in (SEED_H if group == "H" else SEED_V) if t in lib]
        cands.append(forward(rows, group, quant, lib, start=list(start) + [t for t in seed if t not in start],
                             folds=folds, cap=cap, deadline=deadline, keep_start=False, method="seeded"))
        if start:
            cands[-1].terms = list(start) + [t for t in cands[-1].terms if t not in start]
    if not start and (deadline is None or time.time() < deadline):
        st = stlsq(rows, group, quant, lib, folds, cap)
        if st is not None:
            cands.append(st)
    return min(cands, key=lambda c: (c.cv, len(c.terms), complexity(c.terms)))


# ---------------------------------------------------------------------------- chains

def _gate(rows: F.Rows, g: str) -> np.ndarray:
    return rows.scalar(g) > 0.5


def with_prev(rows: F.Rows, group: str, vals: Tuple[np.ndarray, ...]) -> F.Rows:
    r = F.Rows(rows.n, dict(rows.vec), dict(rows.sca), rows.cond, rows.target, rows.flavour)
    if group == "H":
        r.vec["prev"] = (vals[0], vals[1])
    else:
        r.sca["prev"] = vals[0]
    return r


@dataclass
class Chain:
    """``v = stage0(x)``, then for each (gate, stage): ``v = stage(x, prev=v)`` where the gate holds."""

    group: str
    stages: List[Tuple[Optional[str], F.GroupModel]]
    cv: int = 0
    rows_of: List[np.ndarray] = field(default_factory=list)   # training rows each stage was fitted on

    def predict(self, rows: F.Rows) -> Tuple[np.ndarray, ...]:
        vals = self.stages[0][1].predict(rows)
        for gate, m in self.stages[1:]:
            mask = _gate(rows, gate)
            if not mask.any():
                continue
            idx = np.flatnonzero(mask)
            sub = with_prev(rows.take(idx), self.group, tuple(v[idx] for v in vals))
            new = m.predict(sub)
            vals = tuple(np.where(mask, 0.0, v) for v in vals)
            out = []
            for k, v in enumerate(vals):
                v = v.copy()
                v[idx] = new[k]
                out.append(v)
            vals = tuple(out)
        return vals

    def n_params(self) -> int:
        return sum(m.n_params for _, m in self.stages)

    def formula(self) -> str:
        name = "v_h" if self.group == "H" else "v_y"
        lines = ["%s = %s" % (name, self.stages[0][1].formula())]
        for gate, m in self.stages[1:]:
            lines.append("then if %s: %s = %s" % (GATE_NAMES.get(gate, gate), name,
                                                 m.formula().replace("prev_h", "%s_prev" % name).replace("prev_y", "v_y_prev")))
        return "\n".join(lines)

    def terms_used(self) -> List[F.Term]:
        out = []
        for _, m in self.stages:
            out += list(m.terms) + list(m.post_terms)
        return out


def _stage_rows(rows: F.Rows, gates: Sequence[Optional[str]], k: int) -> np.ndarray:
    """Rows on which stage k is the last one applied (fitted there)."""
    mask = np.ones(rows.n, dtype=bool) if gates[k] is None else _gate(rows, gates[k])
    for g in gates[k + 1:]:
        mask &= ~_gate(rows, g)
    return mask


def _snap_and_prune(m: F.GroupModel, rows: F.Rows, group: str, quant: str, keep: int = 0) -> F.GroupModel:
    """Snaps the coefficients, then drops every term whose removal (refit + snap) does not lose
    an exactly reproduced hit (the first ``keep`` terms stay)."""
    F.snap_models([m], [rows], quant)
    have = int(F.exact_group(m, rows, group, quant).sum())
    cost = _band_cost(m, rows, group, quant)
    changed = True
    while changed:
        changed = False
        terms = list(m.terms) + list(m.post_terms)
        for t in terms[keep:]:
            trial_terms = [u for u in terms if u != t]
            if not trial_terms:
                continue
            cap = "auto" if group == "V" else "none"
            tm = fit_terms(rows, trial_terms, group, quant, cap=cap, iters=8)
            F.snap_models([tm], [rows], quant)
            got = int(F.exact_group(tm, rows, group, quant).sum())
            # the exact count alone is no guide when few hits are exact: the dropped term must
            # also not make the misfit of the other hits worse
            c = _band_cost(tm, rows, group, quant)
            if got >= have and c <= 1.05 * cost + 0.5:
                m, have, cost, changed = tm, got, c, True
                break
    return m


def _band_cost(m: F.GroupModel, rows: F.Rows, group: str, quant: str) -> float:
    """Mean distance (units, capped at 5000 per component) of the predictions outside their bands."""
    vals = m.predict(rows)
    lo, hi = F.bands(rows, group, quant)
    pred = np.concatenate([vals[0], vals[1]]) if group == "H" else vals[0]
    return float(np.minimum(np.abs(F.band_residual_units(pred, lo, hi)), 5000.0).mean())


def fit_chain(rows: F.Rows, group: str, quant: str, gates: Sequence[Optional[str]], folds_seed: int,
              min_rows: int, deadline: Optional[float], selections: Optional[List[Selection]] = None,
              snap: bool = False) -> Optional[Chain]:
    """Selects and fits every stage of a chain (``gates[0]`` is None)."""
    stages: List[Tuple[Optional[str], F.GroupModel]] = []
    rows_of = []
    total_cv = 0
    for k, g in enumerate(gates):
        mask = _stage_rows(rows, gates, k)
        if mask.sum() < min_rows:
            return None
        idx = np.flatnonzero(mask)
        sub = rows.take(idx)
        if k > 0:
            partial = Chain(group, list(stages))
            sub = with_prev(sub, group, tuple(v for v in partial.predict(sub)))
        folds = F.folds_of(sub.n, 3, folds_seed)
        if selections is not None and k < len(selections):
            sel = selections[k]
        else:
            start = ([("prev", ("one",))] if group == "H" else [("", ("prev",))]) if k > 0 else ()
            sel = select(sub, group, quant, folds, start=start, prev=k > 0, deadline=deadline)
        m = fit_terms(sub, sel.terms, group, quant, cap="auto" if group == "V" else "none", iters=12)
        if snap:
            m = _snap_and_prune(m, sub, group, quant, keep=1 if k > 0 else 0)
        stages.append((g, m))
        rows_of.append(idx)
        total_cv += sel.cv
    return Chain(group, stages, total_cv, rows_of)


def search_group(rows: F.Rows, group: str, quant: str, seed: int, deadline: Optional[float],
                 max_depth: int = 3) -> Tuple[Chain, List[Dict[str, Any]]]:
    """Single-stage model, then compositions with one or two gates; the lowest held-out misses
    (with a margin per added stage) wins."""
    min_rows = max(15, int(0.05 * rows.n))
    log: List[Dict[str, Any]] = []
    best = fit_chain(rows, group, quant, [None], seed, 3, deadline)
    log.append({"gates": [], "cv_misses": best.cv})
    margin = max(3, int(0.01 * rows.n))
    gates_ok = [g for g in GATES if min_rows <= int(_gate(rows, g).sum()) <= rows.n - min_rows]
    chain_gates: List[Optional[str]] = [None]
    for depth in range(1, max_depth):
        if deadline is not None and time.time() > deadline:
            break
        if best.cv == 0 and depth > 1:
            break
        cand_best = None
        for g in gates_ok:
            if g in chain_gates:
                continue
            gs = chain_gates + [g]
            c = fit_chain(rows, group, quant, gs, seed, min_rows, deadline)
            if c is None:
                continue
            log.append({"gates": [x for x in gs if x], "cv_misses": c.cv})
            if cand_best is None or (c.cv, c.n_params()) < (cand_best[0].cv, cand_best[0].n_params()):
                cand_best = (c, gs)
        if cand_best is None:
            break
        c = cand_best[0]
        # a composition wins if it explains clearly more held-out hits, or as many with fewer
        # parameters (e.g. "divide the knocked-back velocity again" instead of gated copies)
        if c.stages[-1][1].n_params <= 1:   # a stage that only passes the previous value on
            break
        parsimony = depth == 1 and c.cv <= best.cv and c.n_params() < best.n_params()
        if not (c.cv <= best.cv - margin or parsimony):
            break
        best, chain_gates = cand_best
    best.gates = chain_gates  # type: ignore[attr-defined]
    return best, log


def refit_chain(chain: Chain, rows: F.Rows, quant: str, snap: bool) -> Chain:
    """Refits (and snaps, stage by stage) a chain's stages with the same terms on ``rows``."""
    gates = [g for g, _ in chain.stages]
    sels = [Selection(list(m.terms) + list(m.post_terms), 0, "fixed") for _, m in chain.stages]
    c = fit_chain(rows, chain.group, quant, gates, 0, 1, None, selections=sels, snap=snap)
    return c if c is not None else chain


def drop_useless_stages(chain: Chain, rows: F.Rows, quant: str, snap: bool) -> Chain:
    """Removes trailing stages whose removal (refit) loses no exactly reproduced hit."""
    group = chain.group
    have = int(F.exact_group(chain, rows, group, quant).sum())
    while len(chain.stages) > 1:
        trial = Chain(group, chain.stages[:-1])
        trial = refit_chain(trial, rows, quant, snap)
        got = int(F.exact_group(trial, rows, group, quant).sum())
        if got < have:
            break
        chain, have = trial, got
    return chain


# --------------------------------------------------------------------------------- tier 3

def residual_structure(rows: F.Rows, pred: F.Predictor, used: Sequence[F.Term], top: int = 6) -> List[str]:
    """Unused features most correlated with what the model leaves unexplained (in 1/8000)."""
    vx, vy, vz = pred.velocities(rows)
    exact = (pred.ints(rows) == rows.target).all(axis=1)
    out = []
    for group, vals in (("H", (vx, vz)), ("V", (vy,))):
        lo, hi = F.bands(rows, group, pred.quant)
        p = np.concatenate(vals) if group == "H" else vals[0]
        res = -F.band_residual_units(np.nan_to_num(p), lo, hi)
        res[np.tile(exact, 2 if group == "H" else 1)] = 0.0
        if np.count_nonzero(res) < 3:
            continue
        lib = [t for t in library(rows, group) if t not in used]
        X = F.design_matrix(rows, lib, group)
        norms = np.linalg.norm(X, axis=0)
        corr = (X.T @ res) / np.where(norms > 0, norms, np.inf) / np.linalg.norm(res)
        for k in np.argsort(-np.abs(corr))[:top]:
            if abs(corr[k]) < 0.15:
                break
            out.append("%s residual vs %s: corr %+.2f" % ("horizontal" if group == "H" else "vertical",
                                                         F.term_name(lib[k], group), corr[k]))
    return out


@dataclass
class _Cand:
    hypothesis: str
    flavour: str
    quant: str
    H: Chain
    V: Chain
    design: Any
    train: np.ndarray
    test: np.ndarray
    choice: np.ndarray
    exact_train: float
    log: Dict[str, Any] = field(default_factory=dict)
    profile: Dict[str, float] = field(default_factory=dict)


def _setting(context: Dict[str, Any]) -> Dict[str, Any]:
    s = F.tier1_setting(context)
    for r in context.get("results", ()):
        if r.tier == "2" and r.structure.get("hypothesis"):
            s.update({"hypothesis": r.structure["hypothesis"], "flavour": r.structure["flavour"],
                      "quantization": r.structure["quantization"]})
    return s


def fit_tier3(table, opts: fit.FitOptions, context: Dict[str, Any]) -> fit.TierResult:
    t0 = time.time()
    st = _setting(context)
    flavour0 = st.get("flavour", "legacy")
    quant0 = st.get("quantization", "trunc")
    budget = float(context.get("tier_budget_s", 300.0))
    deadline = t0 + budget
    # residual hypothesis: single-stage selections under each, compositions under the best
    hyp_scores: Dict[str, Any] = {}
    best_h = None
    hyps = list(opts.hypotheses)
    if st.get("hypothesis") in hyps:
        hyps.remove(st["hypothesis"])
        hyps.insert(0, st["hypothesis"])
    for hyp in hyps:
        design = fit.Design(table, hyp)
        train, test = fit.split(table, design, opts)
        if len(train) < 20:
            hyp_scores[hyp] = {"skipped": "fewer than 20 usable hits"}
            continue
        if "flavour" not in st:
            st.update(F.detect_setting(design, train, opts.flavours, opts.quantizations))
            flavour0, quant0 = st.get("flavour", flavour0), st.get("quantization", quant0)
        rows = F.build(design, train, design.prior_choice, flavour0)
        folds = F.folds_of(rows.n, 3, opts.seed)
        sH = select(rows, "H", quant0, folds, deadline=t0 + budget * 0.3)
        sV = select(rows, "V", quant0, folds, deadline=t0 + budget * 0.3)
        score = (sH.cv + sV.cv) / max(1, 2 * rows.n)
        hyp_scores[hyp] = {"cv_miss_rate_single_stage": score, "n_train": int(len(train))}
        if best_h is None or score < best_h[0]:
            best_h = (score, hyp, design, train, test)
    if best_h is None:
        return fit.TierResult("3", "sparse terms", False, notes=["no hypothesis had enough usable hits"],
                              details={"hypotheses": hyp_scores})
    _, hyp, design, train, test = best_h
    # an earlier tier's hypothesis, unless clearly worse here
    if st.get("hypothesis") in hyps and best_h[1] != st["hypothesis"] \
            and hyp_scores[st["hypothesis"]].get("cv_miss_rate_single_stage", 1.0) <= best_h[0] + 0.03:
        hyp = st["hypothesis"]
        design = fit.Design(table, hyp)
        train, test = fit.split(table, design, opts)
    # latent victim position: start from the positions tier 2 explained its hits with (same
    # hypothesis) when it explained >= 90% of them, else the prior; then re-pick and search again while that changes them
    choice = design.prior_choice.copy()
    for r in context.get("results", ()):
        tc = r.details.get("train_choice") if r.details else None
        # only from a tier that explained most of its hits: poor fits pick poor positions
        if tc is not None and tc[0] == hyp and len(tc[1]) == design.n and r.exact_train >= 0.9:
            choice[train] = tc[1][train]
    best_fit = None
    for it in range(3):
        rows = F.build(design, train, choice, flavour0)
        H, logH = search_group(rows, "H", quant0, opts.seed, deadline)
        V, logV = search_group(rows, "V", quant0, opts.seed, deadline)
        pred = F.Predictor(refit_chain(H, rows, quant0, False), refit_chain(V, rows, quant0, False), flavour0, quant0)
        rate = F.exact_rate(design, train, choice, pred)
        if best_fit is None or rate > best_fit[0]:
            best_fit = (rate, H, V, logH, logV, choice)
        if design.J <= 1 or rate >= 0.999 or time.time() > deadline:
            break
        new_choice, _, _ = F.repick(design, train, pred)
        if np.array_equal(new_choice[train], choice[train]):
            break
        choice = new_choice
    _, H, V, logH, logV, choice = best_fit
    if design.J > 1:
        pred = F.Predictor(refit_chain(H, F.build(design, train, choice, flavour0), quant0, False),
                           refit_chain(V, F.build(design, train, choice, flavour0), quant0, False), flavour0, quant0)
        new_choice, _, _ = F.repick(design, train, pred)
        choice = new_choice
    trials = []
    for flavour in opts.flavours:
        rws = F.build(design, train, choice, flavour)
        for quant in opts.quantizations:
            p = F.Predictor(refit_chain(H, rws, quant, False), refit_chain(V, rws, quant, False), flavour, quant)
            trials.append((F.exact_rate(design, train, choice, p), flavour, quant))
    trials.sort(key=lambda t: -t[0])
    prof: Dict[str, float] = {}
    best = None
    for rate, flavour, quant in trials[:2]:
        rws = F.build(design, train, choice, flavour)
        p = F.Predictor(drop_useless_stages(refit_chain(H, rws, quant, opts.snap), rws, quant, opts.snap),
                        drop_useless_stages(refit_chain(V, rws, quant, opts.snap), rws, quant, opts.snap), flavour, quant)
        ch2, _, _ = F.repick(design, train, p)
        r2 = F.exact_rate(design, train, ch2, p)
        prof["%s/%s" % (flavour, quant)] = r2
        if best is None or r2 > best[0]:
            best = (r2, p, ch2)
    for rate, flavour, quant in trials[2:]:
        prof["%s/%s (unsnapped)" % (flavour, quant)] = rate
    r2, pred, choice = best
    ev_train = F.evaluate(design, train, pred)
    ev_test = F.evaluate(design, test, pred)
    rows_f = F.build(design, train, ev_train["choice"], pred.flavour)
    used = pred.H.terms_used() + pred.V.terms_used()
    resid = residual_structure(rows_f, pred, used)
    text = format_formula(pred)
    params: Dict[str, float] = {}
    for g, ch in (("H", pred.H), ("V", pred.V)):
        for k, (gate, m) in enumerate(ch.stages):
            for name, v in m.params():
                params["%s stage%d%s %s" % (g, k + 1, "" if gate is None else "[%s]" % gate, name)] = v
    ok = bool(ev_test["exact"] >= 0.99 if ev_test["n"] else ev_train["exact"] >= 0.99)
    notes = []
    if time.time() > deadline:
        notes.append("time budget of %.0f s reached: the search was cut short" % budget)
    res = fit.TierResult(
        tier="3", name="sparse terms", ok=ok, exact_train=ev_train["exact"], exact_test=ev_test["exact"],
        exact_test_prior=ev_test["exact_prior"], n_train=int(len(train)), n_test=int(len(test)), params=params,
        structure={"hypothesis": hyp, "flavour": pred.flavour, "quantization": pred.quant,
                   "horizontal": pred.H.formula(), "vertical": pred.V.formula(),
                   "gates": {"horizontal": [g for g, _ in pred.H.stages[1:]], "vertical": [g for g, _ in pred.V.stages[1:]]}},
        notes=notes,
        details={"hypotheses": hyp_scores, "quantization_profile": prof, "search": {"horizontal": logH, "vertical": logV},
                 "train": {k: v for k, v in ev_train.items() if k != "choice"},
                 "test": {k: v for k, v in ev_test.items() if k != "choice"},
                 "excluded": fit.exclusions(table, design, opts), "residual_structure": resid,
                 "seconds": round(time.time() - t0, 1),
                 "text": text + ("\n  structure left in the residuals:\n    " + "\n    ".join(resid) if resid else "")},
    )

    def _predict(tab, idx=None, _p=pred, _h=hyp) -> np.ndarray:
        d = fit.Design(tab, _h)
        ii = np.arange(d.n) if idx is None else idx
        ch, _, _ = F.repick(d, ii, _p)
        return _p.ints(F.build(d, ii, ch, _p.flavour))

    res.predict = _predict
    return res


def format_formula(pred: F.Predictor) -> str:
    lines = ["  symbolic (%s arithmetic, %s quantization; look = (-sin yaw, cos yaw), d = attacker - victim, "
             "r = residual motion):" % (pred.flavour, pred.quant)]
    for ch in (pred.H, pred.V):
        for line in ch.formula().splitlines():
            lines.append("    " + line)
    return "\n".join(lines)


fit.register_tier("3", "sparse terms (PLAN 16.6)", fit_tier3)

__all__ = ["fit_tier3", "library", "forward", "stlsq", "select", "Chain", "fit_chain", "search_group",
           "format_formula", "residual_structure"]
