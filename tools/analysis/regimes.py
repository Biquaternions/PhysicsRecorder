"""Tier 2 of PLAN.md 16.5: regime discovery (conditions that switch the formula's constants).

Each group (horizontal, vertical) is modelled as linear in the base terms with coefficients that
may differ between regimes:

    horizontal:  v_h = a*r_h + b*d^ + (c + c_s*[sprinting] + c_l*kbLevel)*look
    vertical:    v_y = min(e*r.y + f, L) + g*[extra] + g_s*[sprinting] + g_l*kbLevel
                 (or the cap after the additive part: min(... + ..., L); the cap is profiled)

where ``look = (-sin yaw, cos yaw)``. The regimes are found by a model tree per group: a node is
split on a discrete or thresholded condition (victim on ground, attacker sprinting, extra
knockback, knockback level, distance, relative height, victim r.y, combo index, ticks since the
previous hit, victim ticks airborne, blocking, sneaking, victim sprinting, reach, knockback
resistance, attacker on ground, ticks since sprint start) when that lowers the number of hits the
model fails to explain on held-out folds (3-fold cross-validation inside the node) by a margin
that grows with the node size (penalised complexity); depth <= 3. The leaves are then refitted
on all their hits, their coefficients snapped to short decimals on the exact-reproduction rate,
the victim-candidate latent re-picked, and the arithmetic flavour, quantization and residual
hypothesis profiled. The result reads as a set of cases, with coefficients that are a shared
constant times a per-regime multiplier also given in that factored form.

Registers itself as tier "2" of fit.py.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from . import features as F
from . import fit

H_TERMS: List[F.Term] = [("r", ("one",)), ("dh", ("one",)), ("look", ("one",)), ("look", ("sprint",)),
                         ("look", ("level",))]
V_PRE: List[F.Term] = [("", ("one",)), ("", ("ry",))]
V_POST: List[F.Term] = [("", ("extra",)), ("", ("sprint",)), ("", ("level",))]

MAX_DEPTH = 3
MAX_THRESHOLDS = 8


# ---------------------------------------------------------------------------------- tree

@dataclass
class Node:
    n: int
    cv: int
    model: Optional[F.GroupModel] = None
    cond: Optional[Tuple[str, float, str]] = None   # (name, threshold, kind): right = value > threshold
    left: Optional["Node"] = None
    right: Optional["Node"] = None

    @property
    def leaf(self) -> bool:
        return self.cond is None

    def leaves(self, path: Tuple[str, ...] = ()) -> List[Tuple[Tuple[str, ...], "Node"]]:
        if self.leaf:
            return [(path, self)]
        name, thr, kind = self.cond
        lt, rt = _cond_text(name, thr, kind)
        return self.left.leaves(path + (lt,)) + self.right.leaves(path + (rt,))

    def masks(self, rows: F.Rows) -> List[Tuple["Node", np.ndarray]]:
        out: List[Tuple[Node, np.ndarray]] = []

        def walk(node: Node, mask: np.ndarray) -> None:
            if node.leaf:
                out.append((node, mask))
                return
            name, thr, _ = node.cond
            vals = rows.cond[name][0]
            with np.errstate(invalid="ignore"):
                right = np.nan_to_num(vals, nan=-np.inf) > thr
            walk(node.left, mask & ~right)
            walk(node.right, mask & right)

        walk(self, np.ones(rows.n, dtype=bool))
        return out

    def depth(self) -> int:
        return 0 if self.leaf else 1 + max(self.left.depth(), self.right.depth())


def _cond_text(name: str, thr: float, kind: str) -> Tuple[str, str]:
    if kind == "bool":
        return "not " + name, name
    if kind == "int":
        k = int(math.floor(thr))
        return "%s <= %d" % (name, k), "%s >= %d" % (name, k + 1)
    return "%s <= %.4g" % (name, thr), "%s > %.4g" % (name, thr)


class TreeGroup:
    """A fitted tree of group models; ``predict(rows)`` routes every hit to its leaf."""

    def __init__(self, root: Node, group: str) -> None:
        self.root, self.group = root, group

    def predict(self, rows: F.Rows) -> Tuple[np.ndarray, ...]:
        k = 2 if self.group == "H" else 1
        out = [np.full(rows.n, np.nan) for _ in range(k)]
        for node, mask in self.root.masks(rows):
            if not mask.any() or node.model is None:
                continue
            idx = np.flatnonzero(mask)
            vals = node.model.predict(rows.take(idx))
            for c in range(k):
                out[c][idx] = vals[c]
        return tuple(out)

    def n_params(self) -> int:
        return sum(n.model.n_params for _, n in self.root.leaves() if n.model is not None)


def thresholds(vals: np.ndarray, kind: str) -> List[float]:
    v = vals[np.isfinite(vals)]
    if len(v) == 0:
        return []
    u = np.unique(v)
    if len(u) < 2:
        return []
    if kind == "bool":
        return [0.5] if set(u.tolist()) <= {0.0, 1.0} else []
    if kind == "int" or len(u) <= MAX_THRESHOLDS + 1:
        mids = (u[:-1] + u[1:]) / 2.0
        if kind == "int":
            mids = np.floor(u[:-1]) + 0.5
        if len(mids) > MAX_THRESHOLDS:
            mids = np.unique(np.quantile(mids, np.linspace(0, 1, MAX_THRESHOLDS)))
        return [float(m) for m in mids]
    qs = np.unique(np.quantile(v, np.linspace(0, 1, MAX_THRESHOLDS + 2)[1:-1]))
    return [float(q) for q in qs]


def refine_threshold(r: F.Rows, name: str, thr: float, fitter, quant: str, min_leaf: int) -> Tuple[float, np.ndarray]:
    """A quantile threshold moved to the gap between neighbouring data values that leaves the
    fewest unexplained hits in the two children (fitted on all their hits)."""
    vals = r.cond[name][0]
    ts = thresholds(vals, "float")
    v = np.unique(vals[np.isfinite(vals)])
    lo = max([t for t in ts if t < thr], default=v[0])
    hi = min([t for t in ts if t > thr], default=v[-1])
    inner = v[(v >= lo) & (v <= hi)]
    mids = (inner[:-1] + inner[1:]) / 2.0
    if len(mids) > 40:
        mids = mids[np.unique(np.linspace(0, len(mids) - 1, 40).astype(int))]
    best = None
    for t in list(mids) + [thr]:
        with np.errstate(invalid="ignore"):
            right = np.nan_to_num(vals, nan=-np.inf) > t
        nr = int(right.sum())
        if nr < min_leaf or r.n - nr < min_leaf:
            continue
        miss = 0
        for mask in (~right, right):
            sub = r.take(np.flatnonzero(mask))
            miss += int(F.misses(fitter(sub), sub, quant).sum())
        key = (miss, abs(t - thr))
        if best is None or key < best[0]:
            best = (key, float(t), right)
    return best[1], best[2]


def leaf_fitter(group: str, quant: str, fast: bool):
    iters = 3 if fast else 12
    if group == "H":
        return lambda r: F.fit_group(r, H_TERMS, "H", quant, iters=iters)
    return lambda r: F.fit_group(r, V_PRE, "V", quant, post_terms=V_POST, cap="auto", iters=iters)


def grow(rows: F.Rows, group: str, quant: str, depth: int = MAX_DEPTH, min_leaf: Optional[int] = None,
         seed: int = 0, deadline: Optional[float] = None) -> Node:
    """Greedy model tree: split while the held-out misses drop by a size-dependent margin."""
    fitter = leaf_fitter(group, quant, fast=True)
    if min_leaf is None:
        min_leaf = max(12, int(0.04 * rows.n))

    def cv(r: F.Rows) -> int:
        return F.cv_misses(r, fitter, quant, F.folds_of(r.n, 3, seed))

    def rec(r: F.Rows, d: int) -> Node:
        base = cv(r)
        node = Node(n=r.n, cv=base)
        if d == 0 or r.n < 2 * min_leaf or base <= max(1, 0.005 * r.n):
            return node
        if deadline is not None and time.time() > deadline:
            return node
        best = None
        for name, (vals, kind) in r.cond.items():
            for thr in thresholds(vals, kind):
                with np.errstate(invalid="ignore"):
                    right = np.nan_to_num(vals, nan=-np.inf) > thr
                nr = int(right.sum())
                if nr < min_leaf or r.n - nr < min_leaf:
                    continue
                m = cv(r.take(np.flatnonzero(~right))) + cv(r.take(np.flatnonzero(right)))
                if best is None or m < best[0]:
                    best = (m, name, thr, kind, right)
        need = max(3, 0.02 * r.n)
        if best is None or best[0] > base - need:
            return node
        m, name, thr, kind, right = best
        if kind == "float":
            thr, right = refine_threshold(r, name, thr, fitter, quant, min_leaf)
        node.cond = (name, thr, kind)
        node.left = rec(r.take(np.flatnonzero(~right)), d - 1)
        node.right = rec(r.take(np.flatnonzero(right)), d - 1)
        return node

    return rec(rows, depth)


def fit_leaves(root: Node, rows: F.Rows, group: str, quant: str) -> None:
    fitter = leaf_fitter(group, quant, fast=False)
    for node, mask in root.masks(rows):
        node.model = fitter(rows.take(np.flatnonzero(mask))) if mask.sum() >= 3 else \
            F.GroupModel(group, [], np.zeros(0))


def snap_tree(tree: TreeGroup, rows: F.Rows, quant: str) -> None:
    pairs = [(n, rows.take(np.flatnonzero(m))) for n, m in tree.root.masks(rows) if n.model is not None]
    F.snap_models([n.model for n, _ in pairs], [r for _, r in pairs], quant)


def prune(node: Node, rows: F.Rows, group: str, quant: str) -> None:
    """Bottom-up: two sibling leaves are merged when one snapped model reproduces at least as
    many of their hits exactly (splits that the cross-validation noise let through)."""
    if node.leaf:
        return
    name, thr, _ = node.cond
    with np.errstate(invalid="ignore"):
        right = np.nan_to_num(rows.cond[name][0], nan=-np.inf) > thr
    lrows, rrows = rows.take(np.flatnonzero(~right)), rows.take(np.flatnonzero(right))
    prune(node.left, lrows, group, quant)
    prune(node.right, rrows, group, quant)
    if not (node.left.leaf and node.right.leaf) or node.left.model is None or node.right.model is None:
        return
    have = int(F.exact_group(node.left.model, lrows, group, quant).sum()) + \
        int(F.exact_group(node.right.model, rrows, group, quant).sum())
    merged = leaf_fitter(group, quant, fast=False)(rows)
    F.snap_models([merged], [rows], quant)
    if int(F.exact_group(merged, rows, group, quant).sum()) >= have:
        node.cond, node.left, node.right, node.model = None, None, None, merged


# --------------------------------------------------------------------------------- tier 2

@dataclass
class _Candidate:
    hypothesis: str
    flavour: str
    quant: str
    H: TreeGroup
    V: TreeGroup
    design: Any
    train: np.ndarray
    test: np.ndarray
    choice: np.ndarray
    exact_train: float
    seconds: float = 0.0
    profile: Dict[str, float] = field(default_factory=dict)


def _structure(design, train, choice, flavour, quant, seed, deadline) -> Tuple[TreeGroup, TreeGroup]:
    rows = F.build(design, train, choice, flavour)
    H = TreeGroup(grow(rows, "H", quant, seed=seed, deadline=deadline), "H")
    V = TreeGroup(grow(rows, "V", quant, seed=seed, deadline=deadline), "V")
    return H, V


def _refit(H: TreeGroup, V: TreeGroup, design, train, choice, flavour, quant, snap: bool) -> F.Predictor:
    rows = F.build(design, train, choice, flavour)
    fit_leaves(H.root, rows, "H", quant)
    fit_leaves(V.root, rows, "V", quant)
    if snap:
        snap_tree(H, rows, quant)
        snap_tree(V, rows, quant)
        prune(H.root, rows, "H", quant)
        prune(V.root, rows, "V", quant)
    return F.Predictor(H, V, flavour, quant)


def _copy_tree(node: Node) -> Node:
    n = Node(node.n, node.cv, None, node.cond)
    if not node.leaf:
        n.left, n.right = _copy_tree(node.left), _copy_tree(node.right)
    return n


def fit_tier2(table, opts: fit.FitOptions, context: Dict[str, Any]) -> fit.TierResult:
    t0 = time.time()
    t1 = F.tier1_setting(context)
    flavour0 = t1.get("flavour", "legacy")
    quant0 = t1.get("quantization", "trunc")
    budget = float(context.get("tier_budget_s", 240.0))
    hyps = list(opts.hypotheses)
    if t1.get("hypothesis") in hyps:  # tier 1's choice first (used when time runs short)
        hyps.remove(t1["hypothesis"])
        hyps.insert(0, t1["hypothesis"])
    cands: List[_Candidate] = []
    per_hyp: Dict[str, Any] = {}
    for hyp in hyps:
        design = fit.Design(table, hyp)
        train, test = fit.split(table, design, opts)
        if len(train) < 20:
            per_hyp[hyp] = {"skipped": "fewer than 20 usable hits", "n_train": int(len(train))}
            continue
        th = time.time()
        deadline = t0 + budget
        if not t1.get("flavour"):
            t1.update(F.detect_setting(design, train, opts.flavours, opts.quantizations))
            flavour0, quant0 = t1["flavour"], t1["quantization"]
        choice = design.prior_choice.copy()
        H, V = _structure(design, train, choice, flavour0, quant0, opts.seed, deadline)
        pred = _refit(H, V, design, train, choice, flavour0, quant0, snap=False)
        # latent loop: re-pick victim candidates, regrow once, refit
        for it in range(max(1, min(opts.latent_iterations, 2))):
            new_choice, _, _ = F.repick(design, train, pred)
            if np.array_equal(new_choice[train], choice[train]):
                break
            choice = new_choice
            H, V = _structure(design, train, choice, flavour0, quant0, opts.seed, deadline)
            pred = _refit(H, V, design, train, choice, flavour0, quant0, snap=False)
        # profile flavour and quantization on the found structure (continuous fit, then snap the best two)
        prof: Dict[str, float] = {}
        trials = []
        for flavour in opts.flavours:
            for quant in opts.quantizations:
                Hc = TreeGroup(_copy_tree(H.root), "H")
                Vc = TreeGroup(_copy_tree(V.root), "V")
                p = _refit(Hc, Vc, design, train, choice, flavour, quant, snap=False)
                rate = F.exact_rate(design, train, choice, p)
                trials.append((rate, flavour, quant, Hc, Vc))
        trials.sort(key=lambda t: -t[0])
        best = None
        for rate, flavour, quant, Hc, Vc in trials[:3]:
            p = _refit(Hc, Vc, design, train, choice, flavour, quant, snap=opts.snap)
            ch2, _, _ = F.repick(design, train, p)
            r2 = F.exact_rate(design, train, ch2, p)
            prof["%s/%s" % (flavour, quant)] = r2
            if best is None or r2 > best[0]:
                best = (r2, flavour, quant, Hc, Vc, ch2)
        for rate, flavour, quant, _, _ in trials[3:]:
            prof["%s/%s (unsnapped)" % (flavour, quant)] = rate
        r2, flavour, quant, Hc, Vc, ch2 = best
        c = _Candidate(hyp, flavour, quant, Hc, Vc, design, train, test, ch2, r2, time.time() - th, prof)
        cands.append(c)
        per_hyp[hyp] = {"n_train": int(len(train)), "exact_train": r2, "flavour": flavour, "quantization": quant,
                        "leaves": len(Hc.root.leaves()) + len(Vc.root.leaves())}
        if time.time() > t0 + budget:
            break
    if not cands:
        return fit.TierResult("2", "regimes", False, notes=["no hypothesis had enough usable hits"],
                              details={"hypotheses": per_hyp})
    cands.sort(key=lambda c: (-c.exact_train, c.H.n_params() + c.V.n_params()))
    c = cands[0]
    pred = F.Predictor(c.H, c.V, c.flavour, c.quant)
    ev_train = F.evaluate(c.design, c.train, pred)
    ev_test = F.evaluate(c.design, c.test, pred)
    regimes = describe(c.H, c.V)
    ok = bool(ev_test["exact"] >= 0.99 if ev_test["n"] else ev_train["exact"] >= 0.99)
    params: Dict[str, float] = {}
    for g, tree in (("H", c.H), ("V", c.V)):
        for path, node in tree.root.leaves():
            if node.model is None:
                continue
            for name, v in node.model.params():
                params["%s[%s] %s" % (g, " & ".join(path) or "all", name)] = v
    notes = []
    n_leaves = len(c.H.root.leaves()) + len(c.V.root.leaves())
    if n_leaves == 2:
        notes.append("no condition switches the constants (one regime per group)")
    if time.time() > t0 + budget:
        notes.append("time budget of %.0f s reached: not every hypothesis/split was tried" % budget)
    res = fit.TierResult(
        tier="2", name="regimes", ok=ok, exact_train=ev_train["exact"], exact_test=ev_test["exact"],
        exact_test_prior=ev_test["exact_prior"], n_train=int(len(c.train)), n_test=int(len(c.test)),
        params=params,
        structure={"hypothesis": c.hypothesis, "flavour": c.flavour, "quantization": c.quant,
                   "regimes": regimes},
        notes=notes,
        details={"hypotheses": per_hyp, "quantization_profile": c.profile,
                 "train": {k: v for k, v in ev_train.items() if k != "choice"},
                 "test": {k: v for k, v in ev_test.items() if k != "choice"},
                 "excluded": fit.exclusions(table, c.design, opts), "seconds": round(time.time() - t0, 1),
                 "text": format_regimes(regimes),
                 # the victim positions this tier explained the training hits with (seeds tier 3)
                 "train_choice": (c.hypothesis, np.asarray(ev_train["choice"]).copy())},
    )

    def _predict(tab, idx=None, _c=c) -> np.ndarray:
        d = fit.Design(tab, _c.hypothesis)
        ii = np.arange(d.n) if idx is None else idx
        p = F.Predictor(_c.H, _c.V, _c.flavour, _c.quant)
        ch, _, _ = F.repick(d, ii, p)
        return p.ints(F.build(d, ii, ch, _c.flavour))

    res.predict = _predict
    return res


# -------------------------------------------------------------------------------- report

def describe(H: TreeGroup, V: TreeGroup) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for label, tree in (("horizontal", H), ("vertical", V)):
        cases = []
        per_leaf = []
        for path, node in tree.root.leaves():
            m = node.model
            cond = " and ".join(path) or "always"
            cases.append({"when": cond, "hits": node.n,
                          "formula": ("v_h = " if label == "horizontal" else "v_y = ") + (m.formula() if m else "?"),
                          "dropped": list(m.dropped) if m else []})
            if m is not None:
                per_leaf.append((cond, node.n, {n: v for n, v in m.params()}))
        out[label] = {"cases": cases, "factored": F.factored(per_leaf)}
    return out


def format_regimes(regimes: Dict[str, Any]) -> str:
    lines = []
    for label in ("horizontal", "vertical"):
        g = regimes.get(label) or {}
        lines.append("  %s regimes:" % label)
        for case in g.get("cases", ()):
            lines.append("    when %s (%d hits): %s" % (case["when"], case["hits"], case["formula"]))
            if case.get("dropped"):
                lines.append("      (not separable in this regime: %s)" % ", ".join(case["dropped"]))
        for f in g.get("factored", ()):
            lines.append("    factored: " + f)
    return "\n".join(lines)


fit.register_tier("2", "regimes (PLAN 16.5)", fit_tier2)

__all__ = ["fit_tier2", "grow", "TreeGroup", "Node", "describe", "format_regimes", "H_TERMS", "V_PRE", "V_POST"]
