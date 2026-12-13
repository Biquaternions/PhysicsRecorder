"""Fitting: least squares on quantization bands, profiling of discrete choices, latent victim
positions, exact reproduction on held-out hits, bootstrap intervals, cross-validation, and the tier
registry (PLAN.md 16.4-16.7).

    table = hits.from_pair(doc)
    result = fit.run(table, tiers=("1",))           # list of TierResult
    print(fit.format_result(result[0]))

Discrete choices are profiled, not assumed: the residual-motion hypothesis (shadow.py), the
arithmetic flavour (models.FLAVOURS: 1.8.8 float/table vs 26.4 double/table), the quantization
(models.QUANTIZATIONS) and, per hit, the victim position candidate (PLAN 15.3: fit with the most
likely candidate, re-pick each hit's candidate by lowest error, refit, until stable). Constants
are first fitted continuously (scipy.optimize.least_squares, soft-L1 loss on the distance to the
quantization band, in 1/8000 units), then snapped to short decimal values (and their float32
forms) by coordinate search on the exact-reproduction rate, which is the criterion (R^2 never is).

Tier registry: ``register_tier(key, name, fit_fn)``; ``fit_fn(table, options, context) ->
TierResult``. Tier 1 and the hand-written candidate tier live here; tiers 2 (regimes.py) and 3
(terms.py) register themselves when their modules import (stubs until then). ``context`` carries
the train/test split and the results of earlier tiers (``context["results"]``), so a later tier
can start from tier 1's residual hypothesis, quantization and latent choices.

scipy is imported lazily (only the fitting functions need it).
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from . import models
from .hits import HitTable
from .models import FLAVOURS, PARAMS, QUANTIZATIONS, SPEC, VANILLA, Inputs

UNIT = 8000.0
FRICTIONS = ("horizontalFriction", "verticalFriction")
# Order in which parameters enter the model when the data cannot separate all of them: a later
# parameter that is aliased with earlier ones is held at its vanilla value and reported.
PRIORITY = ("horizontal", "vertical", "horizontalFriction", "verticalFriction", "extraHorizontal",
            "extraVertical", "groundHorizontal", "groundVertical", "sprintExtraPower",
            "sprintHorizontal", "sprintVertical", "knockbackDivisor")
BAND_FAMILY = {"trunc": "trunc", "lp_trunc": "trunc", "round": "round", "lp_round": "round"}


# ------------------------------------------------------------------------------- options

@dataclass
class FitOptions:
    hypotheses: Tuple[str, ...] = ("legacy", "client", "zero")
    flavours: Tuple[str, ...] = FLAVOURS
    quantizations: Tuple[str, ...] = QUANTIZATIONS
    holdout_fraction: float = 0.3
    holdout_scenarios: Optional[Tuple[str, ...]] = None
    scenarios: Optional[Tuple[str, ...]] = None   # fit only these scenario labels
    seed: int = 0
    bootstrap: int = 40
    cv_folds: int = 5
    latent_iterations: int = 4
    ambiguity_units: int = 1
    fixed: Dict[str, float] = field(default_factory=dict)
    snap: bool = True
    exclude_degraded: bool = True
    # hits whose legacy residual still carries a non-restored knockback (known to one step only)
    exclude_uncertain_residual: bool = True
    # hits whose victim-position candidates all have prior 0 (e.g. a hit before the server had
    # processed any movement packet of the victim: its position is not among the candidates)
    exclude_implausible_position: bool = True
    candidate: Optional[str] = None             # --candidate FILE.py or reference name
    truth: Optional[Dict[str, float]] = None    # known tier-1 parameters (self-test)
    verbose: bool = False


@dataclass
class TierResult:
    tier: str
    name: str
    ok: bool
    exact_train: float = math.nan
    exact_test: float = math.nan
    exact_test_prior: float = math.nan
    n_train: int = 0
    n_test: int = 0
    params: Dict[str, float] = field(default_factory=dict)
    structure: Dict[str, Any] = field(default_factory=dict)
    intervals: Dict[str, Tuple[float, float]] = field(default_factory=dict)
    notes: List[str] = field(default_factory=list)
    details: Dict[str, Any] = field(default_factory=dict)
    predict: Optional[Callable[[HitTable, Optional[np.ndarray]], np.ndarray]] = None


@dataclass
class TierSpec:
    key: str
    name: str
    fit: Callable[[HitTable, FitOptions, Dict[str, Any]], TierResult]
    description: str = ""


TIERS: Dict[str, TierSpec] = {}


def register_tier(key: str, name: str, fit_fn: Callable[[HitTable, FitOptions, Dict[str, Any]], TierResult],
                  description: str = "") -> None:
    TIERS[key] = TierSpec(key, name, fit_fn, description)


# ------------------------------------------------------------------------------- design

class Design:
    """The hit table as arrays for one residual hypothesis: (n, J) per candidate, (n,) per hit."""

    def __init__(self, table: HitTable, hypothesis: str) -> None:
        self.table = table
        self.hypothesis = hypothesis
        n = len(table)
        J = max([len(c) for c in table.candidates] + [1])
        self.n, self.J = n, J
        shape = (n, J)
        self.cx = np.full(shape, np.nan)
        self.cz = np.full(shape, np.nan)
        self.cy = np.full(shape, np.nan)
        self.cg = np.zeros(shape, dtype=bool)
        self.rx = np.full(shape, np.nan)
        self.ry = np.full(shape, np.nan)
        self.rz = np.full(shape, np.nan)
        self.prior = np.full(shape, -1.0)
        self.valid = np.zeros(shape, dtype=bool)
        self.ext_age = np.full(shape, np.nan)
        self.r_uncertain = np.zeros(shape, dtype=bool)
        for i, cands in enumerate(table.candidates):
            for j, c in enumerate(cands):
                r = c["r"][hypothesis]
                self.cx[i, j], self.cy[i, j], self.cz[i, j] = c["x"], c["y"], c["z"]
                self.cg[i, j] = bool(c["onGround"])
                self.rx[i, j], self.ry[i, j], self.rz[i, j] = r
                self.prior[i, j] = c.get("prob") if c.get("prob") is not None else 0.0
                self.valid[i, j] = all(v == v for v in r)
                if c.get("external_kb_age") is not None:
                    self.ext_age[i, j] = c["external_kb_age"]
                self.r_uncertain[i, j] = bool(c.get("r_uncertain", False))
        col = table.column
        self.ax = col("attacker_x")
        self.az = col("attacker_z")
        self.yaw = col("attacker_yaw").astype(np.float32)
        self.sprint = col("attacker_sprint", bool)
        self.level = col("knockback_level", int)
        self.res = np.nan_to_num(col("knockback_resistance"), nan=0.0)
        self.target = np.stack([col("s12_x", int), col("s12_y", int), col("s12_z", int)], axis=1)
        self.degraded = col("degraded", bool)
        self.scenario = [r.get("scenario") for r in table.rows]
        pr = np.where(self.valid, self.prior, -2.0)
        self.prior_choice = np.argmax(pr, axis=1)
        self.usable = self.valid.any(axis=1)

    def inputs(self, choice: np.ndarray, idx: Optional[np.ndarray] = None) -> Inputs:
        if idx is None:
            idx = np.arange(self.n)
        ch = choice[idx]
        return Inputs(
            attacker_x=self.ax[idx], attacker_z=self.az[idx],
            victim_x=self.cx[idx, ch], victim_z=self.cz[idx, ch],
            yaw=self.yaw[idx], sprint=self.sprint[idx], level=self.level[idx],
            r_x=self.rx[idx, ch], r_y=self.ry[idx, ch], r_z=self.rz[idx, ch],
            on_ground=self.cg[idx, ch], resistance=self.res[idx],
        )

    def candidate_inputs(self, j: int, idx: np.ndarray) -> Inputs:
        return self.inputs(np.full(self.n, j, dtype=np.int64), idx)


def eligible(table: HitTable, design: Design, opts: FitOptions) -> np.ndarray:
    ok = design.usable.copy()
    if opts.exclude_degraded:
        ok &= ~design.degraded
    if opts.scenarios:
        ok &= np.array([s in opts.scenarios for s in design.scenario], dtype=bool)
    if opts.exclude_implausible_position:
        ok &= (design.prior.max(axis=1) > 0.0) | (design.J == 1)
    if opts.exclude_uncertain_residual:  # same split for every hypothesis
        ok &= ~design.r_uncertain[np.arange(design.n), design.prior_choice]
    # the server draws a random direction for |d|^2 < 1e-4: not reproducible
    x = design.inputs(design.prior_choice)
    ok &= ~models.degenerate(x)
    return ok


def exclusions(table: HitTable, design: Design, opts: FitOptions) -> Dict[str, int]:
    """How many hits each eligibility rule removes (for the report)."""
    n = design.n
    out = {"no usable residual": int((~design.usable).sum())}
    if opts.exclude_degraded:
        out["single-file (degraded) rows"] = int(design.degraded.sum())
    if opts.exclude_implausible_position:
        out["no plausible victim position"] = int(((design.prior.max(axis=1) <= 0.0) & (design.J > 1)).sum())
    if opts.exclude_uncertain_residual:
        out["residual still holds a non-restored knockback"] = int(design.r_uncertain[np.arange(n), design.prior_choice].sum())
    out["random direction (|d| < 0.01)"] = int(models.degenerate(design.inputs(design.prior_choice)).sum())
    return {k: v for k, v in out.items() if v}


def split(table: HitTable, design: Design, opts: FitOptions) -> Tuple[np.ndarray, np.ndarray]:
    ok = np.flatnonzero(eligible(table, design, opts))
    if opts.holdout_scenarios:
        test = np.array([i for i in ok if design.scenario[i] in opts.holdout_scenarios], dtype=np.int64)
        train = np.array([i for i in ok if design.scenario[i] not in opts.holdout_scenarios], dtype=np.int64)
        return train, test
    rng = random.Random(opts.seed)
    idx = list(ok)
    rng.shuffle(idx)
    n_test = int(round(len(idx) * opts.holdout_fraction))
    return np.array(sorted(idx[n_test:]), dtype=np.int64), np.array(sorted(idx[:n_test]), dtype=np.int64)


# ---------------------------------------------------------------------------- continuous fit

def _unpack(names: Sequence[str], theta: np.ndarray, base: Mapping[str, float]) -> Dict[str, float]:
    p = dict(base)
    for n, t in zip(names, theta):
        p[n] = (1.0 / t if t != 0 else math.inf) if n in FRICTIONS else float(t)
    return p


def _pack(names: Sequence[str], p: Mapping[str, float]) -> np.ndarray:
    return np.array([(1.0 / p[n] if p[n] not in (0.0, math.inf) else 0.0) if n in FRICTIONS else p[n]
                     for n in names], dtype=np.float64)


def _bounds(names: Sequence[str]) -> Tuple[np.ndarray, np.ndarray]:
    lo, hi = [], []
    for n in names:
        if n in FRICTIONS:
            lo.append(-20.0)
            hi.append(20.0)
        else:
            s = SPEC[n]
            lo.append(s.lower)
            hi.append(s.upper if math.isfinite(s.upper) else 50.0)
    return np.array(lo), np.array(hi)


def _units(x: Inputs, p: Mapping[str, float], flavour: str) -> np.ndarray:
    vx, vy, vz = models.predict(x, p, flavour)
    return np.stack([vx, vy, vz], axis=1) * UNIT


def band_residual(u: np.ndarray, lo: np.ndarray, hi: np.ndarray) -> np.ndarray:
    return np.where(u < lo, u - lo, np.where(u > hi, u - hi, 0.0))


def continuous_fit(x: Inputs, target: np.ndarray, start: Mapping[str, float], active: Sequence[str],
                   band: str = "trunc", flavour: str = "smooth", max_nfev: int = 300,
                   mode: str = "band") -> Dict[str, float]:
    """Least squares (soft-L1) of the active parameters on the quantization band of ``band``.

    ``mode="band"``: distance to the band plus a weak pull to its middle (precise, for snapping);
    ``mode="center"``: plain distance to the band middle (quantization acts as uniform noise, so
    resampling intervals from this estimator are calibrated; used by the bootstrap).
    """
    from scipy.optimize import least_squares
    names = list(active)
    if not names or len(x) == 0:
        return dict(start)
    lo, hi = models.quant_band(target, band)
    mid = 0.5 * (lo + hi)

    def resid(theta: np.ndarray) -> np.ndarray:
        u = _units(x, _unpack(names, theta, start), flavour)
        if mode == "center":
            out = (u - mid).ravel()
        else:
            rb = band_residual(u, lo, hi)
            out = np.concatenate([rb.ravel(), 0.05 * (u - mid).ravel()])
        return np.nan_to_num(out, nan=1e3, posinf=1e3, neginf=-1e3)

    theta0 = _pack(names, start)
    lb, ub = _bounds(names)
    theta0 = np.clip(theta0, lb + 1e-12, ub - 1e-12)
    sol = least_squares(resid, theta0, bounds=(lb, ub), loss="soft_l1", f_scale=1.0 if mode == "band" else 3.0,
                        x_scale="jac", max_nfev=max_nfev, method="trf")
    return _unpack(names, sol.x, start)


def jacobian(x: Inputs, p: Mapping[str, float], names: Sequence[str], flavour: str = "smooth") -> np.ndarray:
    """d(units)/d(theta) for the parameters ``names`` (frictions as their inverse), flattened."""
    theta = _pack(names, p)
    base = _units(x, _unpack(names, theta, p), flavour).ravel()
    cols = []
    for k in range(len(names)):
        step = 1e-6 * max(1.0, abs(theta[k]))
        t = theta.copy()
        t[k] += step
        cols.append((_units(x, _unpack(names, t, p), flavour).ravel() - base) / step)
    J = np.stack(cols, axis=1) if cols else np.zeros((base.size, 0))
    return np.nan_to_num(J)


def identifiable(x: Inputs, p: Mapping[str, float], candidates: Sequence[str], flavour: str = "smooth",
                 tol_rel: float = 1e-4) -> Tuple[List[str], Dict[str, str]]:
    """Greedy rank check in PRIORITY order: (kept parameters, {dropped: reason})."""
    J = jacobian(x, p, candidates, flavour)
    kept: List[int] = []
    dropped: Dict[str, str] = {}
    for k, name in enumerate(candidates):
        col = J[:, k]
        norm = np.linalg.norm(col)
        if norm < 1e-9:
            dropped[name] = "no hit depends on it"
            continue
        trial = kept + [k]
        M = J[:, trial] / np.linalg.norm(J[:, trial], axis=0)
        s = np.linalg.svd(M, compute_uv=False)
        if s[-1] < tol_rel:
            # aliased: name the earlier parameters it is collinear with
            coef, *_ = np.linalg.lstsq(J[:, kept], col, rcond=None) if kept else (np.zeros(0),)
            partners = [candidates[kept[i]] for i in np.flatnonzero(np.abs(coef) > 1e-6 * np.abs(coef).max())] if kept and len(coef) else []
            dropped[name] = "aliased with " + (", ".join(partners) if partners else "the other terms")
            continue
        kept.append(k)
    return [candidates[k] for k in kept], dropped


# ------------------------------------------------------------------------- breakpoint profile

def profile_vlimit(x: Inputs, target: np.ndarray, p: Mapping[str, float], band: str,
                   flavour: str = "smooth") -> float:
    """Grid profile of the vertical limit with the other parameters fixed (PLAN 16.4)."""
    lo, hi = models.quant_band(target[:, 1], band)
    q = dict(p)
    q["verticalLimit"] = math.inf
    uy = _units(x, q, flavour)[:, 1]
    # what is added after the cap: the extra vertical part
    q0 = dict(q)
    q0["extraVertical"] = 0.0
    uy0 = _units(x, q0, flavour)[:, 1]
    extra = uy - uy0
    obs = 0.5 * (lo + hi) - extra
    capped_like = obs < uy0 - 2.0
    if capped_like.sum() < 2:
        return math.inf
    cands = np.unique(np.round(obs[capped_like] * 2.0) / 2.0)
    if len(cands) > 400:
        cands = np.quantile(obs[capped_like], np.linspace(0, 1, 400))

    def cost(L: float) -> float:
        u = np.minimum(uy0, L) + extra
        r = band_residual(u, lo, hi)
        return float(np.sum(np.sqrt(1.0 + r * r) - 1.0))

    best_L, best_c = math.inf, cost(math.inf)
    for L in cands:
        c = cost(float(L))
        if c < best_c - 1.0:
            best_L, best_c = float(L), c
    return best_L / UNIT if math.isfinite(best_L) else math.inf


# ------------------------------------------------------------------------------ snapping

def exact_rate(x: Inputs, target: np.ndarray, p: Mapping[str, float], flavour: str, quant: str) -> float:
    if len(x) == 0:
        return math.nan
    got = models.predict_ints(x, p, flavour, quant)
    return float((got == target).all(axis=1).mean())


def snap_candidates(value: float, sigma: float, name: str, width: float = 0.0) -> List[float]:
    """Short decimals near ``value`` (and their float32 forms), shortest first. ``width``: how far
    the parameter can move before one quantization step changes (from the Jacobian)."""
    if not math.isfinite(value):
        return [value]
    width = max(6.0 * sigma, width, 2e-6 * max(1.0, abs(value)))
    out = {value}
    for d in range(0, 8):
        c = round(value, d)
        for v in (c, float(np.float32(c))):
            if abs(v - value) <= width:
                out.add(v)
        if name in FRICTIONS and value != 0:
            inv = round(1.0 / value, d)
            if inv != 0 and abs(1.0 / inv - value) <= width:
                out.add(1.0 / inv)
    return sorted(out, key=lambda v: (len(repr(v)), abs(v - value)))


def unit_widths(x: Inputs, p: Mapping[str, float], active: Sequence[str]) -> Dict[str, float]:
    """Per parameter: the change that moves the most sensitive hit by 1.5 quantization steps."""
    if not active or len(x) == 0:
        return {}
    J = jacobian(x, p, active)
    out = {}
    for k, n in enumerate(active):
        m = float(np.max(np.abs(J[:, k]))) if J.size else 0.0
        w = 1.5 / m if m > 0 else 0.0
        if n in FRICTIONS:
            c = 1.0 / p[n] if p[n] not in (0.0, math.inf) else 0.0
            w = w / (c * c) if c != 0 else 0.0
        out[n] = w
    return out


def snap(x: Inputs, target: np.ndarray, p: Mapping[str, float], active: Sequence[str], sigma: Mapping[str, float],
         flavour: str, quant: str, rounds: int = 3, widths: Optional[Mapping[str, float]] = None) -> Tuple[Dict[str, float], float]:
    """Coordinate search over snap candidates maximizing the exact rate."""
    cur = dict(p)
    if widths is None:
        widths = unit_widths(x, p, active)
    cands = {n: snap_candidates(p[n], sigma.get(n, 0.0), n, widths.get(n, 0.0)) for n in active}
    # start from the shortest candidate of each parameter
    trial = dict(cur)
    for n in active:
        trial[n] = cands[n][0]
    best = exact_rate(x, target, cur, flavour, quant)
    t_rate = exact_rate(x, target, trial, flavour, quant)
    if t_rate >= best:
        cur, best = trial, t_rate
    for _ in range(rounds):
        changed = False
        for n in active:
            for v in cands[n]:
                if v == cur[n]:
                    continue
                t = dict(cur)
                t[n] = v
                r = exact_rate(x, target, t, flavour, quant)
                if r > best + 1e-12:
                    cur, best, changed = t, r, True
        if not changed:
            break
    return cur, best


def exact_set_interval(x: Inputs, target: np.ndarray, p: Mapping[str, float], name: str, flavour: str,
                       quant: str, width: float, lose: int = 0) -> Tuple[float, float]:
    """The range of ``name`` (others fixed) over which no more than ``lose`` training hits stop
    being reproduced exactly: the parameter's uncertainty for exactly quantized data."""
    v0 = p[name]
    if not math.isfinite(v0) or len(x) == 0:
        return (v0, v0)
    base = models.predict_ints(x, p, flavour, quant)
    ok0 = (base == target).all(axis=1)
    need = int(ok0.sum()) - lose

    def good(v: float) -> bool:
        q = dict(p)
        q[name] = v
        got = models.predict_ints(x, q, flavour, quant)
        return int((got == target).all(axis=1).sum()) >= need

    step0 = max(width / 64.0, 1e-12 * max(1.0, abs(v0)))
    out = []
    for sign in (-1.0, 1.0):
        inside, step = 0.0, step0
        outside = None
        for _ in range(40):
            if good(v0 + sign * (inside + step)):
                inside += step
                step *= 2.0
            else:
                outside = inside + step
                break
        if outside is None:
            out.append(v0 + sign * inside)
            continue
        for _ in range(30):
            mid = 0.5 * (inside + outside)
            if good(v0 + sign * mid):
                inside = mid
            else:
                outside = mid
        out.append(v0 + sign * inside)
    return (out[0], out[1])


def shortest_in(lo: float, hi: float) -> List[float]:
    """Decimals with the fewest digits inside [lo, hi] (and their float32 forms), shortest first."""
    out: List[float] = []
    if not (math.isfinite(lo) and math.isfinite(hi)) or lo > hi:
        return out
    for d in range(0, 10):
        k = 10.0 ** d
        a = math.ceil(lo * k - 1e-9) / k
        if a <= hi:
            for v in (a, float(np.float32(a))):
                if lo <= v <= hi and v not in out:
                    out.append(v)
        if len(out) >= 4:
            break
    return out


def tidy(x: Inputs, target: np.ndarray, p: Mapping[str, float], active: Sequence[str], flavour: str, quant: str,
         widths: Mapping[str, float]) -> Dict[str, float]:
    """Moves each parameter to the shortest decimal of its exact-set interval when that keeps
    every training hit that was reproduced (e.g. a limit known only from below)."""
    cur = dict(p)
    need = int((models.predict_ints(x, cur, flavour, quant) == target).all(axis=1).sum())
    for n in active:
        lo, hi = exact_set_interval(x, target, cur, n, flavour, quant, widths.get(n, 0.0))
        w = max(10.0 * widths.get(n, 0.0), 0.01 * abs(cur[n]), 1e-9)
        lo, hi = max(lo, cur[n] - w), min(hi, cur[n] + w)
        for v in shortest_in(lo, hi):
            if v == cur[n]:
                break
            t = dict(cur)
            t[n] = v
            if int((models.predict_ints(x, t, flavour, quant) == target).all(axis=1).sum()) >= need:
                if len(repr(v)) < len(repr(cur[n])):
                    cur = t
                break
    return cur


def analytic_sigma(x: Inputs, p: Mapping[str, float], active: Sequence[str]) -> Dict[str, float]:
    """One-sigma parameter errors from quantization noise (1/sqrt(12) unit per component)."""
    if not active or len(x) == 0:
        return {}
    J = jacobian(x, p, active)
    try:
        cov = np.linalg.pinv(J.T @ J) / 12.0
    except np.linalg.LinAlgError:
        return {n: math.nan for n in active}
    out = {}
    for k, n in enumerate(active):
        s = math.sqrt(max(cov[k, k], 0.0))
        if n in FRICTIONS:
            c = 1.0 / p[n] if p[n] not in (0.0, math.inf) else 0.0
            s = s / (c * c) if c != 0 else math.inf
        out[n] = s
    return out


# ------------------------------------------------------------------------------- latent

def repick(design: Design, idx: np.ndarray, p: Mapping[str, float], flavour: str, quant: str,
           ambiguity: int = 1) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Per hit: the candidate with the lowest integer error (ties: higher prior), its error, and
    whether another candidate is within ``ambiguity`` units of it."""
    errs = np.full((len(idx), design.J), np.inf)
    for j in range(design.J):
        ok = design.valid[idx, j]
        if not ok.any():
            continue
        sub = idx[ok]
        got = models.predict_ints(design.candidate_inputs(j, sub), p, flavour, quant)
        e = np.abs(got - design.target[sub]).sum(axis=1).astype(np.float64)
        errs[np.flatnonzero(ok), j] = e
    score = errs - 1e-3 * np.maximum(design.prior[idx], 0.0)
    best = np.argmin(score, axis=1)
    best_err = errs[np.arange(len(idx)), best]
    srt = np.sort(errs, axis=1)
    second = srt[:, 1] if design.J > 1 else np.full(len(idx), np.inf)
    ambiguous = (second - best_err <= ambiguity) & (best_err > 0)
    choice = design.prior_choice.copy()
    choice[idx] = best
    return choice, best_err, ambiguous


# ------------------------------------------------------------------------------- tier 1

@dataclass
class _Fit1:
    hypothesis: str
    flavour: str
    quant: str
    params: Dict[str, float]
    continuous: Dict[str, float]
    active: List[str]
    dropped: Dict[str, str]
    sigma: Dict[str, float]
    choice: np.ndarray
    exact_train: float
    cost: float
    profile: Dict[str, float]


def _robust_cost(x: Inputs, target: np.ndarray, p: Mapping[str, float], flavour: str, quant: str) -> float:
    lo, hi = models.quant_band(target, quant)
    r = band_residual(_units(x, p, flavour), lo, hi)
    r = np.nan_to_num(r, nan=1e3)
    return float(np.sum(np.sqrt(1.0 + r * r) - 1.0))


def _fit_structure(design: Design, train: np.ndarray, opts: FitOptions,
                   choice: Optional[np.ndarray] = None) -> Optional[_Fit1]:
    """Tier 1 under one residual hypothesis, with the latent loop."""
    if len(train) < 3:
        return None
    choice = design.prior_choice.copy() if choice is None else choice.copy()
    candidates = [n for n in PRIORITY if n not in opts.fixed]
    base = dict(VANILLA)
    base.update(opts.fixed)
    best: Optional[_Fit1] = None
    for it in range(max(1, opts.latent_iterations)):
        x = design.inputs(choice, train)
        tgt = design.target[train]
        base_free = dict(base)
        base_free["verticalLimit"] = math.inf
        active, dropped = identifiable(x, base_free, candidates)
        fits: List[_Fit1] = []
        for family in sorted(set(BAND_FAMILY[q] for q in opts.quantizations)):
            p = dict(base_free)
            p = continuous_fit(x, tgt, p, active, band=family)
            vl = math.inf
            for _ in range(2):
                vl = profile_vlimit(x, tgt, p, family)
                p["verticalLimit"] = vl
                act = active + (["verticalLimit"] if math.isfinite(vl) else [])
                p = continuous_fit(x, tgt, p, act, band=family)
            act = active + (["verticalLimit"] if math.isfinite(p["verticalLimit"]) else [])
            sigma = analytic_sigma(x, p, act)
            widths = unit_widths(x, p, act)
            for flavour in opts.flavours:
                for quant in opts.quantizations:
                    if BAND_FAMILY[quant] != family:
                        continue
                    if opts.snap:
                        sp, rate = snap(x, tgt, p, act, sigma, flavour, quant, widths=widths)
                    else:
                        sp, rate = dict(p), exact_rate(x, tgt, p, flavour, quant)
                    cost = _robust_cost(x, tgt, sp, flavour, quant)
                    d = dict(dropped)
                    if not math.isfinite(p["verticalLimit"]):
                        d["verticalLimit"] = "no capped hits (limit above every vertical seen)"
                    fits.append(_Fit1(design.hypothesis, flavour, quant, sp, dict(p), list(act), d, sigma,
                                      choice.copy(), rate, cost, {}))
        fits.sort(key=lambda f: (-f.exact_train, f.cost))
        top = fits[0]
        top.profile = {"%s/%s" % (f.flavour, f.quant): f.exact_train for f in fits}
        new_choice, err, amb = repick(design, train, top.params, top.flavour, top.quant, opts.ambiguity_units)
        top.choice = choice.copy()
        if best is None or (top.exact_train, -top.cost) > (best.exact_train, -best.cost):
            best = top
        if np.array_equal(new_choice[train], choice[train]):
            break
        choice = new_choice
    return best


def _evaluate(design: Design, idx: np.ndarray, f: _Fit1, ambiguity: int) -> Dict[str, Any]:
    if len(idx) == 0:
        return {"exact": math.nan, "exact_prior": math.nan, "n": 0, "ambiguous": 0}
    choice, err, amb = repick(design, idx, f.params, f.flavour, f.quant, ambiguity)
    x_prior = design.inputs(design.prior_choice, idx)
    got_prior = models.predict_ints(x_prior, f.params, f.flavour, f.quant)
    exact_prior = float((got_prior == design.target[idx]).all(axis=1).mean())
    x = design.inputs(choice, idx)
    got = models.predict_ints(x, f.params, f.flavour, f.quant)
    diff = got - design.target[idx]
    return {
        "exact": float((err == 0).mean()), "exact_prior": exact_prior, "n": int(len(idx)),
        "ambiguous": int(amb.sum()), "choice": choice,
        "residual_units_mean_abs": [float(np.mean(np.abs(diff[:, k]))) for k in range(3)],
        "residual_units_max_abs": [int(np.max(np.abs(diff[:, k]))) for k in range(3)],
        "offset_picked": _offset_hist(design, idx, choice),
    }


def _offset_hist(design: Design, idx: np.ndarray, choice: np.ndarray) -> Dict[int, int]:
    out: Dict[int, int] = {}
    for i in idx:
        c = design.table.candidates[i]
        if not c:
            continue
        cc = c[int(choice[i])]
        off = cc.get("offset")
        off = cc["kind"] if cc.get("kind", "move") != "move" else (0 if off is None else int(off))
        out[off] = out.get(off, 0) + 1
    return dict(sorted(out.items(), key=lambda kv: (isinstance(kv[0], str), str(kv[0]) if isinstance(kv[0], str) else kv[0])))


def bootstrap(design: Design, train: np.ndarray, f: _Fit1, n: int, seed: int = 0) -> Dict[str, Tuple[float, float]]:
    """Percentile 95% intervals of the continuous estimates over hit resamples."""
    if n <= 0 or not f.active:
        return {}
    rng = np.random.default_rng(seed)
    band = BAND_FAMILY[f.quant]
    samples = {k: [] for k in f.active}
    for _ in range(n):
        b = rng.choice(train, size=len(train), replace=True)
        x = design.inputs(f.choice, b)
        p = continuous_fit(x, design.target[b], f.params, f.active, band=band, max_nfev=100, mode="center")
        for k in f.active:
            samples[k].append(p[k])
    out = {}
    for k, v in samples.items():
        a = np.array(v, dtype=np.float64)
        a = a[np.isfinite(a)]
        out[k] = (float(np.quantile(a, 0.025)), float(np.quantile(a, 0.975))) if len(a) else (math.nan, math.nan)
    return out


def cross_validate(design: Design, idx: np.ndarray, f: _Fit1, opts: FitOptions, folds: int) -> Dict[str, Any]:
    """k-fold exact-reproduction rate with the chosen structure (hypothesis, flavour, quantization,
    active set) refitted and re-snapped per fold."""
    if folds < 2 or len(idx) < folds * 3:
        return {}
    rng = random.Random(opts.seed + 17)
    order = list(idx)
    rng.shuffle(order)
    parts = [np.array(sorted(order[k::folds]), dtype=np.int64) for k in range(folds)]
    rates = []
    band = BAND_FAMILY[f.quant]
    for k in range(folds):
        test = parts[k]
        train = np.array(sorted(set(order) - set(test.tolist())), dtype=np.int64)
        x = design.inputs(f.choice, train)
        p = continuous_fit(x, design.target[train], f.continuous, f.active, band=band, max_nfev=150)
        sigma = analytic_sigma(x, p, f.active)
        sp, _ = snap(x, design.target[train], p, f.active, sigma, f.flavour, f.quant) if opts.snap else (p, 0)
        _, err, _ = repick(design, test, sp, f.flavour, f.quant, opts.ambiguity_units)
        rates.append(float((err == 0).mean()))
    return {"folds": folds, "exact_per_fold": rates, "exact_mean": float(np.mean(rates))}


def describe_params(p: Mapping[str, float], active: Sequence[str]) -> List[str]:
    lines = []
    for spec in PARAMS:
        v = p.get(spec.name, spec.vanilla)
        tag = "" if spec.name in active else " (held)"
        same = v == spec.vanilla
        lines.append("%-18s %-7s %.10g%s%s" % (spec.name, spec.symbol, v,
                                               "" if same else "   vanilla %.10g" % spec.vanilla, tag))
    return lines


def fit_tier1(table: HitTable, opts: FitOptions, context: Dict[str, Any]) -> TierResult:
    per_hyp: Dict[str, Any] = {}
    best: Optional[Tuple[_Fit1, Design, np.ndarray, np.ndarray]] = None
    for hyp in opts.hypotheses:
        design = Design(table, hyp)
        train, test = split(table, design, opts)
        if len(train) < 5:
            per_hyp[hyp] = {"n_train": int(len(train)), "skipped": "fewer than 5 usable hits"}
            continue
        f = _fit_structure(design, train, opts)
        if f is None:
            continue
        per_hyp[hyp] = {"n_train": int(len(train)), "exact_train": f.exact_train, "cost": f.cost,
                        "flavour": f.flavour, "quantization": f.quant}
        if best is None or (f.exact_train, -f.cost) > (best[0].exact_train, -best[0].cost):
            best = (f, design, train, test)
    if best is None:
        return TierResult("1", "vanilla family", False, notes=["no hypothesis had enough usable hits"],
                          details={"hypotheses": per_hyp})
    f, design, train, test = best
    ev_train = _evaluate(design, train, f, opts.ambiguity_units)
    ev_test = _evaluate(design, test, f, opts.ambiguity_units)
    x_tr = design.inputs(ev_train["choice"], train)
    widths = unit_widths(x_tr, f.params, f.active)
    if opts.snap:
        f.params = tidy(x_tr, design.target[train], f.params, f.active, f.flavour, f.quant, widths)
        ev_train = _evaluate(design, train, f, opts.ambiguity_units)
        ev_test = _evaluate(design, test, f, opts.ambiguity_units)
    intervals = bootstrap(design, train, f, opts.bootstrap, opts.seed)
    exact_set = {n: exact_set_interval(x_tr, design.target[train], f.params, n, f.flavour, f.quant, widths.get(n, 0.0))
                 for n in f.active}
    cv = cross_validate(design, np.concatenate([train, test]), f, opts, opts.cv_folds) if opts.cv_folds else {}
    notes = []
    for name, why in f.dropped.items():
        notes.append("%s held at %.10g: %s" % (name, f.params.get(name, VANILLA[name]), why))
    res = TierResult(
        tier="1", name="vanilla family", ok=bool(ev_test["exact"] >= 0.99 if ev_test["n"] else ev_train["exact"] >= 0.99),
        exact_train=ev_train["exact"], exact_test=ev_test["exact"], exact_test_prior=ev_test["exact_prior"],
        n_train=int(len(train)), n_test=int(len(test)), params=dict(f.params),
        structure={"hypothesis": f.hypothesis, "flavour": f.flavour, "quantization": f.quant,
                   "active": list(f.active), "dropped": dict(f.dropped)},
        intervals=intervals, notes=notes,
        details={"hypotheses": per_hyp, "quantization_profile": f.profile, "continuous": f.continuous,
                 "sigma": f.sigma, "train": {k: v for k, v in ev_train.items() if k != "choice"},
                 "test": {k: v for k, v in ev_test.items() if k != "choice"}, "cv": cv,
                 "train_idx": train, "test_idx": test, "exact_set": exact_set,
                 "excluded": exclusions(table, design, opts)},
    )

    def _predict(tab: HitTable, idx: Optional[np.ndarray] = None, _f=f) -> np.ndarray:
        d = Design(tab, _f.hypothesis)
        ii = np.arange(d.n) if idx is None else idx
        ch, _, _ = repick(d, ii, _f.params, _f.flavour, _f.quant)
        return models.predict_ints(d.inputs(ch, ii), _f.params, _f.flavour, _f.quant)

    res.predict = _predict
    if opts.truth:
        both = np.concatenate([train, test])
        ch, _, _ = repick(design, both, f.params, f.flavour, f.quant)
        x_all = design.inputs(ch, both)
        base_ints = models.predict_ints(x_all, f.params, f.flavour, f.quant)
        equivalent = {}
        for spec in PARAMS:
            t = opts.truth.get(spec.name, spec.vanilla)
            q = dict(f.params)
            q[spec.name] = t
            equivalent[spec.name] = bool(np.array_equal(models.predict_ints(x_all, q, f.flavour, f.quant), base_ints))
        res.details["truth"] = compare_truth(res, opts.truth, equivalent)
        tp = dict(VANILLA)
        tp.update(opts.truth)
        res.details["truth"]["_summary"]["truth_exact_rate"] = float(
            (models.predict_ints(x_all, tp, f.flavour, f.quant) == design.target[both]).all(axis=1).mean())
        res.details["truth"]["_summary"]["jointly_equivalent"] = bool(np.array_equal(
            models.predict_ints(x_all, tp, f.flavour, f.quant), base_ints))
        res.details["truth"]["_combinations"] = {
            k: (v, combinations(tp)[k]) for k, v in combinations(f.params).items()}
    return res


def combinations(p: Mapping[str, float]) -> Dict[str, float]:
    """The products the data identifies when the extra-power parameters are aliased."""
    return {
        "extra per knockback level (not sprinting) = eH/kbDiv": p["extraHorizontal"] / p["knockbackDivisor"],
        "extra per knockback level (sprinting) = eH*sH/kbDiv": p["extraHorizontal"] * p["sprintHorizontal"] / p["knockbackDivisor"],
        "sprint extra = eH*sH*sprintPower": p["extraHorizontal"] * p["sprintHorizontal"] * p["sprintExtraPower"],
        "extra vertical when sprinting = eV*sV": p["extraVertical"] * p["sprintVertical"],
        "base horizontal on ground = h*gH": p["horizontal"] * p["groundHorizontal"],
        "base vertical on ground = v*gV": p["vertical"] * p["groundVertical"],
    }


def compare_truth(res: TierResult, truth: Mapping[str, float],
                  equivalent: Optional[Mapping[str, bool]] = None) -> Dict[str, Any]:
    """Parameter error against known values, interval coverage, exact equality after snapping.

    ``equivalent[name]``: putting the true value in place of the fitted one changes no predicted
    integer on the data, i.e. the data cannot tell the two apart (e.g. 0.4 and 0.4F).
    """
    out: Dict[str, Any] = {}
    exact_set = res.details.get("exact_set") or {}
    active = res.structure.get("active", [])
    for spec in PARAMS:
        t = truth.get(spec.name, spec.vanilla)
        fitted = res.params.get(spec.name, spec.vanilla)
        ci = res.intervals.get(spec.name)
        cont = (res.details.get("continuous") or {}).get(spec.name)
        entry = {"true": t, "fitted": fitted, "error": (fitted - t) if math.isfinite(fitted) and math.isfinite(t) else
                 (0.0 if fitted == t else math.inf), "exact": fitted == t, "active": spec.name in active}
        if cont is not None:
            entry["continuous"] = cont
        if equivalent is not None:
            entry["equivalent"] = bool(equivalent.get(spec.name))
        if ci is not None:
            entry["ci"] = ci
            entry["covered"] = bool(ci[0] <= t <= ci[1]) if math.isfinite(t) else None
        es = exact_set.get(spec.name)
        if es is not None:
            entry["exact_set"] = es
            entry["in_exact_set"] = bool(es[0] <= t <= es[1]) if math.isfinite(t) else None
        out[spec.name] = entry
    relevant = [k for k, e in out.items() if e["active"] or e["true"] != SPEC[k].vanilla]
    fitted_rel = [k for k in relevant if out[k]["active"]]
    out["_summary"] = {
        "all_exact": all(out[k]["exact"] for k in relevant),
        "all_equivalent": all(out[k]["exact"] or out[k].get("equivalent", False) for k in relevant),
        "held": [k for k in relevant if not out[k]["active"]],
        "exact_set_coverage": _ratio([out[k].get("in_exact_set") for k in fitted_rel if out[k].get("in_exact_set") is not None]),
        "max_abs_error": max([abs(out[k]["error"]) for k in fitted_rel if math.isfinite(out[k]["error"])] or [0.0]),
        "coverage": _ratio([out[k].get("covered") for k in fitted_rel if out[k].get("covered") is not None]),
        "relevant": relevant,
    }
    return out


def _ratio(values: Sequence[bool]) -> float:
    return float(sum(1 for v in values if v) / len(values)) if values else math.nan


# ------------------------------------------------------------------------ candidate tier (4)

def fit_candidate(table: HitTable, opts: FitOptions, context: Dict[str, Any]) -> TierResult:
    """PLAN 16.7: fit the free parameters of a hand-written candidate (reference signature)."""
    from scipy.optimize import least_squares
    cand = models.load_candidate(opts.candidate) if isinstance(opts.candidate, str) else opts.candidate
    quant_options = [cand.wire] if cand.wire else list(opts.quantizations)
    free = [k for k in cand.free if k not in opts.fixed]

    def ints(x: Inputs, p: Mapping[str, object], quant: str) -> np.ndarray:
        return cand.ints(x, p, quant)

    # residual hypothesis and quantization with the defaults: "is this server just <candidate>?"
    best_key = None
    per_hyp: Dict[str, Dict[str, float]] = {}
    for hyp in opts.hypotheses:
        d = Design(table, hyp)
        tr, te = split(table, d, opts)
        if len(tr) < 3:
            continue
        xt = d.inputs(d.prior_choice, tr)
        rates = {q: float((ints(xt, cand.defaults, q) == d.target[tr]).all(axis=1).mean()) for q in quant_options}
        per_hyp[hyp] = rates
        q = max(rates, key=rates.get)
        key = (rates[q], hyp == context.get("hypothesis"), -opts.hypotheses.index(hyp))
        if best_key is None or key > best_key[0]:
            best_key = (key, hyp, q, d, tr, te)
    if best_key is None:
        return TierResult("candidate", cand.name, False, notes=["too few usable hits"])
    _, hyp, quant, design, train, test = best_key
    default_rates = per_hyp[hyp]
    choice = design.prior_choice
    x_tr = design.inputs(choice, train)
    tgt = design.target[train]
    params: Dict[str, object] = dict(cand.defaults)
    if free and default_rates[quant] < 0.999:
        lo, hi = models.quant_band(tgt, quant)
        sub = train if len(train) <= 400 else np.array(sorted(random.Random(opts.seed).sample(list(train), 400)))
        x_sub = design.inputs(choice, sub)
        lo_s, hi_s = models.quant_band(design.target[sub], quant)

        names_all = list(free)
        cur_names = {"n": names_all}

        def resid(theta: np.ndarray) -> np.ndarray:
            p = dict(cand.defaults)
            p.update({k: float(t) for k, t in zip(cur_names["n"], theta)})
            vx, vy, vz, _ = cand.velocities(x_sub, p)
            u = np.stack([vx, vy, vz], axis=1) * UNIT
            r = band_residual(u, lo_s, hi_s)
            return np.nan_to_num(np.concatenate([r.ravel(), 0.05 * (u - 0.5 * (lo_s + hi_s)).ravel()]), nan=1e3)

        theta0 = np.array([float(cand.defaults[k]) for k in free])
        # parameters that change no velocity on these hits are left at their defaults
        r0 = resid(theta0)
        effective = []
        cols = []
        for k in range(len(free)):
            t = theta0.copy()
            h = 1e-3 * max(1.0, abs(t[k]))
            t[k] = t[k] + h
            col = (resid(t) - r0) / h
            if np.max(np.abs(col)) <= 1e-6:
                continue
            trial = cols + [col]
            M = np.stack(trial, axis=1)
            M = M / np.linalg.norm(M, axis=0)
            sv = np.linalg.svd(M, compute_uv=False)
            if sv[-1] < 1e-3:
                continue  # aliased with earlier parameters (DEFAULTS order): held
            cols.append(col)
            effective.append(k)
        held = [free[k] for k in range(len(free)) if k not in effective]
        free = [free[k] for k in effective]
        theta0 = theta0[effective]
        cur_names["n"] = free

        def resid_eff(theta: np.ndarray) -> np.ndarray:
            return resid(theta)

        sol = least_squares(resid_eff, theta0, loss="soft_l1", f_scale=1.0, diff_step=1e-4,
                            max_nfev=60 * (len(free) + 1)) if free else None
        if held:
            context.setdefault("candidate_held", held)
        if sol is None:
            sol = type("S", (), {"x": theta0})()
        params.update({k: float(t) for k, t in zip(free, sol.x)})
        # snap (coordinate search with the per-hit candidate, so keep it short)
        cur = dict(params)
        best = float((ints(x_sub, cur, quant) == design.target[sub]).all(axis=1).mean())
        trial = dict(cur)
        for k in free:
            trial[k] = snap_candidates(float(cur[k]), 0.0, k, 2e-3 * max(1.0, abs(float(cur[k]))))[0]
        r = float((ints(x_sub, trial, quant) == design.target[sub]).all(axis=1).mean())
        if r >= best:
            cur, best = trial, r
        for _ in range(2):
            for k in free:
                for v in snap_candidates(float(cur[k]), 0.0, k, 2e-3 * max(1.0, abs(float(cur[k]))))[:8]:
                    t = dict(cur)
                    t[k] = v
                    r = float((ints(x_sub, t, quant) == design.target[sub]).all(axis=1).mean())
                    if r > best:
                        cur, best = t, r
        params = cur
    rate_train = float((ints(x_tr, params, quant) == tgt).all(axis=1).mean())
    rate_test = math.nan
    if len(test):
        rate_test = float((ints(design.inputs(choice, test), params, quant) == design.target[test]).all(axis=1).mean())
    res = TierResult("candidate", cand.name, bool((rate_test if len(test) else rate_train) >= 0.99),
                     exact_train=rate_train, exact_test=rate_test, exact_test_prior=rate_test,
                     n_train=int(len(train)), n_test=int(len(test)),
                     params={k: params[k] for k in free},
                     structure={"hypothesis": hyp, "quantization": quant, "free": free},
                     notes=["held at their defaults (no effect, or aliased with earlier parameters): %s"
                            % ", ".join(context["candidate_held"])] if context.get("candidate_held") else [],
                     details={"default_exact_train": default_rates, "default_exact_by_hypothesis": per_hyp})
    return res


def _stub(tier: str, name: str, module: str) -> Callable[[HitTable, FitOptions, Dict[str, Any]], TierResult]:
    def fn(table: HitTable, opts: FitOptions, context: Dict[str, Any]) -> TierResult:
        return TierResult(tier, name, False, notes=["not implemented yet (%s, phase 9b part B)" % module])
    return fn


register_tier("1", "vanilla family (PLAN 16.4)", fit_tier1)
register_tier("2", "regimes (PLAN 16.5)", _stub("2", "regimes", "analysis/regimes.py"))
register_tier("3", "sparse terms (PLAN 16.6)", _stub("3", "sparse terms", "analysis/terms.py"))
register_tier("candidate", "hand-written candidate (PLAN 16.7)", fit_candidate)

# Tiers 2 and 3 replace their stubs when their modules exist.
for _mod in ("regimes", "terms"):
    try:
        __import__("analysis." + _mod)
    except ImportError:
        pass


def run(table: HitTable, tiers: Sequence[str] = ("1",), opts: Optional[FitOptions] = None) -> List[TierResult]:
    """Runs the tiers in order. With ``tiers=("all",)`` every registered numeric tier runs; else
    a later tier is skipped once one reproduces held-out hits (exact >= 99%)."""
    opts = opts or FitOptions()
    run_all = "all" in tiers
    keys = [k for k in ("1", "2", "3") if run_all or k in tiers]
    context: Dict[str, Any] = {"results": []}
    out: List[TierResult] = []
    for k in keys:
        if not run_all and out and out[-1].ok:
            break
        r = TIERS[k].fit(table, opts, context)
        out.append(r)
        context["results"].append(r)
        if k == "1" and r.structure.get("hypothesis"):
            context["hypothesis"] = r.structure["hypothesis"]
    if opts.candidate:
        out.append(TIERS["candidate"].fit(table, opts, context))
    return out


# ------------------------------------------------------------------------------ reports

def format_result(r: TierResult) -> str:
    lines = ["tier %s: %s  -  %s" % (r.tier, r.name, "RECOVERED" if r.ok else "not recovered")]
    lines.append("  exact reproduction: train %s (%d hits), held-out %s (%d hits; with the prior victim position %s)"
                 % (_pct(r.exact_train), r.n_train, _pct(r.exact_test), r.n_test, _pct(r.exact_test_prior)))
    s = r.structure
    if s:
        lines.append("  structure: " + ", ".join("%s=%s" % (k, v) for k, v in s.items()
                                                  if k not in ("active", "dropped") and not isinstance(v, (dict, list))
                                                  and not (isinstance(v, str) and "=" in v)))
    if r.tier == "1" and r.params:
        for line in describe_params(r.params, s.get("active", [])):
            name = line.split()[0]
            ci = r.intervals.get(name)
            es = (r.details.get("exact_set") or {}).get(name)
            lines.append("    " + line + ("   exact-set %s" % _interval(es, r.params.get(name)) if es else "")
                         + ("   bootstrap 95%% CI [%.8g, %.8g]" % ci if ci else ""))
    elif r.params and not r.details.get("text"):
        for k, v in r.params.items():
            lines.append("    %-20s %.10g" % (k, v))
    d = r.details
    if d.get("text"):
        lines.append(d["text"])
    if d.get("quantization_profile"):
        prof = sorted(d["quantization_profile"].items(), key=lambda kv: -kv[1])
        lines.append("  flavour/quantization (train exact): " + ", ".join("%s %s" % (k, _pct(v)) for k, v in prof))
    if d.get("hypotheses"):
        def _hyp(v: Dict[str, Any]) -> str:
            if "exact_train" in v:
                return _pct(v["exact_train"])
            if "cv_miss_rate_single_stage" in v:
                return "held-out miss rate %s (single stage)" % _pct(v["cv_miss_rate_single_stage"])
            return v.get("skipped", "?")
        lines.append("  residual hypotheses (train exact): " + ", ".join(
            "%s %s" % (k, _hyp(v)) for k, v in d["hypotheses"].items()))
    if d.get("test"):
        t = d["test"]
        if t.get("n"):
            lines.append("  held-out residuals (units of 1/8000): mean |e| x/y/z %s, max %s; ambiguous victim position %d; offsets picked %s"
                         % (["%.3f" % v for v in t["residual_units_mean_abs"]], t["residual_units_max_abs"],
                            t["ambiguous"], t["offset_picked"]))
    if d.get("excluded"):
        lines.append("  not fitted: " + ", ".join("%s %d" % kv for kv in d["excluded"].items()))
    if d.get("cv"):
        lines.append("  %d-fold CV exact: %s (folds %s)" % (d["cv"]["folds"], _pct(d["cv"]["exact_mean"]),
                                                          ", ".join(_pct(v) for v in d["cv"]["exact_per_fold"])))
    if d.get("truth"):
        sm = d["truth"]["_summary"]
        lines.append("  against the known answer: constants exact %s, exact or indistinguishable on the data %s, "
                     "max |error| %.3g, true value inside the exact-set interval %s, inside the bootstrap CI %s"
                     % (sm["all_exact"], sm["all_equivalent"], sm["max_abs_error"], _pct(sm["exact_set_coverage"]),
                        _pct(sm["coverage"])))
        lines.append("  the true parameters reproduce %s of these hits; fitted and true parameters give identical integers on every hit: %s"
                     % (_pct(sm.get("truth_exact_rate", math.nan)), sm.get("jointly_equivalent")))
        if sm.get("held"):
            lines.append("  held (not separable with these data): %s; identified combinations (fitted / true):" % ", ".join(sm["held"]))
            for k, (a, b) in d["truth"].get("_combinations", {}).items():
                lines.append("    %-55s %.8g / %.8g" % (k, a, b))
        for k in sm["relevant"]:
            e = d["truth"][k]
            state = "exact" if e["exact"] else ("error %.3g (indistinguishable on the data)" % e["error"]
                                                 if e.get("equivalent") else "error %.3g" % e["error"])
            lines.append("    %-18s true %.10g fitted %.10g %s%s%s" % (
                k, e["true"], e["fitted"], state,
                ("  exact-set %s" % ("covers" if e.get("in_exact_set") else "misses")) if e.get("in_exact_set") is not None else "",
                ("  CI %s" % ("covers" if e.get("covered") else "misses")) if e.get("covered") is not None else ""))
    for n in r.notes:
        lines.append("  note: " + n)
    return "\n".join(lines)


def _interval(es: Tuple[float, float], v: Optional[float]) -> str:
    lo, hi = es
    far = 1e3 * max(abs(v or 0.0), 1.0)
    if v is not None and hi - v > far:
        return "[%.10g, unbounded)" % lo
    if v is not None and v - lo > far:
        return "(unbounded, %.10g]" % hi
    return "[%.10g, %.10g]" % (lo, hi)


def _pct(v: float) -> str:
    return "n/a" if v is None or (isinstance(v, float) and math.isnan(v)) else "%.1f%%" % (100.0 * v)


# ------------------------------------------------------------------------------ coverage

def coverage(table: HitTable, hypothesis: str = "legacy") -> str:
    """What the data covers, which terms and conditions it can separate, and which controlled
    scenarios of PLAN 16.10 would fill the gaps."""
    from . import features as F
    d = Design(table, hypothesis)
    ok = d.usable & ~d.degraded
    if not ok.any() and d.usable.any():
        ok = d.usable.copy()  # single-file table: describe the degraded rows
    x = d.inputs(d.prior_choice)
    lines = ["coverage (%d hits, %d usable under %s residuals%s)" % (
        d.n, int(ok.sum()), hypothesis, ", single-file rows" if d.degraded[ok].all() and ok.any() else "")]
    hints: List[str] = []

    def count(mask, label):
        k = int((mask & ok).sum())
        lines.append("  %-42s %d" % (label, k))
        return k

    g = x.on_ground
    n_ground = count(g, "victim on ground")
    n_air = count(~g, "victim airborne")
    n_sprint = count(d.sprint, "attacker sprinting (server)")
    n_walk = count(~d.sprint, "attacker not sprinting")
    levels = sorted(set(d.level[ok].tolist()))
    for lv in levels:
        count(d.level == lv, "knockback level %d" % lv)
    count((d.level > 0) & d.sprint, "knockback > 0 and sprinting")
    ry = x.r_y
    n_rise = count(ry > 0, "victim rising (r.y > 0)")
    rh = np.hypot(np.nan_to_num(x.r_x), np.nan_to_num(x.r_z))
    n_move = count(rh > 0.01, "victim moving horizontally (|r_h| > 0.01)")
    dist = np.hypot(x.attacker_x - x.victim_x, x.attacker_z - x.victim_z)
    bins = 0
    for a, b in ((0, 1.5), (1.5, 2.5), (2.5, 3.5), (3.5, 99)):
        bins += count((dist >= a) & (dist < b), "distance [%.1f, %.1f)" % (a, b)) >= 5
    combo = table.column("combo_index")
    tsh = table.column("ticks_since_previous_hit")
    n_combo = count(np.nan_to_num(combo) > 0, "hit index in a combo > 0")
    vals = tsh[ok & np.isfinite(tsh)]
    lines.append("  %-42s %s" % ("ticks since previous hit (range)", "%d-%d" % (vals.min(), vals.max()) if len(vals) else "none"))
    for name in ("victim_blocking", "victim_sneaking"):
        count(table.column(name, bool), name.replace("_", " "))
    count(d.res > 0, "victim with knockback resistance")
    sc: Dict[Any, int] = {}
    for i in np.flatnonzero(ok):
        sc[d.scenario[i]] = sc.get(d.scenario[i], 0) + 1
    lines.append("  scenarios: %s" % (", ".join("%s %d" % (k, v) for k, v in sc.items()) or "none"))
    idx = np.flatnonzero(ok)
    if len(idx) >= 3:
        p = dict(VANILLA)
        p["verticalLimit"] = math.inf
        kept, dropped = identifiable(d.inputs(d.prior_choice, idx), p, list(PRIORITY))
        lines.append("  separable tier-1 terms: " + ", ".join(kept))
        for k, why in dropped.items():
            lines.append("  cannot be told apart: %s (%s)" % (k, why))
        capped = int(((ry / 2.0 + 0.4) > 0.4)[idx].sum())
        lines.append("  hits that would reach a vanilla vertical limit: %d" % capped)
        rows = F.build(d, idx, d.prior_choice, "legacy")
        lx, lz = rows.vec["look"]
        dx, dz = rows.vec["dh"]
        dot = -(lx * dx + lz * dz)  # look along -d^ when the attacker faces the victim
        ang = np.degrees(np.arccos(np.clip(np.nan_to_num(dot), -1, 1)))
        lines.append("  look vs attacker->victim direction: median %.1f deg, 90%% within %.1f deg"
                     % (np.median(ang), np.quantile(ang, 0.9)))
        if np.quantile(ang, 0.9) < 3.0:
            hints.append("the attacker always looks straight at the victim: position-based and look-based "
                         "terms cannot be told apart (scenario 3: fixed yaw offsets)")
        single = [name for name, (v, kind) in rows.cond.items()
                  if len(np.unique(v[np.isfinite(v)])) < 2]
        if single:
            lines.append("  conditions with a single value (tier 2 cannot test whether they switch the formula): "
                         + ", ".join(single))
    if n_ground < 10 or n_air < 10:
        hints.append("few %s hits: scenario 1 (both standing) / 7 (victim jumping)" % ("on-ground" if n_ground < 10 else "airborne"))
    if n_rise < 10:
        hints.append("few rising-victim hits: the vertical limit cannot be measured (scenario 7)")
    if n_sprint < 10 or n_walk < 10:
        hints.append("%s missing: scenario 4 (fresh sprint each hit) and scenario 1" % ("sprint hits" if n_sprint < 10 else "hits without sprint"))
    if len(levels) < 2:
        hints.append("one knockback level only: the enchantment term is not separable (scenario 6)")
    if bins < 2:
        hints.append("one distance range only: distance-dependent terms cannot be found (scenario 2)")
    if n_move < 10:
        hints.append("victim never moves horizontally: horizontal residual terms (friction) not separable (scenario 8)")
    if n_combo < 10 or len(vals) < 10 or (len(vals) and vals.max() - vals.min() < 6):
        hints.append("little variation in hit cadence / combo index: invulnerability window and combo scaling (scenarios 9, 10)")
    if not table.column("victim_blocking", bool)[ok].any():
        hints.append("no hits on a blocking or sneaking victim (scenario 12)")
    if not (d.res[ok] > 0).any():
        hints.append("no knockback resistance (scenario 14)")
    if hints:
        lines.append("  missing scenarios (PLAN 16.10):")
        lines += ["    - " + h for h in hints]
    return "\n".join(lines)


__all__ = ["FitOptions", "TierResult", "TierSpec", "TIERS", "register_tier", "Design", "split", "eligible",
           "continuous_fit", "identifiable", "profile_vlimit", "snap", "snap_candidates", "exact_rate",
           "repick", "bootstrap", "cross_validate", "fit_tier1", "fit_candidate", "run", "format_result",
           "coverage", "compare_truth"]
