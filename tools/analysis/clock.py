"""Server-tick clock of one recording (PLAN.md section 15.2, step 2).

Every clientbound packet gets the server tick in which it was most likely sent, and every
serverbound packet the server tick in which it was most likely processed.

Model. The server sends in per-tick bursts. A packet sent in tick T is received at client time
``t = S(T) + d_down + jitter``. The mapping ``tick_float(t)`` is a piecewise-linear curve through
the anchors (T, t) after smoothing; it absorbs the mean downstream delay, so ``tick_float`` of a
receive time is the send tick plus the jitter of that packet in ticks. Anchors, best first:

  * S03 TimeUpdate: worldAge is the exact server tick (every 20 ticks, all players in the same tick);
  * S32 ConfirmTransaction when an anti-cheat sends one per tick: consecutive action numbers are
    consecutive ticks, so each one is an anchor once the run is placed against the S03 curve;
  * S00 KeepAlive ids: server milliseconds on vanilla/Spigot; used only if they advance at
    ~1000 per second; they give the downstream jitter, and a relative clock when S03 is missing.

Between anchors the inbound stream is cut into bursts (gaps of less than ``burst_gap`` of a
tick); each burst is snapped to the nearest integer tick, non-decreasing.

Serverbound: a packet sent at ``t_tx`` reaches the server at ``t_tx + d_up``. With the curve
built from receive times, the fractional tick at arrival is ``tick_float(t_tx + RTT)`` (the
curve already contains ``d_down``; ``d_up + d_down = RTT``). The server handles packets at the
start of a tick (the main-thread task queue of 1.8), so the processing tick is the first tick
at or after the arrival: ``ceil``.

Ping. The client cannot see its own round trip in S00/C00 (it answers on the network thread
right away; that interval is reported as ``keepalive_turnaround_ms``). The round trip is taken,
best first, from the server's own measurement of those keep-alives as published in S38
(UPDATE_LATENCY / ADD_PLAYER for the own UUID), then from C02 -> S1A(2) of the target (round trip
plus the wait for the next tick, an upper bound: the 10% quantile minus 5 ms is used), else 50 ms
is assumed (flagged).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from .recording import Packet, Recording

NS_PER_TICK = 50_000_000
DEFAULT_RTT_MS = 50.0


@dataclass
class Ping:
    rtt_ms: float
    jitter_ms: float  # spread of the round-trip samples (MAD * 1.4826)
    source: str  # "s38", "c02_s1a", "assumed", "given"
    samples: int
    s38: List[float] = field(default_factory=list)
    c02_s1a: List[float] = field(default_factory=list)
    keepalive_turnaround_ms: Optional[float] = None
    downstream_jitter_ms: Optional[float] = None  # from keep-alive ids
    keepalive_rate_ok: Optional[bool] = None

    def to_json(self) -> Dict[str, Any]:
        return {
            "rtt_ms": _r(self.rtt_ms), "jitter_ms": _r(self.jitter_ms), "source": self.source,
            "samples": self.samples,
            "s38_median_ms": _r(_median(self.s38)) if self.s38 else None,
            "c02_s1a_median_ms": _r(_median(self.c02_s1a)) if self.c02_s1a else None,
            "c02_s1a_samples": len(self.c02_s1a),
            "keepalive_turnaround_ms": _r(self.keepalive_turnaround_ms),
            "downstream_jitter_ms": _r(self.downstream_jitter_ms),
            "keepalive_ids_are_server_ms": self.keepalive_rate_ok,
        }


def _r(v: Optional[float], nd: int = 4) -> Optional[float]:
    return None if v is None or (isinstance(v, float) and not math.isfinite(v)) else round(float(v), nd)


def _median(v) -> float:
    return float(np.median(np.asarray(v, dtype=float))) if len(v) else float("nan")


def _mad(v) -> float:
    a = np.asarray(v, dtype=float)
    if a.size == 0:
        return float("nan")
    return float(1.4826 * np.median(np.abs(a - np.median(a))))


def _running_median(v: np.ndarray, half: int) -> np.ndarray:
    out = np.empty_like(v)
    n = len(v)
    for i in range(n):
        out[i] = np.median(v[max(0, i - half):min(n, i + half + 1)])
    return out


@dataclass
class ClockModel:
    """Mapping client nanoTime <-> server tick of one file."""

    knots_T: np.ndarray  # anchor ticks after smoothing (strictly increasing)
    knots_t: np.ndarray  # matching client times (ns)
    slope: float  # ns per tick of the global fit
    absolute: bool  # False: ticks are relative (no S03 anchor), offset unknown
    anchors: Dict[str, int]  # anchor counts by kind
    anchors_rejected: int
    residual_jitter_ticks: float  # MAD of the anchors around the curve, in ticks
    ping: Ping
    rx_tick: Dict[int, int] = field(default_factory=dict)  # NET_RX seq -> snapped send tick
    rx_tick_float: Dict[int, float] = field(default_factory=dict)
    rx_exact: Dict[int, str] = field(default_factory=dict)  # seq -> anchor kind for anchored bursts
    bursts: int = 0
    bursts_ambiguous: int = 0
    shift_ticks: float = 0.0  # applied by pairing when aligned to another file

    @property
    def rtt_ns(self) -> float:
        return self.ping.rtt_ms * 1e6

    def tick_float(self, t_ns: float) -> float:
        """Send tick of a packet received at t_ns (fractional; the jitter shows as the fraction)."""
        kT, kt = self.knots_T, self.knots_t
        if len(kT) == 1:
            return float(kT[0] + (t_ns - kt[0]) / self.slope) + self.shift_ticks
        if t_ns <= kt[0]:
            v = kT[0] + (t_ns - kt[0]) / self.slope
        elif t_ns >= kt[-1]:
            v = kT[-1] + (t_ns - kt[-1]) / self.slope
        else:
            v = float(np.interp(t_ns, kt, kT))
        return float(v) + self.shift_ticks

    def time_of_tick(self, T: float) -> float:
        """Client receive time of a packet sent in tick T with the mean delay."""
        T = T - self.shift_ticks
        kT, kt = self.knots_T, self.knots_t
        if len(kT) == 1 or T <= kT[0]:
            return float(kt[0] + (T - kT[0]) * self.slope)
        if T >= kT[-1]:
            return float(kt[-1] + (T - kT[-1]) * self.slope)
        return float(np.interp(T, kT, kt))

    def arrival_tick_float(self, t_tx: float, rtt_ns: Optional[float] = None) -> float:
        """Fractional server tick at which a packet sent at t_tx reaches the server."""
        return self.tick_float(t_tx + (self.rtt_ns if rtt_ns is None else rtt_ns))

    def processing_tick(self, t_tx: float, rtt_ns: Optional[float] = None) -> int:
        """The server tick in which a serverbound packet sent at t_tx is most likely handled."""
        return int(math.ceil(self.arrival_tick_float(t_tx, rtt_ns) - 1e-9))

    def rx_send_tick(self, p: Packet) -> int:
        v = self.rx_tick.get(p.seq)
        if v is None:
            return int(round(self.tick_float(p.t_ns)))
        return v + int(round(self.shift_ticks))

    def uncertainty_ticks(self) -> float:
        """One-sigma uncertainty of a tick estimate of a single packet (jitter, at least 0.1)."""
        j = self.residual_jitter_ticks
        if not math.isfinite(j):
            j = 1.0
        return max(0.1, j)

    def to_json(self) -> Dict[str, Any]:
        return {
            "absolute": self.absolute,
            "anchors": self.anchors,
            "anchors_rejected": self.anchors_rejected,
            "ns_per_tick": _r(self.slope, 1),
            "residual_jitter_ticks": _r(self.residual_jitter_ticks),
            "bursts": self.bursts,
            "bursts_ambiguous": self.bursts_ambiguous,
            "shift_ticks": _r(self.shift_ticks),
            "first_anchor_tick": _r(float(self.knots_T[0]) + self.shift_ticks) if len(self.knots_T) else None,
            "ping": self.ping.to_json(),
        }


# ------------------------------------------------------------------------------------- ping

def estimate_ping(rec: Recording, rtt_ms: Optional[float] = None) -> Ping:
    s38: List[float] = []
    for p in rec.rx:
        if p.pid != 0x38 or p.f is None or p.f.get("actionId") not in (0, 2):
            continue
        for e in p.f.get("players", ()):
            if e.get("uuid") == rec.self_uuid and e.get("ping", 0) > 0:
                s38.append(float(e["ping"]))
    # S1A(2) of a target -> the last C02 ATTACK on it before (within 1.5 s). Each sample is the
    # round trip plus the wait for the server tick (plus any extra server delay): an upper bound.
    c02: List[float] = []
    attacks: Dict[int, List[int]] = {}
    for p in rec.tx:
        if p.pid == 0x02 and p.f is not None and p.f.get("actionId") == 1:
            attacks.setdefault(p.f["entityId"], []).append(p.t_ns)
    import bisect
    for p in rec.rx:
        if p.pid == 0x1A and p.f is not None and p.f.get("status") == 2:
            ts = attacks.get(p.f["entityId"])
            if not ts:
                continue
            i = bisect.bisect_left(ts, p.t_ns) - 1
            if i >= 0 and p.t_ns - ts[i] < 1.5e9:
                c02.append((p.t_ns - ts[i]) / 1e6)
    # keep-alive: turnaround and id rate
    turn: List[float] = []
    ka: List[Tuple[int, int]] = []
    pending: Dict[int, int] = {}
    for p in sorted(rec.rx + rec.tx, key=lambda q: q.seq):
        if p.pid != 0x00 or p.f is None:
            continue
        kid = p.f.get("keepAliveId")
        if p.thread is None:
            pending[kid] = p.t_ns
            ka.append((p.t_ns, kid))
        elif kid in pending:
            turn.append((p.t_ns - pending.pop(kid)) / 1e6)
    rate_ok = None
    down_jit = None
    if len(ka) >= 3:
        t = np.array([a for a, _ in ka], dtype=float) / 1e6
        ids = np.array([b for _, b in ka], dtype=float)
        ids = np.unwrap(ids, period=2.0**32) if hasattr(np, "unwrap") else ids
        slope, icpt = np.polyfit(t, ids, 1)
        rate_ok = bool(0.95 < slope < 1.05)
        if rate_ok:
            res = t - (ids - icpt) / slope
            down_jit = _mad(res - np.median(res))
    if rtt_ms is not None:
        src, rtt, jit, n = "given", float(rtt_ms), 0.0, 0
    elif s38:
        src, rtt, jit, n = "s38", _median(s38), _mad(s38), len(s38)
    elif len(c02) >= 2:
        # Upper bounds: the low tail is closest to the round trip itself.
        src, rtt, jit, n = "c02_s1a", max(0.0, float(np.quantile(c02, 0.1)) - 5.0), _mad(c02), len(c02)
    else:
        src, rtt, jit, n = "assumed", DEFAULT_RTT_MS, float("nan"), 0
    return Ping(rtt, jit, src, n, s38, c02, _median(turn) if turn else None, down_jit, rate_ok)


# ------------------------------------------------------------------------------------ anchors

def _s03_anchors(rec: Recording) -> List[Tuple[float, int, int]]:
    out = []
    for p in rec.rx:
        if p.pid == 0x03 and p.f is not None:
            out.append((float(p.f["worldAge"]), p.t_ns, p.seq))
    return out


def _fit_line(T: np.ndarray, t: np.ndarray) -> Tuple[float, float]:
    if len(T) >= 2 and np.ptp(T) > 0:
        b, a = np.polyfit(T, t, 1)
        return float(a), float(b)
    return float(t[0] - T[0] * NS_PER_TICK), float(NS_PER_TICK)


def _clean_anchors(anchors: List[Tuple[float, int, int]]) -> Tuple[List[Tuple[float, int, int]], int]:
    """Drops anchors that do not fit one line (world change, other world's time)."""
    if len(anchors) < 3:
        return anchors, 0
    T = np.array([a[0] for a in anchors])
    t = np.array([a[1] for a in anchors], dtype=float)
    keep = np.ones(len(T), bool)
    for _ in range(3):
        a, b = _fit_line(T[keep], t[keep])
        res = (t - (a + b * T)) / NS_PER_TICK
        med = np.median(res[keep])
        new = np.abs(res - med) < max(20.0, 6 * _mad(res[keep]) if keep.sum() > 2 else 20.0)
        if (new == keep).all():
            break
        keep = new
        if keep.sum() < 2:
            keep[:] = True
            break
    return [x for x, k in zip(anchors, keep) if k], int((~keep).sum())


def _s32_anchors(rec: Recording, curve) -> List[Tuple[float, int, int]]:
    """Per-tick S32 runs placed on the curve: tick = c - actionNumber (or c + actionNumber)."""
    s32 = [p for p in rec.rx if p.pid == 0x32 and p.f is not None]
    if len(s32) < 20:
        return []
    t = np.array([p.t_ns for p in s32], dtype=float)
    dt = np.diff(t) / NS_PER_TICK
    if not (0.7 < np.median(dt) < 1.3):
        return []
    acts = np.array([p.f["actionNumber"] for p in s32], dtype=float)
    Tf = np.array([curve(x) for x in t])
    best = None
    for sign in (-1.0, 1.0):
        c = Tf - sign * acts
        cm = np.median(c)
        spread = np.median(np.abs(c - cm))
        if best is None or spread < best[0]:
            best = (spread, sign, cm)
    spread, sign, cm = best
    if spread > 0.75:
        return []
    out = []
    for p, a, tf in zip(s32, acts, Tf):
        T = round(cm + sign * a)
        if abs(T - tf) < 2.5:  # a gap in the run or a reset of the counter would land far away
            out.append((float(T), p.t_ns, p.seq))
    return out


def estimate_clock(rec: Recording, rtt_ms: Optional[float] = None, burst_gap: float = 0.3,
                   smooth_half: int = 3) -> ClockModel:
    ping = estimate_ping(rec, rtt_ms)
    anchors = _s03_anchors(rec)
    kinds: Dict[str, int] = {}
    absolute = True
    anchors, rejected = _clean_anchors(anchors)
    if anchors:
        kinds["S03"] = len(anchors)
    elif ping.keepalive_rate_ok:
        # Relative clock from the keep-alive ids (server ms / 50).
        absolute = False
        ka = [p for p in rec.rx if p.pid == 0x00 and p.f is not None]
        id0 = ka[0].f["keepAliveId"]
        anchors = [(((p.f["keepAliveId"] - id0) % 2**32) / 50.0, p.t_ns, p.seq) for p in ka]
        kinds["S00"] = len(anchors)
    if not anchors:
        # Nothing at all: assume 20 ticks/s from the first received packet (relative).
        absolute = False
        t0 = rec.rx[0].t_ns if rec.rx else 0
        anchors = [(0.0, t0, -1)]
        kinds["none"] = 1

    def build(anch):
        anch = sorted(anch, key=lambda a: (a[0], a[1]))
        T = np.array([a[0] for a in anch])
        t = np.array([a[1] for a in anch], dtype=float)
        a, b = _fit_line(T, t)
        if len(T) >= 2:
            res = t - (a + b * T)
            sm = _running_median(res, smooth_half)
            # Unique ticks (S32 and S03 can share a tick): average them.
            uT, inv = np.unique(T, return_inverse=True)
            kt = np.zeros(len(uT))
            np.add.at(kt, inv, a + b * T + sm)
            kt /= np.bincount(inv)
            # Monotone in t as well.
            kt = np.maximum.accumulate(kt + np.arange(len(kt)) * 1e-3) - np.arange(len(kt)) * 1e-3
            jitter = _mad((res - sm) / b) if len(T) >= 3 else float("nan")
            return uT, kt, b, jitter
        return T, t, b, float("nan")

    kT, kt, slope, jitter = build(anchors)
    model = ClockModel(kT, kt, slope, absolute, kinds, rejected, jitter, ping)
    if absolute:
        s32 = _s32_anchors(rec, model.tick_float)
        if s32:
            kinds["S32"] = len(s32)
            kT, kt, slope, jitter2 = build(anchors + s32)
            model = ClockModel(kT, kt, slope, absolute, kinds, rejected, jitter, ping)
            exact_s32 = {seq: T for T, _, seq in s32}
        else:
            exact_s32 = {}
    else:
        exact_s32 = {}
    exact_s03 = {seq: T for T, _, seq in anchors} if kinds.get("S03") else {}
    _snap_bursts(rec, model, burst_gap, exact_s03, exact_s32)
    return model


def _snap_bursts(rec: Recording, model: ClockModel, burst_gap: float,
                 exact_s03: Dict[int, float], exact_s32: Dict[int, float]) -> None:
    rx = rec.rx
    if not rx:
        return
    gap = burst_gap * model.slope
    bursts: List[List[Packet]] = [[rx[0]]]
    for prev, p in zip(rx, rx[1:]):
        if p.t_ns - prev.t_ns > gap:
            bursts.append([p])
        else:
            bursts[-1].append(p)
    last = None
    amb = 0
    for b in bursts:
        tf = model.tick_float(b[0].t_ns)
        exact = None
        kind = None
        for p in b:
            if p.seq in exact_s03:
                exact, kind = exact_s03[p.seq], "S03"
                break
            if p.seq in exact_s32:
                exact, kind = exact_s32[p.seq], "S32"
        if exact is not None:
            T = int(exact)
        else:
            # Non-decreasing only: a server also sends between its tick bursts (packets handled
            # off the main thread, the network phase at the end of a tick), so two bursts can
            # share a tick.
            T = int(round(tf))
            if last is not None and T < last:
                T = last
            if abs(tf - T) > 0.4:
                amb += 1
        last = T if last is None else max(last, T)
        for p in b:
            model.rx_tick[p.seq] = T
            model.rx_tick_float[p.seq] = model.tick_float(p.t_ns)
            if kind:
                model.rx_exact[p.seq] = kind
    model.bursts = len(bursts)
    model.bursts_ambiguous = amb


__all__ = ["ClockModel", "Ping", "estimate_clock", "estimate_ping", "NS_PER_TICK"]
