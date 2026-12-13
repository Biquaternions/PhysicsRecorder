"""Shared building blocks of tiers 2 and 3 (PLAN.md 16.5, 16.6): per-hit feature arrays, linear
group models with a profiled vertical cap, quantization-aware robust fitting, snapping of
coefficients on the exact-reproduction rate, and readable formulas.

A *group* is either the horizontal pair (x and z share every coefficient: each horizontal term is
a 2-vector such as ``r_h``, ``d^`` or ``look = (-sin yaw, cos yaw)`` times scalar modulators, so a
model is rotation-equivariant like every server formula) or the vertical component (scalar terms,
optionally capped: ``min(pre, L) + post`` or ``min(pre + post, L)``).

Feature values are computed with the arithmetic of a server family (models.FLAVOURS): the
attacker-victim length as a float ``MathHelper.sqrt`` (legacy) or a double (modern), and the look
vector from the sine table of that family on the server's yaw. Sums of terms are evaluated in
double, so a recovered formula can differ from the server in the last bits of a float32 product;
that changes one quantization step on well under 1% of hits.

numpy only.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from . import models

UNIT = 8000.0
BAND_FAMILY = {"trunc": "trunc", "lp_trunc": "trunc", "round": "round", "lp_round": "round"}
TOL_UNITS = 0.3          # a row counts as explained if its band residual is within this (1/8000)

# Vector bases of horizontal terms and their readable names.
VECTORS = {
    "r": "r_h", "dh": "d^", "d": "d", "look": "look", "look_perp": "look_perp", "dh_perp": "d^_perp",
    "prev": "prev_h",
}
# Scalars that gate or scale a term.
SCALARS_DISCRETE = ("sprint", "extra", "ground", "air", "level", "lvl_pos", "blocking", "sneaking")
SCALAR_NAMES = {
    "one": "1", "sprint": "[sprinting]", "extra": "[extra]", "ground": "[on ground]", "air": "[airborne]",
    "level": "kbLevel", "lvl_pos": "[kbLevel>0]", "dist": "|d|", "inv_dist": "1/|d|", "dist2": "|d|^2",
    "ry": "r.y", "rel_height": "dy", "combo": "comboIndex", "tsh": "ticksSincePrevHit",
    "resist": "kbResistance", "rh_len": "|r_h|", "r_dot_dh": "(r_h.d^)", "r_dot_look": "(r_h.look)",
    "blocking": "[blocking]", "sneaking": "[sneaking]", "airticks": "ticksAirborne", "prev": "prev_y",
}


# ------------------------------------------------------------------------------- features

@dataclass
class Rows:
    """Per-hit feature arrays for one residual hypothesis, flavour and victim-candidate choice."""

    n: int
    vec: Dict[str, Tuple[np.ndarray, np.ndarray]]
    sca: Dict[str, np.ndarray]
    cond: Dict[str, Tuple[np.ndarray, str]]
    target: np.ndarray            # (n, 3) int
    flavour: str
    _cache: Dict[str, np.ndarray] = field(default_factory=dict)

    def scalar(self, name: str) -> np.ndarray:
        """A scalar by name, including derived ones: ``relu(dist-2.5)``, ``min(dist,3)``, ``a*b``."""
        if name in self.sca:
            return self.sca[name]
        if name in self._cache:
            return self._cache[name]
        if "*" in name:
            out = np.ones(self.n)
            for part in name.split("*"):
                out = out * self.scalar(part)
        else:
            m = re.fullmatch(r"relu\((\w+)-([-0-9.e]+)\)", name)
            k = re.fullmatch(r"min\((\w+),([-0-9.e]+)\)", name)
            if m:
                out = np.maximum(self.scalar(m.group(1)) - float(m.group(2)), 0.0)
            elif k:
                out = np.minimum(self.scalar(k.group(1)), float(k.group(2)))
            else:
                raise KeyError("unknown scalar feature %r" % name)
        self._cache[name] = out
        return out

    def take(self, idx: np.ndarray) -> "Rows":
        return Rows(len(idx), {k: (a[idx], b[idx]) for k, (a, b) in self.vec.items()},
                    {k: v[idx] for k, v in self.sca.items()},
                    {k: (v[idx], kind) for k, (v, kind) in self.cond.items()}, self.target[idx], self.flavour)

    def with_prev(self, prev: Tuple[np.ndarray, np.ndarray, np.ndarray]) -> "Rows":
        r = Rows(self.n, dict(self.vec), dict(self.sca), self.cond, self.target, self.flavour)
        r.vec["prev"] = (prev[0], prev[2])
        r.sca["prev"] = prev[1]
        return r


def _row_values(table, idx: np.ndarray, name: str) -> np.ndarray:
    out = np.full(len(idx), np.nan)
    for k, i in enumerate(idx):
        v = table.rows[i].get(name)
        if v is None:
            continue
        try:
            out[k] = float(v)
        except (TypeError, ValueError):
            continue
    return out


def build(design, idx: np.ndarray, choice: np.ndarray, flavour: str) -> Rows:
    """Features of the hits ``idx`` with victim candidate ``choice[idx]`` (fit.Design arrays)."""
    idx = np.asarray(idx, dtype=np.int64)
    ch = choice[idx]
    rx, ry, rz = design.rx[idx, ch], design.ry[idx, ch], design.rz[idx, ch]
    vx, vz, vy = design.cx[idx, ch], design.cz[idx, ch], design.cy[idx, ch]
    ground = design.cg[idx, ch]
    d0 = design.ax[idx] - vx
    d1 = design.az[idx] - vz
    with np.errstate(divide="ignore", invalid="ignore"):
        if flavour == "legacy":
            dist = np.sqrt(d0 * d0 + d1 * d1).astype(np.float32).astype(np.float64)
        else:
            dist = np.sqrt(d0 * d0 + d1 * d1)
        dhx, dhz = d0 / dist, d1 / dist
    yaw32 = models.server_yaw(design.yaw[idx], flavour)
    if flavour == "legacy":
        s, c = models.legacy_sin_cos(yaw32)
    elif flavour == "exact":
        s, c = models.exact_sin_cos(yaw32)
    else:
        s, c = models.modern_sin_cos(yaw32)
    lx, lz = -s.astype(np.float64), c.astype(np.float64)
    sprint = design.sprint[idx].astype(np.float64)
    level = design.level[idx].astype(np.float64)
    extra = ((level > 0) | (sprint > 0)).astype(np.float64)
    g = ground.astype(np.float64)
    table = design.table
    ay = _row_values(table, idx, "attacker_y")
    rel = vy - ay
    combo = np.nan_to_num(_row_values(table, idx, "combo_index"), nan=0.0)
    tsh_raw = _row_values(table, idx, "ticks_since_previous_hit")
    tsh = np.nan_to_num(tsh_raw, nan=100.0)
    blocking = np.nan_to_num(_row_values(table, idx, "victim_blocking"), nan=0.0)
    sneaking = np.nan_to_num(_row_values(table, idx, "victim_sneaking"), nan=0.0)
    airticks = np.full(len(idx), np.nan)
    for k, i in enumerate(idx):
        cands = table.candidates[i]
        j = int(ch[k])
        if j < len(cands) and cands[j].get("ticks_airborne") is not None:
            airticks[k] = float(cands[j]["ticks_airborne"])
    res = design.res[idx].astype(np.float64)
    with np.errstate(divide="ignore", invalid="ignore"):
        vec = {
            "r": (rx, rz), "dh": (dhx, dhz), "d": (d0, d1), "look": (lx, lz),
            "look_perp": (-lz, lx), "dh_perp": (-dhz, dhx),
        }
        sca = {
            "one": np.ones(len(idx)), "sprint": sprint, "extra": extra, "ground": g, "air": 1.0 - g,
            "level": level, "lvl_pos": (level > 0).astype(np.float64), "dist": dist,
            "inv_dist": 1.0 / dist, "dist2": dist * dist, "ry": ry,
            "rel_height": np.nan_to_num(rel, nan=0.0), "combo": combo, "tsh": tsh, "resist": res,
            "rh_len": np.hypot(rx, rz), "r_dot_dh": rx * dhx + rz * dhz, "r_dot_look": rx * lx + rz * lz,
            "blocking": blocking, "sneaking": sneaking, "airticks": np.nan_to_num(airticks, nan=0.0),
        }
    cond = {
        "victim on ground": (g, "bool"), "attacker sprinting": (sprint, "bool"), "extra knockback (kb>0 or sprint)": (extra, "bool"),
        "knockback level": (level, "int"), "distance |d|": (dist, "float"), "relative height": (rel, "float"),
        "victim r.y": (ry, "float"), "combo index": (_row_values(table, idx, "combo_index"), "int"),
        "ticks since previous hit": (tsh_raw, "int"), "victim ticks airborne": (airticks, "int"),
        "victim blocking": (_row_values(table, idx, "victim_blocking"), "bool"),
        "victim sneaking": (_row_values(table, idx, "victim_sneaking"), "bool"),
        "victim sprinting": (_row_values(table, idx, "victim_sprinting"), "bool"),
        "reach": (_row_values(table, idx, "reach"), "float"),
        "knockback resistance": (res, "float"),
        "attacker on ground": (_row_values(table, idx, "attacker_on_ground"), "bool"),
        "ticks since sprint start": (_row_values(table, idx, "ticks_since_sprint_start"), "int"),
    }
    return Rows(len(idx), vec, sca, cond, design.target[idx], flavour)


# ------------------------------------------------------------------------------- terms

Term = Tuple[str, Tuple[str, ...]]   # (vector base or "" for a vertical term, scalar factors)


def term_name(t: Term, group: str) -> str:
    base, mods = t
    parts = [SCALAR_NAMES.get(m, m) for m in mods if m != "one"]
    if group == "H":
        parts.append(VECTORS.get(base, base))
    elif not parts:
        parts = ["1"]
    return "*".join(parts)


def term_values(rows: Rows, t: Term, group: str) -> Tuple[np.ndarray, Optional[np.ndarray]]:
    base, mods = t
    s = np.ones(rows.n)
    for m in mods:
        if m != "one":
            s = s * rows.scalar(m)
    if group == "H":
        fx, fz = rows.vec[base]
        return fx * s, fz * s
    return s, None


def design_matrix(rows: Rows, terms: Sequence[Term], group: str) -> np.ndarray:
    """(2n, k) for H (x rows then z rows), (n, k) for V."""
    m = 2 * rows.n if group == "H" else rows.n
    X = np.zeros((m, len(terms)))
    for k, t in enumerate(terms):
        a, b = term_values(rows, t, group)
        X[:, k] = np.concatenate([a, b]) if group == "H" else a
    return np.nan_to_num(X, nan=0.0, posinf=0.0, neginf=0.0)


def bands(rows: Rows, group: str, quant: str) -> Tuple[np.ndarray, np.ndarray]:
    """Quantization band of the target in blocks/tick, stacked like design_matrix."""
    fam = BAND_FAMILY[quant]
    if group == "H":
        t = np.concatenate([rows.target[:, 0], rows.target[:, 2]])
    else:
        t = rows.target[:, 1]
    lo, hi = models.quant_band(t, quant if quant in models.QUANTIZATIONS else fam)
    return lo / UNIT, hi / UNIT


def band_residual_units(pred: np.ndarray, lo: np.ndarray, hi: np.ndarray) -> np.ndarray:
    return np.where(pred < lo, pred - lo, np.where(pred > hi, pred - hi, 0.0)) * UNIT


# ----------------------------------------------------------------------------- fitting

def _lstsq(X: np.ndarray, y: np.ndarray) -> np.ndarray:
    if X.shape[1] == 0:
        return np.zeros(0)
    beta, *_ = np.linalg.lstsq(X, y, rcond=None)
    return beta


def band_fit(X: np.ndarray, lo: np.ndarray, hi: np.ndarray, iters: int = 6,
             beta0: Optional[np.ndarray] = None) -> np.ndarray:
    """Robust (soft-L1, then Cauchy) IRLS fit of X @ beta to the bands [lo, hi]."""
    if X.shape[1] == 0 or X.shape[0] == 0:
        return np.zeros(X.shape[1])
    mid = 0.5 * (lo + hi)
    beta = _lstsq(X, mid) if beta0 is None else beta0
    for it in range(iters):
        pred = X @ beta
        r = band_residual_units(pred, lo, hi)
        if it < max(iters - 2, iters // 2):
            w = 1.0 / np.sqrt(1.0 + r * r)
        else:
            w = 1.0 / (1.0 + (r / 2.0) ** 2)
        t = 0.7 * np.clip(pred, lo, hi) + 0.3 * mid
        sw = np.sqrt(w)
        beta = _lstsq(X * sw[:, None], t * sw)
    return beta


def independent_columns(X: np.ndarray, tol: float = 1e-7) -> List[int]:
    """Greedy rank check in column order: columns that add a new direction."""
    kept: List[int] = []
    for k in range(X.shape[1]):
        col = X[:, k]
        if np.linalg.norm(col) < 1e-12:
            continue
        trial = kept + [k]
        M = X[:, trial] / np.linalg.norm(X[:, trial], axis=0)
        if np.linalg.svd(M, compute_uv=False)[-1] < tol:
            continue
        kept.append(k)
    return kept


@dataclass
class GroupModel:
    """A linear model of one group; V may be capped. Coefficients in blocks/tick per feature."""

    group: str
    terms: List[Term]
    coef: np.ndarray
    post_terms: List[Term] = field(default_factory=list)   # V, cap "before": added after the cap
    post_coef: np.ndarray = field(default_factory=lambda: np.zeros(0))
    cap: float = math.inf
    cap_mode: str = "before"
    dropped: List[str] = field(default_factory=list)

    @property
    def n_params(self) -> int:
        return len(self.terms) + len(self.post_terms) + (1 if math.isfinite(self.cap) else 0)

    def predict(self, rows: Rows) -> Tuple[np.ndarray, ...]:
        if self.group == "H":
            X = design_matrix(rows, self.terms, "H")
            v = X @ self.coef if len(self.terms) else np.zeros(2 * rows.n)
            return v[:rows.n], v[rows.n:]
        pre = design_matrix(rows, self.terms, "V") @ self.coef if self.terms else np.zeros(rows.n)
        post = design_matrix(rows, self.post_terms, "V") @ self.post_coef if self.post_terms else np.zeros(rows.n)
        if self.cap_mode == "after":
            return (np.minimum(pre + post, self.cap),)
        return (np.minimum(pre, self.cap) + post,)

    def params(self) -> List[Tuple[str, float]]:
        out = [(term_name(t, self.group), float(c)) for t, c in zip(self.terms, self.coef)]
        out += [(term_name(t, self.group) + " (after cap)", float(c)) for t, c in zip(self.post_terms, self.post_coef)]
        if math.isfinite(self.cap):
            out.append(("cap", float(self.cap)))
        return out

    def formula(self) -> str:
        def lin(terms, coef):
            parts = []
            for t, c in zip(terms, coef):
                c = float(c)
                if c == 0.0:
                    continue
                parts.append("%s%s*%s" % ("- " if c < 0 else "+ ", fmt_num(abs(c)), term_name(t, self.group)))
            s = " ".join(parts).lstrip("+ ")
            if s.startswith("- "):
                s = "-" + s[2:]
            return s or "0"
        pre = lin(self.terms, self.coef)
        if not math.isfinite(self.cap):
            post = lin(self.post_terms, self.post_coef)
            return pre if post == "0" else (post if pre == "0" else pre + " + " + post)
        if self.cap_mode == "after":
            post = lin(self.post_terms, self.post_coef)
            return "min(%s, %s)" % (pre if post == "0" else pre + " + " + post, fmt_num(self.cap))
        post = lin(self.post_terms, self.post_coef)
        return "min(%s, %s)%s" % (pre, fmt_num(self.cap), "" if post == "0" else " + " + post)


def fmt_num(v: float) -> str:
    """Shortest of: a decimal that is ``v`` exactly, ``<decimal>F`` (the float32 widened) or
    ``(1/<decimal>)`` (a division by a constant); decimals win ties."""
    v = float(v)
    if not math.isfinite(v):
        return repr(v)
    forms: List[Tuple[int, int, str]] = []
    for d in range(1, 13):
        c = float("%.*g" % (d, v))
        if c == v:
            forms.append((len("%.*g" % (d, v)), 0, "%.*g" % (d, v)))
            break
        if d <= 8 and float(np.float32(c)) == v:
            forms.append((len("%.*gF" % (d, v)), 1, "%.*gF" % (d, v)))
        if d <= 4 and v != 0.0:
            inv = float("%.*g" % (d, 1.0 / v))
            if inv != 0.0 and 1.0 / inv == v:
                forms.append((len("(1/%.*g)" % (d, inv)), 2, "(1/%.*g)" % (d, inv)))
    return min(forms)[2] if forms else "%.12g" % v


def fit_group(rows: Rows, terms: Sequence[Term], group: str, quant: str, *, cap: str = "auto",
              post_terms: Sequence[Term] = (), iters: int = 6, mask: Optional[np.ndarray] = None,
              drop_dependent: bool = True) -> GroupModel:
    """Fits a group model on ``rows`` (optionally a hit mask). ``cap``: "none", "before", "after",
    "auto" (V only: profiled, kept if it explains clearly more hits)."""
    terms = list(terms)
    post_terms = list(post_terms) if group == "V" else []
    sel = np.arange(rows.n) if mask is None else np.flatnonzero(mask)
    sub = rows.take(sel) if mask is not None else rows
    lo, hi = bands(sub, group, quant)
    dropped: List[str] = []
    if drop_dependent and terms:
        allt = terms + post_terms
        keep = independent_columns(design_matrix(sub, allt, group))
        dropped = [term_name(allt[k], group) for k in range(len(allt)) if k not in keep]
        nt = len(terms)
        terms = [allt[k] for k in keep if k < nt]
        post_terms = [allt[k] for k in keep if k >= nt]
    X = design_matrix(sub, terms + post_terms, group)
    beta = band_fit(X, lo, hi, iters)
    k = len(terms)
    model = GroupModel(group, terms, beta[:k], post_terms, beta[k:], dropped=dropped)
    if group != "V" or cap == "none" or sub.n < 6:
        return model
    modes = ("before", "after") if cap == "auto" else (cap,)
    best = model
    best_miss = misses(model, sub, quant).sum()
    for mode in modes:
        m = _fit_capped(sub, terms, post_terms, quant, mode, lo, hi, beta, iters)
        if m is None:
            continue
        mm = misses(m, sub, quant).sum()
        if mm < best_miss - max(2, 0.01 * sub.n):
            best, best_miss = m, mm
    best.dropped = dropped
    return best


def _fit_capped(sub: Rows, terms, post_terms, quant, mode, lo, hi, beta, iters) -> Optional[GroupModel]:
    """Alternates between profiling the cap L (grid over the observed capped values) and refitting
    the linear part on the uncapped hits; returns the iterate that explains the most hits."""
    k = len(terms)
    Xpre = design_matrix(sub, terms, "V")
    Xpost = design_matrix(sub, post_terms, "V")
    mid = 0.5 * (lo + hi)
    b, c = beta[:k], beta[k:]
    best: Optional[GroupModel] = None
    best_miss = None
    top = 2 if iters <= 3 else 4
    for _ in range(6):
        pre = Xpre @ b if k else np.zeros(sub.n)
        post = Xpost @ c if len(post_terms) else np.zeros(sub.n)
        if mode == "before":
            obs = mid - post
            uncapped_pred = pre
        else:
            obs = mid
            uncapped_pred = pre + post
        capped_like = obs < uncapped_pred - 2.0 / UNIT
        if capped_like.sum() < 3:
            break
        cands = np.unique(np.round(obs[capped_like] * UNIT * 2.0) / 2.0) / UNIT
        if len(cands) > 80:
            cands = np.unique(np.quantile(obs[capped_like], np.linspace(0, 1, 80)))
        P = np.minimum(uncapped_pred[:, None], cands[None, :])
        if mode == "before":
            P = P + post[:, None]
        r = band_residual_units(P, lo[:, None], hi[:, None])
        cost = np.sum(np.sqrt(1.0 + r * r) - 1.0, axis=0)
        it_best = None
        for ci in np.argsort(cost)[:top]:
            L = float(cands[ci])
            unc = uncapped_pred < L
            if unc.sum() < max(3, k + len(post_terms)):
                continue
            if mode == "before":
                A = np.vstack([np.hstack([Xpre[unc], Xpost[unc]]),
                               np.hstack([np.zeros((int((~unc).sum()), k)), Xpost[~unc]])])
                lo2 = np.concatenate([lo[unc], lo[~unc] - L])
                hi2 = np.concatenate([hi[unc], hi[~unc] - L])
            else:
                A = np.hstack([Xpre[unc], Xpost[unc]])
                lo2, hi2 = lo[unc], hi[unc]
            bc = band_fit(A, lo2, hi2, max(iters, 4))
            m = GroupModel("V", terms, bc[:k], post_terms, bc[k:], L, mode)
            mm = int(misses(m, sub, quant).sum())
            if it_best is None or mm < it_best[0]:
                it_best = (mm, m)
        if it_best is None:
            break
        mm, m = it_best
        b, c = m.coef, m.post_coef
        if best is None or mm < best_miss:
            best, best_miss = m, mm
        else:
            break
        if mm == 0:
            break
    return best


# ------------------------------------------------------------------------------ scoring

def placeholder(target: np.ndarray, quant: str) -> np.ndarray:
    """Velocities (blocks) that quantize back to ``target`` (the components a group does not model)."""
    t = target.astype(np.float64)
    if BAND_FAMILY[quant] == "trunc":
        return (t + 0.5 * np.sign(t)) / UNIT
    return t / UNIT


def quantize_group(rows: Rows, group: str, values: Tuple[np.ndarray, ...], quant: str) -> np.ndarray:
    """Integers of the group's components, the other components held at their observed values."""
    ph = [placeholder(rows.target[:, k], quant) for k in range(3)]
    if group == "H":
        q = models.quantize(values[0], ph[1], values[1], quant)
        return q[:, [0, 2]]
    q = models.quantize(ph[0], values[0], ph[2], quant)
    return q[:, [1]]


def group_target(rows: Rows, group: str) -> np.ndarray:
    return rows.target[:, [0, 2]] if group == "H" else rows.target[:, [1]]


def exact_group(model_or_values, rows: Rows, group: str, quant: str) -> np.ndarray:
    vals = model_or_values.predict(rows) if hasattr(model_or_values, "predict") else model_or_values
    return (quantize_group(rows, group, vals, quant) == group_target(rows, group)).all(axis=1)


def misses(model, rows: Rows, quant: str, tol: float = TOL_UNITS) -> np.ndarray:
    """Per hit: True if a component's prediction is outside its quantization band by > tol units."""
    vals = model.predict(rows)
    group = model.group
    lo, hi = bands(rows, group, quant)
    if group == "H":
        pred = np.concatenate([vals[0], vals[1]])
    else:
        pred = vals[0]
    r = np.abs(band_residual_units(np.nan_to_num(pred, nan=1e9), lo, hi)) > tol
    if group == "H":
        return r[:rows.n] | r[rows.n:]
    return r


def folds_of(n: int, k: int, seed: int = 0) -> List[np.ndarray]:
    rng = np.random.default_rng(seed)
    perm = rng.permutation(n)
    return [np.sort(perm[i::k]) for i in range(k)]


def cv_misses(rows: Rows, fitter, quant: str, folds: Sequence[np.ndarray]) -> int:
    """Held-out misses over k folds; ``fitter(train_rows) -> model``."""
    return cv_score(rows, fitter, quant, folds)[0]


def cv_score(rows: Rows, fitter, quant: str, folds: Sequence[np.ndarray]) -> Tuple[int, float]:
    """(held-out misses, held-out robust cost) over k folds. The cost is the soft-L1 distance to
    the quantization band in 1/8000 units, capped per hit, so it is smooth where the miss count
    is flat (a single term rarely makes any hit exact)."""
    total, cost = 0, 0.0
    n = rows.n
    for f in folds:
        mask = np.ones(n, dtype=bool)
        mask[f] = False
        tr = rows.take(np.flatnonzero(mask))
        try:
            m = fitter(tr)
        except (np.linalg.LinAlgError, ValueError):
            total += len(f)
            cost += 50.0 * len(f)
            continue
        te = rows.take(f)
        total += int(misses(m, te, quant).sum())
        vals = m.predict(te)
        lo, hi = bands(te, m.group, quant)
        pred = np.concatenate([vals[0], vals[1]]) if m.group == "H" else vals[0]
        r = band_residual_units(np.nan_to_num(pred, nan=1e6), lo, hi)
        cost += float(np.sum(np.minimum(np.sqrt(1.0 + r * r) - 1.0, 5000.0)))
    return total, cost


# ------------------------------------------------------------------------------ snapping

def sig_digits(v: float) -> int:
    """Significant digits of the shortest repr of ``v`` (0 for zero)."""
    if v == 0.0:
        return 0
    mant = repr(abs(float(v))).split("e")[0].replace(".", "").lstrip("0")
    return len(mant.rstrip("0")) or 1


def snap_values(value: float, width: float) -> List[float]:
    """Short decimals near ``value``, their float32 forms and reciprocals of short decimals (a
    division by a constant), shortest description first."""
    value = float(value)
    if not math.isfinite(value):
        return [value]
    width = max(width, 1e-9 * max(1.0, abs(value)))
    out: Dict[float, int] = {value: 20}

    def add(v: float, cost: int) -> None:
        if abs(v - value) <= width and (v not in out or out[v] > cost):
            out[v] = cost

    for d in range(0, 9):
        c = float(round(value, d))
        add(c, sig_digits(c))
        add(float(np.float32(c)), sig_digits(c) + 1)
        if value != 0.0 and d <= 4:
            inv = float(round(1.0 / value, d))
            if inv != 0.0:
                add(1.0 / inv, sig_digits(inv) + 1)
    return sorted(out, key=lambda v: (out[v], abs(v - value)))


def _system(m: GroupModel, rows: Rows, quant: str) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Linear system (A, lo, hi) in theta = (coef, post_coef) for the current cap of ``m``."""
    lo, hi = bands(rows, m.group, quant)
    allt = m.terms + m.post_terms
    X = design_matrix(rows, allt, m.group)
    if m.group == "H" or not math.isfinite(m.cap):
        return X, lo, hi
    k = len(m.terms)
    theta = np.concatenate([m.coef, m.post_coef])
    pre = X[:, :k] @ theta[:k]
    post = X[:, k:] @ theta[k:]
    if m.cap_mode == "before":
        unc = pre < m.cap
        A = X.copy()
        A[~unc, :k] = 0.0
        return A, np.where(unc, lo, lo - m.cap), np.where(unc, hi, hi - m.cap)
    unc = pre + post < m.cap
    return X[unc], lo[unc], hi[unc]


def _refit_free(m: GroupModel, rows: Rows, quant: str, fixed: Sequence[bool], iters: int = 6) -> None:
    theta = np.concatenate([m.coef, m.post_coef])
    free = ~np.asarray(fixed, dtype=bool)
    if not free.any() or rows.n == 0:
        return
    A, lo, hi = _system(m, rows, quant)
    if A.shape[0] == 0:
        return
    shift = A[:, ~free] @ theta[~free] if (~free).any() else 0.0
    theta = theta.copy()
    theta[free] = band_fit(A[:, free], lo - shift, hi - shift, iters, beta0=theta[free])
    k = len(m.terms)
    m.coef, m.post_coef = theta[:k], theta[k:]


def snap_leaf(m: GroupModel, rows: Rows, quant: str) -> GroupModel:
    """Fixes the parameters one at a time to the shortest decimal (or float32 form) that keeps the
    exact count, refitting the still-free coefficients after each step (coupled parameters such as
    a constant and an additive term are not snapped in isolation)."""
    if rows.n == 0:
        return m

    def score() -> int:
        return int(exact_group(m, rows, m.group, quant).sum())

    best = score()
    nlin = len(m.coef) + len(m.post_coef)
    fixed = [False] * nlin
    X = design_matrix(rows, m.terms + m.post_terms, m.group)
    theta0 = np.concatenate([m.coef, m.post_coef])

    def first_cost(k: int) -> int:
        mx = float(np.max(np.abs(X[:, k]))) if X.size else 0.0
        w = (4.0 / UNIT) / mx if mx > 0 else 1e-6
        return sig_digits(snap_values(float(theta0[k]), w)[0])

    # the parameters that snap to the shortest numbers first, the cap last (a cap and a
    # constant close to it are only determined together)
    order: List[Any] = sorted(range(nlin), key=first_cost) + (["cap"] if math.isfinite(m.cap) else [])
    for p in order:
        snapshot = (m.coef.copy(), m.post_coef.copy(), m.cap)
        if p == "cap":
            cur, width = m.cap, 3.0 / UNIT
        else:
            theta = np.concatenate([m.coef, m.post_coef])
            cur = float(theta[p])
            mx = float(np.max(np.abs(X[:, p]))) if X.size else 0.0
            width = (4.0 / UNIT) / mx if mx > 0 else 1e-6
        accepted = False
        for v in snap_values(cur, width):
            m.coef, m.post_coef, m.cap = snapshot[0].copy(), snapshot[1].copy(), snapshot[2]
            if p == "cap":
                m.cap = v
                _refit_free(m, rows, quant, fixed, iters=4)
            else:
                theta = np.concatenate([m.coef, m.post_coef])
                theta[p] = v
                k = len(m.terms)
                m.coef, m.post_coef = theta[:k], theta[k:]
                fixed_try = list(fixed)
                fixed_try[p] = True
                _refit_free(m, rows, quant, fixed_try, iters=4)
            s = score()
            if s >= best:
                best, accepted = s, True
                break
        if not accepted:
            m.coef, m.post_coef, m.cap = snapshot
        if p != "cap":
            fixed[p] = True
    _joint_grid(m, rows, quant, X)
    return m


def _joint_grid(m: GroupModel, rows: Rows, quant: str, X: np.ndarray, max_combos: int = 600) -> None:
    """Parameters still not short after the sequential pass are searched jointly over their few
    shortest candidates (e.g. a constant and a cap that are only determined together)."""
    import itertools
    nlin = len(m.coef) + len(m.post_coef)
    params: List[Any] = [k for k in range(nlin)] + (["cap"] if math.isfinite(m.cap) else [])

    def get(p):
        return m.cap if p == "cap" else float(np.concatenate([m.coef, m.post_coef])[p])

    def put_all(vals: Dict[Any, float]) -> None:
        theta = np.concatenate([m.coef, m.post_coef])
        for p, v in vals.items():
            if p == "cap":
                m.cap = v
            else:
                theta[p] = v
        k = len(m.terms)
        m.coef, m.post_coef = theta[:k], theta[k:]

    loose = [p for p in params if sig_digits(get(p)) > 3]
    if not loose or len(loose) > 6:
        return
    opts: Dict[Any, List[float]] = {}
    for p in loose:
        if p == "cap":
            w = 6.0 / UNIT
        else:
            mx = float(np.max(np.abs(X[:, p]))) if X.size else 0.0
            w = (8.0 / UNIT) / mx if mx > 0 else 1e-6
        c = [v for v in snap_values(get(p), w) if sig_digits(v) <= 4 and v != get(p)][:3]
        opts[p] = c + [get(p)]
    combos = 1
    for p in loose:
        combos *= len(opts[p])
    if combos > max_combos:
        return
    cur = {p: get(p) for p in loose}
    best = (int(exact_group(m, rows, m.group, quant).sum()), -sum(sig_digits(v) for v in cur.values()), cur)
    for vals in itertools.product(*[opts[p] for p in loose]):
        trial = dict(zip(loose, vals))
        put_all(trial)
        sc = int(exact_group(m, rows, m.group, quant).sum())
        key = (sc, -sum(sig_digits(v) for v in vals))
        if key > best[:2]:
            best = (key[0], key[1], trial)
    put_all(best[2])


def snap_models(models_: List[GroupModel], rows_of: List[Rows], quant: str, rounds: int = 3,
                exact_fn=None) -> List[GroupModel]:
    """Short decimals for every coefficient (and cap); criterion: training hits reproduced
    exactly. Without ``exact_fn`` the models are independent (disjoint rows, e.g. the leaves of a
    tree): each is snapped on its own rows (snap_leaf, then a coordinate polish). With
    ``exact_fn(models) -> count`` they are polished jointly (e.g. chained stages)."""
    if exact_fn is None:
        for m, r in zip(models_, rows_of):
            snap_leaf(m, r, quant)
            snap_models([m], [r], quant, rounds,
                        exact_fn=lambda ms, _m=m, _r=r: int(exact_group(_m, _r, _m.group, quant).sum()) if _r.n else 0)
        return models_
    params: List[Tuple[int, str, int]] = []
    for mi, m in enumerate(models_):
        params += [(mi, "coef", k) for k in range(len(m.coef))]
        params += [(mi, "post", k) for k in range(len(m.post_coef))]
        if math.isfinite(m.cap):
            params.append((mi, "cap", 0))

    def score() -> int:
        if exact_fn is not None:
            return int(exact_fn(models_))
        return int(sum(exact_group(m, r, m.group, quant).sum() for m, r in zip(models_, rows_of) if r.n))

    def get(p):
        mi, kind, k = p
        m = models_[mi]
        return m.cap if kind == "cap" else (m.coef[k] if kind == "coef" else m.post_coef[k])

    def put(p, v):
        mi, kind, k = p
        m = models_[mi]
        if kind == "cap":
            m.cap = v
        elif kind == "coef":
            m.coef = m.coef.copy()
            m.coef[k] = v
        else:
            m.post_coef = m.post_coef.copy()
            m.post_coef[k] = v

    def width(p) -> float:
        mi, kind, k = p
        m, r = models_[mi], rows_of[mi]
        if r.n == 0:
            return 1e-6
        if kind == "cap":
            return 3.0 / UNIT
        X = design_matrix(r, m.terms if kind == "coef" else m.post_terms, m.group)
        mx = float(np.max(np.abs(X[:, k]))) if X.size else 0.0
        return (4.0 / UNIT) / mx if mx > 0 else 1e-6

    cands = {p: snap_values(float(get(p)), width(p)) for p in params}
    best = score()
    # shortest candidates first, all at once
    saved = {p: get(p) for p in params}
    for p in params:
        put(p, cands[p][0])
    s = score()
    if s >= best:
        best = s
    else:
        for p in params:
            put(p, saved[p])
    for _ in range(rounds):
        changed = False
        for p in params:
            cur = get(p)
            for v in cands[p]:
                if v == cur:
                    continue
                put(p, v)
                s = score()
                rank = cands[p].index
                if s > best or (s == best and (cur not in cands[p] or rank(v) < rank(cur))):
                    best, cur, changed = s, v, True
                else:
                    put(p, cur)
        if not changed:
            break
    return models_


# ------------------------------------------------------------------- combined predictors

class Predictor:
    """Horizontal and vertical group predictors (anything with ``predict(rows)``) plus the
    arithmetic flavour of the features and the quantization: a complete hit -> integers map."""

    def __init__(self, H, V, flavour: str, quant: str) -> None:
        self.H, self.V, self.flavour, self.quant = H, V, flavour, quant

    def velocities(self, rows: Rows) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
        vx, vz = self.H.predict(rows)
        (vy,) = self.V.predict(rows)
        return vx, vy, vz

    def ints(self, rows: Rows) -> np.ndarray:
        vx, vy, vz = self.velocities(rows)
        return models.quantize(vx, vy, vz, self.quant)


def repick(design, idx: np.ndarray, pred: Predictor, ambiguity: int = 1) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Per hit: the victim candidate whose prediction has the lowest integer error (ties: the
    higher prior), its error, and whether another candidate is within ``ambiguity`` units."""
    errs = np.full((len(idx), design.J), np.inf)
    for j in range(design.J):
        ok = design.valid[idx, j]
        if not ok.any():
            continue
        sub = idx[ok]
        rows = build(design, sub, np.full(design.n, j, dtype=np.int64), pred.flavour)
        got = pred.ints(rows)
        errs[np.flatnonzero(ok), j] = np.abs(got - design.target[sub]).sum(axis=1)
    score = errs - 1e-3 * np.maximum(design.prior[idx], 0.0)
    best = np.argmin(score, axis=1)
    best_err = errs[np.arange(len(idx)), best]
    srt = np.sort(errs, axis=1)
    second = srt[:, 1] if design.J > 1 else np.full(len(idx), np.inf)
    ambiguous = (second - best_err <= ambiguity) & (best_err > 0)
    choice = design.prior_choice.copy()
    choice[idx] = best
    return choice, best_err, ambiguous


def evaluate(design, idx: np.ndarray, pred: Predictor) -> Dict[str, Any]:
    """Exact reproduction with the best-explaining victim candidate and with the prior one."""
    if len(idx) == 0:
        return {"exact": math.nan, "exact_prior": math.nan, "n": 0, "ambiguous": 0, "choice": design.prior_choice.copy()}
    choice, err, amb = repick(design, idx, pred)
    rows_p = build(design, idx, design.prior_choice, pred.flavour)
    exact_prior = float((pred.ints(rows_p) == design.target[idx]).all(axis=1).mean())
    rows = build(design, idx, choice, pred.flavour)
    diff = pred.ints(rows) - design.target[idx]
    return {"exact": float((err == 0).mean()), "exact_prior": exact_prior, "n": int(len(idx)),
            "ambiguous": int(amb.sum()), "choice": choice,
            "residual_units_mean_abs": [float(np.mean(np.abs(diff[:, k]))) for k in range(3)],
            "residual_units_max_abs": [int(np.max(np.abs(diff[:, k]))) for k in range(3)],
            "offset_picked": _offset_hist(design, idx, choice)}


def _offset_hist(design, idx: np.ndarray, choice: np.ndarray) -> Dict[int, int]:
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


def exact_rate(design, idx: np.ndarray, choice: np.ndarray, pred: Predictor) -> float:
    if len(idx) == 0:
        return math.nan
    rows = build(design, idx, choice, pred.flavour)
    return float((pred.ints(rows) == design.target[idx]).all(axis=1).mean())


def tier1_setting(context: Mapping[str, Any]) -> Dict[str, Any]:
    """Hypothesis, flavour and quantization tier 1 chose (defaults when it did not run)."""
    for r in context.get("results", ()):
        if r.tier == "1" and r.structure.get("hypothesis"):
            return {"hypothesis": r.structure["hypothesis"], "flavour": r.structure.get("flavour", "legacy"),
                    "quantization": r.structure.get("quantization", "trunc"), "exact_test": r.exact_test}
    return {}


BASE_H: List[Term] = [("r", ("one",)), ("dh", ("one",)), ("look", ("one",)), ("look", ("sprint",)),
                      ("look", ("level",))]
BASE_V_PRE: List[Term] = [("", ("one",)), ("", ("ry",))]
BASE_V_POST: List[Term] = [("", ("extra",)), ("", ("sprint",)), ("", ("level",))]


def detect_setting(design, idx: np.ndarray, flavours: Sequence[str], quants: Sequence[str]) -> Dict[str, Any]:
    """Flavour and quantization under which the vanilla-like base model explains most hits
    (used when tier 1 has not run)."""
    best = None
    for flavour in flavours:
        rows = build(design, idx, design.prior_choice, flavour)
        for quant in quants:
            H = fit_group(rows, BASE_H, "H", quant, iters=4)
            V = fit_group(rows, BASE_V_PRE, "V", quant, post_terms=BASE_V_POST, cap="auto", iters=4)
            ok = int((exact_group(H, rows, "H", quant) & exact_group(V, rows, "V", quant)).sum())
            miss = int((misses(H, rows, quant) | misses(V, rows, quant)).sum())
            key = (ok, -miss)
            if best is None or key > best[0]:
                best = (key, flavour, quant)
    return {"flavour": best[1], "quantization": best[2]} if best else {}


def factored(per_leaf: Sequence[Tuple[str, int, Dict[str, float]]]) -> List[str]:
    """PLAN 16.5: coefficients that differ between regimes as (shared constant) x (multiplier),
    when the multiplier is a short decimal. ``per_leaf``: (label, n hits, {term: coefficient})."""
    if len(per_leaf) < 2:
        return []
    ref_label, _, ref = max(per_leaf, key=lambda t: t[1])
    out = []
    for term in sorted({k for _, _, d in per_leaf for k in d}):
        r = ref.get(term)
        if r is None or r == 0.0:
            continue
        mults = []
        for label, _, d in per_leaf:
            v = d.get(term)
            if v is None or v == r or v == 0.0:
                continue
            ratio = v / r
            short = fmt_num(float("%.6g" % ratio))
            if len(short.rstrip("F")) <= 6 and abs(float(short.rstrip("F")) - ratio) <= 1e-6 * max(1.0, abs(ratio)):
                mults.append("%s x %s in [%s]" % (fmt_num(r), short.rstrip("F"), label))
        if mults:
            out.append("%s: %s in [%s]; %s" % (term, fmt_num(r), ref_label, "; ".join(mults)))
    return out


__all__ = ["Rows", "build", "Term", "term_name", "term_values", "design_matrix", "bands", "band_fit",
           "GroupModel", "fit_group", "misses", "cv_misses", "folds_of", "exact_group", "quantize_group",
           "snap_models", "snap_values", "fmt_num", "independent_columns", "UNIT", "TOL_UNITS", "Predictor",
           "repick", "evaluate", "exact_rate", "tier1_setting", "factored"]
